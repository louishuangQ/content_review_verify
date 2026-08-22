"""自校验（第二阶段）检查器。

执行顺序（由 main.py 编排）：第一阶段 content-review 输出 checklist →
VerifyChecker 将文档原文 + 初审 checklist 发给 LLM → LLM 逐条复核每条审核项
描述的问题是否真实存在（pass/fail），并提出初审遗漏的新增审核项 →
合并为统一复审 checklist（保持初审字段不变，仅追加复审字段）。

复用 v2 的 LLMConfig / LLMClient（OpenAI 兼容接口，配置同源，不硬编码密钥）。
支持注入 llm_callable（messages -> raw_text）用于单元测试，避免真实网络调用。
"""
from __future__ import annotations

from typing import Any, Callable

from ..models import (
    ChecklistItem,
    VerifyItem,
    VerifyResult,
    Severity,
    FixMethod,
)
from ..llm.config import LLMConfig, LLMConfigError
from ..llm.client import LLMClient, LLMCallError
from ..llm.checker import (
    _normalize_category,
    _normalize_severity,
    _normalize_fix_method,
    _clamp_conf,
)
from .prompts import build_verify_prompt, parse_verify_json


def _normalize_verify_result(raw: Any) -> VerifyResult:
    """归一化 LLM 返回的 verify_result。非法值默认 pass（保持初审）。"""
    if isinstance(raw, str):
        key = raw.strip().lower()
        if key in VerifyResult._value2member_map_:
            return VerifyResult(key)
    return VerifyResult.passed


class VerifyChecker:
    """自校验检查器。

    verify(text, checklist_items) 返回 (verifications_by_id, new_items_dicts)。
    其中 verifications_by_id 以初审 id 为键，值为 {verify_result, verify_note}。
    """

    name = "verify"
    category = "verify"

    def __init__(
        self,
        config: LLMConfig | None = None,
        *,
        llm_callable: Callable[[list[dict[str, str]]], str] | None = None,
    ):
        self.config = config
        self._llm_callable = llm_callable

    def _call_llm(self, messages: list[dict[str, str]]) -> str:
        """调用 LLM。优先用注入的 callable（测试），否则用 LLMClient。"""
        if self._llm_callable is not None:
            return self._llm_callable(messages)
        if self.config is None:
            self.config = LLMConfig.load()
        client = LLMClient(self.config)
        return client.chat(messages)

    def verify(
        self,
        text: str,
        checklist_items: list[ChecklistItem],
        *,
        doc_url: str | None = None,
    ) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
        """对初审 checklist 逐条复核。

        Args:
            text: 文档原文（与第一阶段审核同一文档）。
            checklist_items: 第一阶段 checklist（ChecklistItem 列表）。
            doc_url: 可选文档来源。

        Returns:
            (verifications_by_id, new_items)。
            - verifications_by_id: {初审id: {"verify_result": VerifyResult,
              "verify_note": str}}
            - new_items: LLM 提出的新增项 dict 列表（初审同构字段）。

        LLM 调用失败时抛 LLMConfigError / LLMCallError，由上层（main.py）
        捕获并记录错误，不阻断响应（返回空复核结果）。
        """
        items_dicts = [it.model_dump() for it in checklist_items]
        messages = build_verify_prompt(text, items_dicts, doc_url=doc_url)

        # 走真实路径但未启用 → 视为不可用，返回空复核
        if self._llm_callable is None:
            if self.config is None:
                self.config = LLMConfig.load()
            if not self.config.enabled:
                return {}, []

        try:
            raw = self._call_llm(messages)
        except (LLMConfigError, LLMCallError):
            # 配置/调用类异常向上传播，由上层捕获并记录，不阻断响应
            raise

        verifications, new_items = parse_verify_json(raw)

        # 以初审 id 为键归集复核结论
        by_id: dict[str, dict[str, Any]] = {}
        for v in verifications:
            vid = str(v.get("id", "")).strip()
            if not vid:
                continue
            by_id[vid] = {
                "verify_result": _normalize_verify_result(v.get("verify_result")),
                "verify_note": str(v.get("verify_note", "")).strip(),
            }
        return by_id, new_items

    # ------ 组装复审 checklist ------

    @staticmethod
    def to_verified_checklist(
        checklist_items: list[ChecklistItem],
        verifications_by_id: dict[str, dict[str, Any]],
        new_items: list[dict[str, Any]],
    ) -> list[VerifyItem]:
        """把初审 checklist + LLM 复核结论合并为统一复审 checklist。

        - 初审项：保持全部初审字段不变，追加 verify_result / verify_note /
          verify_is_new=False。LLM 未给出结论的项默认 pass（保持初审结果）。
        - 新增项：初审字段以 "N/A" 标注（id="N/A"），其余字段取自 LLM，
          source="llm"，verify_result=na，verify_is_new=True。
        """
        out: list[VerifyItem] = []

        for it in checklist_items:
            base = it.model_dump()
            verdict = verifications_by_id.get(it.id)
            if verdict is not None:
                vr: VerifyResult = verdict["verify_result"]
                note: str = verdict["verify_note"]
            else:
                vr = VerifyResult.passed
                note = "LLM 未返回该条复审结论，默认保持初审结果"
            out.append(
                VerifyItem(
                    **base,
                    verify_result=vr,
                    verify_note=note,
                    verify_is_new=False,
                )
            )

        # 新增项：初审字段以 N/A 标注
        for idx, ni in enumerate(new_items, 1):
            original = str(ni.get("original", ""))[:200]
            description = str(ni.get("description", "")).strip()
            suggestion = str(ni.get("suggestion", "")).strip() or description
            out.append(
                VerifyItem(
                    id="N/A",
                    checked=False,
                    category=_normalize_category(ni.get("category")),
                    source="llm",
                    severity=_normalize_severity(ni.get("severity")),
                    description=description or "复审新增项",
                    location=str(ni.get("location", "unknown")),
                    original=original,
                    suggestion=suggestion[:500],
                    fix_method=_normalize_fix_method(ni.get("fix_method")),
                    confidence=_clamp_conf(ni.get("confidence", 0.5)),
                    verify_result=VerifyResult.not_applicable,
                    verify_note=str(ni.get("description", "")).strip()
                    or "复审新发现的遗漏问题",
                    verify_is_new=True,
                )
            )
        return out

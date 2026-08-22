"""LLM 查漏补缺检查器。

执行顺序（由 main.py 编排）：规则检查器全部跑完 → 汇总规则结果 →
将文档原文 + 规则结果一并发给 LLM → LLM 输出补充发现的问题。

本检查器不读 JSON 规则配置，而是调用 OpenAI 兼容 LLM。
支持注入 llm_callable（messages -> raw_text）用于单元测试，避免真实网络调用。
"""
from __future__ import annotations

from typing import Any, Callable

from ..models import AnnotationItem, Severity, FixMethod
from .config import LLMConfig, LLMConfigError
from .client import LLMClient, LLMCallError
from .prompts import build_review_prompt, parse_llm_json

# 中文维度名 → checklist category 英文键
DIMENSION_MAP: dict[str, str] = {
    "拼写": "spelling",
    "语法": "grammar",
    "格式": "format",
    "结构": "structure",
    "内容完整性": "content_completeness",
    "逻辑一致性": "logical_consistency",
    "术语准确性": "terminology_accuracy",
    "敏感信息": "sensitive_info",
}

# 已知英文维度键直接保留
_KNOWN_EN = set(DIMENSION_MAP.values())


def _normalize_category(raw: Any) -> str:
    if not isinstance(raw, str):
        return "unknown"
    key = raw.strip()
    # 中文直接映射
    if key in DIMENSION_MAP:
        return DIMENSION_MAP[key]
    # 英文小写后若命中已知键则保留，否则原样保留（便于扩展）
    low = key.lower()
    if low in _KNOWN_EN:
        return low
    # 容错：包含中文关键字
    for cn, en in DIMENSION_MAP.items():
        if cn in key:
            return en
    return key.lower() or "unknown"


def _normalize_severity(raw: Any) -> Severity:
    if isinstance(raw, str) and raw.strip().lower() in Severity._value2member_map_:
        return Severity(raw.strip().lower())
    return Severity.medium


def _normalize_fix_method(raw: Any) -> FixMethod:
    if isinstance(raw, str) and raw.strip().lower() in FixMethod._value2member_map_:
        return FixMethod(raw.strip().lower())
    return FixMethod.manual


def _clamp_conf(val: Any) -> float:
    try:
        v = float(val)
    except (TypeError, ValueError):
        return 0.5
    if v < 0.0:
        return 0.0
    if v > 1.0:
        return 1.0
    return v


class LLMChecker:
    """LLM 查漏补缺检查器。

    check(text, rule_findings) 返回 list[AnnotationItem]，其中
    needs_llm_review=False、checker="llm"、source 由 checklist 转换器标记为 llm。
    """

    name = "llm"
    category = "llm"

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
        # 真实路径
        if self.config is None:
            self.config = LLMConfig.load()
        client = LLMClient(self.config)
        return client.chat(messages)

    def check(
        self,
        text: str,
        rule_findings: list[dict[str, Any]] | None = None,
        *,
        doc_url: str | None = None,
    ) -> list[AnnotationItem]:
        """对文档原文做 LLM 查漏补缺。

        Args:
            text: 文档原文。
            rule_findings: 规则检查器已检出项（dict 列表），供 LLM 避免重复。
            doc_url: 可选文档来源。

        Returns:
            LLM 新发现的标注项列表（已去重规则检出项，结构同规则检查器）。
        """
        rule_findings = rule_findings or []
        messages = build_review_prompt(text, rule_findings, doc_url=doc_url)

        # 若走真实路径但未启用 / 缺配置，直接返回空（上层会先判断 enabled）
        if self._llm_callable is None:
            if self.config is None:
                self.config = LLMConfig.load()
            if not self.config.enabled:
                return []

        try:
            raw = self._call_llm(messages)
        except (LLMConfigError, LLMCallError):
            # 配置/调用类异常按领域约定向上抛，由上层（_run_llm）捕获并记录，
            # 不阻断规则结果输出。其他异常也一并传播，由上层兜底。
            raise

        issues = parse_llm_json(raw)
        return self._to_annotations(issues, rule_findings)

    def _to_annotations(
        self,
        issues: list[dict[str, Any]],
        rule_findings: list[dict[str, Any]],
    ) -> list[AnnotationItem]:
        """把 LLM 返回的 issue dict 转为 AnnotationItem，并去除与规则重复项。"""
        # 规则已检出项的 original 集合（小写、去空格）用于去重
        rule_originals = {
            str(it.get("original", "")).strip().lower()
            for it in rule_findings
            if it.get("original")
        }

        results: list[AnnotationItem] = []
        for idx, issue in enumerate(issues, 1):
            original = str(issue.get("original", ""))[:200]
            # 去重：与规则检出项原文相同则跳过
            if original and original.strip().lower() in rule_originals:
                continue
            category = _normalize_category(issue.get("category"))
            description = str(issue.get("description", "")).strip()
            suggestion = str(issue.get("suggestion", "")).strip() or description
            results.append(
                AnnotationItem(
                    checker="llm",
                    rule_id=f"LLM-{idx:03d}",
                    rule_name=description or category,
                    type=category,
                    location=str(issue.get("location", "unknown")),
                    original=original,
                    suggestion=suggestion[:500],
                    severity=_normalize_severity(issue.get("severity")),
                    fix_method=_normalize_fix_method(issue.get("fix_method")),
                    confidence=_clamp_conf(issue.get("confidence", 0.5)),
                    needs_llm_review=False,
                )
            )
        return results

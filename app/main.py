"""FastAPI 主应用 - Content Review Verify API v1.0.0

在规则引擎（5 个规则检查器）基础上新增 LLM 查漏补缺检查器、统一 checklist 输出，
以及 LLM 自校验（第二阶段）。LLM 在规则检查器全部跑完后介入，配置由
config/llm.json 或环境变量提供。
"""
from __future__ import annotations
import time
from collections import Counter

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from .models import (
    ReviewRequest,
    ReviewResponse,
    AnnotationItem,
    ChecklistItem,
    Severity,
)
from .checkers import (
    SpellingChecker,
    FormatChecker,
    DesensitizationChecker,
    StructureChecker,
    GrammarChecker,
)
from .checklist import to_checklist
from .llm import LLMChecker, LLMConfig
from .verify import VerifyChecker
from .models import VerifyRequest, VerifyResponse, VerifySummary, VerifyItem

app = FastAPI(
    title="Content Review Verify API",
    description="飞书知识库技术文档内容审核 - 规则引擎 + LLM 查漏补缺 + "
    "LLM 自校验（第二阶段）",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# 规则检查器（单例，v1 不变）
_checkers = {
    "spelling": SpellingChecker(),
    "format": FormatChecker(),
    "desensitization": DesensitizationChecker(),
    "structure": StructureChecker(),
    "grammar": GrammarChecker(),
}

ALL_CATEGORIES = list(_checkers.keys())


def _load_llm_config() -> LLMConfig:
    """加载 LLM 配置（config/llm.json 或环境变量）。"""
    return LLMConfig.load()


def _rule_findings_dicts(items: list[AnnotationItem]) -> list[dict]:
    """把规则标注项转为 LLM prompt 需要的 dict 结构。"""
    return [
        {
            "category": a.type,
            "location": a.location,
            "original": a.original,
            "suggestion": a.suggestion,
        }
        for a in items
    ]


def _run_rules(text: str, categories: list[str]) -> list[AnnotationItem]:
    """执行选定的规则检查器，返回标注项列表。"""
    all_annotations: list[AnnotationItem] = []
    for cat in categories:
        checker = _checkers[cat]
        all_annotations.extend(checker.check(text))
    return all_annotations


def _run_llm(
    text: str,
    rule_items: list[AnnotationItem],
    doc_url: str | None,
    llm_checker: LLMChecker | None,
) -> tuple[list[AnnotationItem], bool, str | None]:
    """运行 LLM 查漏补缺。返回 (llm_items, llm_used, llm_error)。"""
    if llm_checker is None:
        return [], False, None
    try:
        items = llm_checker.check(
            text, _rule_findings_dicts(rule_items), doc_url=doc_url
        )
        return items, True, None
    except Exception as exc:  # 不阻断规则结果
        return [], False, f"{type(exc).__name__}: {exc}"


@app.get("/api/v1/health")
def health():
    """健康检查"""
    cfg = _load_llm_config()
    return {
        "status": "ok",
        "version": "1.0.0",
        "checkers": list(_checkers.keys()) + ["llm", "verify"],
        "rules_count": {
            name: len(c.rules) + len(getattr(c, "struct_rules", []))
            for name, c in _checkers.items()
        },
        "llm": {
            "enabled": cfg.enabled,
            "provider": cfg.provider,
            "model": cfg.model,
            "api_base": cfg.api_base,
            "configured": bool(cfg.api_key),
        },
        "verify": {
            "enabled": cfg.enabled,
            "endpoint": "/api/v1/verify",
            "description": "第二阶段 LLM 自校验：对第一阶段 checklist 逐条复核",
        },
    }


@app.get("/api/v1/categories")
def list_categories():
    """列出可用检查器类别"""
    return {
        "categories": ALL_CATEGORIES + ["llm", "verify"],
        "descriptions": {
            "spelling": "拼写检查 - 术语表驱动（NEMA→NMEA, untill→until 等 30 条规则）",
            "format": "格式检查 - 正则+结构规则（HTML标签残留、PDF页码、全角引号、AT命令未代码块化 等）",
            "desensitization": "脱敏检查 - 模式匹配（客户名、手机号、邮箱、密钥密码、IP地址 等）",
            "structure": "结构检查 - 标题层级规则（多H1、跳级、空章节、伪标题、编号段落 等）",
            "grammar": "语法检查 - 简单规则（缺be动词、主谓一致、中式英语、冗余表达 等）",
            "llm": "LLM 查漏补缺 - 在规则检查器跑完后介入，发现规则未覆盖的问题（需配置 API key）",
            "verify": "LLM 自校验（第二阶段）- 对第一阶段 checklist 逐条复核，判断每条审核项描述的问题是否真实存在，并可新增遗漏项（需配置 API key）",
        },
    }


@app.post("/api/v1/review", response_model=ReviewResponse)
def review(req: ReviewRequest):
    """
    审核文档内容。v2 执行流程：

    1. 规则检查器（选定类别）全部跑完
    2. 若 include_llm=true，把原文 + 规则结果发给 LLM 查漏补缺
    3. 按规则项 + LLM 项合并为统一 checklist 输出

    output_format:
    - legacy：仅输出 v1 逐项标注项（annotations）
    - checklist：仅输出统一 checklist
    - all（默认）：两者都输出
    """
    if not req.text and not req.doc_url:
        raise HTTPException(status_code=400, detail="text 或 doc_url 至少提供一个")

    text = req.text or ""
    if not text and req.doc_url:
        raise HTTPException(
            status_code=501,
            detail="doc_url 自动拉取功能尚未实现，请预取文档内容后通过 text 参数传入",
        )

    categories = req.categories or ALL_CATEGORIES
    invalid = [c for c in categories if c not in _checkers]
    if invalid:
        raise HTTPException(
            status_code=400,
            detail=f"未知的规则检查器类别: {invalid}。可选: {ALL_CATEGORIES}",
        )

    start = time.time()

    # 1. 规则检查器全部跑完
    rule_annotations = _run_rules(text, categories)

    # 2. LLM 查漏补缺（可选）
    llm_items: list[AnnotationItem] = []
    llm_used = False
    llm_error: str | None = None
    if req.include_llm:
        cfg = _load_llm_config()
        llm_checker = LLMChecker(cfg)
        llm_items, llm_used, llm_error = _run_llm(
            text, rule_annotations, req.doc_url, llm_checker
        )

    elapsed_ms = int((time.time() - start) * 1000)

    all_annotations = rule_annotations + llm_items
    checklist = to_checklist(rule_annotations, llm_items)

    by_category = Counter(a.type for a in all_annotations)
    by_severity = Counter(a.severity.value for a in all_annotations)
    by_source = Counter(
        "llm" if a.checker == "llm" else "rule" for a in all_annotations
    )

    # 按 output_format 裁剪输出
    fmt = req.output_format
    out_annotations = all_annotations if fmt in ("legacy", "all") else []
    out_checklist = checklist if fmt in ("checklist", "all") else []

    return ReviewResponse(
        total_issues=len(all_annotations),
        by_category=dict(by_category),
        by_severity=dict(by_severity),
        by_source={"rule": by_source.get("rule", 0), "llm": by_source.get("llm", 0)},
        annotations=out_annotations,
        checklist=out_checklist,
        checked_categories=categories + (["llm"] if req.include_llm else []),
        text_length=len(text),
        elapsed_ms=elapsed_ms,
        llm_used=llm_used,
        llm_error=llm_error,
    )


@app.post("/api/v1/review/{checker_name}")
def review_single(checker_name: str, req: ReviewRequest):
    """
    单独调用某个检查器。

    - spelling / format / desensitization / structure / grammar：单独跑该规则检查器
    - llm：先跑全部规则检查器，再用 LLM 查漏补缺，返回统一 checklist
      （LLM 必须在规则跑完后介入，无法脱离规则独立运行）
    """
    if checker_name == "llm":
        if not req.text:
            raise HTTPException(status_code=400, detail="text 参数必填")
        cfg = _load_llm_config()
        start = time.time()
        rule_items = _run_rules(req.text, ALL_CATEGORIES)
        llm_checker = LLMChecker(cfg)
        llm_items, llm_used, llm_error = _run_llm(
            req.text, rule_items, req.doc_url, llm_checker
        )
        elapsed_ms = int((time.time() - start) * 1000)
        checklist = to_checklist(rule_items, llm_items)
        all_items = rule_items + llm_items
        return {
            "checker": "llm",
            "total_issues": len(all_items),
            "rule_issues": len(rule_items),
            "llm_issues": len(llm_items),
            "llm_used": llm_used,
            "llm_error": llm_error,
            "checklist": [c.model_dump() for c in checklist],
            "annotations": [a.model_dump() for a in all_items],
            "text_length": len(req.text),
            "elapsed_ms": elapsed_ms,
        }

    if checker_name not in _checkers:
        raise HTTPException(
            status_code=404,
            detail=f"检查器 '{checker_name}' 不存在。可选: {ALL_CATEGORIES + ['llm']}",
        )
    if not req.text:
        raise HTTPException(status_code=400, detail="text 参数必填")

    checker = _checkers[checker_name]
    start = time.time()
    items = checker.check(req.text)
    elapsed_ms = int((time.time() - start) * 1000)

    return {
        "checker": checker_name,
        "total_issues": len(items),
        "annotations": [a.model_dump() for a in items],
        "text_length": len(req.text),
        "elapsed_ms": elapsed_ms,
    }


# ===== 第二阶段：LLM 自校验 =====


@app.post("/api/v1/verify", response_model=VerifyResponse)
def verify(req: VerifyRequest):
    """
    自校验（第二阶段）：对第一阶段 content-review 输出的 checklist 逐条复核。

    执行流程：
    1. 接收被审核文档原文 + 第一阶段 checklist（初审结果）
    2. LLM 逐条对照文档原文，复核每条审核项描述的问题是否真实存在（pass/fail）
    3. LLM 同时提出初审遗漏的新增审核项
    4. 保持原 checklist 格式与字段，仅追加复审字段，按 4 板块输出：
       pass 项 / fail 项 / 新增项 / 复审结果总结

    LLM 调用失败时不阻断，响应中记录错误信息并返回空复审结果（保持初审）。
    """
    if not req.text and not req.doc_url:
        raise HTTPException(status_code=400, detail="text 或 doc_url 至少提供一个")

    text = req.text or ""
    if not text and req.doc_url:
        raise HTTPException(
            status_code=501,
            detail="doc_url 自动拉取功能尚未实现，请预取文档内容后通过 text 参数传入",
        )
    if not req.checklist:
        raise HTTPException(status_code=400, detail="checklist 不能为空")

    start = time.time()
    cfg = _load_llm_config()
    verifier = VerifyChecker(cfg)

    llm_used = False
    llm_error: str | None = None
    verifications_by_id: dict = {}
    new_items: list[dict] = []
    try:
        verifications_by_id, new_items = verifier.verify(
            text, req.checklist, doc_url=req.doc_url
        )
        # 仅在 LLM 启用时标记为已使用（verify 在未启用时提前返回空）
        llm_used = cfg.enabled
    except Exception as exc:  # 不阻断，记录错误
        llm_error = f"{type(exc).__name__}: {exc}"
        # 复核失败：所有初审项默认 pass（保持初审），无新增项
        llm_used = False
        verifications_by_id = {}
        new_items = []

    verified = VerifyChecker.to_verified_checklist(
        req.checklist, verifications_by_id, new_items
    )

    pass_items = [it for it in verified if not it.verify_is_new
                  and it.verify_result.value == "pass"]
    fail_items = [it for it in verified if not it.verify_is_new
                  and it.verify_result.value == "fail"]
    new_verify_items = [it for it in verified if it.verify_is_new]

    total_initial = len(req.checklist)
    pass_count = len(pass_items)
    fail_count = len(fail_items)
    new_count = len(new_verify_items)
    initial_accuracy = (
        round(pass_count / total_initial, 4) if total_initial else 0.0
    )

    elapsed_ms = int((time.time() - start) * 1000)

    return VerifyResponse(
        pass_items=pass_items,
        fail_items=fail_items,
        new_items=new_verify_items,
        summary=VerifySummary(
            total_initial=total_initial,
            pass_count=pass_count,
            fail_count=fail_count,
            new_count=new_count,
            initial_accuracy=initial_accuracy,
            llm_used=llm_used,
            llm_error=llm_error,
        ),
        verified_checklist=verified,
        elapsed_ms=elapsed_ms,
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8900)

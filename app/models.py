"""Pydantic 数据模型 - API 输入输出 schema

v2 在 v1 基础上：
- 保留 v1 全部字段（AnnotationItem / ReviewResponse），保证向后兼容
- 新增 ChecklistItem（统一 checklist 输出）
- ReviewRequest 新增 include_llm / output_format
- ReviewResponse 新增 checklist / llm_used / llm_error 等字段
"""
from __future__ import annotations
from pydantic import BaseModel, Field
from typing import Optional, Literal
from enum import Enum


class Severity(str, Enum):
    critical = "critical"
    high = "high"
    medium = "medium"
    low = "low"


class FixMethod(str, Enum):
    replace = "replace"
    delete = "delete"
    wrap_codeblock = "wrap_codeblock"
    manual = "manual"
    none = "none"


class ReviewRequest(BaseModel):
    """API 请求体（v2 兼容 v1）"""
    text: Optional[str] = Field(
        None, description="待审核的 Markdown 或纯文本内容"
    )
    doc_url: Optional[str] = Field(
        None, description="飞书文档 URL（需配合 fetch 模块，v1/v2 仅记录不自动拉取）"
    )
    categories: Optional[list[str]] = Field(
        None,
        description="启用的规则检查器类别，默认全部。"
        "可选: spelling, format, desensitization, structure, grammar",
        examples=[["spelling", "format", "desensitization", "structure", "grammar"]],
    )
    include_llm: bool = Field(
        False,
        description="是否在规则检查器跑完后追加 LLM 查漏补缺检查。"
        "需在 config/llm.json 或环境变量配置 API key。",
    )
    output_format: Literal["legacy", "checklist", "all"] = Field(
        "all",
        description="输出格式：legacy=仅 v1 标注项；checklist=仅统一 checklist；"
        "all=两者都输出（默认，最大兼容）",
    )


class AnnotationItem(BaseModel):
    """单条标注项（v1 结构，保留不变）"""
    checker: str = Field(description="检查器名称")
    rule_id: str = Field(description="规则 ID")
    rule_name: str = Field(description="规则名称")
    type: str = Field(description="问题类型（spelling/format/.../llm）")
    location: str = Field(description="问题位置（行号 + 行内偏移）")
    original: str = Field(description="原始文本片段")
    suggestion: str = Field(description="修正建议")
    severity: Severity = Field(description="严重级别")
    fix_method: FixMethod = Field(description="修复方式")
    confidence: float = Field(
        ge=0.0, le=1.0, description="置信度 0.0-1.0，规则引擎固定为 1.0 或 0.5（需LLM复核）"
    )
    needs_llm_review: bool = Field(
        default=False, description="是否需要 LLM 二次复核"
    )


class ChecklistItem(BaseModel):
    """统一 checklist 待确认项。

    每个审核项作为一个待确认项，用户可逐条打勾授权修改。
    source=rule 来自规则检查器，source=llm 来自 LLM 查漏补缺。
    """
    id: str = Field(description="审核项 ID（R-001 规则 / L-001 LLM）")
    checked: bool = Field(
        False, description="是否已确认/授权修改，默认 false 待用户确认"
    )
    category: str = Field(
        description="问题类别（spelling/format/structure/grammar/llm 等）"
    )
    source: Literal["rule", "llm"] = Field(
        description="来源：rule=规则检查器 / llm=LLM 查漏补缺"
    )
    severity: Severity = Field(description="严重级别")
    description: str = Field(description="问题说明")
    location: str = Field(description="问题位置")
    original: str = Field(description="原始文本片段")
    suggestion: str = Field(description="修正建议")
    fix_method: FixMethod = Field(description="修复方式")
    confidence: float = Field(
        ge=0.0, le=1.0, description="置信度 0.0-1.0"
    )


# ===== 自校验（第二阶段）数据模型 =====


class VerifyResult(str, Enum):
    """复审结果。

    - passed(值 pass)：复审确认该审核项描述的问题真实存在（初审判断正确）
    - failed(值 fail)：复审确认该审核项描述的问题不存在（初审误报）
    - not_applicable(值 na)：新增项——初审未检出，复审新发现
    """

    passed = "pass"
    failed = "fail"
    not_applicable = "na"


class VerifyItem(ChecklistItem):
    """复审 checklist 项。

    保持初审 ChecklistItem 全部字段不变，仅追加复审字段：
    - verify_result：复审结果（pass / fail / na）
    - verify_note：复审说明
    - verify_is_new：是否为复审新增项（True 时初审字段以 "N/A" 标注）
    """

    verify_result: VerifyResult = Field(
        description="复审结果: pass=确认问题存在(初审正确); "
        "fail=问题不存在(初审误报); na=新增项(初审未检出)"
    )
    verify_note: str = Field(
        default="", description="复审说明（为何 pass/fail，或新增项的发现依据）"
    )
    verify_is_new: bool = Field(
        default=False, description="是否为复审新增项（初审字段以 N/A 标注）"
    )


class VerifyRequest(BaseModel):
    """自校验 API 请求体。

    输入：被审核文档内容（markdown 文本或飞书文档 URL）+ 第一阶段 checklist JSON。
    """

    text: Optional[str] = Field(
        None, description="待复核的 Markdown 或纯文本内容（第一阶段审核同一文档）"
    )
    doc_url: Optional[str] = Field(
        None, description="飞书文档 URL（仅作上下文记录，v2 不自动拉取，需预取后用 text 传入）"
    )
    checklist: list[ChecklistItem] = Field(
        ..., description="第一阶段 content-review 输出的 checklist（初审结果）"
    )


class VerifySummary(BaseModel):
    """复审结果总结。"""

    total_initial: int = Field(description="初审审核项总数")
    pass_count: int = Field(description="复审确认问题存在（初审正确）的项数")
    fail_count: int = Field(description="复审确认问题不存在（初审误报）的项数")
    new_count: int = Field(description="复审新增项数")
    initial_accuracy: float = Field(
        description="初审准确率 = pass_count / total_initial（0.0-1.0）"
    )
    llm_used: bool = Field(default=False, description="本次是否实际调用了 LLM 复审")
    llm_error: Optional[str] = Field(
        None, description="LLM 复审错误信息（调用失败时记录，不阻断响应）"
    )


class VerifyResponse(BaseModel):
    """自校验 API 响应体。

    响应分 4 个板块组织（对照需求）：
    1. pass_items：pass 项（保持初审结果）
    2. fail_items：fail 项（增加复审结果）
    3. new_items：新增项（初审结果 N/A，增加复审结果）
    4. summary：复审结果总结

    另附 verified_checklist：含全部复审项的合并清单，便于外部程序整体消费。
    """

    pass_items: list[VerifyItem] = Field(
        default_factory=list, description="pass 项（复审确认问题存在，保持初审结果）"
    )
    fail_items: list[VerifyItem] = Field(
        default_factory=list, description="fail 项（复审确认问题不存在，初审误报）"
    )
    new_items: list[VerifyItem] = Field(
        default_factory=list, description="新增项（初审未检出，复审新发现）"
    )
    summary: VerifySummary = Field(description="复审结果总结")
    verified_checklist: list[VerifyItem] = Field(
        default_factory=list,
        description="全部复审项合并清单（pass+fail+new，保持原 checklist 顺序）",
    )
    elapsed_ms: int = Field(description="耗时（毫秒）")


class ReviewResponse(BaseModel):
    """API 响应体（v2 兼容 v1）

    legacy 字段（annotations 等）保留供 v1 调用方使用；
    checklist 为 v2 统一输出，每个审核项为待确认项。
    """
    total_issues: int = Field(description="发现问题总数（规则+LLM）")
    by_category: dict[str, int] = Field(description="按类别统计")
    by_severity: dict[str, int] = Field(description="按严重级别统计")
    by_source: dict[str, int] = Field(
        description="按来源统计（rule / llm）"
    )
    annotations: list[AnnotationItem] = Field(
        default_factory=list,
        description="v1 逐项分类标注项（output_format=legacy/all 时输出）",
    )
    checklist: list[ChecklistItem] = Field(
        default_factory=list,
        description="统一 checklist 待确认项（output_format=checklist/all 时输出）",
    )
    checked_categories: list[str] = Field(description="实际执行的检查器")
    text_length: int = Field(description="审核文本长度")
    elapsed_ms: int = Field(description="耗时（毫秒）")
    llm_used: bool = Field(
        False, description="本次是否实际调用了 LLM 检查器"
    )
    llm_error: Optional[str] = Field(
        None, description="LLM 检查器错误信息（调用失败时记录，不阻断规则结果）"
    )

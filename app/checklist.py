"""统一 checklist 转换器。

把规则检查器与 LLM 检查器的 AnnotationItem 统一转为 ChecklistItem。
- 规则项：source="rule"，id 形如 R-001
- LLM 项：source="llm"，id 形如 L-001
规则项、LLM 项各自全局自增编号（R-001/R-002…、L-001/L-002…），保证 id 唯一。
"""
from __future__ import annotations

from typing import Iterable

from .models import AnnotationItem, ChecklistItem


def _description_for(item: AnnotationItem) -> str:
    """为标注项生成 checklist 的 description。"""
    parts = []
    if item.rule_id:
        parts.append(f"[{item.rule_id}]")
    if item.rule_name:
        parts.append(item.rule_name)
    desc = " ".join(parts).strip()
    return desc or item.type


def to_checklist(
    rule_items: Iterable[AnnotationItem],
    llm_items: Iterable[AnnotationItem] | None = None,
) -> list[ChecklistItem]:
    """把规则 + LLM 标注项合并为统一 checklist。

    Args:
        rule_items: 规则检查器输出。
        llm_items: LLM 检查器输出（可选）。

    Returns:
        统一 ChecklistItem 列表。规则项在前、LLM 项在后，各自全局自增编号。
    """
    llm_items = llm_items or []

    def _build(items: Iterable[AnnotationItem], prefix: str, source: str) -> list[ChecklistItem]:
        # 同一来源内全局自增，保证 id 唯一（R-001/R-002…、L-001/L-002…）
        seq = 0
        out: list[ChecklistItem] = []
        for it in items:
            seq += 1
            cid = f"{prefix}{seq:03d}"
            out.append(
                ChecklistItem(
                    id=cid,
                    checked=False,
                    category=it.type,
                    source=source,
                    severity=it.severity,
                    description=_description_for(it),
                    location=it.location,
                    original=it.original,
                    suggestion=it.suggestion,
                    fix_method=it.fix_method,
                    confidence=it.confidence,
                )
            )
        return out

    return _build(rule_items, "R-", "rule") + _build(llm_items, "L-", "llm")

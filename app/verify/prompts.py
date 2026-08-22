"""自校验（第二阶段）LLM prompt 构建与响应解析。

设计要点（对照需求）：
- 输入初审 checklist 的每一条审核项，要求 LLM 逐条复核"该审核项描述的问题
  在文档原文中是否真实存在"。
- 对每条输出 verify_result（pass=问题存在/初审正确；fail=问题不存在/误报）
  + verify_note（复审说明）。
- 同时要求 LLM 提出初审遗漏的新增审核项（含与初审同构的完整字段）。
- 输出 JSON 结构固定，便于 VerifyChecker 合并为统一复审 checklist。
"""
from __future__ import annotations

import json
import re
from typing import Any


SYSTEM_PROMPT = (
    "你是一名严谨的技术文档复审专家。你的任务是对初审 checklist 中的每一条审核项"
    "进行逐条复核：判断该审核项所描述的问题在文档原文中是否真实存在。"
    "只依据文档原文客观判断，不要臆测；不要把初审已检出的问题重复报告为新增项。"
    "对于初审遗漏的问题，在 new_items 中按相同字段结构提出。"
)


def _format_checklist_items(items: list[dict[str, Any]]) -> str:
    """把初审 checklist 压缩成 LLM 可读的清单。"""
    if not items:
        return "（无）"
    lines = []
    for i, it in enumerate(items, 1):
        lines.append(
            f"{i}. id={it.get('id', '?')} | 类别={it.get('category', '?')} | "
            f"严重度={it.get('severity', '?')} | 位置={it.get('location', '?')} | "
            f"原文={str(it.get('original', ''))[:80]} | "
            f"说明={str(it.get('description', ''))[:120]} | "
            f"建议={str(it.get('suggestion', ''))[:80]}"
        )
    return "\n".join(lines)


def build_verify_prompt(
    text: str,
    checklist_items: list[dict[str, Any]],
    *,
    doc_url: str | None = None,
) -> list[dict[str, str]]:
    """构建发给 LLM 的复审 messages 列表。

    Args:
        text: 待复核文档原文（与第一阶段审核同一文档）。
        checklist_items: 第一阶段 checklist（dict 列表，含 id/category/severity/
            location/original/description/suggestion 等）。
        doc_url: 可选，文档来源 URL（仅作上下文提示）。

    Returns:
        OpenAI 兼容的 messages 列表 [{role, content}, ...]。
    """
    items_text = _format_checklist_items(checklist_items)

    # 截断超长文档，避免超出 token 上限
    max_chars = 12000
    shown = text if len(text) <= max_chars else (
        text[:max_chars] + f"\n\n[…文档被截断，原文共 {len(text)} 字符…]"
    )

    ids = [str(it.get("id", "")).strip() for it in checklist_items if it.get("id")]
    ids_hint = "、".join(ids) if ids else "（空）"

    user_content = f"""请对以下初审 checklist 逐条复核，判断每条审核项描述的问题在文档原文中是否真实存在。

## 复审规则
- verify_result=pass：该审核项描述的问题在原文中**确实存在**（初审判断正确）。
- verify_result=fail：该审核项描述的问题在原文中**不存在**（初审误报）。
- 必须对初审 checklist 中的**每一条**给出结论，不得遗漏。
- verify_note 简要说明判断依据（引用原文或指出缺失）。
- 若发现初审遗漏的新问题，放入 new_items，按与初审相同的字段结构填写。

## 初审 checklist（需逐条复核）
{items_text}

## 待复核文档原文
{shown}

## 输出要求
只输出一个 JSON 对象，不要输出任何解释性文字或 markdown 代码块标记。
必须覆盖初审 checklist 的全部 id（{ids_hint}）。结构如下：

{{
  "verifications": [
    {{
      "id": "初审审核项 id（如 R-001 / L-001）",
      "verify_result": "pass|fail",
      "verify_note": "复审说明"
    }}
  ],
  "new_items": [
    {{
      "category": "拼写|语法|格式|结构|内容完整性|逻辑一致性|术语准确性|敏感信息",
      "severity": "critical|high|medium|low",
      "location": "问题位置（行号或可定位的原文片段）",
      "original": "问题原文片段（≤200字符）",
      "description": "问题说明",
      "suggestion": "修正建议",
      "fix_method": "replace|delete|wrap_codeblock|manual|none",
      "confidence": 0.0到1.0之间的置信度
    }}
  ]
}}

如果没有新增项，new_items 返回 []。
"""
    if doc_url:
        user_content = f"（文档来源：{doc_url}）\n\n" + user_content

    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]


def parse_verify_json(raw: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """解析 LLM 复审返回的 JSON。

    Returns:
        (verifications, new_items)。verifications 每项含 id/verify_result/
        verify_note；new_items 每项含初审同构字段。格式异常时返回 ([], [])。
    """
    if not raw or not raw.strip():
        return [], []

    text = raw.strip()

    # 剥离 ```json ... ``` 包裹
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()

    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{[\s\S]*\}", text)
        if not m:
            return [], []
        try:
            data = json.loads(m.group(0))
        except json.JSONDecodeError:
            return [], []

    if not isinstance(data, dict):
        return [], []

    verifications = data.get("verifications", [])
    new_items = data.get("new_items", [])

    if not isinstance(verifications, list):
        verifications = []
    if not isinstance(new_items, list):
        new_items = []

    verifications = [v for v in verifications if isinstance(v, dict)]
    new_items = [n for n in new_items if isinstance(n, dict)]
    return verifications, new_items

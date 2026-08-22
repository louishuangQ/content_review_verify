"""LLM prompt 构建与响应解析。

设计要点（对照需求）：
- 告知 LLM 规则检查器已检出的问题列表（避免重复）
- 要求 LLM 输出与规则检查器相同的 JSON 结构（便于合并）
- 指定审核维度：拼写、语法、格式、结构、内容完整性、逻辑一致性、术语准确性、敏感信息
"""
from __future__ import annotations

import json
import re
from typing import Any


# LLM 被要求覆盖的审核维度
REVIEW_DIMENSIONS = [
    ("spelling", "拼写（含术语拼写、大小写规范、中英文错别字）"),
    ("grammar", "语法（主谓一致、时态、介词、中式英语、冗余表达）"),
    ("format", "格式（HTML 残留、全角符号、代码块包裹、标点空格、图片 alt）"),
    ("structure", "结构（标题层级、空章节、目录缺失、伪标题、列表拆分）"),
    ("content_completeness", "内容完整性（步骤缺失前提条件、参数说明不全、缺示例）"),
    ("logical_consistency", "逻辑一致性（前后矛盾、数值/单位/接口名不一致）"),
    ("terminology_accuracy", "术语准确性（术语误用、缩写未定义、混用）"),
    ("sensitive_info", "敏感信息（客户名、手机号、邮箱、密钥、IP、设备 ID 等明文）"),
]

SYSTEM_PROMPT = (
    "你是一名严谨的技术文档审核专家，负责审核物联网/通信模组类技术文档"
    "（Markdown 或纯文本）。你的任务是在规则检查器已检出的问题之外，"
    "「查漏补缺」地发现规则未覆盖的问题。不要重复报告规则已检出的问题。"
    "只输出真实存在的问题，宁可少报也不臆造。"
)


def _format_rule_findings(rule_items: list[dict[str, Any]]) -> str:
    """把规则检出项压缩成 LLM 可读的清单。"""
    if not rule_items:
        return "（无）"
    lines = []
    for i, it in enumerate(rule_items, 1):
        lines.append(
            f"{i}. [{it.get('category', '?')}] {it.get('location', '?')} "
            f"| 原文:{it.get('original', '')[:80]} "
            f"| 建议:{it.get('suggestion', '')[:80]}"
        )
    return "\n".join(lines)


def build_review_prompt(
    text: str,
    rule_findings: list[dict[str, Any]],
    *,
    doc_url: str | None = None,
) -> list[dict[str, str]]:
    """构建发给 LLM 的 messages 列表。

    Args:
        text: 待审核文档原文。
        rule_findings: 规则检查器已检出项（dict 列表，键含 category/location/
            original/suggestion），供 LLM 避免重复。
        doc_url: 可选，文档来源 URL（仅作上下文提示）。

    Returns:
        OpenAI 兼容的 messages 列表 [{role, content}, ...]。
    """
    dims_text = "\n".join(
        f"- {name}：{desc}" for name, desc in REVIEW_DIMENSIONS
    )
    findings_text = _format_rule_findings(rule_findings)

    # 截断超长文档，避免超出 token 上限
    max_chars = 12000
    shown = text if len(text) <= max_chars else (
        text[:max_chars] + f"\n\n[…文档被截断，原文共 {len(text)} 字符…]"
    )

    user_content = f"""请审核以下技术文档，找出规则检查器未覆盖的问题。

## 审核维度
{dims_text}

## 规则检查器已检出的问题（请勿重复报告这些）
{findings_text}

## 待审核文档原文
{shown}

## 输出要求
请只输出一个 JSON 对象，不要输出任何解释性文字或 markdown 代码块标记。
JSON 结构如下：

{{
  "issues": [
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

规则：
1. 只报告规则检查器「未」检出的新问题，不要重复已检出项。
2. 如果没有发现新问题，返回 {{"issues": []}}。
3. location 必须能让审核者定位到问题（行号或原文片段）。
4. confidence 反映你对这是一个真实问题的把握，0.0-1.0。
"""
    if doc_url:
        user_content = f"（文档来源：{doc_url}）\n\n" + user_content

    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]


def parse_llm_json(raw: str) -> list[dict[str, Any]]:
    """解析 LLM 返回的 JSON，提取 issues 列表。

    容错：剥离 markdown 代码块包裹、提取首个 JSON 对象。
    """
    if not raw or not raw.strip():
        return []

    text = raw.strip()

    # 剥离 ```json ... ``` 包裹
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()

    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # 尝试提取首个 {...} 块
        m = re.search(r"\{[\s\S]*\}", text)
        if not m:
            return []
        try:
            data = json.loads(m.group(0))
        except json.JSONDecodeError:
            return []

    if isinstance(data, list):
        return [d for d in data if isinstance(d, dict)]
    if isinstance(data, dict):
        issues = data.get("issues", data)
        if isinstance(issues, list):
            return [d for d in issues if isinstance(d, dict)]
        if isinstance(issues, dict):
            return [issues]
    return []

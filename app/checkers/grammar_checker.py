"""语法检查器 - 简单确定性规则 + 复杂句标注"""
from __future__ import annotations
import re

from .base import BaseChecker
from ..models import AnnotationItem


class GrammarChecker(BaseChecker):
    """语法检查器：缺be动词、主谓一致、冗余词、中式英语、标点空格。复杂句标注需LLM复核。"""

    name = "grammar"
    category = "grammar"
    config_file = "grammar_rules.json"

    def check(self, text: str) -> list[AnnotationItem]:
        results: list[AnnotationItem] = []
        lines = self._split_lines(text)
        in_code = False

        for line_no, offset, line in lines:
            stripped = line.strip()
            if stripped.startswith("```"):
                in_code = not in_code
                continue
            if in_code:
                continue
            # 跳过命令行
            if stripped.startswith("$") or stripped.startswith(">>>"):
                continue

            for rule in self.rules:
                patterns = rule.get("patterns", [])
                needs_llm = rule.get("needs_llm_review", False)

                for pat_str in patterns:
                    try:
                        pattern = re.compile(pat_str, re.IGNORECASE if "chinese" not in pat_str else 0)
                    except re.error:
                        continue

                    for m in pattern.finditer(line):
                        col = m.start() + 1
                        results.append(
                            self._make_annotation(
                                line_no=line_no,
                                col=col,
                                original=m.group(),
                                rule=rule,
                                confidence=0.5 if needs_llm else 1.0,
                                needs_llm=needs_llm,
                            )
                        )

        return results

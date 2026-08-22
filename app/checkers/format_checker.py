"""格式检查器 - 正则 + 结构规则"""
from __future__ import annotations
import re

from .base import BaseChecker
from ..models import AnnotationItem


class FormatChecker(BaseChecker):
    """格式检查器：正则模式匹配 + 结构化规则（图片alt超长、重复图片、注意段落未引用块化）。"""

    name = "format"
    category = "format"
    config_file = "format_rules.json"

    def check(self, text: str) -> list[AnnotationItem]:
        results: list[AnnotationItem] = []

        # 1. 正则规则检查
        results.extend(self._check_regex_rules(text))

        # 2. 结构规则检查
        results.extend(self._check_struct_rules(text))

        return results

    def _check_regex_rules(self, text: str) -> list[AnnotationItem]:
        results: list[AnnotationItem] = []
        lines = self._split_lines(text)

        for line_no, offset, line in lines:
            for rule in self.rules:
                pattern_str = rule.get("pattern", "")
                if not pattern_str:
                    continue

                try:
                    pattern = re.compile(pattern_str)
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
                        )
                    )

        return results

    def _check_struct_rules(self, text: str) -> list[AnnotationItem]:
        results: list[AnnotationItem] = []
        lines = self._split_lines(text)

        for rule in self.struct_rules:
            name = rule.get("name", "")

            if name == "image_alt_too_long":
                results.extend(self._check_alt_length(text, rule))
            elif name == "repeated_identical_images":
                results.extend(self._check_repeated_images(text, rule))
            elif name == "note_not_blockquote":
                results.extend(self._check_note_blockquote(lines, rule))

        return results

    def _check_alt_length(self, text: str, rule: dict) -> list[AnnotationItem]:
        """检查图片 alt-text 是否超长"""
        results: list[AnnotationItem] = []
        threshold = rule.get("threshold", 80)
        # Markdown 图片语法 ![alt](url)
        pattern = re.compile(r"!\[([^\]]*)\]\([^)]+\)")
        for m in pattern.finditer(text):
            alt = m.group(1)
            if len(alt) > threshold:
                # 计算行号
                pos = m.start()
                line_no = text[:pos].count("\n") + 1
                results.append(
                    self._make_annotation(
                        line_no=line_no,
                        col=m.start() - (text.rfind("\n", 0, pos) + 1) + 1,
                        original=f"![{alt[:50]}...]",
                        rule=rule,
                    )
                )
        return results

    def _check_repeated_images(self, text: str, rule: dict) -> list[AnnotationItem]:
        """检查重复图片"""
        results: list[AnnotationItem] = []
        pattern = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")
        seen: dict[str, int] = {}
        for m in pattern.finditer(text):
            url = m.group(1)
            if url in seen:
                pos = m.start()
                line_no = text[:pos].count("\n") + 1
                results.append(
                    self._make_annotation(
                        line_no=line_no,
                        col=m.start() - (text.rfind("\n", 0, pos) + 1) + 1,
                        original=f"重复图片: {url[:50]}",
                        rule=rule,
                    )
                )
            else:
                seen[url] = m.start()
        return results

    def _check_note_blockquote(self, lines: list, rule: dict) -> list[AnnotationItem]:
        """检查注意/提示段落是否未转为引用块"""
        results: list[AnnotationItem] = []
        triggers = rule.get("triggers", ["注意", "Note:", "Caution:"])
        for line_no, offset, line in lines:
            stripped = line.strip()
            for trigger in triggers:
                if stripped.startswith(trigger) and not stripped.startswith(">"):
                    results.append(
                        self._make_annotation(
                            line_no=line_no,
                            col=1,
                            original=stripped[:80],
                            rule=rule,
                        )
                    )
                    break
        return results

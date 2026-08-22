"""结构检查器 - 标题层级规则"""
from __future__ import annotations
import re

from .base import BaseChecker
from ..models import AnnotationItem


class StructureChecker(BaseChecker):
    """结构检查器：多H1、跳级、空章节、FAQ-Q应为H2、目录缺失、伪标题、编号段落应为H2。"""

    name = "structure"
    category = "structure"
    config_file = "structure_rules.json"

    def check(self, text: str) -> list[AnnotationItem]:
        results: list[AnnotationItem] = []
        lines = self._split_lines(text)

        # 1. 提取标题层级地图
        headings = self._extract_headings(lines)

        # 2. 逐规则检查
        for rule in self.rules:
            name = rule.get("name", "")

            if name == "multiple_h1":
                results.extend(self._check_multiple_h1(headings, rule))
            elif name == "heading_skip_level":
                results.extend(self._check_skip_level(headings, rule))
            elif name == "empty_section":
                results.extend(self._check_empty_section(lines, headings, rule))
            elif name == "faq_q_as_h1":
                results.extend(self._check_faq_h1(lines, rule))
            elif name == "no_toc":
                results.extend(self._check_no_toc(text, headings, rule))
            elif name == "missing_h1":
                if not headings:
                    results.append(
                        self._make_annotation(
                            line_no=1, col=1, original="(文档无H1标题)", rule=rule
                        )
                    )
            elif name == "pseudo_title_page_marker":
                results.extend(self._check_pseudo(lines, rule, rule["pattern"]))
            elif name == "pseudo_title_page_number":
                results.extend(self._check_pseudo(lines, rule, rule["pattern"]))
            elif name == "pseudo_title_cont":
                results.extend(self._check_pseudo(lines, rule, rule["pattern"]))
            elif name == "numbered_paragraph_should_be_h2":
                results.extend(self._check_numbered_paragraph(lines, rule))
            elif name == "bold_paragraph_should_be_heading":
                results.extend(self._check_bold_paragraph(lines, rule))
            elif name == "ol_split_multiple":
                results.extend(self._check_ol_split(lines, rule))

        return results

    @staticmethod
    def _extract_headings(lines: list) -> list[dict]:
        """提取所有标题，返回 [{level, text, line_no, col}]"""
        headings = []
        in_code = False
        for line_no, offset, line in lines:
            stripped = line.strip()
            if stripped.startswith("```"):
                in_code = not in_code
                continue
            if in_code:
                continue
            m = re.match(r"^(#{1,6})\s+(.+)$", stripped)
            if m:
                level = len(m.group(1))
                text = m.group(2).strip()
                headings.append({"level": level, "text": text, "line_no": line_no, "col": 1})
        return headings

    def _check_multiple_h1(self, headings: list[dict], rule: dict) -> list[AnnotationItem]:
        results = []
        h1s = [h for h in headings if h["level"] == 1]
        if len(h1s) > 1:
            for h in h1s[1:]:  # 第一个保留，其余标注
                results.append(
                    self._make_annotation(
                        line_no=h["line_no"], col=1,
                        original=f"# {h['text']}", rule=rule
                    )
                )
        return results

    def _check_skip_level(self, headings: list[dict], rule: dict) -> list[AnnotationItem]:
        results = []
        for i in range(1, len(headings)):
            prev = headings[i - 1]
            curr = headings[i]
            if curr["level"] > prev["level"] + 1:
                results.append(
                    self._make_annotation(
                        line_no=curr["line_no"], col=1,
                        original=f"H{prev['level']}→H{curr['level']} 跳级",
                        rule=rule,
                    )
                )
        return results

    def _check_empty_section(self, lines: list, headings: list[dict], rule: dict) -> list[AnnotationItem]:
        results = []
        for i, h in enumerate(headings):
            # 找到标题行到下一个标题行之间的内容
            start_line = h["line_no"]
            end_line = headings[i + 1]["line_no"] if i + 1 < len(headings) else len(lines) + 1
            has_content = False
            for line_no, offset, line in lines:
                if start_line < line_no < end_line:
                    if line.strip():
                        has_content = True
                        break
            if not has_content:
                results.append(
                    self._make_annotation(
                        line_no=h["line_no"], col=1,
                        original=f"空章节: {h['text']}", rule=rule
                    )
                )
        return results

    def _check_faq_h1(self, lines: list, rule: dict) -> list[AnnotationItem]:
        results = []
        pattern = re.compile(rule.get("pattern", r"^#\s*Q[：:].+"))
        for line_no, offset, line in lines:
            if pattern.match(line.strip()):
                results.append(
                    self._make_annotation(
                        line_no=line_no, col=1, original=line.strip()[:80], rule=rule
                    )
                )
        return results

    def _check_no_toc(self, text: str, headings: list[dict], rule: dict) -> list[AnnotationItem]:
        results = []
        min_count = rule.get("min_heading_count", 3)
        if len(headings) >= min_count:
            # 检查是否有目录标记
            toc_markers = ["Content:", "目录", "Table of Contents", "## Contents"]
            has_toc = any(m in text[:2000] for m in toc_markers)
            if not has_toc:
                results.append(
                    self._make_annotation(
                        line_no=1, col=1, original="缺少目录/Content列表", rule=rule
                    )
                )
        return results

    def _check_pseudo(self, lines: list, rule: dict, pattern_str: str) -> list[AnnotationItem]:
        results = []
        try:
            pattern = re.compile(pattern_str)
        except re.error:
            return results
        for line_no, offset, line in lines:
            if pattern.search(line.strip()):
                results.append(
                    self._make_annotation(
                        line_no=line_no, col=1, original=line.strip()[:80], rule=rule
                    )
                )
        return results

    def _check_numbered_paragraph(self, lines: list, rule: dict) -> list[AnnotationItem]:
        results = []
        pattern = re.compile(rule.get("pattern", r"^\d+\.\s+.{1,50}$"))
        in_code = False
        prev_was_content = False
        for i, (line_no, offset, line) in enumerate(lines):
            stripped = line.strip()
            if stripped.startswith("```"):
                in_code = not in_code
                continue
            if in_code:
                continue
            # 检查是否已有 heading 标记
            if stripped.startswith("#"):
                prev_was_content = True
                continue
            if pattern.match(stripped):
                # 检查前后是否为正文（不是列表项）
                next_line = lines[i + 1][2].strip() if i + 1 < len(lines) else ""
                if prev_was_content and next_line and not next_line.startswith(("-", "*")):
                    results.append(
                        self._make_annotation(
                            line_no=line_no, col=1, original=stripped[:80], rule=rule
                        )
                    )
            prev_was_content = bool(stripped)
        return results

    def _check_bold_paragraph(self, lines: list, rule: dict) -> list[AnnotationItem]:
        results = []
        pattern = re.compile(rule.get("pattern", r"^\*\*.+\*\*\s*$"))
        in_code = False
        for line_no, offset, line in lines:
            stripped = line.strip()
            if stripped.startswith("```"):
                in_code = not in_code
                continue
            if in_code:
                continue
            if pattern.match(stripped):
                results.append(
                    self._make_annotation(
                        line_no=line_no, col=1, original=stripped[:80], rule=rule
                    )
                )
        return results

    def _check_ol_split(self, lines: list, rule: dict) -> list[AnnotationItem]:
        """检查有序列表被拆分为多个独立列表"""
        results = []
        in_list = False
        list_start_count = 0
        for line_no, offset, line in lines:
            stripped = line.strip()
            m = re.match(r"^(\d+)\.\s+", stripped)
            if m:
                num = int(m.group(1))
                if not in_list:
                    in_list = True
                    list_start_count = num
                elif num == 1 and list_start_count > 1:
                    # 新列表从1开始，但前一个列表不是从1开始 → 可能被拆分
                    results.append(
                        self._make_annotation(
                            line_no=line_no, col=1,
                            original=f"有序列表序号重置为1（前序列表从{list_start_count}开始）",
                            rule=rule,
                        )
                    )
            else:
                if stripped and in_list:
                    in_list = False
        return results

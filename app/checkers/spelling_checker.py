"""拼写检查器 - 术语表驱动 + 上下文白名单防误判"""
from __future__ import annotations
import re

from .base import BaseChecker
from ..models import AnnotationItem


class SpellingChecker(BaseChecker):
    """拼写检查器：基于术语对照表（wrong→correct），支持上下文白名单防误判。"""

    name = "spelling"
    category = "spelling"
    config_file = "spelling_rules.json"

    def check(self, text: str) -> list[AnnotationItem]:
        results: list[AnnotationItem] = []
        lines = self._split_lines(text)

        for line_no, offset, line in lines:
            # 跳过代码块内的内容（但允许检查行内代码外部分）
            for rule in self.rules:
                wrong = rule["wrong"]
                correct = rule.get("correct", "")
                case_sensitive = rule.get("case_sensitive", True)

                # 上下文白名单检查
                whitelist = rule.get("whitelist", [])
                if self._in_whitelist(line, wrong, whitelist):
                    continue

                # 大小写敏感匹配
                flags = 0 if case_sensitive else re.IGNORECASE
                pattern = re.compile(re.escape(wrong), flags)

                for m in pattern.finditer(line):
                    col = m.start() + 1
                    # 检查是否在代码块内
                    if self._is_inside_inline_code(line, m.start()):
                        continue
                    # 检查是否在 AT 命令/代码块上下文
                    if self._is_protected_context(line, m.start(), m.end()):
                        continue

                    results.append(
                        self._make_annotation(
                            line_no=line_no,
                            col=col,
                            original=m.group(),
                            rule=rule,
                        )
                    )

        return results

    def _in_whitelist(self, line: str, wrong: str, whitelist: list[str]) -> bool:
        """检查当前行是否命中白名单上下文（白名单项出现说明不应改）"""
        for wl in whitelist:
            if wl in line:
                return True
        return False

    @staticmethod
    def _is_inside_inline_code(line: str, pos: int) -> bool:
        """判断位置是否在行内代码 `...` 内"""
        before = line[:pos]
        count = before.count("`")
        return count % 2 == 1

    @staticmethod
    def _is_protected_context(line: str, start: int, end: int) -> bool:
        """检查是否在受保护上下文中（代码块标记行、命令行 $ 开头）"""
        stripped = line.strip()
        if stripped.startswith("$") or stripped.startswith(">>>"):
            return True
        if stripped.startswith("```"):
            return True
        return False

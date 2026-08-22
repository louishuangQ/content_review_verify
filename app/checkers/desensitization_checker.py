"""脱敏检查器 - 模式匹配敏感信息"""
from __future__ import annotations
import re

from .base import BaseChecker
from ..models import AnnotationItem


class DesensitizationChecker(BaseChecker):
    """脱敏检查器：模式匹配客户名、手机号、邮箱、密钥/密码、IP地址、个人路径、内部代号。"""

    name = "desensitization"
    category = "desensitization"
    config_file = "desensitization_rules.json"

    def check(self, text: str) -> list[AnnotationItem]:
        results: list[AnnotationItem] = []
        lines = self._split_lines(text)

        for line_no, offset, line in lines:
            for rule in self.rules:
                patterns = rule.get("patterns", [])
                whitelist = rule.get("whitelist", [])

                for pat_str in patterns:
                    try:
                        pattern = re.compile(pat_str)
                    except re.error:
                        continue

                    for m in pattern.finditer(line):
                        # 白名单按「匹配项」粒度跳过，避免整行漏报其他敏感信息
                        if any(wl in m.group() for wl in whitelist):
                            continue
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

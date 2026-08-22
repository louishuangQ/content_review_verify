"""基类检查器 - 所有检查器继承此类"""
from __future__ import annotations
import json
import os
from abc import ABC, abstractmethod
from typing import Any

from ..models import AnnotationItem, Severity, FixMethod


class BaseChecker(ABC):
    """检查器抽象基类"""

    name: str = "base"
    category: str = "base"
    config_file: str = ""

    def __init__(self, config_dir: str | None = None):
        if config_dir is None:
            config_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config")
        self.config_dir = config_dir
        self.rules: list[dict] = []
        self._load_config()

    def _load_config(self) -> None:
        """从 JSON 配置文件加载规则"""
        if not self.config_file:
            return
        path = os.path.join(self.config_dir, self.config_file)
        if not os.path.exists(path):
            raise FileNotFoundError(f"Config file not found: {path}")
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        self.rules = data.get("rules", data.get("regex_rules", []))
        self.struct_rules = data.get("struct_rules", [])
        self._meta = data.get("_meta", {})

    def _make_annotation(
        self,
        line_no: int,
        col: int,
        original: str,
        rule: dict,
        confidence: float = 1.0,
        needs_llm: bool = False,
    ) -> AnnotationItem:
        """构造标注项"""
        return AnnotationItem(
            checker=self.name,
            rule_id=rule.get("id", ""),
            rule_name=rule.get("name", ""),
            type=self.category,
            location=f"line {line_no}, col {col}",
            original=original[:200],
            suggestion=rule.get("suggestion", rule.get("correct", "")),
            severity=Severity(rule.get("severity", "medium")),
            fix_method=FixMethod(rule.get("fix_method", "manual")),
            confidence=confidence,
            needs_llm_review=needs_llm or rule.get("needs_llm_review", False),
        )

    @abstractmethod
    def check(self, text: str) -> list[AnnotationItem]:
        """执行检查，返回标注项列表"""
        ...

    @staticmethod
    def _split_lines(text: str) -> list[tuple[int, int, str]]:
        """拆分行，返回 (行号, 起始偏移, 行内容) 列表"""
        lines = []
        offset = 0
        for i, line in enumerate(text.split("\n"), 1):
            lines.append((i, offset, line))
            offset += len(line) + 1
        return lines

    @staticmethod
    def _is_in_code_block(line: str, in_block: bool) -> bool:
        """判断当前行是否在代码块内"""
        stripped = line.strip()
        if stripped.startswith("```"):
            return not in_block  # toggle
        return in_block

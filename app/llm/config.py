"""LLM 配置：从 config/llm.json 加载，环境变量覆盖，不硬编码密钥。"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any


class LLMConfigError(Exception):
    """LLM 配置错误（缺失密钥 / 未启用等）。"""


def _coerce_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if val is None:
        return False
    return str(val).strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class LLMConfig:
    """LLM 检查器配置。环境变量优先于配置文件，绝不硬编码密钥。"""

    enabled: bool = False
    provider: str = "openai"
    model: str = "gpt-4o-mini"
    api_key: str = ""
    api_base: str = "https://api.openai.com/v1"
    max_tokens: int = 4096
    temperature: float = 0.1
    timeout: int = 60
    use_json_mode: bool = True
    # 允许在调用时注入自定义 transport（测试用 monkeypatch 替换）
    transport: Any = field(default=None, repr=False)

    @classmethod
    def load(cls, config_path: str | None = None) -> "LLMConfig":
        """加载配置：先读 JSON，再用环境变量覆盖。"""
        if config_path is None:
            config_path = os.path.join(
                os.path.dirname(os.path.dirname(__file__)),
                "config",
                "llm.json",
            )

        data: dict[str, Any] = {}
        if os.path.exists(config_path):
            with open(config_path, "r", encoding="utf-8") as f:
                data = json.load(f)

        # 环境变量覆盖（优先级最高）
        def pick(key: str, env: str) -> Any:
            if env in os.environ and os.environ[env] != "":
                return os.environ[env]
            return data.get(key)

        enabled = _coerce_bool(pick("enabled", "LLM_ENABLED"))
        use_json_mode_raw = pick("use_json_mode", "LLM_JSON_MODE")
        max_tokens_raw = pick("max_tokens", "LLM_MAX_TOKENS")
        temperature_raw = pick("temperature", "LLM_TEMPERATURE")
        timeout_raw = pick("timeout", "LLM_TIMEOUT")

        def to_int(val: Any, default: int) -> int:
            try:
                return int(val) if val is not None else default
            except (TypeError, ValueError):
                return default

        def to_float(val: Any, default: float) -> float:
            try:
                return float(val) if val is not None else default
            except (TypeError, ValueError):
                return default

        return cls(
            enabled=enabled,
            provider=str(pick("provider", "LLM_PROVIDER") or "openai"),
            model=str(pick("model", "LLM_MODEL") or "gpt-4o-mini"),
            api_key=str(pick("api_key", "LLM_API_KEY") or ""),
            api_base=str(pick("api_base", "LLM_API_BASE") or "https://api.openai.com/v1"),
            max_tokens=to_int(max_tokens_raw, 4096),
            temperature=to_float(temperature_raw, 0.1),
            timeout=to_int(timeout_raw, 60),
            use_json_mode=True if use_json_mode_raw is None else _coerce_bool(use_json_mode_raw),
        )

    def require_ready(self) -> None:
        """校验配置可用于发起调用，否则抛 LLMConfigError。"""
        if not self.enabled:
            raise LLMConfigError("LLM 检查器未启用（config/llm.json 的 enabled=false 或环境变量未设置）")
        if not self.api_key:
            raise LLMConfigError(
                "缺少 LLM API key：请在 config/llm.json 设置 api_key，"
                "或导出环境变量 LLM_API_KEY"
            )
        if not self.api_base:
            raise LLMConfigError("缺少 LLM api_base（OpenAI 兼容接口地址）")
        if not self.model:
            raise LLMConfigError("缺少 LLM model 名称")

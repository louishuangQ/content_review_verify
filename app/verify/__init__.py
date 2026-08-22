"""自校验（第二阶段）模块：LLM 驱动的初审结果复核。

复用 v2 的 LLMConfig / LLMClient（OpenAI 兼容接口，配置同源，不硬编码密钥）。
对外暴露 VerifyChecker，由 main.py 的 POST /api/v1/verify 端点编排。
"""
from .prompts import build_verify_prompt, parse_verify_json
from .checker import VerifyChecker

__all__ = [
    "VerifyChecker",
    "build_verify_prompt",
    "parse_verify_json",
]

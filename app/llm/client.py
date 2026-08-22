"""OpenAI 兼容 Chat Completions 客户端（同步，httpx 实现）。

不硬编码任何密钥；密钥来自 LLMConfig（config/llm.json 或环境变量）。
支持通过 LLMConfig.transport 注入自定义 httpx transport，便于单元测试 mock。
"""
from __future__ import annotations

import json
from typing import Any

import httpx

from .config import LLMConfig, LLMConfigError


class LLMCallError(Exception):
    """LLM 调用失败（网络 / HTTP 非 2xx / 响应解析失败）。"""


class LLMClient:
    """OpenAI 兼容接口的薄封装，只暴露 chat 方法。"""

    def __init__(self, config: LLMConfig):
        self.config = config

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }

    def _build_body(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        body = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
        }
        # 部分 OpenAI 兼容接口（DeepSeek / Moonshot 等）不支持 json_object，
        # 默认开启，可通过 config/llm.json 或 LLM_JSON_MODE 关闭。
        if self.config.use_json_mode:
            body["response_format"] = {"type": "json_object"}
        return body

    def chat(self, messages: list[dict[str, str]]) -> str:
        """发起一次 chat completion，返回 assistant 文本内容。

        失败抛 LLMCallError；配置缺失抛 LLMConfigError。
        """
        self.config.require_ready()
        url = self.config.api_base.rstrip("/") + "/chat/completions"
        body = self._build_body(messages)

        client_kwargs: dict[str, Any] = {"timeout": self.config.timeout}
        if self.config.transport is not None:
            client_kwargs["transport"] = self.config.transport

        try:
            with httpx.Client(**client_kwargs) as client:
                resp = client.post(url, headers=self._headers(), json=body)
        except httpx.HTTPError as exc:  # 网络层
            raise LLMCallError(f"LLM 网络请求失败：{exc}") from exc

        if resp.status_code >= 400:
            raise LLMCallError(
                f"LLM 接口返回 HTTP {resp.status_code}：{resp.text[:500]}"
            )

        try:
            data = resp.json()
        except json.JSONDecodeError as exc:
            raise LLMCallError(f"LLM 响应非 JSON：{exc}") from exc

        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMCallError(f"LLM 响应结构异常：{data}") from exc

        if not isinstance(content, str) or not content.strip():
            raise LLMCallError("LLM 返回空内容")
        return content

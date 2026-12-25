"""OpenAI 兼容 LLM 轻客户端：真实调用取 content 与 usage（含 cached_tokens）。离线提示词进化专用。

密钥只从环境变量读取，禁止硬编码入库。
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass

import httpx

DEFAULT_BASE_URL = "https://api.wwaihh.xyz/v1"
DEFAULT_MODEL = "deepseek-v4.1-flash"


@dataclass(frozen=True)
class ChatResult:
    content: str
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int

    @property
    def cache_hit_rate(self) -> float:
        return self.cached_tokens / self.prompt_tokens if self.prompt_tokens else 0.0


class LlmClient:
    def __init__(self, base_url: str | None = None, api_key: str | None = None,
                 model: str | None = None, timeout: float = 120.0) -> None:
        self.base_url = (base_url or os.environ.get("PROMPT_EVOLVE_BASE_URL", DEFAULT_BASE_URL)).rstrip("/")
        self.api_key = api_key or os.environ.get("PROMPT_EVOLVE_API_KEY", "").strip()
        self.model = model or os.environ.get("PROMPT_EVOLVE_MODEL", DEFAULT_MODEL)
        self._client = httpx.Client(timeout=timeout)
        if not self.api_key:
            raise RuntimeError("缺少 PROMPT_EVOLVE_API_KEY 环境变量（不硬编码密钥）")

    def chat(self, messages: list[dict[str, str]], temperature: float = 0.0,
             max_tokens: int = 1600, json_mode: bool = False, retries: int = 3) -> ChatResult:
        payload: dict[str, object] = {"model": self.model, "messages": messages,
                                      "temperature": temperature, "max_tokens": max_tokens}
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        last_error: Exception | None = None
        for attempt in range(retries):
            try:
                resp = self._client.post(
                    f"{self.base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                    json=payload)
                if resp.status_code >= 500:
                    raise httpx.HTTPStatusError("server error", request=resp.request, response=resp)
                resp.raise_for_status()
                data = resp.json()
                choice = (data.get("choices") or [{}])[0]
                content = str((choice.get("message") or {}).get("content") or "")
                usage = data.get("usage") or {}
                details = usage.get("prompt_tokens_details") or {}
                return ChatResult(content=content,
                                  prompt_tokens=int(usage.get("prompt_tokens") or 0),
                                  completion_tokens=int(usage.get("completion_tokens") or 0),
                                  cached_tokens=int(details.get("cached_tokens") or 0))
            except (httpx.HTTPError, ValueError) as exc:
                last_error = exc
                time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"LLM 调用失败（{retries} 次重试）：{last_error}")

    def chat_json(self, messages: list[dict[str, str]], temperature: float = 0.0,
                  max_tokens: int = 1600) -> dict[str, object]:
        result = self.chat(messages, temperature=temperature, max_tokens=max_tokens, json_mode=True)
        text = result.content.strip()
        if text.startswith("```"):
            text = text.strip("`")
            text = text[text.find("{"):]
        try:
            parsed = json.loads(text)
        except ValueError:
            start, end = text.find("{"), text.rfind("}")
            try:
                parsed = json.loads(text[start:end + 1]) if start >= 0 and end > start else {}
            except ValueError:
                parsed = {}
        return parsed if isinstance(parsed, dict) else {}

    def close(self) -> None:
        self._client.close()


__all__ = ["ChatResult", "DEFAULT_BASE_URL", "DEFAULT_MODEL", "LlmClient"]

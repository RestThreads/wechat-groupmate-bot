"""DeepSeek（OpenAI 兼容）对话客户端：带重试，失败抛 LLMError。"""
from __future__ import annotations

import time
from typing import Any, Callable, Protocol


class LLMError(RuntimeError):
    """模型调用重试后仍失败。"""


class ChatClient(Protocol):
    def complete(self, messages: list[dict[str, Any]]) -> str: ...


class DeepSeekClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 60.0,
        retries: int = 2,
        _client: Any = None,
        _sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if _client is None:
            from openai import OpenAI   # 延迟导入：测试和 --fake 不需要真的建连接

            _client = OpenAI(base_url=base_url, api_key=api_key or "missing", timeout=timeout)
        self._client = _client
        self._model = model
        self._retries = max(0, retries)
        self._sleep = _sleep

    def complete(self, messages: list[dict[str, Any]]) -> str:
        last: Exception | None = None
        for attempt in range(self._retries + 1):
            try:
                resp = self._client.chat.completions.create(
                    model=self._model, messages=messages
                )
                return (resp.choices[0].message.content or "").strip()
            except Exception as e:  # noqa: BLE001  网络/限流/鉴权都归到重试
                last = e
                if attempt < self._retries:
                    self._sleep(2 ** attempt)     # 1 秒、2 秒…
        raise LLMError(f"模型调用失败（重试 {self._retries} 次后）：{last!r}") from last

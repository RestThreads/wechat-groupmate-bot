"""DeepSeek（OpenAI 兼容）对话客户端：带重试，失败抛 LLMError；支持工具调用。"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Protocol

from ..config import LLMConfig


class LLMError(RuntimeError):
    """模型调用重试后仍失败。"""


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str          # 模型给的 JSON 字符串，原样保留


@dataclass(frozen=True)
class LLMReply:
    text: str
    tool_calls: tuple[ToolCall, ...] = ()

    def assistant_message(self) -> dict[str, Any]:
        """回填进对话历史的 assistant 消息（续接工具结果时必须带上）。"""
        if not self.tool_calls:
            return {"role": "assistant", "content": self.text}
        return {
            "role": "assistant",
            "content": self.text or None,
            "tool_calls": [
                {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}}
                for c in self.tool_calls
            ],
        }


class ChatClient(Protocol):
    def complete(self, messages: list[dict[str, Any]]) -> str: ...

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
    ) -> LLMReply: ...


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

    def _create(self, **kwargs: Any) -> Any:
        last: Exception | None = None
        for attempt in range(self._retries + 1):
            try:
                return self._client.chat.completions.create(model=self._model, **kwargs)
            except Exception as e:  # noqa: BLE001  网络/限流/鉴权都归到重试
                last = e
                if attempt < self._retries:
                    self._sleep(2 ** attempt)     # 1 秒、2 秒…
        raise LLMError(f"模型调用失败（重试 {self._retries} 次后）：{last!r}") from last

    def complete(self, messages: list[dict[str, Any]]) -> str:
        resp = self._create(messages=messages)
        return (resp.choices[0].message.content or "").strip()

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
    ) -> LLMReply:
        kwargs: dict[str, Any] = {"messages": messages}
        if tools:
            kwargs["tools"] = tools
        if tool_choice:
            kwargs["tool_choice"] = tool_choice
        msg = self._create(**kwargs).choices[0].message
        calls = tuple(
            ToolCall(id=str(c.id), name=str(c.function.name), arguments=str(c.function.arguments or ""))
            for c in (getattr(msg, "tool_calls", None) or [])
        )
        return LLMReply(text=(msg.content or "").strip(), tool_calls=calls)


class ReloadingClient:
    """配置里的模型设置（地址、key、模型名…）改了就重建底层客户端，保存配置后不用重启。"""

    def __init__(self, get_llm_cfg: Callable[[], LLMConfig],
                 factory: Callable[[LLMConfig], ChatClient]) -> None:
        self._get = get_llm_cfg
        self._factory = factory
        self._lock = threading.Lock()
        self._key: tuple | None = None
        self._client: ChatClient | None = None

    def _current(self) -> ChatClient:
        c = self._get()
        key = (c.base_url, c.resolve_api_key(), c.model, c.timeout, c.retries)
        with self._lock:
            if key != self._key or self._client is None:
                self._client = self._factory(c)
                self._key = key
            return self._client

    def complete(self, messages: list[dict[str, Any]]) -> str:
        return self._current().complete(messages)

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = None,
    ) -> LLMReply:
        return self._current().chat(messages, tools=tools, tool_choice=tool_choice)


def deepseek_from_config(c: LLMConfig) -> DeepSeekClient:
    return DeepSeekClient(c.base_url, c.resolve_api_key(), c.model, timeout=c.timeout, retries=c.retries)

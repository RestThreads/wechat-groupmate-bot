"""OpenAI 兼容的对话客户端：带重试，失败抛 LLMError；支持工具调用。

两种协议：chat（/chat/completions，DeepSeek 等）和 responses（/responses）。
上层一律用 chat 格式的 messages / tools，responses 客户端在这里转换。
"""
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
    """chat 协议（/chat/completions）。名字沿用历史，DeepSeek 以外的兼容服务也能用。"""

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

    def _call(self, **kwargs: Any) -> Any:
        return self._client.chat.completions.create(model=self._model, **kwargs)

    def _create(self, **kwargs: Any) -> Any:
        last: Exception | None = None
        for attempt in range(self._retries + 1):
            try:
                return self._call(**kwargs)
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


def _text_of(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):                # chat 格式的多段内容
        return "".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
    return str(content)


def to_responses_input(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """chat 格式的 messages → (instructions, input 列表)。"""
    instructions: list[str] = []
    items: list[dict[str, Any]] = []
    for m in messages:
        role = m.get("role")
        if role in ("system", "developer"):
            instructions.append(_text_of(m.get("content")))
        elif role == "tool":
            items.append({"type": "function_call_output", "call_id": str(m.get("tool_call_id", "")),
                          "output": _text_of(m.get("content"))})
        elif role == "assistant":
            text = _text_of(m.get("content"))
            if text:
                items.append({"role": "assistant", "content": text})
            for c in m.get("tool_calls") or []:
                fn = c.get("function") or {}
                items.append({"type": "function_call", "call_id": str(c.get("id", "")),
                              "name": str(fn.get("name", "")), "arguments": str(fn.get("arguments") or "")})
        else:
            items.append({"role": "user", "content": _text_of(m.get("content"))})
    return "\n\n".join(t for t in instructions if t), items


def to_responses_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """chat 格式 {"type":"function","function":{...}} → responses 格式（字段拍平）。"""
    out = []
    for t in tools:
        fn = t.get("function")
        out.append({"type": "function", **fn} if t.get("type") == "function" and isinstance(fn, dict) else t)
    return out


def parse_responses_output(resp: Any) -> LLMReply:
    texts: list[str] = []
    calls: list[ToolCall] = []
    for item in getattr(resp, "output", None) or []:
        kind = getattr(item, "type", None)
        if kind == "message":
            for part in getattr(item, "content", None) or []:
                if getattr(part, "type", None) == "output_text":
                    texts.append(str(getattr(part, "text", "") or ""))
        elif kind == "function_call":
            calls.append(ToolCall(id=str(getattr(item, "call_id", "") or getattr(item, "id", "")),
                                  name=str(getattr(item, "name", "")),
                                  arguments=str(getattr(item, "arguments", "") or "")))
    return LLMReply(text="".join(texts).strip(), tool_calls=tuple(calls))


class ResponsesClient(DeepSeekClient):
    """responses 协议（/responses）。不让服务端保存对话（store=False），每次都带完整上下文。"""

    def _call(self, **kwargs: Any) -> Any:
        instructions, items = to_responses_input(kwargs.pop("messages"))
        req: dict[str, Any] = {"model": self._model, "input": items, "store": False}
        if instructions:
            req["instructions"] = instructions
        if kwargs.get("tools"):
            req["tools"] = to_responses_tools(kwargs["tools"])
        if kwargs.get("tool_choice"):
            req["tool_choice"] = kwargs["tool_choice"]
        return self._client.responses.create(**req)

    def complete(self, messages: list[dict[str, Any]]) -> str:
        return parse_responses_output(self._create(messages=messages)).text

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
        return parse_responses_output(self._create(**kwargs))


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
        key = (c.api, c.base_url, c.resolve_api_key(), c.model, c.timeout, c.retries)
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


def client_from_config(c: LLMConfig) -> DeepSeekClient:
    cls = ResponsesClient if c.api == "responses" else DeepSeekClient
    return cls(c.base_url, c.resolve_api_key(), c.model, timeout=c.timeout, retries=c.retries)


deepseek_from_config = client_from_config      # 旧名字

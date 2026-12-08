"""内存里的假收发层：测试用，也用于在没有微信的机器上联调（--fake）。"""
from __future__ import annotations

import time
from typing import IO

from .text import clean_text
from .transport import Event, EventHandler


class FakeTransport:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.fail_sends = False
        self._handler: EventHandler | None = None
        self._connected = False

    def start(self, on_event: EventHandler) -> None:
        self._handler = on_event
        self._connected = True

    def stop(self) -> None:
        self._connected = False

    def is_connected(self) -> bool:
        return self._connected

    def send_text(self, chat_name: str, text: str) -> bool:
        if self.fail_sends:
            return False
        self.sent.append((chat_name, text))
        return True

    def emit(self, event: Event) -> None:
        if self._handler is None:
            raise RuntimeError("FakeTransport 还没 start()")
        self._handler(event)


def make_group_event(
    raw: str,
    chat_name: str = "测试群",
    sender_name: str = "小明",
    ts: float | None = None,
    is_self: bool = False,
) -> Event:
    return Event(
        chat_id=f"{chat_name}@chatroom",
        chat_name=chat_name,
        is_group=True,
        sender_id=f"wxid_{sender_name}",
        sender_name=sender_name,
        raw=raw,
        text=clean_text(raw),
        ts=time.time() if ts is None else ts,
        is_self=is_self,
    )


def run_console(transport: FakeTransport, stdin: IO[str]) -> None:
    """从输入流读 `群名|发言人|内容`，每行当作一条群消息喂给机器人。"""
    for line in stdin:
        line = line.rstrip("\n")
        if not line.strip():
            continue
        parts = line.split("|", 2)
        if len(parts) != 3:
            print("格式：群名|发言人|内容")
            continue
        chat, sender, content = (p.strip() for p in parts)
        transport.emit(make_group_event(content, chat_name=chat, sender_name=sender))

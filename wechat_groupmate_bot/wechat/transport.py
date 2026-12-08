"""收发层的抽象：核心逻辑只认这里的类型，不认具体怎么读微信。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol


@dataclass(frozen=True)
class Event:
    chat_id: str            # 会话底层 id，群是 xxx@chatroom
    chat_name: str          # 会话显示名（发送时用它找聊天）
    is_group: bool
    sender_id: str
    sender_name: str
    raw: str                # 原始正文，用来判断是否被 @
    text: str               # 清洗后的正文，用来给模型看
    ts: float
    is_self: bool = False   # 机器人所用微信号自己发的
    mentions: tuple[str, ...] = ()   # 被 @ 的 wxid 列表（读得到时才有，预留）


EventHandler = Callable[[Event], None]


class ChatTransport(Protocol):
    def start(self, on_event: EventHandler) -> None: ...

    def stop(self) -> None: ...

    def send_text(self, chat_name: str, text: str) -> bool: ...

    def is_connected(self) -> bool: ...

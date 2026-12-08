"""对话层：拼提示词 → 调模型 → 拆成适合发微信的几段。第一期不带工具。"""
from __future__ import annotations

import re
from typing import Callable, Sequence

from ..config import Config
from ..wechat.transport import Event
from .llm import ChatClient, LLMError
from .memory import MemoryStore, StoredMessage

BOT_LABEL = "我"
_SENT_SPLIT = re.compile(r"(?<=[。！？!?…])")
_BOT_PREFIX = re.compile(rf"^\s*{BOT_LABEL}\s*[:：]\s*")


def build_messages(
    persona: str,
    summary: str,
    history: Sequence[StoredMessage],
    sender_name: str,
    text: str,
) -> list[dict[str, str]]:
    system = persona.strip()
    if summary:
        system += "\n\n【此前群聊的摘要】\n" + summary
    parts: list[str] = []
    if history:
        lines = [f"{BOT_LABEL if m.is_bot else m.sender}: {m.text}" for m in history]
        parts.append("【最近的群聊记录】\n" + "\n".join(lines))
    parts.append(f"【现在 {sender_name} @ 了你，说】\n{text or '（只 @ 了你，没说别的）'}")
    parts.append("请直接用一两句话回复，语气自然；不要加“我：”之类的前缀，也不要复述上面的格式。")
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": "\n\n".join(parts)},
    ]


def split_reply(text: str, max_chars: int = 200, max_segments: int = 4) -> list[str]:
    """按换行、再按句子拆成不超过 max_chars 的几段，最多 max_segments 段。"""
    segs: list[str] = []
    for para in re.split(r"\n+", str(text or "")):
        para = para.strip()
        if not para:
            continue
        if len(para) <= max_chars:
            segs.append(para)
            continue
        cur = ""
        for sent in _SENT_SPLIT.split(para):
            if not sent:
                continue
            while len(sent) > max_chars:          # 单句就超长：硬切
                if cur.strip():
                    segs.append(cur.strip())
                    cur = ""
                segs.append(sent[:max_chars])
                sent = sent[max_chars:]
            if len(cur) + len(sent) <= max_chars:
                cur += sent
            else:
                if cur.strip():
                    segs.append(cur.strip())
                cur = sent
        if cur.strip():
            segs.append(cur.strip())
    return segs[:max_segments]


class Agent:
    def __init__(
        self,
        llm: ChatClient,
        memory: MemoryStore,
        log: Callable[[str], None] = print,
    ) -> None:
        self._llm = llm
        self._memory = memory
        self._log = log

    def reply(self, ev: Event, cfg: Config, question: str, persona: str) -> list[str]:
        """返回要发的几段话；模型失败或没内容就返回 []（群里保持安静）。"""
        history = self._memory.recent(ev.chat_id, cfg.context_messages)
        summary = self._memory.get_summary(ev.chat_id)
        messages = build_messages(persona, summary, history, ev.sender_name, question)
        try:
            raw = self._llm.complete(messages)
        except LLMError as e:
            self._log(f"[{ev.chat_name}] 模型调用失败，本次不回复：{e}")
            return []
        raw = _BOT_PREFIX.sub("", raw)
        return split_reply(raw, cfg.max_segment_chars, cfg.max_segments)

    def summarize(self, old_summary: str, msgs: Sequence[StoredMessage]) -> str:
        lines = "\n".join(f"{BOT_LABEL if m.is_bot else m.sender}: {m.text}" for m in msgs)
        user = (f"已有摘要：\n{old_summary}\n\n" if old_summary else "") + f"新增群聊记录：\n{lines}"
        messages = [
            {"role": "system", "content": "你是群聊记录整理员。把已有摘要和新增记录合并成一份不超过 300 字的中文摘要，"
                                           "保留人物、关键事实、未完成的事项，去掉寒暄。只输出摘要正文。"},
            {"role": "user", "content": user},
        ]
        return self._llm.complete(messages)

"""消息路由：过滤 → 记忆 → 判断是否被 @ → 节流 → 生成回复 → 入发送队列。"""
from __future__ import annotations

import time
from typing import Callable, Sequence

from ..config import Config
from ..wechat.mention import is_mentioned, strip_bot_mentions
from ..wechat.transport import Event
from .agent import BOT_LABEL, Agent
from .memory import MemoryStore
from .outbox import Outbox, OutItem
from .throttle import Throttle

# handle() 的返回值，测试和状态页计数都用它
IGNORED_SELF = "ignored_self"
IGNORED_PRIVATE = "ignored_private"
BLOCKED = "blocked"
GROUP_DISABLED = "group_disabled"
RECORDED = "recorded"
THROTTLED = "throttled"
LLM_FAILED = "llm_failed"
REPLIED = "replied"


class Router:
    def __init__(
        self,
        get_cfg: Callable[[], Config],
        memory: MemoryStore,
        agent: Agent,
        throttle: Throttle,
        outbox: Outbox,
        log: Callable[[str], None] = print,
        count: Callable[[str], None] = lambda key: None,
        bot_ids: Sequence[str] = (),
    ) -> None:
        self._get_cfg = get_cfg
        self._memory = memory
        self._agent = agent
        self._throttle = throttle
        self._outbox = outbox
        self._log = log
        self._count = count
        self._bot_ids = tuple(bot_ids)

    def handle(self, ev: Event) -> str:
        outcome = self._route(ev)
        self._count(outcome)
        return outcome

    def _route(self, ev: Event) -> str:
        cfg = self._get_cfg()
        if ev.is_self:
            return IGNORED_SELF                      # 机器人自己发的，永远不处理（防自问自答）
        if not ev.is_group:
            return IGNORED_PRIVATE                   # 第一期只做群聊
        if cfg.is_blocked(ev.chat_name, ev.chat_id, ev.sender_name, ev.sender_id):
            return BLOCKED
        if not cfg.group_enabled(ev.chat_name, ev.chat_id):
            return GROUP_DISABLED

        mentioned = is_mentioned(ev, cfg.aliases, self._bot_ids, cfg.require_at)
        segments: list[str] = []
        notice: str | None = None
        outcome = RECORDED
        if mentioned:
            outcome, segments, notice = self._respond(ev, cfg)

        # 先记提问再记回复，顺序才对；回复生成时读的是「提问之前」的历史
        self._memory.add(ev.chat_id, ev.sender_name, ev.text, ev.ts)
        if segments:
            self._memory.add(ev.chat_id, BOT_LABEL, "\n".join(segments), time.time(), is_bot=True)
            self._throttle.record(ev.chat_id)
            self._outbox.put(OutItem(ev.chat_name, segments))
            self._compress(ev, cfg)
        elif notice:
            self._outbox.put(OutItem(ev.chat_name, [notice]))
        return outcome

    def _respond(self, ev: Event, cfg: Config) -> tuple[str, list[str], str | None]:
        verdict = self._throttle.check(ev.chat_id, cfg.throttle)
        if verdict is not None:
            self._log(f"[{ev.chat_name}] 被 @ 但触发节流（{verdict}）")
            notice = cfg.throttle.notice if self._throttle.should_notice(ev.chat_id, cfg.throttle) else None
            return THROTTLED, [], notice
        question = strip_bot_mentions(ev.text, cfg.aliases)
        persona = cfg.persona_for(ev.chat_name, ev.chat_id)
        segments = self._agent.reply(ev, cfg, question, persona)
        if not segments:
            return LLM_FAILED, [], None
        return REPLIED, segments, None

    def _compress(self, ev: Event, cfg: Config) -> None:
        try:
            self._memory.compress_if_needed(
                ev.chat_id, keep=cfg.context_messages, trigger=cfg.summary_trigger,
                summarizer=self._agent.summarize,
            )
        except Exception as e:  # noqa: BLE001  摘要失败不影响聊天
            self._log(f"[{ev.chat_name}] 记忆压缩失败：{e!r}")

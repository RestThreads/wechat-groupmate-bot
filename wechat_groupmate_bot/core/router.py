"""消息路由：过滤 → 记忆 → 判断是否被 @ → 节流 → 生成回复 → 入发送队列。"""
from __future__ import annotations

import time
from typing import Callable, Sequence

from ..config import Config
from ..wechat.mention import is_mentioned, strip_bot_mentions
from ..wechat.transport import Event
from .agent import BOT_LABEL, Agent
from .commands import CLEAR_MEMORY, GRANT, RESET, REVOKE, parse_command
from .dsh_worker import DshJob, DshWorker
from .grants import GrantStore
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
COMMAND = "command"
DSH_QUEUED = "dsh_queued"
DSH_BUSY = "dsh_busy"

BUSY_TEXT = "手上的活太多了，稍后再 @ 我吧"
NOT_OWNER_TEXT = "只有主人可以用这个指令"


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
        grants: GrantStore | None = None,
        dsh_worker: DshWorker | None = None,
        dsh_ping: Callable[[], tuple[bool, str]] | None = None,
    ) -> None:
        self._get_cfg = get_cfg
        self._memory = memory
        self._agent = agent
        self._throttle = throttle
        self._outbox = outbox
        self._log = log
        self._count = count
        self._bot_ids = tuple(bot_ids)
        self._grants = grants
        self._dsh_worker = dsh_worker
        self._dsh_ping = dsh_ping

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
        # 指令不进记忆：模型不需要看到，「清空记忆」也不该被自己留下
        if outcome != COMMAND:
            self._memory.add(ev.chat_id, ev.sender_name, ev.text, ev.ts)
        if segments:
            self._memory.add(ev.chat_id, BOT_LABEL, "\n".join(segments), time.time(), is_bot=True)
            if not cfg.is_owner(ev.sender_id):
                self._throttle.record(ev.chat_id)
            self._outbox.put(OutItem(ev.chat_name, segments))
            self._compress(ev, cfg)
        elif notice:
            self._outbox.put(OutItem(ev.chat_name, [notice]))
        return outcome

    def _respond(self, ev: Event, cfg: Config) -> tuple[str, list[str], str | None]:
        """返回 (结果, 要发且要记进记忆的回复, 只发不记的提示)。"""
        question = strip_bot_mentions(ev.text, cfg.aliases)
        # 带上 wxid：主人要填 owners 时，@ 一下机器人就能在日志里看到自己的 wxid
        self._log(f"[{ev.chat_name}] {ev.sender_name}（{ev.sender_id or '读不到 wxid'}）@了我：{question[:40]}")
        owner = cfg.is_owner(ev.sender_id)
        cmd = parse_command(question)
        if cmd is not None:                          # 主人指令：不经模型；主人不受节流
            if not owner:
                # 非主人的拒绝也要节流，免得有人刷「授权DSH」逼机器人高频发消息
                if self._throttle.check(ev.chat_id, cfg.throttle) is not None:
                    self._log(f"[{ev.chat_name}] 非主人（{ev.sender_name}/{ev.sender_id}）的主人指令触发节流，已忽略")
                    return COMMAND, [], None
                self._throttle.record(ev.chat_id)
            return COMMAND, [], self._command(ev, cfg, cmd)

        # 主人不受节流，也不占群友的次数
        verdict = None if owner else self._throttle.check(ev.chat_id, cfg.throttle)
        if verdict is not None:
            self._log(f"[{ev.chat_name}] 被 @ 但触发节流（{verdict}）")
            notice = cfg.throttle.notice if self._throttle.should_notice(ev.chat_id, cfg.throttle) else None
            return THROTTLED, [], notice
        persona = cfg.persona_for(ev.chat_name, ev.chat_id)
        reply = self._agent.respond(ev, cfg, question, persona, allow_dsh=self._dsh_allowed(ev, cfg),
                                    from_owner=owner)
        if reply.dsh is not None and self._dsh_worker is not None:
            job = DshJob(ev.chat_id, ev.chat_name, ev.sender_name, ev.sender_id, reply.dsh)
            if not self._dsh_worker.submit(job):
                self._log(f"[{ev.chat_name}] DSH 队列已满，拒收：{reply.dsh.task[:40]}")
                return DSH_BUSY, [], BUSY_TEXT
            if not owner:
                self._throttle.record(ev.chat_id)    # 一次查询只算一次；结果由 worker 发出并写记忆
            return DSH_QUEUED, [], (cfg.dsh.ack_text or None)
        if not reply.segments:
            return LLM_FAILED, [], None
        return REPLIED, reply.segments, None

    def _dsh_allowed(self, ev: Event, cfg: Config) -> bool:
        if not cfg.dsh.enabled or self._grants is None or self._dsh_worker is None:
            return False                             # 功能没开：不写日志，免得每条都刷
        if not self._grants.is_granted(ev.chat_id):
            self._log(f"[{ev.chat_name}] 本群未授权 DSH，这次不能联网查询（主人 @ 机器人发「授权DSH」开启）")
            return False
        return True

    def _command(self, ev: Event, cfg: Config, cmd: str) -> str:
        if not cfg.is_owner(ev.sender_id):
            self._log(f"[{ev.chat_name}] 非主人（{ev.sender_name}/{ev.sender_id}）尝试主人指令，已拒绝")
            return NOT_OWNER_TEXT
        if cmd == CLEAR_MEMORY:
            self._memory.clear(ev.chat_id)
            self._log(f"[{ev.chat_name}] 主人清空了本群的上下文记忆")
            return "好的，之前聊的我都忘了，咱们重新开始～"
        if self._grants is None:
            return "这个机器人没有启用 DSH 功能"
        off_hint = "" if cfg.dsh.enabled else "（注意：配置里 dsh.enabled 还关着，需要先打开才会生效）"
        if cmd == GRANT:
            new = self._grants.grant(ev.chat_id, ev.chat_name, ev.sender_id)
            self._log(f"[{ev.chat_name}] 主人{'授权' if new else '重复授权'} DSH")
            if not new:
                return "本群之前已经授权过 DSH 了" + off_hint
            return ("已授权本群使用 DSH。注意：现在群里任何人 @ 我，都可能让 DSH 在主人电脑上查资料、执行操作；"
                    "要收回请发「取消授权DSH」。" + off_hint)
        if cmd == REVOKE:
            removed = self._grants.revoke(ev.chat_id)
            self._log(f"[{ev.chat_name}] 主人收回 DSH 授权（之前{'有' if removed else '没有'}授权）")
            return "已收回本群的 DSH 授权" if removed else "本群本来就没有授权 DSH"
        if cmd == RESET:
            had = self._grants.reset_session(ev.chat_id)
            self._log(f"[{ev.chat_name}] 主人重置了 DSH 会话（之前{'有' if had else '没有'}会话）")
            return "好的，下次用 DSH 会开一个新的 DSH 会话，之前查过的内容它就不记得了"
        granted = self._grants.is_granted(ev.chat_id)
        sid = self._grants.get_session(ev.chat_id)
        parts = [f"本群 DSH：{'已授权' if granted else '未授权'}", f"功能{'已开启' if cfg.dsh.enabled else '未开启'}",
                 f"会话：{sid[-8:] if sid else '还没有（下次使用时新建）'}"]
        if cfg.dsh.enabled and self._dsh_ping is not None:
            parts.append(self._dsh_ping()[1])
        return "；".join(parts)

    def _compress(self, ev: Event, cfg: Config) -> None:
        try:
            self._memory.compress_if_needed(
                ev.chat_id, keep=cfg.context_messages, trigger=cfg.summary_trigger,
                summarizer=self._agent.summarize,
            )
        except Exception as e:  # noqa: BLE001  摘要失败不影响聊天
            self._log(f"[{ev.chat_name}] 记忆压缩失败：{e!r}")

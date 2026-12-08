"""后台执行 DSH 任务：串行、一次一个；收消息的线程只管把任务放进来，不等结果。

每个任务起一个独立的 dsh 进程，超时就连进程一起结束，不存在「迟到的结果串到下一个任务」的问题。
每个群有自己的 DSH 会话：第一次新建，会话 id 存进数据库，之后续用。
"""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass
from typing import Callable, Protocol

from ..config import Config
from .agent import BOT_LABEL, Agent, PendingDsh
from .grants import GrantStore
from pathlib import Path

from .dsh import DshHeadless, DshResult
from .memory import MemoryStore
from .outbox import Outbox, OutItem

FAIL_TEXT = "DSH 那边暂时用不了，稍后再试试吧"
TIMEOUT_TEXT = "DSH 查太久了，这次先算了"


class DshAsker(Protocol):
    def ask(self, task: str, sender_name: str, sender_id: str, group_name: str,
            chat_id: str = "", session_id: str = "") -> DshResult: ...


def default_client_factory(log: Callable[[str], None]) -> Callable[[Config], DshHeadless]:
    """每个任务按当前配置新建客户端，设置页改了立即生效。"""
    def make(cfg: Config) -> DshHeadless:
        d = cfg.dsh
        return DshHeadless(
            command=d.command, permission_mode=d.permission_mode, timeout_sec=d.timeout_sec,
            workdir=Path(cfg.data_dir) / "dsh-work", logs_dir=Path(cfg.data_dir) / "dsh-logs",
            fallback_api_key=cfg.llm.resolve_api_key(), log=log,
        )
    return make


@dataclass
class DshJob:
    chat_id: str
    chat_name: str
    sender_name: str
    sender_id: str
    pending: PendingDsh


class DshWorker:
    def __init__(
        self,
        client_factory: Callable[[Config], DshAsker],
        agent: Agent,
        memory: MemoryStore,
        outbox: Outbox,
        get_cfg: Callable[[], Config],
        log: Callable[[str], None] = print,
        count: Callable[[str], None] = lambda key: None,
        sessions: GrantStore | None = None,
    ) -> None:
        self._factory = client_factory
        self._sessions = sessions
        self._agent = agent
        self._memory = memory
        self._outbox = outbox
        self._get_cfg = get_cfg
        self._log = log
        self._count = count
        self._q: "queue.Queue[DshJob]" = queue.Queue()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def submit(self, job: DshJob) -> bool:
        """排队的任务（不含正在跑的）达到 max_pending 就拒收。"""
        with self._lock:
            if self._q.qsize() >= self._get_cfg().dsh.max_pending:
                return False
            self._q.put(job)
            return True

    def pending(self) -> int:
        return self._q.qsize()

    def run_once(self, timeout: float = 0.0) -> bool:
        try:
            job = self._q.get(timeout=timeout) if timeout > 0 else self._q.get_nowait()
        except queue.Empty:
            return False
        cfg = self._get_cfg()
        self._log(f"[{job.chat_name}] 交给 DSH（{job.sender_name}）：{job.pending.task[:60]}")
        client = None
        try:
            client = self._factory(cfg)
            sid = self._sessions.get_session(job.chat_id) if self._sessions else ""
            result = client.ask(job.pending.task, job.sender_name, job.sender_id, job.chat_name,
                                chat_id=job.chat_id, session_id=sid)
        except Exception as e:  # noqa: BLE001  任何异常都要给群里一个交代
            result = DshResult(False, error=repr(e))
        finally:
            close = getattr(client, "close", None)
            if callable(close):
                close()
        if self._sessions is not None and result.session_id:
            self._sessions.set_session(job.chat_id, result.session_id)
        if result.ok:
            self._log(f"[{job.chat_name}] DSH 完成（{result.elapsed_sec:.0f} 秒）：{' '.join(result.text.split())[:60]}")
            segments = self._agent.finish(job.pending, result.text, cfg)
            self._count("dsh_ok")
        else:
            self._log(f"[{job.chat_name}] DSH 任务失败：{result.error}")
            segments = [TIMEOUT_TEXT if result.timed_out else FAIL_TEXT]
            self._count("dsh_failed")
        self._memory.add(job.chat_id, BOT_LABEL, "\n".join(segments), time.time(), is_bot=True)
        self._outbox.put(OutItem(job.chat_name, segments))
        return True

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def loop() -> None:
            while not self._stop.is_set():
                try:
                    self.run_once(timeout=0.5)
                except Exception as e:  # noqa: BLE001  后台线程不能死
                    self._log(f"DSH 线程异常：{e!r}")

        self._thread = threading.Thread(target=loop, name="dsh-worker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)

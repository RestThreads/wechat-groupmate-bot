"""后台执行 DSH 任务：串行、一次一个；收消息的线程只管把任务放进来，不等结果。"""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass
from typing import Callable, Protocol

from ..config import Config
from .agent import BOT_LABEL, Agent, PendingDsh
from .dsh import DshClient, DshResult
from .memory import MemoryStore
from .outbox import Outbox, OutItem

FAIL_TEXT = "DSH 那边暂时用不了，稍后再试试吧"
TIMEOUT_TEXT = "DSH 查太久了，这次先算了"


class DshAsker(Protocol):
    def ask(self, task: str, sender_name: str, sender_id: str, group_name: str) -> DshResult: ...

    def drain(self, tags: set[str], wait_sec: float) -> set[str]: ...


def default_client_factory(log: Callable[[str], None]) -> Callable[[Config], DshClient]:
    """每个任务按当前配置新建客户端，地址/令牌改了热重载就能生效。"""
    def make(cfg: Config) -> DshClient:
        d = cfg.dsh
        return DshClient(d.base_url, d.token, d.timeout_sec, d.poll_sec, log)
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
    ) -> None:
        self._factory = client_factory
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
        self._late: set[str] = set()     # 超时了、DSH 可能还在跑的任务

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
            if self._late:
                self._log(f"上个 DSH 任务超时，先等它的迟到结果（最多 {int(cfg.dsh.timeout_sec)} 秒）")
                self._late = client.drain(self._late, cfg.dsh.timeout_sec)
                if self._late:
                    self._log("⚠ 上个超时任务的结果还没回来，继续发新任务；这次的结果可能错位")
                    self._late = set()
            result = client.ask(job.pending.task, job.sender_name, job.sender_id, job.chat_name)
            if result.timed_out and result.tag:
                self._late.add(result.tag)
        except Exception as e:  # noqa: BLE001  任何异常都要给群里一个交代
            result = DshResult(False, error=repr(e))
        finally:
            close = getattr(client, "close", None)
            if callable(close):
                close()
        if result.ok:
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

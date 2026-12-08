"""串行发送队列：UI 自动化一次只能发一条，所以所有出站消息排队、逐段发送。"""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass
from typing import Callable

from ..config import Config
from ..wechat.transport import ChatTransport


@dataclass
class OutItem:
    chat_name: str
    segments: list[str]


class Outbox:
    def __init__(
        self,
        transport: ChatTransport,
        get_cfg: Callable[[], Config],
        log: Callable[[str], None] = print,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._transport = transport
        self._get_cfg = get_cfg
        self._log = log
        self._sleep = sleep
        self._q: "queue.Queue[OutItem]" = queue.Queue()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.sent_count = 0

    def put(self, item: OutItem) -> None:
        self._q.put(item)

    def pending(self) -> int:
        return self._q.qsize()

    def run_once(self, timeout: float = 0.0) -> bool:
        """处理队首一项。队列空返回 False。"""
        try:
            item = self._q.get(timeout=timeout) if timeout > 0 else self._q.get_nowait()
        except queue.Empty:
            return False
        cfg = self._get_cfg()
        for i, seg in enumerate(item.segments):
            if i > 0 and cfg.segment_delay_sec > 0:
                self._sleep(cfg.segment_delay_sec)
            if cfg.dry_run:
                self._log(f"[试运行] 本该发给「{item.chat_name}」：{seg}")
                continue
            try:
                ok = self._transport.send_text(item.chat_name, seg)
            except Exception as e:  # noqa: BLE001
                self._log(f"[{item.chat_name}] 发送异常：{e!r}")
                ok = False
            if not ok:
                self._log(f"[{item.chat_name}] 发送失败，丢弃剩余 {len(item.segments) - i - 1} 段")
                break
            self.sent_count += 1
        return True

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def loop() -> None:
            while not self._stop.is_set():
                try:
                    self.run_once(timeout=0.5)
                except Exception as e:  # noqa: BLE001  发送线程不能死
                    self._log(f"发送线程异常：{e!r}")

        self._thread = threading.Thread(target=loop, name="outbox", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)

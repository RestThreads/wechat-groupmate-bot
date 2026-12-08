"""运行时状态：日志环形缓冲 + 计数器，状态页读它。"""
from __future__ import annotations

import threading
import time
from collections import Counter, deque


class RuntimeState:
    def __init__(self, max_logs: int = 200) -> None:
        self.started_at = time.time()
        self._logs: deque[str] = deque(maxlen=max_logs)
        self._counters: Counter[str] = Counter()
        self._lock = threading.Lock()

    def log(self, msg: str) -> None:
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        with self._lock:
            self._logs.append(line)
        print(line, flush=True)

    def count(self, key: str) -> None:
        with self._lock:
            self._counters[key] += 1

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "uptime_sec": int(time.time() - self.started_at),
                "counters": dict(self._counters),
                "logs": list(self._logs),
            }

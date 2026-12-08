"""运行时状态：日志环形缓冲、计数器、最近出现过的群（配置页用来一键加群）。"""
from __future__ import annotations

import threading
import time
from collections import Counter, deque


class RuntimeState:
    def __init__(self, max_logs: int = 200, max_chats: int = 50) -> None:
        self.started_at = time.time()
        self._logs: deque[str] = deque(maxlen=max_logs)
        self._counters: Counter[str] = Counter()
        self._chats: dict[str, dict] = {}
        self._max_chats = max_chats
        self._lock = threading.Lock()

    def log(self, msg: str) -> None:
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        with self._lock:
            self._logs.append(line)
        print(line, flush=True)

    def count(self, key: str) -> None:
        with self._lock:
            self._counters[key] += 1

    def seen_chat(self, chat_id: str, chat_name: str, ts: float | None = None) -> None:
        with self._lock:
            c = self._chats.get(chat_id) or {"chat_id": chat_id, "count": 0}
            c["chat_name"] = chat_name
            c["last_seen"] = time.time() if ts is None else ts
            c["count"] += 1
            self._chats[chat_id] = c
            if len(self._chats) > self._max_chats:
                oldest = min(self._chats.values(), key=lambda x: x["last_seen"])
                del self._chats[oldest["chat_id"]]

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "uptime_sec": int(time.time() - self.started_at),
                "counters": dict(self._counters),
                "logs": list(self._logs),
                "recent_chats": sorted((dict(c) for c in self._chats.values()),
                                       key=lambda c: c["last_seen"], reverse=True),
            }

"""发送节流：每群最小间隔 + 每小时上限；超限时的提示也限频，免得自己刷屏。"""
from __future__ import annotations

import time
from collections import defaultdict, deque
from typing import Callable

from ..config import ThrottleConfig

INTERVAL = "interval"
HOURLY = "hourly"


class Throttle:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._sent: dict[str, deque[float]] = defaultdict(deque)
        self._last_notice: dict[str, float] = {}

    def check(self, chat_id: str, cfg: ThrottleConfig) -> str | None:
        """返回 None 表示可以回；否则返回被拦的原因。"""
        now = self._clock()
        hits = self._sent[chat_id]
        while hits and now - hits[0] >= 3600:
            hits.popleft()
        if cfg.min_interval_sec > 0 and hits and now - hits[-1] < cfg.min_interval_sec:
            return INTERVAL
        if cfg.max_per_hour > 0 and len(hits) >= cfg.max_per_hour:
            return HOURLY
        return None

    def record(self, chat_id: str) -> None:
        self._sent[chat_id].append(self._clock())

    def should_notice(self, chat_id: str, cfg: ThrottleConfig) -> bool:
        """被拦时要不要发一句提示。同一个群在冷却期内只提示一次。"""
        if not cfg.notice:
            return False
        now = self._clock()
        last = self._last_notice.get(chat_id)
        if last is not None and now - last < cfg.notice_cooldown_sec:
            return False
        self._last_notice[chat_id] = now
        return True

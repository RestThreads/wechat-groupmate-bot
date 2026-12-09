"""每个群独立的对话记忆：SQLite 存消息 + 滚动摘要，重启不丢。"""
from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import Callable, Sequence


@dataclass(frozen=True)
class StoredMessage:
    id: int
    chat_id: str
    sender: str
    text: str
    ts: float
    is_bot: bool


Summarizer = Callable[[str, Sequence[StoredMessage]], str]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT    NOT NULL,
    sender  TEXT    NOT NULL,
    text    TEXT    NOT NULL,
    ts      REAL    NOT NULL,
    is_bot  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_messages_chat ON messages (chat_id, id);
CREATE TABLE IF NOT EXISTS summaries (
    chat_id TEXT PRIMARY KEY,
    summary TEXT    NOT NULL,
    upto_id INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS cutoffs (
    chat_id  TEXT PRIMARY KEY,
    after_id INTEGER NOT NULL
);
"""


class MemoryStore:
    def __init__(self, path: str = ":memory:") -> None:
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row(r: tuple) -> StoredMessage:
        return StoredMessage(r[0], r[1], r[2], r[3], r[4], bool(r[5]))

    def add(self, chat_id: str, sender: str, text: str,
            ts: float | None = None, is_bot: bool = False) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO messages (chat_id, sender, text, ts, is_bot) VALUES (?,?,?,?,?)",
                (chat_id, sender, text, time.time() if ts is None else ts, int(is_bot)),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def _cutoff(self, chat_id: str) -> int:
        """清空过记忆的群：只看这个 id 之后的消息。调用方要持有锁。"""
        r = self._conn.execute("SELECT after_id FROM cutoffs WHERE chat_id=?", (chat_id,)).fetchone()
        return r[0] if r else 0

    def clear(self, chat_id: str) -> None:
        """清空本群的上下文记忆：删掉摘要，之前的消息不再交给模型。

        消息行本身不删（日记功能以后还要用），只记下「从哪条之后算起」。
        """
        with self._lock:
            r = self._conn.execute("SELECT MAX(id) FROM messages WHERE chat_id=?", (chat_id,)).fetchone()
            self._conn.execute(
                "INSERT INTO cutoffs (chat_id, after_id) VALUES (?,?) "
                "ON CONFLICT(chat_id) DO UPDATE SET after_id=excluded.after_id",
                (chat_id, r[0] or 0),
            )
            self._conn.execute("DELETE FROM summaries WHERE chat_id=?", (chat_id,))
            self._conn.commit()

    def recent(self, chat_id: str, limit: int) -> list[StoredMessage]:
        """最近 limit 条（清空记忆之后的），按时间从旧到新。"""
        if limit <= 0:
            return []
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, chat_id, sender, text, ts, is_bot FROM messages "
                "WHERE chat_id=? AND id>? ORDER BY id DESC LIMIT ?",
                (chat_id, self._cutoff(chat_id), limit),
            ).fetchall()
        return [self._row(r) for r in reversed(rows)]

    def get_summary(self, chat_id: str) -> str:
        with self._lock:
            r = self._conn.execute(
                "SELECT summary FROM summaries WHERE chat_id=?", (chat_id,)
            ).fetchone()
        return r[0] if r else ""

    def compress_if_needed(self, chat_id: str, keep: int, trigger: int,
                           summarizer: Summarizer) -> bool:
        """窗口（最近 keep 条）之外、还没摘要过的旧消息攒够 trigger 条，就压成摘要。

        旧消息行不删（日记功能以后还要用），只是推进「已摘要到哪一条」。
        """
        keep = max(1, keep)
        with self._lock:
            boundary_row = self._conn.execute(
                "SELECT id FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT 1 OFFSET ?",
                (chat_id, keep - 1),
            ).fetchone()
            if boundary_row is None:
                return False
            boundary = boundary_row[0]
            s = self._conn.execute(
                "SELECT summary, upto_id FROM summaries WHERE chat_id=?", (chat_id,)
            ).fetchone()
            old_summary, upto = (s[0], s[1]) if s else ("", 0)
            upto = max(upto, self._cutoff(chat_id))
            rows = self._conn.execute(
                "SELECT id, chat_id, sender, text, ts, is_bot FROM messages "
                "WHERE chat_id=? AND id>? AND id<? ORDER BY id",
                (chat_id, upto, boundary),
            ).fetchall()
        overflow = [self._row(r) for r in rows]
        if len(overflow) < trigger:
            return False
        new_summary = summarizer(old_summary, overflow).strip()   # 可能很慢，不占着锁
        if not new_summary:
            return False
        with self._lock:
            if self._cutoff(chat_id) >= overflow[-1].id:
                return False                         # 摘要期间被清空了，作废
            self._conn.execute(
                "INSERT INTO summaries (chat_id, summary, upto_id) VALUES (?,?,?) "
                "ON CONFLICT(chat_id) DO UPDATE SET summary=excluded.summary, upto_id=excluded.upto_id",
                (chat_id, new_summary, overflow[-1].id),
            )
            self._conn.commit()
        return True

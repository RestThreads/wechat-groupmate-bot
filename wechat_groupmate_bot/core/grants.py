"""DSH 授权：哪些群被主人授权可以调用 DSH（持久化，直到主人收回）；以及每个群自己的 DSH 会话 id。"""
from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass

_SCHEMA = """
CREATE TABLE IF NOT EXISTS dsh_grants (
    chat_id    TEXT PRIMARY KEY,
    chat_name  TEXT NOT NULL,
    granted_by TEXT NOT NULL,
    granted_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS dsh_sessions (
    chat_id    TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    updated_at REAL NOT NULL
);
"""


@dataclass(frozen=True)
class Grant:
    chat_id: str
    chat_name: str
    granted_by: str
    granted_at: float


class GrantStore:
    """可以和 MemoryStore 共用同一个 SQLite 文件（各自一个连接）。"""

    def __init__(self, path: str = ":memory:") -> None:
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def grant(self, chat_id: str, chat_name: str, granted_by: str) -> bool:
        """授权；已经授权过返回 False。"""
        with self._lock:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO dsh_grants (chat_id, chat_name, granted_by, granted_at) VALUES (?,?,?,?)",
                (chat_id, chat_name, granted_by, time.time()),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def revoke(self, chat_id: str) -> bool:
        """收回；本来就没授权返回 False。"""
        with self._lock:
            cur = self._conn.execute("DELETE FROM dsh_grants WHERE chat_id=?", (chat_id,))
            self._conn.execute("DELETE FROM dsh_sessions WHERE chat_id=?", (chat_id,))   # 收回就不留上下文
            self._conn.commit()
            return cur.rowcount > 0

    def is_granted(self, chat_id: str) -> bool:
        with self._lock:
            r = self._conn.execute("SELECT 1 FROM dsh_grants WHERE chat_id=?", (chat_id,)).fetchone()
        return r is not None

    def list(self) -> list[Grant]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT chat_id, chat_name, granted_by, granted_at FROM dsh_grants ORDER BY granted_at"
            ).fetchall()
        return [Grant(*r) for r in rows]

    # ---- 每个群自己的 DSH 会话 ----

    def get_session(self, chat_id: str) -> str:
        with self._lock:
            r = self._conn.execute("SELECT session_id FROM dsh_sessions WHERE chat_id=?", (chat_id,)).fetchone()
        return r[0] if r else ""

    def set_session(self, chat_id: str, session_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO dsh_sessions (chat_id, session_id, updated_at) VALUES (?,?,?) "
                "ON CONFLICT(chat_id) DO UPDATE SET session_id=excluded.session_id, updated_at=excluded.updated_at",
                (chat_id, session_id, time.time()),
            )
            self._conn.commit()

    def reset_session(self, chat_id: str) -> bool:
        """忘掉这个群的会话，下次用 DSH 时新建；本来就没有返回 False。"""
        with self._lock:
            cur = self._conn.execute("DELETE FROM dsh_sessions WHERE chat_id=?", (chat_id,))
            self._conn.commit()
            return cur.rowcount > 0

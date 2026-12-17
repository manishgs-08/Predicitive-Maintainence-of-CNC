"""Thread-safe SQLite connection and transaction management."""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
import threading
from typing import Iterator

DEFAULT_DB_PATH = str(
    Path(__file__).resolve().parent.parent.parent / "data" / "runtime" / "cnc_platform.db"
)


def resolve_db_path(explicit_path: str | None = None) -> str:
    """Resolve SQLite database path from explicit argument or environment variable."""
    if explicit_path:
        return explicit_path
    return os.getenv("PBL5_DB_PATH", DEFAULT_DB_PATH)


class DatabaseManager:
    """Manages SQLite connections, WAL mode, foreign keys, and serialized transactions."""

    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = resolve_db_path(db_path)
        self._is_memory = self.db_path == ":memory:" or self.db_path.startswith("file::memory:")
        if not self._is_memory:
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None

    def get_connection(self) -> sqlite3.Connection:
        with self._lock:
            if self._conn is None:
                conn = sqlite3.connect(
                    self.db_path,
                    check_same_thread=False,
                    timeout=15.0,
                    isolation_level=None,
                )
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA foreign_keys = ON;")
                if not self._is_memory:
                    conn.execute("PRAGMA journal_mode = WAL;")
                conn.execute("PRAGMA busy_timeout = 10000;")
                self._conn = conn
            return self._conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Execute a serialized atomic SQLite transaction."""
        with self._lock:
            conn = self.get_connection()
            conn.execute("BEGIN IMMEDIATE;")
            try:
                yield conn
            except Exception:
                conn.execute("ROLLBACK;")
                raise
            else:
                conn.execute("COMMIT;")

    @contextmanager
    def read_cursor(self) -> Iterator[sqlite3.Cursor]:
        """Provide a thread-safe read cursor without opening a write transaction."""
        with self._lock:
            conn = self.get_connection()
            cur = conn.cursor()
            try:
                yield cur
            finally:
                cur.close()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

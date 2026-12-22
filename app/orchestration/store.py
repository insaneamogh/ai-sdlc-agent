"""Durable run storage in SQLite: the current record of each run and its event log."""

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class RunStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        with self._lock, self._db:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, created_at TEXT, status TEXT, record TEXT)"
            )
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, event TEXT)"
            )
            self._db.execute("CREATE INDEX IF NOT EXISTS events_by_run ON events (run_id, seq)")

    def close(self) -> None:
        self._db.close()

    def save(self, record: dict) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO runs VALUES (?, ?, ?, ?) "
                "ON CONFLICT (id) DO UPDATE SET status = excluded.status, record = excluded.record",
                (record["id"], record["started_at"], record["status"], json.dumps(record)),
            )

    def get(self, run_id: str) -> Optional[dict]:
        with self._lock:
            row = self._db.execute("SELECT record FROM runs WHERE id = ?", (run_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def recent(self, limit: int) -> List[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT record FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def with_status(self, status: str) -> List[dict]:
        with self._lock:
            rows = self._db.execute("SELECT record FROM runs WHERE status = ?", (status,)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def add_event(self, run_id: str, event: dict) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT INTO events (run_id, event) VALUES (?, ?)", (run_id, json.dumps(event)))

    def events(self, run_id: str, after: int = 0) -> List[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT seq, event FROM events WHERE run_id = ? AND seq > ? ORDER BY seq", (run_id, after)
            ).fetchall()
        return [{"seq": seq, **json.loads(event)} for seq, event in rows]

"""Durable run storage in SQLite: each run's current record, its event log and its trace."""

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

MAX_SPAN_TEXT = 300_000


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
            if "user_id" not in [column[1] for column in self._db.execute("PRAGMA table_info(runs)")]:
                self._db.execute("ALTER TABLE runs ADD COLUMN user_id TEXT")  # from before there were accounts
            self._db.execute("CREATE INDEX IF NOT EXISTS runs_by_user ON runs (user_id, created_at)")
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS spans "
                "(id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, summary TEXT, input TEXT, output TEXT)"
            )
            self._db.execute("CREATE INDEX IF NOT EXISTS spans_by_run ON spans (run_id, id)")

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def save(self, record: dict) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO runs (id, created_at, status, record, user_id) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT (id) DO UPDATE SET status = excluded.status, record = excluded.record",
                (record["id"], record["started_at"], record["status"], json.dumps(record), record.get("user_id")),
            )

    def get(self, run_id: str) -> Optional[dict]:
        with self._lock:
            row = self._db.execute("SELECT record FROM runs WHERE id = ?", (run_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def adopt(self, user_id: str) -> None:
        """Give runs from before there were accounts to `user_id`."""
        with self._lock, self._db:
            self._db.execute("UPDATE runs SET user_id = ? WHERE user_id IS NULL", (user_id,))

    def owner(self, run_id: str) -> Optional[str]:
        with self._lock:
            row = self._db.execute("SELECT user_id FROM runs WHERE id = ?", (run_id,)).fetchone()
        return row[0] if row else None

    def recent(self, user_id: str, limit: int) -> List[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT record FROM runs WHERE user_id = ? ORDER BY created_at DESC LIMIT ?", (user_id, limit)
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

    def add_span(self, run_id: str, span: dict) -> dict:
        """Store one unit of work and return its summary, without the full input and output."""
        summary = {k: v for k, v in span.items() if k not in ("input", "output")}
        with self._lock, self._db:
            cursor = self._db.execute(
                "INSERT INTO spans (run_id, summary, input, output) VALUES (?, ?, ?, ?)",
                (run_id, json.dumps(summary), span["input"][:MAX_SPAN_TEXT], span["output"][:MAX_SPAN_TEXT]),
            )
        return {"id": cursor.lastrowid, **summary}

    def spans(self, run_id: str) -> List[dict]:
        with self._lock:
            rows = self._db.execute("SELECT id, summary FROM spans WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
        return [{"id": id_, **json.loads(summary)} for id_, summary in rows]

    def span(self, run_id: str, span_id: int) -> Optional[dict]:
        with self._lock:
            row = self._db.execute(
                "SELECT id, summary, input, output FROM spans WHERE run_id = ? AND id = ?", (run_id, span_id)
            ).fetchone()
        return {"id": row[0], **json.loads(row[1]), "input": row[2], "output": row[3]} if row else None

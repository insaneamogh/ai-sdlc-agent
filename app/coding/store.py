"""Coding sessions, their events and their traces, in SQLite. The terminal and the server may use it at the same time."""

import json
import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional

NEW = {"status": "queued", "result": None, "diff": "", "error": None, "steps": 0, "input_tokens": 0, "cached_tokens": 0,
       "output_tokens": 0, "finished_at": None}
_SPAN = ("id", "parent_id", "kind", "name", "status", "start_ms", "end_ms", "attrs")


def now_ms() -> int:
    return int(time.time() * 1000)


def new_id() -> str:
    return uuid.uuid4().hex


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False, timeout=15, isolation_level=None)
        os.chmod(path, 0o600)
        self._db.executescript("""
            PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON;
            CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, user_id TEXT NOT NULL, created_at INTEGER, status TEXT, record TEXT);
            CREATE INDEX IF NOT EXISTS sessions_by_user ON sessions(user_id, created_at);
            CREATE TABLE IF NOT EXISTS events(session_id TEXT REFERENCES sessions ON DELETE CASCADE, seq INTEGER, type TEXT, data TEXT,
                                              ts INTEGER, PRIMARY KEY(session_id, seq));
            CREATE TABLE IF NOT EXISTS spans(id TEXT PRIMARY KEY, session_id TEXT REFERENCES sessions ON DELETE CASCADE, parent_id TEXT,
                                             kind TEXT, name TEXT, status TEXT, start_ms INTEGER, end_ms INTEGER, attrs TEXT, input TEXT, output TEXT);
            CREATE INDEX IF NOT EXISTS spans_by_session ON spans(session_id, start_ms);
        """)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    @contextmanager
    def _write(self):
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def _rows(self, query: str, *values) -> list:
        with self._lock:
            return self._db.execute(query, values).fetchall()

    # ---- sessions ------------------------------------------------------------

    def create(self, user_id: str, **values) -> str:
        record = {**NEW, "id": new_id(), "user_id": user_id, "created_at": now_ms(), **values}
        with self._write() as db:
            db.execute("INSERT INTO sessions VALUES(?,?,?,?,?)", (record["id"], user_id, record["created_at"], record["status"], json.dumps(record)))
        return record["id"]

    def get(self, session_id: str) -> Optional[dict]:
        rows = self._rows("SELECT record FROM sessions WHERE id=?", session_id)
        return json.loads(rows[0][0]) if rows else None

    def update(self, session_id: str, **values) -> None:
        with self._write() as db:
            row = db.execute("SELECT record FROM sessions WHERE id=?", (session_id,)).fetchone()
            if row:
                record = {**json.loads(row[0]), **values}
                db.execute("UPDATE sessions SET status=?, record=? WHERE id=?", (record["status"], json.dumps(record), session_id))

    def delete(self, session_id: str) -> None:
        with self._write() as db:
            db.execute("DELETE FROM sessions WHERE id=?", (session_id,))

    def recent(self, user_id: str, limit: int = 50) -> List[dict]:
        """Without the bulky parts."""
        rows = self._rows("SELECT record FROM sessions WHERE user_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?", user_id, limit)
        return [{k: v for k, v in json.loads(r).items() if k not in ("diff", "task")} for (r,) in rows]

    def with_status(self, *statuses: str) -> List[dict]:
        rows = self._rows(f"SELECT record FROM sessions WHERE status IN ({','.join('?' * len(statuses))})", *statuses)
        return [json.loads(r) for (r,) in rows]

    def ids(self) -> set:
        return {r[0] for r in self._rows("SELECT id FROM sessions")}

    # ---- events --------------------------------------------------------------

    def add_event(self, session_id: str, type: str, data: dict, ts: int) -> int:
        with self._write() as db:
            seq = db.execute("SELECT COALESCE(MAX(seq),0)+1 FROM events WHERE session_id=?", (session_id,)).fetchone()[0]
            db.execute("INSERT INTO events VALUES(?,?,?,?,?)", (session_id, seq, type, json.dumps(data, default=str), ts))
        return seq

    def last_event(self, session_id: str) -> int:
        return self._rows("SELECT COALESCE(MAX(seq),0) FROM events WHERE session_id=?", session_id)[0][0]

    def events(self, session_id: str, after: int = 0) -> List[dict]:
        rows = self._rows("SELECT seq,type,data,ts FROM events WHERE session_id=? AND seq>? ORDER BY seq", session_id, after)
        return [{"seq": seq, "type": type, "data": json.loads(data), "ts": ts} for seq, type, data, ts in rows]

    # ---- traces --------------------------------------------------------------

    def open_span(self, session_id: str, span: Dict[str, Any]) -> None:
        with self._write() as db:
            db.execute("INSERT INTO spans(id,session_id,parent_id,kind,name,status,start_ms,attrs,input) VALUES(?,?,?,?,?,'running',?,?,?)",
                       (span["id"], session_id, span["parent_id"], span["kind"], span["name"], span["start_ms"], json.dumps(span["attrs"], default=str), span["input"]))

    def close_span(self, span_id: str, status: str, end_ms: int, attrs: dict, output: Optional[str]) -> None:
        with self._write() as db:
            db.execute("UPDATE spans SET status=?, end_ms=?, attrs=?, output=? WHERE id=?", (status, end_ms, json.dumps(attrs, default=str), output, span_id))

    def spans(self, session_id: str) -> List[dict]:
        rows = self._rows(f"SELECT {','.join(_SPAN)} FROM spans WHERE session_id=? ORDER BY start_ms, rowid", session_id)
        return [{**dict(zip(_SPAN, r)), "attrs": json.loads(r[-1])} for r in rows]

    def span(self, session_id: str, span_id: str) -> Optional[dict]:
        rows = self._rows(f"SELECT {','.join(_SPAN)},input,output FROM spans WHERE session_id=? AND id=?", session_id, span_id)
        return {**dict(zip((*_SPAN, "input", "output"), rows[0])), "attrs": json.loads(rows[0][7])} if rows else None

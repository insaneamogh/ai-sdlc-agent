"""Database tables. SQLite by default, any SQLAlchemy URL through DATABASE_URL."""

import time
import uuid
from functools import lru_cache
from pathlib import Path

from sqlalchemy import (JSON, BigInteger, Boolean, Column, ForeignKey, Index, Integer, MetaData, String, Table, Text,
                        create_engine, event)
from sqlalchemy.engine import Engine

from app.config import get_settings

metadata = MetaData()

users = Table(
    "users", metadata,
    Column("id", String(32), primary_key=True),
    Column("email", String(320), nullable=False, unique=True),
    Column("password_hash", String(256), nullable=False),
    Column("created_at", BigInteger, nullable=False),
)

auth_sessions = Table(
    "auth_sessions", metadata,
    Column("token_hash", String(64), primary_key=True),
    Column("user_id", String(32), ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("expires_at", BigInteger, nullable=False),
)

credentials = Table(
    "credentials", metadata,
    Column("id", String(32), primary_key=True),
    Column("user_id", String(32), ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("kind", String(16), nullable=False),  # llm, github, jira
    Column("provider", String(32), nullable=False),
    Column("label", String(120), nullable=False),
    Column("base_url", String(500), nullable=False, default=""),
    Column("secret_enc", Text, nullable=False),
    Column("hint", String(16), nullable=False, default=""),
    Column("meta", JSON, nullable=False, default=dict),
    Column("created_at", BigInteger, nullable=False),
    Index("ix_credentials_user", "user_id", "kind"),
)

runs = Table(
    "runs", metadata,
    Column("id", String(32), primary_key=True),
    Column("user_id", String(32), ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("credential_id", String(32)),
    Column("provider", String(32), nullable=False),
    Column("model", String(200), nullable=False),
    Column("title", String(200), nullable=False),
    Column("task", Text, nullable=False),
    Column("source", JSON, nullable=False),
    Column("options", JSON, nullable=False),
    Column("status", String(16), nullable=False),  # queued, running, waiting, completed, failed, cancelled
    Column("result", JSON),
    Column("diff", Text),
    Column("error", Text),
    Column("steps", Integer, nullable=False, default=0),
    Column("input_tokens", BigInteger, nullable=False, default=0),
    Column("cached_tokens", BigInteger, nullable=False, default=0),
    Column("output_tokens", BigInteger, nullable=False, default=0),
    Column("created_at", BigInteger, nullable=False),
    Column("finished_at", BigInteger),
    Column("archived", Boolean, nullable=False, default=False),
    Index("ix_runs_user", "user_id", "created_at"),
)

run_events = Table(
    "run_events", metadata,
    Column("run_id", String(32), ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True),
    Column("seq", Integer, primary_key=True),
    Column("type", String(32), nullable=False),
    Column("data", JSON, nullable=False),
    Column("ts", BigInteger, nullable=False),
)

spans = Table(
    "spans", metadata,
    Column("id", String(16), primary_key=True),
    Column("run_id", String(32), ForeignKey("runs.id", ondelete="CASCADE"), nullable=False),
    Column("parent_id", String(16)),
    Column("kind", String(16), nullable=False),  # run, llm, tool, index, check
    Column("name", String(200), nullable=False),
    Column("status", String(16), nullable=False),
    Column("start_ms", BigInteger, nullable=False),
    Column("end_ms", BigInteger),
    Column("attrs", JSON, nullable=False, default=dict),
    Column("input", Text),
    Column("output", Text),
    Index("ix_spans_run", "run_id", "start_ms"),
)


def now_ms() -> int:
    return int(time.time() * 1000)


def new_id() -> str:
    return uuid.uuid4().hex


def data_dir() -> Path:
    path = Path(get_settings().data_dir).expanduser().resolve()
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


@lru_cache()
def engine() -> Engine:
    url = get_settings().database_url or f"sqlite:///{data_dir() / 'app.db'}"
    is_sqlite = url.startswith("sqlite")
    eng = create_engine(url, pool_pre_ping=True, connect_args={"check_same_thread": False, "timeout": 15} if is_sqlite else {})
    if is_sqlite:
        @event.listens_for(eng, "connect")
        def _pragmas(conn, _):
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA foreign_keys=ON")
    metadata.create_all(eng)
    return eng

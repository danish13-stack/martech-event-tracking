"""SQLite storage: one events table, one rejected_events table."""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")


def fmt_ts(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def connect(path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init(path: str | Path) -> None:
    conn = connect(path)
    try:
        # WAL lets the dashboard read while we write. Network filesystems (PythonAnywhere)
        # can't do WAL's shared memory, so it can be switched off: SQLITE_JOURNAL_MODE=DELETE.
        mode = os.environ.get("SQLITE_JOURNAL_MODE", "WAL").upper()
        if mode not in {"WAL", "DELETE", "TRUNCATE", "PERSIST"}:
            raise ValueError(f"SQLITE_JOURNAL_MODE must be WAL, DELETE, TRUNCATE or PERSIST, not {mode!r}")
        conn.execute(f"PRAGMA journal_mode={mode}")
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


EVENT_COLUMNS = (
    "event_id", "type", "event", "anonymous_id", "user_id", "session_id",
    "event_ts", "client_ts", "sent_at", "received_at", "clock_skew_ms",
    "utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term",
    "referrer", "page_path", "page_url", "properties", "traits", "context",
    "library_version", "plan_version",
)
_INSERT_EVENT = (
    f"INSERT OR IGNORE INTO events ({', '.join(EVENT_COLUMNS)}) "
    f"VALUES ({', '.join('?' for _ in EVENT_COLUMNS)})"
)


def insert_event(conn: sqlite3.Connection, row: dict) -> bool:
    """True if stored, False if this event_id was already there (a duplicate)."""
    cur = conn.execute(_INSERT_EVENT, [row.get(c) for c in EVENT_COLUMNS])
    return cur.rowcount == 1


def insert_rejected(conn: sqlite3.Connection, *, received_at: str, raw, reason_code: str,
                    reason: str, plan_version: int) -> None:
    def s(value, limit=200):
        return value[:limit] if isinstance(value, str) else None

    d = raw if isinstance(raw, dict) else {}
    ctx = d.get("context") if isinstance(d.get("context"), dict) else {}
    lib = ctx.get("library") if isinstance(ctx.get("library"), dict) else {}
    conn.execute(
        "INSERT INTO rejected_events (received_at, event_id, event, anonymous_id, reason_code, "
        "reason, payload, library_version, plan_version) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            received_at, s(d.get("event_id")), s(d.get("event")), s(d.get("anonymous_id")),
            reason_code, reason, json.dumps(raw, ensure_ascii=False), s(lib.get("version"), 40),
            plan_version,
        ),
    )


def snapshot(path: str | Path, dest: str | Path) -> None:
    """Copy the database to dest as one consistent file, even while events are being written."""
    src = connect(path)
    out = sqlite3.connect(str(dest))
    try:
        src.backup(out)
        out.execute("PRAGMA journal_mode=DELETE")  # a single self-contained file
    finally:
        out.close()
        src.close()

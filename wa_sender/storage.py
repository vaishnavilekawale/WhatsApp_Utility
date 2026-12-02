"""SQLite persistence for campaigns (jobs) and per-row results."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Dict, Iterable, List, Optional

from .config import DB_PATH, ensure_dirs

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    mode TEXT NOT NULL,
    input_name TEXT NOT NULL,
    status TEXT NOT NULL,            -- queued | running | done | cancelled | failed
    total INTEGER NOT NULL DEFAULT 0,
    sent INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    error TEXT
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    serial_no TEXT, mobile TEXT, text TEXT, file_path TEXT,
    status TEXT NOT NULL,            -- PENDING | SENT | FAILED
    details TEXT,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_msg_job ON messages(job_id);
"""


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


@contextmanager
def _conn():
    ensure_dirs()
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init_db() -> None:
    with _conn() as c:
        c.executescript(SCHEMA)
        # a crash / restart may have left jobs "running": mark them failed
        c.execute("UPDATE jobs SET status='failed', error='Interrupted (application restarted)', "
                  "finished_at=? WHERE status IN ('queued','running')", (now(),))
        c.execute("UPDATE messages SET status='FAILED', details='Interrupted' WHERE status='PENDING'")


def create_job(mode: str, input_name: str) -> int:
    with _conn() as c:
        cur = c.execute("INSERT INTO jobs(created_at, mode, input_name, status) VALUES (?,?,?,'queued')",
                        (now(), mode, input_name))
        return cur.lastrowid


def add_messages(job_id: int, rows: Iterable) -> None:
    """rows: Record objects. Invalid rows are stored as FAILED straight away."""
    with _conn() as c:
        data = [(job_id, r.serial_no, r.mobile, r.text, r.file_path,
                 "PENDING" if r.valid else "FAILED", r.error, now()) for r in rows]
        c.executemany("INSERT INTO messages(job_id, serial_no, mobile, text, file_path, status, details, "
                      "updated_at) VALUES (?,?,?,?,?,?,?,?)", data)
        total = len(data)
        failed = sum(1 for d in data if d[5] == "FAILED")
        c.execute("UPDATE jobs SET total=?, failed=? WHERE id=?", (total, failed, job_id))


def pending_messages(job_id: int) -> List[sqlite3.Row]:
    with _conn() as c:
        return c.execute("SELECT * FROM messages WHERE job_id=? AND status='PENDING' ORDER BY id",
                         (job_id,)).fetchall()


def set_message(msg_id: int, job_id: int, ok: bool, details: str) -> None:
    with _conn() as c:
        c.execute("UPDATE messages SET status=?, details=?, updated_at=? WHERE id=?",
                  ("SENT" if ok else "FAILED", details, now(), msg_id))
        col = "sent" if ok else "failed"
        c.execute(f"UPDATE jobs SET {col}={col}+1 WHERE id=?", (job_id,))


def fail_pending(job_id: int, reason: str) -> None:
    """Mark every still-pending row as FAILED (cancel / provider error)."""
    with _conn() as c:
        n = c.execute("UPDATE messages SET status='FAILED', details=?, updated_at=? "
                      "WHERE job_id=? AND status='PENDING'", (reason, now(), job_id)).rowcount
        c.execute("UPDATE jobs SET failed=failed+? WHERE id=?", (n, job_id))


def set_job(job_id: int, **fields) -> None:
    if not fields:
        return
    keys = ", ".join(f"{k}=?" for k in fields)
    with _conn() as c:
        c.execute(f"UPDATE jobs SET {keys} WHERE id=?", (*fields.values(), job_id))


def get_job(job_id: int) -> Optional[Dict]:
    with _conn() as c:
        r = c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return dict(r) if r else None


def list_jobs(limit: int = 100) -> List[Dict]:
    with _conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM jobs ORDER BY id DESC LIMIT ?", (limit,))]


def get_messages(job_id: int) -> List[Dict]:
    with _conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT id, serial_no, mobile, text, file_path, status, details, updated_at "
            "FROM messages WHERE job_id=? ORDER BY id", (job_id,))]


def delete_job(job_id: int) -> None:
    with _conn() as c:
        c.execute("DELETE FROM jobs WHERE id=?", (job_id,))


def stats() -> Dict:
    with _conn() as c:
        t = c.execute("SELECT COUNT(*) n, COALESCE(SUM(sent),0) s, COALESCE(SUM(failed),0) f FROM jobs").fetchone()
        days = c.execute(
            "SELECT substr(updated_at,1,10) d, "
            "SUM(status='SENT') s, SUM(status='FAILED') f FROM messages "
            "WHERE status IN ('SENT','FAILED') AND updated_at >= date('now','-6 days','localtime') "
            "GROUP BY d ORDER BY d").fetchall()
        return {"campaigns": t["n"], "sent": t["s"], "failed": t["f"],
                "daily": [dict(d) for d in days]}

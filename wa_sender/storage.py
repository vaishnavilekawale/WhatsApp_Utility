"""Persistence for campaigns (jobs) and per-row results (Neon Postgres or SQLite)."""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Dict, Iterable, List, Optional

from .config import DB_PATH, ensure_dirs

DATABASE_URL = (os.environ.get("DATABASE_URL") or "").strip()
USE_PG = bool(DATABASE_URL)

if USE_PG:
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as exc:
        raise RuntimeError(
            "DATABASE_URL is set, so 'psycopg[binary]' must be installed in requirements.txt"
        ) from exc

SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    mode TEXT NOT NULL,
    input_name TEXT NOT NULL,
    status TEXT NOT NULL,
    total INTEGER NOT NULL DEFAULT 0,
    sent INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    error TEXT
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    serial_no TEXT, mobile TEXT, text TEXT, file_path TEXT,
    status TEXT NOT NULL,
    details TEXT,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_msg_job ON messages(job_id);
"""

PG_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id SERIAL PRIMARY KEY,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    mode TEXT NOT NULL,
    input_name TEXT NOT NULL,
    status TEXT NOT NULL,
    total INTEGER NOT NULL DEFAULT 0,
    sent INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    error TEXT
);
CREATE TABLE IF NOT EXISTS messages (
    id SERIAL PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    serial_no TEXT,
    mobile TEXT,
    text TEXT,
    file_path TEXT,
    status TEXT NOT NULL,
    details TEXT,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_msg_job ON messages(job_id);
"""


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _q(sql: str) -> str:
    """Convert '?' placeholders to '%s' for PostgreSQL."""
    return sql.replace("?", "%s") if USE_PG else sql


@contextmanager
def _conn():
    if USE_PG:
        sslmode = "require" if "sslmode=" not in DATABASE_URL else None
        conn_kwargs = {"row_factory": dict_row, "connect_timeout": 15}
        if sslmode:
            conn_kwargs["sslmode"] = sslmode
        con = psycopg.connect(DATABASE_URL, **conn_kwargs)
        try:
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()
    else:
        ensure_dirs()
        con = sqlite3.connect(DB_PATH, timeout=30)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        try:
            yield con
            con.commit()
        finally:
            con.close()


def _exec(con, sql: str, params=()):
    return con.execute(_q(sql), params)


def init_db() -> None:
    with _conn() as c:
        if USE_PG:
            for stmt in [s.strip() for s in PG_SCHEMA.split(";") if s.strip()]:
                c.execute(stmt)
        else:
            c.executescript(SQLITE_SCHEMA)

        _exec(
            c,
            "UPDATE jobs SET status='failed', error='Interrupted (application restarted)', "
            "finished_at=? WHERE status IN ('queued','running')",
            (now(),),
        )
        _exec(c, "UPDATE messages SET status='FAILED', details='Interrupted' WHERE status='PENDING'")


def create_job(mode: str, input_name: str) -> int:
    with _conn() as c:
        if USE_PG:
            row = _exec(
                c,
                "INSERT INTO jobs(created_at, mode, input_name, status) VALUES (?, ?, ?, 'queued') RETURNING id",
                (now(), mode, input_name),
            ).fetchone()
            return int(row["id"])
        cur = _exec(
            c,
            "INSERT INTO jobs(created_at, mode, input_name, status) VALUES (?, ?, ?, 'queued')",
            (now(), mode, input_name),
        )
        return int(cur.lastrowid)


def add_messages(job_id: int, rows: Iterable) -> None:
    """rows: Record objects. Invalid rows are stored as FAILED straight away."""
    with _conn() as c:
        ts = now()
        data = [
            (
                job_id,
                r.serial_no,
                r.mobile,
                r.text,
                r.file_path,
                "PENDING" if r.valid else "FAILED",
                r.error,
                ts,
            )
            for r in rows
        ]
        if not data:
            return
        insert_sql = _q(
            "INSERT INTO messages(job_id, serial_no, mobile, text, file_path, status, details, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
        )
        if USE_PG:
            with c.cursor() as cur:
                cur.executemany(insert_sql, data)
        else:
            c.executemany(insert_sql, data)

        total = len(data)
        failed = sum(1 for d in data if d[5] == "FAILED")
        _exec(c, "UPDATE jobs SET total=?, failed=? WHERE id=?", (total, failed, job_id))


def pending_messages(job_id: int) -> List:
    with _conn() as c:
        return _exec(
            c,
            "SELECT * FROM messages WHERE job_id=? AND status='PENDING' ORDER BY id",
            (job_id,),
        ).fetchall()


def set_message(msg_id: int, job_id: int, ok: bool, details: str) -> None:
    with _conn() as c:
        _exec(
            c,
            "UPDATE messages SET status=?, details=?, updated_at=? WHERE id=?",
            ("SENT" if ok else "FAILED", details, now(), msg_id),
        )
        col = "sent" if ok else "failed"
        _exec(c, f"UPDATE jobs SET {col}={col}+1 WHERE id=?", (job_id,))


def fail_pending(job_id: int, reason: str) -> None:
    """Mark every still-pending row as FAILED (cancel / provider error)."""
    with _conn() as c:
        cur = _exec(
            c,
            "UPDATE messages SET status='FAILED', details=?, updated_at=? "
            "WHERE job_id=? AND status='PENDING'",
            (reason, now(), job_id),
        )
        n = cur.rowcount or 0
        _exec(c, "UPDATE jobs SET failed=failed+? WHERE id=?", (n, job_id))


def set_job(job_id: int, **fields) -> None:
    if not fields:
        return
    keys = ", ".join(f"{k}=?" for k in fields)
    with _conn() as c:
        _exec(c, f"UPDATE jobs SET {keys} WHERE id=?", (*fields.values(), job_id))


def get_job(job_id: int) -> Optional[Dict]:
    with _conn() as c:
        r = _exec(c, "SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return dict(r) if r else None


def list_jobs(limit: int = 100) -> List[Dict]:
    with _conn() as c:
        rows = _exec(c, "SELECT * FROM jobs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]


def get_messages(job_id: int) -> List[Dict]:
    with _conn() as c:
        rows = _exec(
            c,
            "SELECT id, serial_no, mobile, text, file_path, status, details, updated_at "
            "FROM messages WHERE job_id=? ORDER BY id",
            (job_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def delete_job(job_id: int) -> None:
    with _conn() as c:
        _exec(c, "DELETE FROM jobs WHERE id=?", (job_id,))


def stats() -> Dict:
    with _conn() as c:
        t = _exec(
            c,
            "SELECT COUNT(*) AS n, COALESCE(SUM(sent),0) AS s, COALESCE(SUM(failed),0) AS f FROM jobs",
        ).fetchone()

        if USE_PG:
            days = _exec(
                c,
                "SELECT SUBSTR(updated_at, 1, 10) AS d, "
                "COALESCE(SUM(CASE WHEN status='SENT' THEN 1 ELSE 0 END), 0) AS s, "
                "COALESCE(SUM(CASE WHEN status='FAILED' THEN 1 ELSE 0 END), 0) AS f "
                "FROM messages "
                "WHERE status IN ('SENT','FAILED') "
                "AND updated_at >= TO_CHAR((CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Kolkata') - INTERVAL '6 days', 'YYYY-MM-DD HH24:MI:SS') "
                "GROUP BY d ORDER BY d",
            ).fetchall()
        else:
            days = _exec(
                c,
                "SELECT substr(updated_at,1,10) AS d, "
                "SUM(status='SENT') AS s, SUM(status='FAILED') AS f FROM messages "
                "WHERE status IN ('SENT','FAILED') AND updated_at >= date('now','-6 days','localtime') "
                "GROUP BY d ORDER BY d",
            ).fetchall()

        return {
            "campaigns": int(t["n"] or 0),
            "sent": int(t["s"] or 0),
            "failed": int(t["f"] or 0),
            "daily": [dict(d) for d in days],
        }

    
# """SQLite persistence for campaigns (jobs) and per-row results."""
# from __future__ import annotations

# import sqlite3
# from contextlib import contextmanager
# from datetime import datetime
# from typing import Dict, Iterable, List, Optional

# from .config import DB_PATH, ensure_dirs

# SCHEMA = """
# CREATE TABLE IF NOT EXISTS jobs (
#     id INTEGER PRIMARY KEY AUTOINCREMENT,
#     created_at TEXT NOT NULL,
#     finished_at TEXT,
#     mode TEXT NOT NULL,
#     input_name TEXT NOT NULL,
#     status TEXT NOT NULL,            -- queued | running | done | cancelled | failed
#     total INTEGER NOT NULL DEFAULT 0,
#     sent INTEGER NOT NULL DEFAULT 0,
#     failed INTEGER NOT NULL DEFAULT 0,
#     error TEXT
# );
# CREATE TABLE IF NOT EXISTS messages (
#     id INTEGER PRIMARY KEY AUTOINCREMENT,
#     job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
#     serial_no TEXT, mobile TEXT, text TEXT, file_path TEXT,
#     status TEXT NOT NULL,            -- PENDING | SENT | FAILED
#     details TEXT,
#     updated_at TEXT
# );
# CREATE INDEX IF NOT EXISTS ix_msg_job ON messages(job_id);
# """


# def now() -> str:
#     return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# @contextmanager
# def _conn():
#     ensure_dirs()
#     con = sqlite3.connect(DB_PATH, timeout=30)
#     con.row_factory = sqlite3.Row
#     con.execute("PRAGMA foreign_keys=ON")
#     try:
#         yield con
#         con.commit()
#     finally:
#         con.close()


# def init_db() -> None:
#     with _conn() as c:
#         c.executescript(SCHEMA)
#         # a crash / restart may have left jobs "running": mark them failed
#         c.execute("UPDATE jobs SET status='failed', error='Interrupted (application restarted)', "
#                   "finished_at=? WHERE status IN ('queued','running')", (now(),))
#         c.execute("UPDATE messages SET status='FAILED', details='Interrupted' WHERE status='PENDING'")


# def create_job(mode: str, input_name: str) -> int:
#     with _conn() as c:
#         cur = c.execute("INSERT INTO jobs(created_at, mode, input_name, status) VALUES (?,?,?,'queued')",
#                         (now(), mode, input_name))
#         return cur.lastrowid


# def add_messages(job_id: int, rows: Iterable) -> None:
#     """rows: Record objects. Invalid rows are stored as FAILED straight away."""
#     with _conn() as c:
#         data = [(job_id, r.serial_no, r.mobile, r.text, r.file_path,
#                  "PENDING" if r.valid else "FAILED", r.error, now()) for r in rows]
#         c.executemany("INSERT INTO messages(job_id, serial_no, mobile, text, file_path, status, details, "
#                       "updated_at) VALUES (?,?,?,?,?,?,?,?)", data)
#         total = len(data)
#         failed = sum(1 for d in data if d[5] == "FAILED")
#         c.execute("UPDATE jobs SET total=?, failed=? WHERE id=?", (total, failed, job_id))


# def pending_messages(job_id: int) -> List[sqlite3.Row]:
#     with _conn() as c:
#         return c.execute("SELECT * FROM messages WHERE job_id=? AND status='PENDING' ORDER BY id",
#                          (job_id,)).fetchall()


# def set_message(msg_id: int, job_id: int, ok: bool, details: str) -> None:
#     with _conn() as c:
#         c.execute("UPDATE messages SET status=?, details=?, updated_at=? WHERE id=?",
#                   ("SENT" if ok else "FAILED", details, now(), msg_id))
#         col = "sent" if ok else "failed"
#         c.execute(f"UPDATE jobs SET {col}={col}+1 WHERE id=?", (job_id,))


# def fail_pending(job_id: int, reason: str) -> None:
#     """Mark every still-pending row as FAILED (cancel / provider error)."""
#     with _conn() as c:
#         n = c.execute("UPDATE messages SET status='FAILED', details=?, updated_at=? "
#                       "WHERE job_id=? AND status='PENDING'", (reason, now(), job_id)).rowcount
#         c.execute("UPDATE jobs SET failed=failed+? WHERE id=?", (n, job_id))


# def set_job(job_id: int, **fields) -> None:
#     if not fields:
#         return
#     keys = ", ".join(f"{k}=?" for k in fields)
#     with _conn() as c:
#         c.execute(f"UPDATE jobs SET {keys} WHERE id=?", (*fields.values(), job_id))


# def get_job(job_id: int) -> Optional[Dict]:
#     with _conn() as c:
#         r = c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
#         return dict(r) if r else None


# def list_jobs(limit: int = 100) -> List[Dict]:
#     with _conn() as c:
#         return [dict(r) for r in c.execute("SELECT * FROM jobs ORDER BY id DESC LIMIT ?", (limit,))]


# def get_messages(job_id: int) -> List[Dict]:
#     with _conn() as c:
#         return [dict(r) for r in c.execute(
#             "SELECT id, serial_no, mobile, text, file_path, status, details, updated_at "
#             "FROM messages WHERE job_id=? ORDER BY id", (job_id,))]


# def delete_job(job_id: int) -> None:
#     with _conn() as c:
#         c.execute("DELETE FROM jobs WHERE id=?", (job_id,))


# def stats() -> Dict:
#     with _conn() as c:
#         t = c.execute("SELECT COUNT(*) n, COALESCE(SUM(sent),0) s, COALESCE(SUM(failed),0) f FROM jobs").fetchone()
#         days = c.execute(
#             "SELECT substr(updated_at,1,10) d, "
#             "SUM(status='SENT') s, SUM(status='FAILED') f FROM messages "
#             "WHERE status IN ('SENT','FAILED') AND updated_at >= date('now','-6 days','localtime') "
#             "GROUP BY d ORDER BY d").fetchall()
#         return {"campaigns": t["n"], "sent": t["s"], "failed": t["f"],
#                 "daily": [dict(d) for d in days]}

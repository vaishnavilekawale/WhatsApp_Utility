"""Persistence for campaigns (jobs) and per-row results (Neon Postgres or SQLite)."""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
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
CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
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
CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attachments (
    name TEXT PRIMARY KEY,
    data BYTEA NOT NULL,
    size INTEGER NOT NULL,
    created_at TEXT
);
"""


def _now_dt() -> datetime:
    """Current time. Set APP_TZ (e.g. Asia/Kolkata) on a server that runs in UTC."""
    tz = os.environ.get("APP_TZ", "").strip()
    if tz:
        try:
            from zoneinfo import ZoneInfo
            return datetime.now(ZoneInfo(tz)).replace(tzinfo=None)
        except Exception:  # noqa: BLE001 - unknown zone / tzdata missing
            pass
    return datetime.now()


def now() -> str:
    return _now_dt().strftime("%Y-%m-%d %H:%M:%S")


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


def requeue_failed(job_id: int) -> int:
    """Put FAILED rows back to PENDING so the campaign can be run again (retry / resume).

    Rows that can never succeed (bad number, nothing to send) stay FAILED.
    Returns how many rows were queued."""
    with _conn() as c:
        rows = _exec(c, "SELECT id, mobile, text, file_path FROM messages WHERE job_id=? AND status='FAILED'",
                     (job_id,)).fetchall()
        ids = [(r["id"],) for r in rows
               if 8 <= len(r["mobile"] or "") <= 15 and ((r["text"] or "").strip() or r["file_path"])]
        if not ids:
            return 0
        sql = _q("UPDATE messages SET status='PENDING', details='Queued for retry', updated_at=? WHERE id=?")
        data = [(now(), i[0]) for i in ids]
        if USE_PG:
            with c.cursor() as cur:
                cur.executemany(sql, data)
        else:
            c.executemany(sql, data)
        _exec(c, "UPDATE jobs SET status='queued', error=NULL, finished_at=NULL, "
                 "sent=(SELECT COUNT(*) FROM messages WHERE job_id=? AND status='SENT'), "
                 "failed=(SELECT COUNT(*) FROM messages WHERE job_id=? AND status='FAILED') WHERE id=?",
              (job_id, job_id, job_id))
        return len(ids)


def delete_job(job_id: int) -> None:
    with _conn() as c:
        _exec(c, "DELETE FROM jobs WHERE id=?", (job_id,))


def stats() -> Dict:
    with _conn() as c:
        t = _exec(
            c,
            "SELECT COUNT(*) AS n, COALESCE(SUM(sent),0) AS s, COALESCE(SUM(failed),0) AS f FROM jobs",
        ).fetchone()

        cutoff = (_now_dt() - timedelta(days=6)).strftime("%Y-%m-%d 00:00:00")
        days = _exec(
            c,
            "SELECT substr(updated_at, 1, 10) AS d, "
            "SUM(CASE WHEN status='SENT' THEN 1 ELSE 0 END) AS s, "
            "SUM(CASE WHEN status='FAILED' THEN 1 ELSE 0 END) AS f "
            "FROM messages WHERE status IN ('SENT','FAILED') AND updated_at >= ? "
            "GROUP BY d ORDER BY d",
            (cutoff,),
        ).fetchall()

        return {
            "campaigns": int(t["n"] or 0),
            "sent": int(t["s"] or 0),
            "failed": int(t["f"] or 0),
            "daily": [{"d": d["d"], "s": int(d["s"] or 0), "f": int(d["f"] or 0)} for d in days],
        }


# ------------------------------------------------------------------ settings
def load_settings() -> Dict:
    """Dashboard settings kept in the database (survive redeploys on hosts with a temporary disk)."""
    import json
    try:
        with _conn() as c:
            row = _exec(c, "SELECT value FROM app_settings WHERE key=?", ("settings",)).fetchone()
            return json.loads(row["value"]) if row else {}
    except Exception:  # noqa: BLE001 - table missing on first start etc.
        return {}


def save_settings_json(data: Dict) -> None:
    import json
    with _conn() as c:
        _exec(c, "DELETE FROM app_settings WHERE key=?", ("settings",))
        _exec(c, "INSERT INTO app_settings(key, value) VALUES (?, ?)", ("settings", json.dumps(data)))


# -------------------------------------------------------------- attachments
# Render's free disk is wiped on every restart, so uploaded attachments are also kept in Neon
# and copied back to the disk when the app starts. (Local PC: the disk is permanent, nothing to do.)
def save_attachment(name: str, data: bytes) -> None:
    if not USE_PG:
        return
    with _conn() as c:
        _exec(c, "DELETE FROM attachments WHERE name=?", (name,))
        _exec(c, "INSERT INTO attachments(name, data, size, created_at) VALUES (?, ?, ?, ?)",
              (name, data, len(data), now()))


def delete_attachment(name: str) -> None:
    if not USE_PG:
        return
    with _conn() as c:
        _exec(c, "DELETE FROM attachments WHERE name=?", (name,))


def restore_attachments(target_dir: str) -> int:
    """Copy attachments that are in the database but missing on disk. Returns how many were restored."""
    if not USE_PG:
        return 0
    os.makedirs(target_dir, exist_ok=True)
    restored = 0
    with _conn() as c:
        names = [r["name"] for r in _exec(c, "SELECT name FROM attachments").fetchall()]
        for name in names:
            path = os.path.join(target_dir, os.path.basename(name))
            if os.path.isfile(path):
                continue
            row = _exec(c, "SELECT data FROM attachments WHERE name=?", (name,)).fetchone()
            if row:
                with open(path, "wb") as fh:
                    fh.write(bytes(row["data"]))
                restored += 1
    return restored

"""Flask dashboard + JSON API (with optional password login for hosted use)."""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import time
import uuid
from datetime import timedelta

from flask import (Flask, jsonify, redirect, render_template, request, send_file,
                   session, url_for)
from werkzeug.utils import secure_filename

from .. import __version__, storage
from ..config import (ATTACH_DIR, DATA_DIR, IS_HOSTED, UPLOAD_DIR, USE_DB, ensure_dirs,
                      load_config, save_settings)
from ..excel_io import read_rows, write_template
from ..factory import MODES, create_sender
from ..jobs import Busy, manager

MASK = "********"
MAX_ATTACHMENT_MB = 16          # per file (files are also stored in Neon on a hosted site)


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        return max(minimum, int(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return default


def _fmt_wait(sec: int) -> str:
    m, s = divmod(max(1, int(sec)), 60)
    return f"{m} min {s} s" if m else f"{s} s"

HOSTED_MSG = ("Not available on a hosted website (needs a visible browser to scan the QR code). "
              "Run the app on your own PC to use this method.")


def create_app() -> Flask:
    ensure_dirs()
    storage.init_db()
    try:
        n = storage.restore_attachments(ATTACH_DIR)     # Render's disk is empty after every restart
        if n:
            logging.getLogger(__name__).info("Restored %d attachment(s) from the database", n)
    except Exception:  # noqa: BLE001 - never block start-up because of this
        logging.getLogger(__name__).exception("Could not restore attachments")
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 64 * 1024 * 1024   # Excel + attachments upload limit

    # ------------------------------------------------------------------ login
    password = os.environ.get("DASHBOARD_PASSWORD") or os.environ.get("APP_PASSWORD") or ""
    auth_enabled = bool(password)
    if IS_HOSTED and not auth_enabled:
        raise RuntimeError("DASHBOARD_PASSWORD is not set. A hosted dashboard without a password would let "
                           "anyone send messages from your number. Set it in the host's environment variables.")
    app.secret_key = (os.environ.get("SECRET_KEY")
                      or (hashlib.sha256(("wa-sender:" + password).encode()).hexdigest()
                          if auth_enabled else secrets.token_hex(16)))
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      SESSION_COOKIE_SECURE=IS_HOSTED,
                      PERMANENT_SESSION_LIFETIME=timedelta(hours=12))
    if IS_HOSTED:
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)   # real client IP / https behind Render
    # Login lock-out. Defaults: 5 wrong passwords -> locked for 5 minutes (per IP address).
    # Change with the environment variables LOGIN_MAX_ATTEMPTS and LOGIN_LOCK_MINUTES.
    # The counter lives in memory: restarting the service clears every lock.
    max_fails = _env_int("LOGIN_MAX_ATTEMPTS", 5)
    lock_sec = _env_int("LOGIN_LOCK_MINUTES", 5) * 60
    failures: dict = {}   # ip -> {"n": wrong attempts, "first": time, "until": locked until}

    def err(msg, code=400):
        return jsonify({"error": msg}), code

    @app.before_request
    def guard():
        if not auth_enabled or request.endpoint in ("login", "static", "healthz"):
            return None
        if session.get("auth"):
            return None
        if request.path.startswith("/api/"):
            return err("Login required", 401)
        return redirect(url_for("login"))

    @app.route("/healthz", methods=["GET", "HEAD"])
    def healthz():
        """Tiny public endpoint for keep-alive pings (cron-job.org) and Render's health check.
        Returns 2 bytes, shows no data and needs no login."""
        return "ok", 200, {"Content-Type": "text/plain", "Cache-Control": "no-store"}

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if not auth_enabled or session.get("auth"):
            return redirect(url_for("index"))
        message, wait = "", 0
        if request.method == "POST":
            ip, now = request.remote_addr or "?", time.time()
            if len(failures) > 1000:                                   # keep the dict small
                for k in [k for k, v in failures.items() if v["until"] < now and now - v["first"] > lock_sec]:
                    failures.pop(k, None)
            rec = failures.get(ip) or {"n": 0, "first": now, "until": 0}
            if rec["until"] and rec["until"] <= now:                   # lock expired -> fresh start
                rec = {"n": 0, "first": now, "until": 0}
            if now - rec["first"] > lock_sec:                          # old failures are forgotten
                rec = {"n": 0, "first": now, "until": 0}
            if rec["until"] > now:                                     # still locked (right password too)
                wait = int(rec["until"] - now) + 1
            elif hmac.compare_digest(request.form.get("password", "").encode(), password.encode()):
                failures.pop(ip, None)
                session.clear()
                session["auth"] = True
                session.permanent = True
                return redirect(url_for("index"))
            else:
                rec["n"] += 1
                if rec["n"] >= max_fails:
                    rec["until"] = now + lock_sec
                    wait = lock_sec
                else:
                    message = f"Wrong password. {max_fails - rec['n']} attempt(s) left."
                failures[ip] = rec
            if wait:
                message = f"Too many wrong attempts. Try again in {_fmt_wait(wait)}."
        resp = render_template("login.html", message=message, wait=wait, version=__version__)
        return resp, (429 if wait else 200), ({"Retry-After": str(wait)} if wait else {})

    @app.route("/logout", methods=["GET", "POST"])
    def logout():
        session.clear()
        return redirect(url_for("login") if auth_enabled else url_for("index"))

    # ------------------------------------------------------------------ pages
    @app.get("/")
    def index():
        return render_template("index.html", version=__version__, auth=auth_enabled)

    # ----------------------------------------------------------------- status
    @app.get("/api/status")
    def status():
        cfg = load_config()
        if IS_HOSTED:
            personal = {"ready": False, "available": False, "message": HOSTED_MSG}
        else:
            ok_p, msg_p = create_sender("personal", cfg).check()
            personal = {"ready": ok_p, "available": True, "message": msg_p}
        c = cfg["cloud_api"]
        configured = bool(c["access_token"] and c["phone_number_id"])
        return jsonify({
            "version": __version__,
            "busy": manager.busy,
            "current_job": manager.current_job,
            "login": manager.login,
            "hosted": IS_HOSTED,
            "auth": auth_enabled,
            "database": "Neon / PostgreSQL" if USE_DB else "SQLite (local file)",
            "personal": personal,
            "cloud": {"ready": configured, "available": True,
                      "message": "Token and phone number ID saved" if configured
                      else "Add access token and phone number ID in Settings"},
            "modes": MODES,
        })

    @app.get("/api/stats")
    def stats():
        return jsonify(storage.stats())

    # ---------------------------------------------------------------- uploads
    def build_preview(upload_id: str, file_name: str):
        path = os.path.join(UPLOAD_DIR, upload_id)
        cfg = load_config()
        rows = read_rows(path, cfg["default_country_code"], cfg.get("attachments_dir", ""))
        return {
            "upload_id": upload_id,
            "file_name": file_name,
            "total": len(rows),
            "valid": sum(r.valid for r in rows),
            "invalid": sum(not r.valid for r in rows),
            "rows": [{"serial_no": r.serial_no, "mobile": r.mobile, "text": r.text,
                      "file_path": r.file_path, "error": r.error} for r in rows[:500]],
        }

    @app.post("/api/preview")
    def preview():
        f = request.files.get("file")
        if not f or not f.filename:
            return err("Choose an Excel (.xlsx) file.")
        if not f.filename.lower().endswith((".xlsx", ".xlsm")):
            return err("Only .xlsx files are supported.")
        upload_id = f"{uuid.uuid4().hex[:12]}_{secure_filename(f.filename) or 'input.xlsx'}"
        path = os.path.join(UPLOAD_DIR, upload_id)
        f.save(path)
        try:
            return jsonify(build_preview(upload_id, f.filename))
        except Exception as exc:  # noqa: BLE001
            os.remove(path)
            return err(str(exc))

    @app.get("/api/preview/<upload_id>")
    def preview_again(upload_id):
        """Re-check an already uploaded Excel (e.g. after uploading attachments)."""
        upload_id = os.path.basename(upload_id)
        if not os.path.isfile(os.path.join(UPLOAD_DIR, upload_id)):
            return err("Upload the Excel file again.", 404)
        try:
            return jsonify(build_preview(upload_id, request.args.get("name") or upload_id))
        except Exception as exc:  # noqa: BLE001
            return err(str(exc))

    @app.get("/api/template")
    def template():
        path = os.path.join(DATA_DIR, "sample_input.xlsx")
        write_template(path)
        return send_file(path, as_attachment=True, download_name="sample_input.xlsx")

    # ------------------------------------------------------------ attachments
    def list_attachments():
        out = []
        for name in sorted(os.listdir(ATTACH_DIR)):
            p = os.path.join(ATTACH_DIR, name)
            if os.path.isfile(p):
                out.append({"name": name, "size": os.path.getsize(p)})
        return out

    @app.get("/api/attachments")
    def attachments():
        return jsonify(list_attachments())

    @app.post("/api/attachments")
    def upload_attachments():
        files = request.files.getlist("files")
        if not files:
            return err("Choose one or more files.")
        saved = []
        for f in files:
            if not f.filename:
                continue
            name = secure_filename(f.filename)
            if not name or "." not in name:      # e.g. a name with only non-latin letters
                ext = os.path.splitext(f.filename)[1] or ".bin"
                name = f"file_{uuid.uuid4().hex[:6]}{ext}"
            data = f.read()
            if len(data) > MAX_ATTACHMENT_MB * 1024 * 1024:
                return err(f"'{f.filename}' is larger than {MAX_ATTACHMENT_MB} MB.")
            with open(os.path.join(ATTACH_DIR, name), "wb") as fh:
                fh.write(data)
            storage.save_attachment(name, data)          # survives restarts on Render (Neon)
            saved.append(name)
        return jsonify({"saved": saved, "files": list_attachments()})

    @app.delete("/api/attachments/<name>")
    def delete_attachment(name):
        name = os.path.basename(name)
        try:
            os.remove(os.path.join(ATTACH_DIR, name))
        except OSError:
            pass
        storage.delete_attachment(name)
        return jsonify({"files": list_attachments()})

    # ------------------------------------------------------------------- jobs
    @app.post("/api/jobs")
    def start_job():
        body = request.get_json(silent=True) or {}
        mode, upload_id = body.get("mode"), os.path.basename(body.get("upload_id", ""))
        if mode not in MODES:
            return err("Choose a sending method.")
        if mode == "personal" and IS_HOSTED:
            return err(HOSTED_MSG)
        path = os.path.join(UPLOAD_DIR, upload_id)
        if not upload_id or not os.path.isfile(path):
            return err("Upload the Excel file again.")
        try:
            job_id = manager.start_job(path, body.get("file_name") or upload_id, mode)
        except Busy as exc:
            return err(str(exc), 409)
        except Exception as exc:  # noqa: BLE001
            return err(str(exc))
        return jsonify({"job_id": job_id})

    @app.get("/api/jobs")
    def jobs():
        return jsonify(storage.list_jobs())

    @app.get("/api/jobs/<int:job_id>")
    def job(job_id):
        j = storage.get_job(job_id)
        if not j:
            return err("Not found", 404)
        j["messages"] = storage.get_messages(job_id)
        return jsonify(j)

    @app.post("/api/jobs/<int:job_id>/cancel")
    def cancel(job_id):
        if manager.current_job == job_id:
            manager.cancel()
        return jsonify({"ok": True})

    @app.post("/api/jobs/<int:job_id>/retry")
    def retry(job_id):
        """Send the FAILED rows of a finished / interrupted campaign again."""
        j = storage.get_job(job_id)
        if not j:
            return err("Not found", 404)
        if j["mode"] == "personal" and IS_HOSTED:
            return err(HOSTED_MSG)
        try:
            n = manager.retry_job(job_id)
        except Busy as exc:
            return err(str(exc), 409)
        except ValueError as exc:
            return err(str(exc))
        return jsonify({"ok": True, "queued": n})

    @app.delete("/api/jobs/<int:job_id>")
    def delete(job_id):
        if manager.current_job == job_id:
            return err("Cancel the running campaign first.", 409)
        storage.delete_job(job_id)
        try:
            os.remove(manager.report_path(job_id))
        except OSError:
            pass
        return jsonify({"ok": True})

    @app.get("/api/jobs/<int:job_id>/report")
    def report(job_id):
        if not storage.get_job(job_id):
            return err("Not found", 404)
        path = manager.export_report(job_id)
        return send_file(path, as_attachment=True, download_name=f"whatsapp_report_{job_id}.xlsx")

    # --------------------------------------------------------------- settings
    @app.get("/api/settings")
    def get_settings():
        cfg = load_config()
        cfg["cloud_api"]["access_token"] = MASK if cfg["cloud_api"]["access_token"] else ""
        cfg["personal"].pop("profile_dir", None)
        return jsonify(cfg)

    @app.put("/api/settings")
    def put_settings():
        body = request.get_json(silent=True) or {}
        if (body.get("cloud_api") or {}).get("access_token") == MASK:
            body["cloud_api"].pop("access_token")      # unchanged
        try:
            save_settings(body)
        except (ValueError, TypeError) as exc:
            return err(str(exc))
        return jsonify({"ok": True})

    # ------------------------------------------------------ connection actions
    @app.post("/api/personal/login")
    def personal_login():
        if IS_HOSTED:
            return err(HOSTED_MSG)
        try:
            manager.start_login()
        except Busy as exc:
            return err(str(exc), 409)
        return jsonify({"ok": True})

    @app.post("/api/personal/check")
    def personal_check():
        """Real check of the own-number login (opens the hidden browser, 10-30 s)."""
        if IS_HOSTED:
            return err(HOSTED_MSG)
        if manager.busy:
            return err("Another task is running. Wait for it to finish.", 409)
        ok, msg = create_sender("personal", load_config()).check_live()
        return jsonify({"ok": ok, "message": msg})

    @app.post("/api/cloud/check")
    def cloud_check():
        ok, msg = create_sender("cloud", load_config()).check()
        return jsonify({"ok": ok, "message": msg})

    return app

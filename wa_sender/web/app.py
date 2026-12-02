"""Flask dashboard + JSON API."""
from __future__ import annotations

import os
import uuid

from flask import Flask, jsonify, render_template, request, send_file
from werkzeug.utils import secure_filename

from .. import __version__, storage
from ..config import (DATA_DIR, UPLOAD_DIR, ensure_dirs, load_config, save_settings)
from ..excel_io import read_rows, write_template
from ..factory import MODES, create_sender
from ..jobs import Busy, manager

MASK = "********"


def create_app() -> Flask:
    ensure_dirs()
    storage.init_db()
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024  # 20 MB Excel upload limit

    def err(msg, code=400):
        return jsonify({"error": msg}), code

    # ------------------------------------------------------------------ pages
    @app.get("/")
    def index():
        return render_template("index.html", version=__version__)

    # ----------------------------------------------------------------- status
    @app.get("/api/status")
    def status():
        cfg = load_config()
        ok_p, msg_p = create_sender("personal", cfg).check()
        c = cfg["cloud_api"]
        configured = bool(c["access_token"] and c["phone_number_id"])
        return jsonify({
            "version": __version__,
            "busy": manager.busy,
            "current_job": manager.current_job,
            "login": manager.login,
            "personal": {"ready": ok_p, "message": msg_p},
            "cloud": {"ready": configured,
                      "message": "Token and phone number ID saved" if configured
                      else "Add access token and phone number ID in Settings"},
            "modes": MODES,
        })

    @app.get("/api/stats")
    def stats():
        return jsonify(storage.stats())

    # ---------------------------------------------------------------- uploads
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
        cfg = load_config()
        try:
            rows = read_rows(path, cfg["default_country_code"], cfg.get("attachments_dir", ""))
        except Exception as exc:  # noqa: BLE001
            os.remove(path)
            return err(str(exc))
        return jsonify({
            "upload_id": upload_id,
            "file_name": f.filename,
            "total": len(rows),
            "valid": sum(r.valid for r in rows),
            "invalid": sum(not r.valid for r in rows),
            "rows": [{"serial_no": r.serial_no, "mobile": r.mobile, "text": r.text,
                      "file_path": r.file_path, "error": r.error} for r in rows[:500]],
        })

    @app.get("/api/template")
    def template():
        path = os.path.join(DATA_DIR, "sample_input.xlsx")
        write_template(path)
        return send_file(path, as_attachment=True, download_name="sample_input.xlsx")

    # ------------------------------------------------------------------- jobs
    @app.post("/api/jobs")
    def start_job():
        body = request.get_json(silent=True) or {}
        mode, upload_id = body.get("mode"), os.path.basename(body.get("upload_id", ""))
        if mode not in MODES:
            return err("Choose a sending method.")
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
        try:
            manager.start_login()
        except Busy as exc:
            return err(str(exc), 409)
        return jsonify({"ok": True})

    @app.post("/api/cloud/check")
    def cloud_check():
        ok, msg = create_sender("cloud", load_config()).check()
        return jsonify({"ok": ok, "message": msg})

    return app

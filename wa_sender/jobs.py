"""Background job manager: runs one campaign at a time in a worker thread.

Browser automation (Playwright) must be created and used in the SAME thread,
so the sender is opened, used and closed entirely inside the worker thread.
"""
from __future__ import annotations

import logging
import os
import threading
from typing import Dict, Optional

from . import storage
from .base import Cancelled
from .config import REPORT_DIR, ensure_dirs, load_config
from .excel_io import read_rows, write_report
from .factory import create_sender
from .models import Record, SendResult

log = logging.getLogger(__name__)


class Busy(RuntimeError):
    """Another campaign / login is already running."""


class JobManager:
    def __init__(self):
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self.current_job: Optional[int] = None
        self.login = {"state": "idle", "message": ""}   # idle | running | done | error

    # ------------------------------------------------------------------ state
    @property
    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _start_thread(self, target, *args) -> None:
        if self.busy:
            raise Busy("Another task is running. Wait for it to finish or cancel it.")
        self._thread = threading.Thread(target=target, args=args, daemon=True)
        self._thread.start()

    # -------------------------------------------------------------- campaigns
    def start_job(self, upload_path: str, input_name: str, mode: str) -> int:
        with self._lock:
            if self.busy:
                raise Busy("Another task is running. Wait for it to finish or cancel it.")
            cfg = load_config()
            rows = read_rows(upload_path, cfg["default_country_code"], cfg.get("attachments_dir", ""))
            if not rows:
                raise ValueError("The Excel file has no data rows.")
            job_id = storage.create_job(mode, input_name)
            storage.add_messages(job_id, rows)
            self._stop.clear()
            self.current_job = job_id
            self._start_thread(self._work, job_id, mode)
            return job_id

    def retry_job(self, job_id: int) -> int:
        """Run the FAILED rows of a finished campaign again. Returns the number of rows queued."""
        with self._lock:
            if self.busy:
                raise Busy("Another task is running. Wait for it to finish or cancel it.")
            job = storage.get_job(job_id)
            if not job:
                raise ValueError("Campaign not found.")
            if job["status"] in ("queued", "running"):
                raise ValueError("This campaign is still running.")
            n = storage.requeue_failed(job_id)
            if not n:
                raise ValueError("Nothing to retry (rows with an invalid number or no content are skipped).")
            self._stop.clear()
            self.current_job = job_id
            self._start_thread(self._work, job_id, job["mode"])
            return n

    def cancel(self) -> None:
        self._stop.set()

    def _work(self, job_id: int, mode: str) -> None:
        storage.set_job(job_id, status="running")
        status, error = "done", None
        try:
            cfg = load_config()
            pending = storage.pending_messages(job_id)
            if pending:
                sender = create_sender(mode, cfg)
                sender.stop = self._stop            # lets Cancel interrupt waits immediately
                with sender:
                    for m in pending:
                        if self._stop.is_set():
                            raise Cancelled()
                        rec = Record(m["serial_no"], m["mobile"], m["text"] or "", m["file_path"])
                        res = sender.send(rec)
                        storage.set_message(m["id"], job_id, res.success, res.message)
                        log.info("Job %s row %s -> %s %s", job_id, rec.serial_no,
                                 "SENT" if res.success else "FAILED", res.message)
        except Cancelled:
            status = "cancelled"
            storage.fail_pending(job_id, "Cancelled by user")
        except Exception as exc:  # noqa: BLE001 - provider could not start etc.
            log.exception("Job %s failed", job_id)
            status, error = "failed", f"{type(exc).__name__}: {exc}"
            storage.fail_pending(job_id, error)
        finally:
            try:
                self.export_report(job_id)
            except Exception:  # noqa: BLE001
                log.exception("Could not write report")
            storage.set_job(job_id, status=status, error=error, finished_at=storage.now())
            self.current_job = None

    # ----------------------------------------------------------------- report
    @staticmethod
    def report_path(job_id: int) -> str:
        return os.path.join(REPORT_DIR, f"report_job{job_id}.xlsx")

    def export_report(self, job_id: int) -> str:
        ensure_dirs()
        results = [SendResult(m["serial_no"], m["mobile"], m["status"] == "SENT", m["details"] or "")
                   for m in storage.get_messages(job_id)]
        return write_report(results, self.report_path(job_id))

    # ------------------------------------------------------- personal log-in
    def start_login(self) -> None:
        """Open a VISIBLE browser once so the user can scan the WhatsApp QR code."""
        with self._lock:
            if self.busy:
                raise Busy("Another task is running. Wait for it to finish or cancel it.")
            self.login = {"state": "running", "message": "Browser opened - scan the QR code with your phone "
                                                         "(WhatsApp > Linked devices). Do not close the window."}
            self._start_thread(self._login_work)

    def _login_work(self) -> None:
        try:
            with create_sender("personal", load_config(), login_mode=True):
                pass
            self.login = {"state": "done", "message": "WhatsApp linked successfully."}
        except Exception as exc:  # noqa: BLE001
            self.login = {"state": "error", "message": f"{type(exc).__name__}: {exc}"}


manager = JobManager()

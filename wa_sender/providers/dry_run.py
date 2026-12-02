"""Simulation provider: sends nothing. Use it to test Excel files and the dashboard.

Rows whose text contains the word FAIL are reported as failed (to test reports).
"""
from __future__ import annotations

from ..base import WhatsAppSender
from ..models import Record, SendResult


class DryRunSender(WhatsAppSender):
    def __init__(self, cfg: dict):
        self.delay = float(cfg.get("dry_delay_sec", 0.3))

    def send(self, record: Record) -> SendResult:
        self._sleep(self.delay)
        if "FAIL" in record.text:
            return SendResult(record.serial_no, record.mobile, False, "Simulated failure")
        extra = f" + file {record.file_path}" if record.file_path else ""
        return SendResult(record.serial_no, record.mobile, True, f"dry-run (not sent){extra}")

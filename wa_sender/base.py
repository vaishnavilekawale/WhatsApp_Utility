"""Abstract base class: every sending method implements this interface.

To add a new provider (Twilio, Gupshup, ...): subclass WhatsAppSender, put it
in wa_sender/providers/ and register it in factory.py. Nothing else changes.
"""
from __future__ import annotations

import mimetypes
import threading
import time
from abc import ABC, abstractmethod
from typing import Optional, Tuple

from .models import Record, SendResult


class Cancelled(Exception):
    """Raised inside a provider when the user pressed Cancel."""


class WhatsAppSender(ABC):
    stop: Optional[threading.Event] = None   # set by the job manager; set() = user cancelled

    def _sleep(self, seconds: float) -> None:
        """Sleep that wakes up immediately on Cancel (raises Cancelled)."""
        if self.stop is None:
            time.sleep(seconds)
        elif self.stop.wait(seconds):
            raise Cancelled()

    def open(self) -> None:
        """Prepare connection / browser. Optional."""

    def close(self) -> None:
        """Release resources. Optional."""

    @abstractmethod
    def send(self, record: Record) -> SendResult:
        """Send text and/or file for one record. Must never raise for a
        per-message problem - return SendResult(success=False, ...)."""

    def check(self) -> Tuple[bool, str]:
        """Quick health check used by the dashboard. Returns (ok, message)."""
        return True, "Ready"

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *exc):
        self.close()


def guess_mime(path: str) -> str:
    return mimetypes.guess_type(path)[0] or "application/octet-stream"

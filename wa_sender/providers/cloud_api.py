"""Option 2 - COMPANY number via the official WhatsApp Business Cloud API (Meta).

Official, stable, no browser, no ban risk. Free tier: Meta gives a free test
number (max 5 recipients) and free service conversations; business-initiated
messages outside the 24-hour window must use an approved TEMPLATE
(set `use_template: true` in config.yaml).
"""
from __future__ import annotations

import logging
import os
import time
from typing import Optional

import requests

from ..base import Cancelled, WhatsAppSender, guess_mime
from ..models import Record, SendResult

log = logging.getLogger(__name__)


class CloudApiSender(WhatsAppSender):
    def __init__(self, cfg: dict):
        c = cfg["cloud_api"]
        self.token = os.environ.get("WA_CLOUD_TOKEN") or c.get("access_token", "")
        self.phone_number_id = str(c.get("phone_number_id", ""))
        self.version = c.get("api_version", "v21.0")
        self.use_template = bool(c.get("use_template", False))
        self.template_name = c.get("template_name", "")
        self.template_lang = c.get("template_language", "en")
        self.retries = int(c.get("retries", 3))
        self.timeout = int(c.get("timeout_sec", 60))
        host = str(c.get("base_url", "https://graph.facebook.com")).rstrip("/")
        self.base = f"{host}/{self.version}/{self.phone_number_id}"
        self.session: Optional[requests.Session] = None

    # ---------------------------------------------------------------- lifecycle
    def open(self) -> None:
        if not self.token or not self.phone_number_id or "PASTE" in self.token:
            raise RuntimeError("Cloud API token / phone number ID not configured "
                               "(Dashboard > Settings or config.yaml).")
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Bearer {self.token}"

    def close(self) -> None:
        if self.session:
            self.session.close()

    def check(self):
        """Ask Meta for the sender number details (validates token + phone number ID)."""
        try:
            self.open()
            data = self._request("GET", self.base, params={"fields": "display_phone_number,verified_name"})
            return True, f"Connected: {data.get('verified_name', '?')} ({data.get('display_phone_number', '?')})"
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)
        finally:
            self.close()

    # ------------------------------------------------------------------ helpers
    def _request(self, method: str, url: str, **kw) -> dict:
        """HTTP call with retry on 429 / 5xx. Raises RuntimeError on failure."""
        last = ""
        for attempt in range(1, self.retries + 1):
            try:
                r = self.session.request(method, url, timeout=self.timeout, **kw)
            except requests.RequestException as exc:
                last = str(exc)
            else:
                if r.status_code < 300:
                    return r.json()
                try:
                    err = r.json().get("error", {})
                    last = f"HTTP {r.status_code}: {err.get('message', r.text)} (code {err.get('code')})"
                except ValueError:
                    last = f"HTTP {r.status_code}: {r.text[:200]}"
                if r.status_code not in (429, 500, 502, 503, 504):
                    break  # permanent error - do not retry
            self._sleep(2 ** attempt)
        raise RuntimeError(last)

    def _post_message(self, payload: dict) -> str:
        payload = {"messaging_product": "whatsapp", "recipient_type": "individual", **payload}
        data = self._request("POST", f"{self.base}/messages", json=payload)
        return data["messages"][0]["id"]

    def _upload_media(self, path: str) -> str:
        mime = guess_mime(path)
        with open(path, "rb") as fh:
            data = self._request(
                "POST", f"{self.base}/media",
                data={"messaging_product": "whatsapp", "type": mime},
                files={"file": (os.path.basename(path), fh, mime)})
        return data["id"]

    @staticmethod
    def _media_type(mime: str) -> str:
        if mime in ("image/jpeg", "image/png"):
            return "image"
        if mime in ("video/mp4", "video/3gpp"):
            return "video"
        if mime.startswith("audio/"):
            return "audio"
        return "document"

    # --------------------------------------------------------------------- send
    def send(self, record: Record) -> SendResult:
        to = record.mobile
        try:
            ids = []
            if self.use_template:
                ids.append(self._send_template(to, record.text))
            if record.file_path:
                is_url = record.file_path.lower().startswith(("http://", "https://"))
                name = os.path.basename(record.file_path.split("?")[0]) or "file"
                kind = self._media_type(guess_mime(name if is_url else record.file_path))
                # a public https link is handed to Meta as-is; a local file is uploaded first
                media = {"link": record.file_path} if is_url else {"id": self._upload_media(record.file_path)}
                if kind == "document":
                    media["filename"] = name
                # captions are supported for image / video / document
                if record.text and not self.use_template and kind != "audio":
                    media["caption"] = record.text
                ids.append(self._post_message({"to": to, "type": kind, kind: media}))
                if record.text and not self.use_template and kind == "audio":
                    ids.append(self._post_message(
                        {"to": to, "type": "text", "text": {"body": record.text}}))
            elif record.text and not self.use_template:
                ids.append(self._post_message(
                    {"to": to, "type": "text", "text": {"body": record.text, "preview_url": True}}))
            return SendResult(record.serial_no, to, True, ",".join(ids))
        except Cancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - report per row, keep going
            return SendResult(record.serial_no, to, False, str(exc))

    def _send_template(self, to: str, text: str) -> str:
        template = {"name": self.template_name, "language": {"code": self.template_lang}}
        if text:  # template body variable {{1}}
            template["components"] = [
                {"type": "body", "parameters": [{"type": "text", "text": text[:1024]}]}]
        return self._post_message({"to": to, "type": "template", "template": template})

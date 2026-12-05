"""Option 1 - YOUR OWN WhatsApp number (free, no paid API).

How it works: a Chromium browser is controlled by Playwright. Your WhatsApp
Web login is saved in a profile folder, so after scanning the QR code ONCE
(`python main.py --mode personal --login` or the dashboard button) the tool runs HEADLESS: no window, nothing opens
on your screen.

IMPORTANT (be honest with your boss):
  * This is unofficial. WhatsApp's terms discourage automation; sending many
    messages quickly to people who have not saved your number can get the
    number BLOCKED. Keep delays on (default 8-15 s) and send small batches.
  * WhatsApp Web's page layout changes now and then; if a selector stops
    working, only the SELECTORS block below needs updating.
"""
from __future__ import annotations

import logging
import os
import random
import time
from urllib.parse import quote

from ..base import Cancelled, WhatsAppSender, guess_mime
from ..models import Record, SendResult

log = logging.getLogger(__name__)

# ---- all page selectors live here (easy to fix if WhatsApp changes the UI) ----
SELECTORS = {
    "logged_in": '#pane-side, [data-testid="chat-list"], div[aria-label="Chat list"]',
    "qr": 'canvas[aria-label*="QR" i], div[data-ref]',
    "compose": 'footer div[contenteditable="true"], div[contenteditable="true"][data-tab="10"]',
    "invalid_popup": 'div[role="dialog"], div[data-animate-modal-popup="true"]',
    "attach_btn": ('button[aria-label="Attach" i], [data-icon="plus-rounded"], '
                   '[data-icon="attach-menu-plus"], [data-icon="plus"], [data-icon="clip"]'),
    "file_inputs": 'input[type="file"]',
    "caption": 'div[role="textbox"][aria-label*="caption" i]',
    # preview send button is <div role="button" aria-label="Send 1 selected">; the chat-footer
    # <button aria-label="Send"> must NOT match (it is visible whenever the message box has text)
    "send_btn": '[role="button"][aria-label^="Send" i]',
}
WA_URL = "https://web.whatsapp.com/"
INVALID_HINTS = ("invalid", "not on whatsapp", "isn't on whatsapp", "not registered",
                 "not a whatsapp", "doesn't exist")
LINKED_MARKER = ".linked"   # created after a successful QR login


class PersonalNumberSender(WhatsAppSender):
    def __init__(self, cfg: dict, login_mode: bool = False):
        c = cfg.get("personal", {})
        self.profile_dir = os.path.abspath(c.get("profile_dir", "./data/wa_profile"))
        self.headless = False if login_mode else bool(c.get("headless", True))
        self.login_mode = login_mode
        self.min_delay = float(c.get("min_delay_sec", 4))
        self.max_delay = float(c.get("max_delay_sec", 8))
        self.channel = c.get("browser_channel", "chrome")  # "chrome" = installed Google Chrome
        self.load_timeout = int(c.get("page_load_timeout_sec", 60)) * 1000
        self._pw = None
        self._ctx = None
        self.page = None
        self._first = True
        self.debug = bool(c.get("debug_screenshots", False))

    # ---------------------------------------------------------------- lifecycle
    def open(self) -> None:
        from playwright.sync_api import sync_playwright  # imported lazily
        self._pw = sync_playwright().start()
        opts = dict(headless=self.headless, viewport={"width": 1280, "height": 900},
                    args=["--disable-blink-features=AutomationControlled"])
        try:
            # Real Google Chrome is accepted by WhatsApp Web far more reliably
            # than the bundled "Chrome for Testing".
            self._ctx = self._pw.chromium.launch_persistent_context(
                self.profile_dir, channel=self.channel or None, **opts)
        except Exception as exc:  # Chrome not installed -> use bundled Chromium
            log.warning("Could not start channel '%s' (%s); using bundled Chromium.",
                        self.channel, str(exc).splitlines()[0])
            self._ctx = self._pw.chromium.launch_persistent_context(self.profile_dir, **opts)
        try:
            self.page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
            self.page.goto(WA_URL, timeout=self.load_timeout, wait_until="domcontentloaded")
            self._wait_login()
        except Exception as exc:
            if "closed" in str(exc).lower():
                raise RuntimeError(
                    "The browser window was closed before login finished. Do NOT close it: "
                    "scan the QR code and wait until your chat list appears (the tool closes "
                    "it itself). If it keeps closing, close all Chrome windows, delete the "
                    "'wa_profile' folder and try again.") from None
            raise

    def close(self) -> None:
        try:
            if self._ctx:
                self._ctx.close()
        finally:
            if self._pw:
                self._pw.stop()

    def _forget_link(self) -> None:
        """The saved login is dead (logged out from the phone): the dashboard must stop saying 'linked'."""
        try:
            os.remove(os.path.join(self.profile_dir, LINKED_MARKER))
        except OSError:
            pass

    def _wait_login(self) -> None:
        page = self.page
        deadline = time.time() + (300 if self.login_mode else 60)
        qr_seen = 0
        while time.time() < deadline:
            if page.locator(SELECTORS["logged_in"]).count():
                log.info("WhatsApp Web is logged in.")
                if self.login_mode:
                    self._sleep(5)  # let the session settle to disk
                    with open(os.path.join(self.profile_dir, LINKED_MARKER), "w") as fh:
                        fh.write("linked")
                return
            if not self.login_mode:
                # A QR code on screen in the hidden browser = WhatsApp no longer knows this device
                # (e.g. "Log out" under Linked devices on the phone). Stop at once, do not wait 60 s.
                qr_seen = qr_seen + 1 if page.locator(SELECTORS["qr"]).count() else 0
                if qr_seen >= 4:
                    self._forget_link()
                    raise RuntimeError(
                        "WhatsApp is no longer linked (it was logged out from the phone). "
                        "Open Settings and click 'Link WhatsApp (scan QR)' again.")
            self._sleep(1)
        if self.login_mode:
            raise RuntimeError("QR code was not scanned within 5 minutes.")
        raise RuntimeError(
            "Not logged in to WhatsApp Web. Click 'Link WhatsApp' in the dashboard "
            "(or run once: python main.py --mode personal --login).")

    def check(self):
        """Cheap check (does not start a browser): has the QR code been scanned before?
        It cannot know about a logout done on the phone - use check_live() for that."""
        if os.path.isfile(os.path.join(self.profile_dir, LINKED_MARKER)):
            return True, "WhatsApp is linked"
        return False, "Not linked yet - click 'Link WhatsApp' and scan the QR code"

    def check_live(self):
        """Real check: opens the hidden browser and looks at WhatsApp Web (takes 10-30 seconds)."""
        if not os.path.isfile(os.path.join(self.profile_dir, LINKED_MARKER)):
            return self.check()
        try:
            self.open()
            return True, "WhatsApp is linked and logged in"
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)
        finally:
            self.close()

    # --------------------------------------------------------------------- send
    def send(self, record: Record) -> SendResult:
        try:
            if not self._first:
                self._sleep(random.uniform(self.min_delay, self.max_delay))
            self._first = False
            if record.file_path and record.file_path.lower().startswith(("http://", "https://")):
                raise RuntimeError("File links (URLs) work only with the Company number method; "
                                   "use a file on this computer for the Own number method.")
            self._open_chat(record)
            if record.file_path:
                self._send_file(record)
            else:
                self._send_text()
                self._sleep(1.5)  # give WhatsApp time to push the message out
            return SendResult(record.serial_no, record.mobile, True, "sent")
        except Cancelled:
            raise
        except Exception as exc:  # noqa: BLE001
            self._debug_screenshot(record)
            return SendResult(record.serial_no, record.mobile, False, f"{type(exc).__name__}: {exc}")

    def _debug_screenshot(self, record: Record, name: str = "fail") -> None:
        """Save what the browser showed at the failure to data/debug/ (helps fix selectors)."""
        try:
            d = os.path.join(os.path.dirname(self.profile_dir), "debug")
            os.makedirs(d, exist_ok=True)
            self.page.screenshot(path=os.path.join(d, f"{name}_row{record.serial_no}.png"))
            info = self.page.evaluate("""() => {
                const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
                const out = [];
                document.querySelectorAll('[data-icon],[aria-label],input[type=file],div[role=dialog]').forEach(e => {
                    if (e.tagName === 'INPUT' || vis(e))
                        out.push(e.tagName + ' icon=' + (e.getAttribute('data-icon') || '') +
                                 ' aria=' + (e.getAttribute('aria-label') || '') +
                                 ' accept=' + (e.getAttribute('accept') || '') + ' role=' + (e.getAttribute('role') || ''));
                });
                return out.join('\\n');
            }""")
            with open(os.path.join(d, f"{name}_row{record.serial_no}.txt"), "w", encoding="utf-8") as fh:
                fh.write(info)
        except Exception:  # noqa: BLE001
            pass

    def _open_chat(self, record: Record) -> None:
        page = self.page
        # For file messages we type the caption later; for text we prefill via URL.
        url = f"{WA_URL}send?phone={record.mobile}"
        if not record.file_path and record.text:
            url += f"&text={quote(record.text)}"
        page.goto(url, timeout=self.load_timeout, wait_until="domcontentloaded")
        deadline = time.time() + 45
        while time.time() < deadline:
            if page.locator(SELECTORS["compose"]).count():
                return
            if self._not_on_whatsapp():
                raise RuntimeError("Number is not on WhatsApp (or invalid)")
            self._sleep(0.4)
        raise TimeoutError("Chat did not open (check internet / number)")

    def _not_on_whatsapp(self) -> bool:
        """WhatsApp shows a popup ("Phone number shared via url is invalid" etc.) for bad numbers."""
        try:
            dlg = self.page.locator(SELECTORS["invalid_popup"])
            if not dlg.count():
                return False
            txt = " ".join(dlg.all_inner_texts()).lower()
            return any(k in txt for k in INVALID_HINTS)
        except Exception:  # noqa: BLE001 - page may be navigating
            return False

    def _send_text(self) -> None:
        box = self.page.locator(SELECTORS["compose"]).first
        box.click()
        self.page.keyboard.press("Enter")

    def _wait_visible(self, selector: str, timeout_ms: int = 30000):
        """First VISIBLE element matching selector (the DOM also holds hidden copies,
        e.g. the chat-box send icon, so `.first` is not reliable)."""
        loc = self.page.locator(selector)
        deadline = time.time() + timeout_ms / 1000
        while time.time() < deadline:
            for i in range(loc.count()):
                item = loc.nth(i)
                try:
                    if item.is_visible():
                        return item
                except Exception:  # noqa: BLE001 - element detached meanwhile
                    pass
            self._sleep(0.3)
        raise TimeoutError(f"Element not visible: {selector.split(',')[0]} ...")

    def _send_file(self, record: Record) -> None:
        page = self.page
        mime = guess_mime(record.file_path)
        media = mime.startswith("image/") or mime.startswith("video/")
        try:   # WhatsApp keeps a draft per chat: clear it so Enter can never send an old draft
            self.page.locator(SELECTORS["compose"]).first.click()
            page.keyboard.press("ControlOrMeta+A")
            page.keyboard.press("Delete")
        except Exception:  # noqa: BLE001
            pass
        self._wait_visible(SELECTORS["attach_btn"], 20000).click()
        self._sleep(1)
        # Preferred: do what a human does - click "Document" / "Photos & videos" in the attach
        # menu and hand the file to the native file chooser.
        item = "Photos & videos" if media else "Document"
        try:
            with page.expect_file_chooser(timeout=10000) as chooser:
                self._wait_visible(f'[role="menuitem"][aria-label="{item}" i]', 8000).click()
            chooser.value.set_files(record.file_path)
        except Exception as exc:  # noqa: BLE001 - fall back to the hidden <input type=file>
            log.warning("File chooser route failed (%s); using hidden input", str(exc).splitlines()[0])
            inputs = page.locator(SELECTORS["file_inputs"])
            target = None
            for i in range(inputs.count()):
                accept = (inputs.nth(i).get_attribute("accept") or "")
                if media == ("image" in accept or "video" in accept):
                    target = inputs.nth(i)
                    break
            (target or inputs.first).set_input_files(record.file_path)
        # wait for the preview (its send button is the only VISIBLE one; the chat-box
        # send icon is hidden while the message box is empty)
        send_btn = self._wait_visible(SELECTORS["send_btn"], 45000)
        if record.text:
            try:
                cap = self._wait_visible(SELECTORS["caption"], 5000)
                cap.click()
                page.keyboard.insert_text(record.text)
            except TimeoutError:
                log.warning("Caption box not found; sending file without caption")
        try:
            send_btn.click(timeout=5000)
        except Exception:  # noqa: BLE001 - fall back to the Enter key
            page.keyboard.press("Enter")
        self._sleep(2)
        if self.debug:
            self._debug_screenshot(record, "after_send")
        # verify: the preview (and its send button) must disappear, otherwise nothing was sent
        started, retried = time.time(), False
        while time.time() - started < 90:      # large files need time to upload
            if not self._any_visible(SELECTORS["send_btn"]):
                self._confirm_in_chat(record)
                return
            if not retried and time.time() - started > 6:
                retried = True                 # click did not work: press Enter in the caption box
                try:
                    cap = self._wait_visible(SELECTORS["caption"], 3000)
                    cap.click()
                except Exception:  # noqa: BLE001
                    pass
                page.keyboard.press("Enter")
            self._sleep(0.5)
        raise TimeoutError("File preview did not close - message may not have been sent. Still visible: "
                           + self._describe_visible(SELECTORS["send_btn"]))

    def _confirm_in_chat(self, record: Record) -> None:
        """The preview closed - make sure the file really appears in the chat before we say SENT."""
        name = os.path.basename(record.file_path)
        loc = self.page.get_by_text(name)
        deadline = time.time() + 25
        while time.time() < deadline:
            try:
                if any(loc.nth(i).is_visible() for i in range(loc.count())):
                    self._sleep(3)          # let the upload finish before the next page load
                    return
            except Exception:  # noqa: BLE001
                pass
            self._sleep(1)
        raise TimeoutError(f"Preview closed but '{name}' is not visible in the chat - treated as NOT sent")

    def _describe_visible(self, selector: str) -> str:
        loc = self.page.locator(selector)
        out = []
        try:
            for i in range(loc.count()):
                if loc.nth(i).is_visible():
                    out.append(f"<{loc.nth(i).evaluate('e => e.tagName')} aria={loc.nth(i).get_attribute('aria-label')!r}>")
        except Exception:  # noqa: BLE001
            pass
        return ", ".join(out) or "(nothing)"

    def _any_visible(self, selector: str) -> bool:
        loc = self.page.locator(selector)
        try:
            return any(loc.nth(i).is_visible() for i in range(loc.count()))
        except Exception:  # noqa: BLE001
            return False

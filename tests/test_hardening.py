"""Tests for: login lock-out, hosted file-path guard, retry of failed rows, attachment storage."""
import os
import tempfile
import time
import unittest
from unittest import mock

from tests.test_all import make_xlsx          # also sets WA_DATA_DIR / WA_CONFIG before wa_sender is imported

from wa_sender import excel_io, storage        # noqa: E402
from wa_sender.web import app as webapp        # noqa: E402


def _client(password="pw", **env):
    with mock.patch.dict(os.environ, {"DASHBOARD_PASSWORD": password, **env}, clear=False):
        return webapp.create_app().test_client()


class LockoutTests(unittest.TestCase):
    def test_lock_message_and_duration(self):
        c = _client(LOGIN_MAX_ATTEMPTS="3", LOGIN_LOCK_MINUTES="2")
        self.assertIn(b"2 attempt(s) left", c.post("/login", data={"password": "x"}).data)
        c.post("/login", data={"password": "x"})
        r = c.post("/login", data={"password": "x"})
        self.assertEqual(r.status_code, 429)
        self.assertIn(b"Try again in 2 min", r.data)
        self.assertEqual(r.headers["Retry-After"], "120")
        self.assertEqual(c.post("/login", data={"password": "pw"}).status_code, 429)   # right password refused too

    def test_lock_expires(self):
        c = _client(LOGIN_MAX_ATTEMPTS="2", LOGIN_LOCK_MINUTES="1")
        c.post("/login", data={"password": "x"}); c.post("/login", data={"password": "x"})
        real = time.time
        with mock.patch.object(webapp.time, "time", lambda: real() + 61):
            self.assertEqual(c.post("/login", data={"password": "pw"}).status_code, 302)


class HealthzTests(unittest.TestCase):
    def test_public_tiny_endpoint(self):
        c = _client()
        r = c.get("/healthz")                       # no login needed
        self.assertEqual((r.status_code, r.data), (200, b"ok"))
        self.assertEqual(c.head("/healthz").status_code, 200)
        self.assertEqual(c.get("/api/stats").status_code, 401)    # everything else is still protected


class _FakePage:
    """WhatsApp Web page stub: `qr` = a QR code is shown, otherwise the chat list is shown."""
    def __init__(self, qr):
        self.qr = qr

    def locator(self, selector):
        from wa_sender.providers.personal import SELECTORS
        shown = (selector == SELECTORS["qr"]) if self.qr else (selector == SELECTORS["logged_in"])
        return mock.Mock(count=lambda: 1 if shown else 0)


class LoggedOutOnPhoneTests(unittest.TestCase):
    def _sender(self, qr):
        from wa_sender.providers.personal import PersonalNumberSender, LINKED_MARKER
        d = tempfile.mkdtemp()
        open(os.path.join(d, LINKED_MARKER), "w").close()
        s = PersonalNumberSender({"personal": {"profile_dir": d}})
        s.page = _FakePage(qr)
        s._sleep = lambda sec: None                       # no real waiting in tests
        return s, os.path.join(d, LINKED_MARKER)

    def test_qr_screen_means_logged_out_and_clears_the_link(self):
        s, marker = self._sender(qr=True)
        self.assertTrue(s.check()[0])                     # the cheap check is fooled by the old marker
        with self.assertRaises(RuntimeError) as cm:
            s._wait_login()
        self.assertIn("no longer linked", str(cm.exception))
        self.assertFalse(os.path.exists(marker))
        self.assertFalse(s.check()[0])                    # dashboard now says "Not linked"

    def test_chat_list_keeps_the_link(self):
        s, marker = self._sender(qr=False)
        s._wait_login()
        self.assertTrue(os.path.exists(marker))

    def test_check_live_reports_logout(self):
        s, marker = self._sender(qr=True)
        s.open = lambda: s._wait_login()
        s.close = lambda: None
        ok, msg = s.check_live()
        self.assertFalse(ok)
        self.assertIn("no longer linked", msg)

    def test_live_check_endpoint_blocked_on_hosted(self):
        with mock.patch.object(webapp, "IS_HOSTED", True):
            c = _client()
            c.post("/login", data={"password": "pw"})
            self.assertEqual(c.post("/api/personal/check").status_code, 400)


class DotenvTests(unittest.TestCase):
    def test_env_file_is_loaded_but_never_overrides(self):
        from wa_sender import config
        d = tempfile.mkdtemp(); f = os.path.join(d, ".env")
        with open(f, "w", encoding="utf-8") as fh:
            fh.write('# comment\nWA_TEST_A="secret one"\nWA_TEST_B=2\n\nbad line\n')
        with mock.patch.dict(os.environ, {"WA_TEST_B": "keep"}, clear=False):
            os.environ.pop("WA_TEST_A", None)
            self.assertEqual(config.load_dotenv(f), 1)
            self.assertEqual(os.environ["WA_TEST_A"], "secret one")
            self.assertEqual(os.environ["WA_TEST_B"], "keep")
            os.environ.pop("WA_TEST_A", None)
        self.assertEqual(config.load_dotenv(os.path.join(d, "missing.env")), 0)


class HostedPathGuardTests(unittest.TestCase):
    def test_server_paths_are_refused_on_hosted(self):
        d = tempfile.mkdtemp()
        secret = os.path.join(d, "secret.txt"); open(secret, "w").write("x")
        att = tempfile.mkdtemp(); open(os.path.join(att, "ok.pdf"), "w").write("x")
        x = make_xlsx(os.path.join(d, "i.xlsx"), [
            (1, "9876543210", "t", secret),                     # absolute path outside attachments
            (2, "9876543211", "t", "../" + os.path.basename(d) + "/secret.txt"),   # ../ traversal
            (3, "9876543212", "t", "ok.pdf"),                   # uploaded file by name
            (4, "9876543213", "t", "https://example.com/a.pdf")])
        with mock.patch.object(excel_io, "IS_HOSTED", True), mock.patch.object(excel_io, "ATTACH_DIR", att):
            rows = excel_io.read_rows(x)
        self.assertEqual([r.valid for r in rows], [False, False, True, True])
        self.assertIn("not allowed", rows[0].error)
        # on a personal PC absolute paths keep working
        with mock.patch.object(excel_io, "IS_HOSTED", False):
            self.assertTrue(excel_io.read_rows(x)[0].valid)


class RetryTests(unittest.TestCase):
    def test_retry_failed_rows(self):
        c = _client()
        c.post("/login", data={"password": "pw"})
        jid = storage.create_job("dry", "r.xlsx")
        from wa_sender.models import Record
        storage.add_messages(jid, [Record("1", "919876543210", "a"), Record("2", "919876543211", "b"),
                                   Record("3", "12", "bad", None, "Invalid mobile number")])
        m = storage.get_messages(jid)
        storage.set_message(m[0]["id"], jid, True, "ok")
        storage.set_message(m[1]["id"], jid, False, "network down")
        storage.set_job(jid, status="done")
        r = c.post(f"/api/jobs/{jid}/retry")
        self.assertEqual(r.get_json(), {"ok": True, "queued": 1})          # the invalid number is not retried
        for _ in range(80):
            j = c.get(f"/api/jobs/{jid}").get_json()
            if j["status"] not in ("queued", "running"):
                break
            time.sleep(0.1)
        self.assertEqual((j["status"], j["sent"], j["failed"]), ("done", 2, 1))
        self.assertEqual(c.post(f"/api/jobs/{jid}/retry").status_code, 400)  # nothing left to retry
        self.assertEqual(c.post("/api/jobs/99999/retry").status_code, 404)


class AttachmentLimitTests(unittest.TestCase):
    def test_too_big_file_refused(self):
        from io import BytesIO
        c = _client()
        c.post("/login", data={"password": "pw"})
        with mock.patch.object(webapp, "MAX_ATTACHMENT_MB", 0):
            r = c.post("/api/attachments", data={"files": (BytesIO(b"x" * 10), "a.pdf")},
                       content_type="multipart/form-data")
        self.assertEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main()

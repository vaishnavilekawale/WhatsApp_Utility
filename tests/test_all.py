"""Offline tests: python -m unittest discover tests -v   (no WhatsApp / internet needed)"""
import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO

_TMP = tempfile.mkdtemp()
os.environ["WA_DATA_DIR"] = os.path.join(_TMP, "data")
os.environ["WA_CONFIG"] = os.path.join(_TMP, "config.yaml")

from openpyxl import Workbook, load_workbook  # noqa: E402

from wa_sender import config  # noqa: E402
from wa_sender.excel_io import normalize_mobile, read_rows  # noqa: E402
from wa_sender.models import Record  # noqa: E402


def make_xlsx(path, rows, header=("SerialNo", "MobileNumber", "TextToRespond", "FilePathToUpload")):
    wb = Workbook(); ws = wb.active; ws.append(list(header))
    for r in rows:
        ws.append(list(r))
    wb.save(path)
    return path


class ExcelTests(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize_mobile(9876543210.0), "919876543210")
        self.assertEqual(normalize_mobile("+91 98765-43210"), "919876543210")
        self.assertEqual(normalize_mobile("09876543210"), "919876543210")
        self.assertEqual(normalize_mobile("0044 7911 123456"), "447911123456")

    def test_rows_and_validation(self):
        d = tempfile.mkdtemp()
        f = os.path.join(d, "a.pdf")
        with open(f, "w") as fh:
            fh.write("x")
        x = make_xlsx(os.path.join(d, "in.xlsx"), [
            (1, 9876543210, "hello", None), (2, "123", "bad number", None),
            (3, "9876543211", None, None), (4, "9876543212", "cap", f),
            (5, "9876543213", "cap", os.path.join(d, "missing.pdf")), (None, None, None, None)])
        rows = read_rows(x)
        self.assertEqual(len(rows), 5)
        self.assertEqual([r.valid for r in rows], [True, False, False, True, False])
        self.assertIn("Invalid mobile", rows[1].error)
        self.assertIn("File not found", rows[4].error)

    def test_alias_headers_and_missing_column(self):
        d = tempfile.mkdtemp()
        x = make_xlsx(os.path.join(d, "i.xlsx"), [(1, "9876543210", "hi")], header=("Sr No", "Mobile", "Message"))
        self.assertTrue(read_rows(x)[0].valid)
        y = make_xlsx(os.path.join(d, "j.xlsx"), [(1, "x")], header=("a", "b"))
        with self.assertRaises(ValueError):
            read_rows(y)


class _FakeMeta(BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        self._send(200, {"verified_name": "Test Co", "display_phone_number": "+91 99999 00000"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); body = self.rfile.read(n)
        _FakeMeta.calls.append((self.path, self.headers.get("Authorization"), body[:200]))
        if self.path.endswith("/media"):
            return self._send(200, {"id": "MEDIA1"})
        if b"919000000000" in body:
            return self._send(400, {"error": {"message": "Recipient not allowed", "code": 131030}})
        self._send(200, {"messages": [{"id": "wamid.TEST"}]})


class CloudTests(unittest.TestCase):
    def test_cloud_against_fake_server(self):
        srv = HTTPServer(("127.0.0.1", 0), _FakeMeta)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        from wa_sender.providers.cloud_api import CloudApiSender
        cfg = config.load_config()
        cfg["cloud_api"].update(access_token="TOK", phone_number_id="123",
                                base_url=f"http://127.0.0.1:{srv.server_port}")
        s = CloudApiSender(cfg)
        ok, msg = s.check()
        self.assertTrue(ok, msg); self.assertIn("Test Co", msg)
        f = os.path.join(tempfile.mkdtemp(), "inv.pdf"); open(f, "wb").write(b"%PDF-1.4")
        with s:
            self.assertTrue(s.send(Record("1", "919876543210", "hello")).success)
            r = s.send(Record("2", "919876543210", "see file", f))
            self.assertTrue(r.success, r.message)
            bad = s.send(Record("3", "919000000000", "x"))
            self.assertFalse(bad.success); self.assertIn("Recipient not allowed", bad.message)
        self.assertTrue(any(c[0].endswith("/media") for c in _FakeMeta.calls))
        self.assertTrue(all(c[1] == "Bearer TOK" for c in _FakeMeta.calls))
        srv.shutdown()

    def test_cloud_unconfigured(self):
        from wa_sender.providers.cloud_api import CloudApiSender
        ok, msg = CloudApiSender(config.load_config()).check()
        self.assertFalse(ok)


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from wa_sender.web import create_app
        cls.client = create_app().test_client()

    def _wait(self, job_id):
        for _ in range(100):
            j = self.client.get(f"/api/jobs/{job_id}").get_json()
            if j["status"] not in ("queued", "running"):
                return j
            time.sleep(0.1)
        self.fail("job did not finish")

    def test_full_flow(self):
        base = self.client.get("/api/stats").get_json()
        d = tempfile.mkdtemp()
        x = make_xlsx(os.path.join(d, "c.xlsx"), [(1, "9876543210", "hello", None), (2, "9876543211", "please FAIL", None),
                                                  (3, "12", "bad", None)])
        r = self.client.post("/api/preview", data={"file": (open(x, "rb"), "c.xlsx")},
                             content_type="multipart/form-data")
        pv = r.get_json(); self.assertEqual((pv["total"], pv["valid"], pv["invalid"]), (3, 2, 1))
        r = self.client.post("/api/jobs", json={"mode": "dry", "upload_id": pv["upload_id"], "file_name": "c.xlsx"})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        j = self._wait(r.get_json()["job_id"])
        self.assertEqual((j["status"], j["sent"], j["failed"], j["total"]), ("done", 1, 2, 3))
        rep = self.client.get(f"/api/jobs/{j['id']}/report")
        ws = load_workbook(BytesIO(rep.data)).active
        self.assertEqual([c.value for c in ws["C"]][1:], ["SENT", "FAILED", "FAILED"])
        st = self.client.get("/api/stats").get_json()
        self.assertEqual((st["sent"] - base["sent"], st["failed"] - base["failed"]), (1, 2))
        self.assertEqual(self.client.delete(f"/api/jobs/{j['id']}").status_code, 200)

    def test_cloud_without_credentials_fails_cleanly(self):
        d = tempfile.mkdtemp()
        x = make_xlsx(os.path.join(d, "c.xlsx"), [(1, "9876543210", "hello", None)])
        pv = self.client.post("/api/preview", data={"file": (open(x, "rb"), "c.xlsx")},
                              content_type="multipart/form-data").get_json()
        jid = self.client.post("/api/jobs", json={"mode": "cloud", "upload_id": pv["upload_id"]}).get_json()["job_id"]
        j = self._wait(jid)
        self.assertEqual(j["status"], "failed"); self.assertIn("not configured", j["error"])

    def test_settings_roundtrip_and_token_mask(self):
        r = self.client.put("/api/settings", json={"cloud_api": {"access_token": "SECRET", "phone_number_id": "55"},
                                                   "personal": {"min_delay_sec": 3, "max_delay_sec": 6}})
        self.assertEqual(r.status_code, 200)
        s = self.client.get("/api/settings").get_json()
        self.assertEqual(s["cloud_api"]["access_token"], "********")
        self.client.put("/api/settings", json=s)           # saving the masked form keeps the token
        self.assertEqual(config.load_config()["cloud_api"]["access_token"], "SECRET")
        bad = self.client.put("/api/settings", json={"personal": {"min_delay_sec": 9, "max_delay_sec": 1}})
        self.assertEqual(bad.status_code, 400)

    def test_pages_and_template(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/api/status").status_code, 200)
        self.assertEqual(self.client.get("/api/template").status_code, 200)
        self.assertEqual(self.client.post("/api/preview", data={}).status_code, 400)


if __name__ == "__main__":
    unittest.main()

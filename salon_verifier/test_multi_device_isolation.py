"""Two devices/browsers must never share spreadsheets, SQLite state, scans, or exports."""
from contextlib import ExitStack, closing
import csv
import http.cookiejar
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from salon_verifier import app, mailbox_personal as personal, radar_core as core, radar_providers as providers, workspaces
from salon_verifier.test_radar import reacher


class MultiDeviceIsolationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        # Simulate hosted VERIFIER_DATA_DIR where DATA_ROOT == STATE_ROOT.
        self.stack.enter_context(patch.dict(os.environ, {"VERIFIER_DATA_DIR": str(self.root), "REACHER_URL": ""}))
        self.stack.enter_context(patch.object(app, "DATA_ROOT", self.root))
        self.stack.enter_context(patch.object(app, "STATE_ROOT", self.root))
        self.stack.enter_context(patch.object(app, "UPLOADS", self.root / "uploads"))
        self.stack.enter_context(patch.object(app, "SELECTION", self.root / "selection.json"))
        self.stack.enter_context(patch.object(app, "DB", self.root / "verifier.sqlite3"))
        self.stack.enter_context(patch.object(app, "REFERENCE", self.root / "reference.csv"))
        self.stack.enter_context(patch.object(app, "PUBLIC_FINDINGS", self.root / "public_findings.json"))
        self.stack.enter_context(patch.object(app, "SOURCE", self.root / "No spreadsheet selected.csv"))
        self.stack.enter_context(patch.object(app, "SETTINGS", {}))
        self.stack.enter_context(patch.object(app, "FIELDS", []))
        self.stack.enter_context(patch.object(app, "TABLE_CACHE", None))
        self.stack.enter_context(patch.object(app, "WORKSPACE_MANAGER", workspaces.WorkspaceManager(app)))
        self.stack.enter_context(patch.object(app.Handler, "log_message", lambda *args: None))
        self.stack.enter_context(patch.object(app, "public_url", return_value=True))
        app.set_job(state="idle", error="", done=0, total=0, phase="")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.device_a = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.device_b = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def get_json(self, opener, path, headers=None):
        req = urllib.request.Request(self.url + path, headers={"X-Verifier-UI": "1", **(headers or {})})
        with opener.open(req, timeout=5) as resp:
            return json.load(resp)

    def post_json(self, opener, path, payload, headers=None):
        req = urllib.request.Request(
            self.url + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Verifier-UI": "1", **(headers or {})},
        )
        with opener.open(req, timeout=5) as resp:
            return json.load(resp)

    def upload(self, opener, filename, content: bytes):
        req = urllib.request.Request(
            self.url + "/api/upload",
            data=content,
            headers={"Content-Type": "application/octet-stream", "X-Filename": filename, "X-Verifier-UI": "1"},
        )
        with opener.open(req, timeout=5) as resp:
            return json.load(resp)

    def wait_idle(self, opener, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            summary = self.get_json(opener, "/api/summary")
            if summary["job"]["state"] != "running":
                return summary
            time.sleep(0.05)
        self.fail("Verification job did not finish in time")

    def wait_radar(self, opener, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            report = self.get_json(opener, "/api/radar")
            if report["state"] != "running":
                return report
            time.sleep(0.05)
        self.fail("Radar scan did not finish in time")

    def test_two_devices_have_completely_isolated_files_db_scans_and_exports(self):
        # Legacy files in root or root/uploads from older single-tenant runs must not leak.
        (self.root / "legacy_reference.csv").write_text("Company Name,City\nOld,NY\n", encoding="utf-8")
        (self.root / "uploads").mkdir(exist_ok=True)
        (self.root / "uploads" / "previous_user.csv").write_text("Company Name\nOld Salon\n", encoding="utf-8")

        # Device A opens the site and gets a session cookie.
        with self.device_a.open(self.url + "/verification", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.headers.get("Cache-Control"), "no-store")
            set_cookie_a = resp.headers.get("Set-Cookie", "")
            self.assertIn("verifier_session=", set_cookie_a)
            self.assertIn("HttpOnly", set_cookie_a)

        # Device A uploads a spreadsheet, deletes a column, uploads a reference CSV, and runs verification + radar.
        csv_a = (
            "Company Name,Company Email,Company Phone,Company Website,ZIP Code,City,State,Country,Internal Note\n"
            "Alpha Salon,alpha@alpha.example,+12125550101,https://alpha.example,10001,New York,NY,USA,note-a\n"
        ).encode("utf-8")
        uploaded_a = self.upload(self.device_a, "alpha.csv", csv_a)
        self.assertEqual(uploaded_a["rows"], 1)
        self.post_json(self.device_a, "/api/columns", {"action": "delete", "column": "Internal Note"})

        ref_a = "Company Name,City,State,Company Email\nAlpha Salon,New York,NY,alpha@alpha.example\n".encode("utf-8")
        req_ref = urllib.request.Request(
            self.url + "/api/reference",
            data=ref_a,
            headers={"Content-Type": "text/csv", "X-Verifier-UI": "1"},
        )
        with self.device_a.open(req_ref, timeout=5) as resp:
            self.assertEqual(json.load(resp)["loaded"], 1)

        site_a = {
            "pages": [{"url": "https://alpha.example", "text": "Alpha Salon New York 10001 +12125550101 alpha@alpha.example"}],
            "links": [{"url": "https://alpha.glossgenius.com/book", "label": "Book now", "page": "https://alpha.example"}],
            "contact_links": [],
            "structured": [],
            "error": "",
        }
        with patch.object(app, "fetch_website", return_value=site_a):
            self.post_json(self.device_a, "/api/run", {"online": True, "radar": False})
            summary_a = self.wait_idle(self.device_a)
            self.assertEqual(summary_a["job"]["state"], "complete")
            self.assertEqual(summary_a["reviewed"], 1)
            self.assertTrue(summary_a["reference_loaded"])

            self.post_json(self.device_a, "/api/radar/settings", {**core.DEFAULT_SETTINGS, "browser": False, "search": False, "email": False})
            self.post_json(self.device_a, "/api/radar/run", {})
            radar_a = self.wait_radar(self.device_a)
            self.assertEqual(radar_a["state"], "complete")
            self.assertEqual(radar_a["rows"][0]["company"], "Alpha Salon")

        # Now Device B opens the web app! It must see ZERO of Device A's data.
        with self.device_b.open(self.url + "/", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            set_cookie_b = resp.headers.get("Set-Cookie", "")
            self.assertIn("verifier_session=", set_cookie_b)
            self.assertNotEqual(set_cookie_a.split(";", 1)[0], set_cookie_b.split(";", 1)[0])

        files_b = self.get_json(self.device_b, "/api/files")
        self.assertEqual(files_b["files"], [])
        self.assertEqual(files_b["selected"], "")

        summary_b = self.get_json(self.device_b, "/api/summary")
        self.assertEqual(summary_b["rows"], 0)
        self.assertEqual(summary_b["reviewed"], 0)
        self.assertEqual(summary_b["counts"], {})
        self.assertFalse(summary_b["reference_loaded"])
        self.assertEqual(summary_b["job"]["state"], "idle")
        self.assertEqual(summary_b["quality"]["state"], "empty")
        self.assertFalse(summary_b["data_ready"])

        rows_b = self.get_json(self.device_b, "/api/rows")
        self.assertEqual(rows_b["total"], 0)
        self.assertEqual(rows_b["rows"], [])

        radar_b = self.get_json(self.device_b, "/api/radar")
        self.assertEqual(radar_b["state"], "needs_checks")
        self.assertEqual(radar_b["rows"], [])

        for export_path in ("/api/export", "/api/export-updated", "/api/radar/export"):
            with self.assertRaises(urllib.error.HTTPError) as err:
                self.device_b.open(urllib.request.Request(self.url + export_path, headers={"X-Verifier-UI": "1"}), timeout=5)
            self.assertEqual(err.exception.code, 409)

        # Device B uploads its own spreadsheet and runs its own verification.
        csv_b = (
            "Company Name,Company Email,Company Phone,Company Website,ZIP Code,City,State,Country\n"
            "Beta Barber,beta@beta.example,+13125550202,https://beta.example,60601,Chicago,IL,USA\n"
            "Gamma Studio,gamma@gamma.example,+13125550203,https://gamma.example,60602,Chicago,IL,USA\n"
        ).encode("utf-8")
        uploaded_b = self.upload(self.device_b, "beta.csv", csv_b)
        self.assertEqual(uploaded_b["rows"], 2)

        self.post_json(self.device_b, "/api/run", {"online": False, "radar": False})
        summary_b2 = self.wait_idle(self.device_b)
        self.assertEqual(summary_b2["rows"], 2)
        self.assertEqual(summary_b2["reviewed"], 2)

        # Verify Device A still only sees Alpha Salon (1 row) and Device B only sees Beta/Gamma (2 rows).
        rows_a_after = self.get_json(self.device_a, "/api/rows")
        rows_b_after = self.get_json(self.device_b, "/api/rows")
        self.assertEqual([r["company"] for r in rows_a_after["rows"]], ["Alpha Salon"])
        self.assertEqual([r["company"] for r in rows_b_after["rows"]], ["Beta Barber", "Gamma Studio"])

        with self.device_a.open(self.url + "/api/export-updated", timeout=5) as resp:
            exported_a = resp.read().decode("utf-8-sig")
            self.assertIn("Alpha Salon", exported_a)
            self.assertNotIn("Beta Barber", exported_a)
            self.assertNotIn("Internal Note", exported_a)

        with self.device_b.open(self.url + "/api/export-updated", timeout=5) as resp:
            exported_b = resp.read().decode("utf-8-sig")
            self.assertIn("Beta Barber", exported_b)
            self.assertNotIn("Alpha Salon", exported_b)

    def test_mailbox_helper_routes_to_owning_browser_workspace_only(self):
        with self.device_a.open(self.url + "/radar", timeout=5):
            pass
        with self.device_b.open(self.url + "/radar", timeout=5):
            pass
        csv_a = "Company Name,Company Email,Company Phone,Company Website,ZIP Code,City,State,Country\nAlpha Salon,alpha@alpha.example,+12125550101,https://alpha.example,10001,New York,NY,USA\n".encode()
        csv_b = "Company Name,Company Email,Company Phone,Company Website,ZIP Code,City,State,Country\nBeta Salon,beta@beta.example,+12125550102,https://beta.example,10002,New York,NY,USA\n".encode()
        self.upload(self.device_a, "a.csv", csv_a)
        self.upload(self.device_b, "b.csv", csv_b)

        with patch.object(providers, "check_email", side_effect=lambda email, allow: {"email": email, "status": "basic_pass", "campaign_ok": False}):
            for opener in (self.device_a, self.device_b):
                self.post_json(opener, "/api/run", {"online": False, "radar": False})
                self.wait_idle(opener)
                self.post_json(opener, "/api/radar/settings", {**core.DEFAULT_SETTINGS, "browser": False, "search": False, "email": True})
                self.post_json(opener, "/api/radar/run", {})
                self.wait_radar(opener)

        # Initialize mailbox cookies and pair Device A's helper.
        self.get_json(self.device_a, personal.PREFIX + "status")
        self.get_json(self.device_b, personal.PREFIX + "status")
        code_a = self.post_json(self.device_a, personal.PREFIX + "pair", {}, headers={"X-Mailbox-UI": "1"})["code"]
        claim_req = urllib.request.Request(
            self.url + personal.PREFIX + "claim",
            data=json.dumps({"code": code_a, "name": "Alice PC"}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(claim_req, timeout=5) as resp:
            cred_a = json.load(resp)["credential"]

        self.post_json(self.device_a, personal.PREFIX + "start", {}, headers={"X-Mailbox-UI": "1"})
        work_req = urllib.request.Request(
            self.url + personal.PREFIX + "device/work",
            data=b"{}",
            headers={"Content-Type": "application/json", "X-Mailbox-Agent-Secret": cred_a},
        )
        with urllib.request.urlopen(work_req, timeout=5) as resp:
            job = json.load(resp)["job"]
        self.assertEqual(job["email"], "alpha@alpha.example")

        submit_req = urllib.request.Request(
            self.url + personal.PREFIX + "device/result",
            data=json.dumps({**job, "reacher": reacher(job["email"])}).encode(),
            headers={"Content-Type": "application/json", "X-Mailbox-Agent-Secret": cred_a},
        )
        with urllib.request.urlopen(submit_req, timeout=5) as resp:
            self.assertEqual(json.load(resp)["status"], "safe")

        radar_a = self.get_json(self.device_a, "/api/radar")
        radar_b = self.get_json(self.device_b, "/api/radar")
        self.assertEqual(radar_a["rows"][0]["contacts"]["companyemail"]["state"], "safe")
        self.assertEqual(radar_b["rows"][0]["contacts"]["companyemail"]["state"], "basic_pass")
        self.assertEqual(radar_b["mailbox_helper"]["configured"], False)

    def test_restart_preserves_session_and_invalid_cookie_gets_fresh_workspace(self):
        with self.device_a.open(self.url + "/", timeout=5):
            pass
        self.upload(self.device_a, "alpha.csv", b"Company Name,Company Email\nAlpha,a@example.com\n")
        self.post_json(self.device_a, "/api/run", {"online": False, "radar": False})
        self.wait_idle(self.device_a)

        # Simulate server restart by replacing in-memory WORKSPACE_MANAGER with a fresh instance.
        with patch.object(app, "WORKSPACE_MANAGER", workspaces.WorkspaceManager(app)):
            summary_a = self.get_json(self.device_a, "/api/summary")
            self.assertEqual(summary_a["source_name"], "alpha.csv")
            self.assertEqual(summary_a["reviewed"], 1)

            # A client sending a forged/stale cookie receives a brand-new clean session.
            bad_client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
            req = urllib.request.Request(
                self.url + "/api/summary",
                headers={"Cookie": f"{workspaces.COOKIE_NAME}={'0' * 64}", "X-Verifier-UI": "1"},
            )
            with bad_client.open(req, timeout=5) as resp:
                self.assertIn(f"{workspaces.COOKIE_NAME}=", resp.headers.get("Set-Cookie", ""))
                summary_bad = json.load(resp)
            self.assertEqual(summary_bad["rows"], 0)
            self.assertEqual(summary_bad["reviewed"], 0)


if __name__ == "__main__":
    unittest.main()

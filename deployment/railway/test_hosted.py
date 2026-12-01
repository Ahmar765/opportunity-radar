"""Exercise the hosted verifier's authentication and restart persistence."""
import base64
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

STAGE = Path(__file__).resolve().parent / "stage" / "verifier"


class HostedVerifierTest(unittest.TestCase):
    def test_explicit_public_mode_has_no_login_challenge(self):
        with tempfile.TemporaryDirectory() as directory:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            root = f"http://127.0.0.1:{port}"
            env = dict(os.environ, PORT=str(port), VERIFIER_HOST="127.0.0.1",
                       VERIFIER_DATA_DIR=directory, VERIFIER_PUBLIC_ACCESS="true", VERIFIER_WEB_PASSWORD="")
            proc = subprocess.Popen([sys.executable, str(STAGE / "verifier_server.py")],
                                    env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                for attempt in range(60):
                    try:
                        with urllib.request.urlopen(root + "/health", timeout=1):
                            break
                    except (OSError, urllib.error.URLError):
                        if proc.poll() is not None:
                            self.fail("Public server exited during startup")
                        time.sleep(0.1)
                for path in ("/sources", "/verification", "/quality", "/radar", "/settings", "/settings.js", "/api/settings/search", "/api/files", "/api/summary", "/api/radar"):
                    with urllib.request.urlopen(root + path, timeout=5) as response:
                        self.assertEqual(response.status, 200)
                        self.assertNotIn("WWW-Authenticate", response.headers)
                req = urllib.request.Request(root + "/api/upload", data=b"Company Name,Company Email\nPublic Example,info@example.com\n",
                    headers={"X-Filename": "public-qa.csv", "Content-Type": "application/octet-stream"})
                with urllib.request.urlopen(req, timeout=5) as response:
                    self.assertEqual(json.load(response)["rows"], 1)
                with urllib.request.urlopen(root + "/api/summary", timeout=5) as response:
                    self.assertEqual(json.load(response)["rows"], 1)
            finally:
                proc.terminate()
                proc.wait(timeout=5)

    def test_login_upload_export_and_persistent_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            root = f"http://127.0.0.1:{port}"
            auth = "Basic " + base64.b64encode(b"admin:qa-password").decode()
            env = dict(os.environ, PORT=str(port), VERIFIER_HOST="127.0.0.1",
                       VERIFIER_DATA_DIR=directory, VERIFIER_WEB_PASSWORD="qa-password",
                       VERIFIER_PUBLIC_ACCESS="false",
                       MAILBOX_AGENT_SECRET="h" * 48,
                       PYTHONDONTWRITEBYTECODE="1")

            def start():
                proc = subprocess.Popen([sys.executable, str(STAGE / "verifier_server.py")],
                                        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                for _ in range(60):
                    try:
                        with urllib.request.urlopen(root + "/health", timeout=1) as response:
                            if response.status == 200:
                                return proc
                    except (OSError, urllib.error.URLError):
                        time.sleep(0.1)
                    if proc.poll() is not None:
                        raise AssertionError("Hosted verifier exited during startup")
                proc.terminate()
                proc.wait(timeout=5)
                raise AssertionError("Hosted verifier did not become healthy")

            def request(path, data=None, headers=None):
                supplied = {"Authorization": auth, **(headers or {})}
                return urllib.request.urlopen(urllib.request.Request(root + path, data=data, headers=supplied), timeout=5)

            proc = start()
            try:
                worker_headers = {"X-Mailbox-Agent-Secret": "h" * 48, "Content-Type": "application/json"}
                req = urllib.request.Request(root + "/api/radar/mailbox/work", data=b"{}", headers=worker_headers)
                with urllib.request.urlopen(req, timeout=5) as response:
                    self.assertIsNone(json.load(response)["job"])
                for path, data in (("/api/files", None), ("/api/radar/mailbox/work", b"{}")):
                    headers = worker_headers if path == "/api/files" else {}
                    with self.assertRaises(urllib.error.HTTPError) as error:
                        urllib.request.urlopen(urllib.request.Request(root + path, data=data, headers=headers), timeout=5)
                    self.assertEqual(error.exception.code, 401)
                for path, data in (("/api/files", None), ("/api/upload", b"private,data"), ("/api/radar", None),
                                   ("/api/radar/export", None), ("/api/radar/evidence?file=bad", None),
                                   ("/api/radar/run", b"{}")):
                    with self.assertRaises(urllib.error.HTTPError) as caught:
                        urllib.request.urlopen(urllib.request.Request(root + path, data=data), timeout=5)
                    self.assertEqual(caught.exception.code, 401)
                with request("/") as response:
                    self.assertIn(b"Spreadsheet Verifier", response.read())
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
                with request("/api/radar/mailbox/status") as response:
                    self.assertTrue(json.load(response)["personal"])
                    cookie = response.headers["Set-Cookie"].split(";", 1)[0]
                    self.assertIn("HttpOnly", response.headers["Set-Cookie"])
                    self.assertIn("SameSite=Strict", response.headers["Set-Cookie"])
                with request("/api/radar/mailbox/pair", b"{}", {"Cookie": cookie, "X-Mailbox-UI": "1"}) as response:
                    code = json.load(response)["code"]
                claim = urllib.request.Request(root + "/api/radar/mailbox/claim", data=json.dumps({"code": code}).encode(), headers={"Content-Type":"application/json"})
                with urllib.request.urlopen(claim, timeout=5) as response:
                    credential = json.load(response)["credential"]
                work = urllib.request.Request(root + "/api/radar/mailbox/device/work", data=b"{}", headers={"X-Mailbox-Agent-Secret":credential})
                with urllib.request.urlopen(work, timeout=5) as response:
                    self.assertIsNone(json.load(response)["job"])
                with request("/api/upload", b"Company Name,Company Email\nExample,hello@example.com\n",
                             {"X-Filename": "qa.csv", "Content-Type": "application/octet-stream"}) as response:
                    self.assertEqual(json.load(response)["rows"], 1)
                with request("/api/summary") as response:
                    baseline = json.load(response)["quality"]
                self.assertEqual(baseline["state"], "not_run")
                self.assertEqual(baseline["before"]["score"], 80)
                self.assertIsNone(baseline["after"])
                with request("/api/run", b'{"online":false}', {"Content-Type": "application/json"}) as response:
                    self.assertEqual(response.status, 200)
                for _ in range(50):
                    with request("/api/summary") as response:
                        summary = json.load(response)
                    if summary["job"]["state"] != "running":
                        break
                    time.sleep(0.1)
                self.assertEqual(summary["job"]["state"], "complete")
                self.assertEqual(summary["quality"]["state"], "complete")
                self.assertEqual(summary["quality"]["gain"], 0)
                self.assertEqual(summary["quality"]["changes"]["filled_fields"], 0)
                with request("/api/export-updated") as response:
                    self.assertIn(b"hello@example.com", response.read())
                with request("/api/radar/settings", b'{"browser":false,"search":false,"email":false}', {"Content-Type": "application/json"}) as response:
                    self.assertEqual(response.status, 200)
                with request("/api/radar/run", b'{}', {"Content-Type": "application/json"}) as response:
                    self.assertEqual(response.status, 200)
                for _ in range(50):
                    with request("/api/radar") as response:
                        radar = json.load(response)
                    if radar["state"] != "running":
                        break
                    time.sleep(.1)
                self.assertEqual(radar["state"], "complete")
                self.assertEqual(radar["rows"][0]["score"], 0)
                self.assertFalse(radar["rows"][0]["campaign_ready"])
                with request("/api/columns", b'{"action":"delete","column":"Company Email"}', {"Content-Type": "application/json"}) as response:
                    self.assertEqual(json.load(response)["deleted_columns"], ["Company Email"])
                proc.terminate()
                proc.wait(timeout=5)
                proc = start()
                with request("/api/summary") as response:
                    summary = json.load(response)
                self.assertEqual(summary["fields"], 1)
                self.assertEqual(summary["deleted_columns"], ["Company Email"])
                self.assertEqual(summary["quality"]["state"], "stale")
                self.assertIsNone(summary["quality"]["after"])
                self.assertEqual(summary["quality"]["before"]["scored_columns"], 1)
                with request("/api/columns", b'{"action":"restore","column":"Company Email"}', {"Content-Type": "application/json"}) as response:
                    self.assertEqual(json.load(response)["deleted_columns"], [])
                with request("/api/summary") as response:
                    summary = json.load(response)
                self.assertEqual(summary["rows"], 1)
                self.assertEqual(summary["reviewed"], 1)
                self.assertEqual(summary["quality"]["state"], "complete")
                with request("/api/radar") as response:
                    radar = json.load(response)
                self.assertEqual(radar["state"], "complete")
                self.assertEqual(radar["rows"][0]["score"], 0)
                with request("/api/radar/export") as response:
                    self.assertIn(b"radar_score", response.read())
                with request("/api/export-updated") as response:
                    self.assertIn(b"hello@example.com", response.read())
            finally:
                proc.terminate()
                proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()

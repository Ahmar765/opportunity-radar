"""Separate browsers and computers cannot see or overwrite one another's mailbox results."""
import http.cookiejar
import json
import time
import urllib.error
import urllib.request
from contextlib import closing
from unittest.mock import patch

from salon_verifier import app, mailbox_personal as personal, radar_service as service
from salon_verifier.test_mailbox_bridge import MailboxBridgeTests
from salon_verifier.test_radar import reacher


class PersonalMailboxTests(MailboxBridgeTests):
    def setUp(self):
        super().setUp()
        self.email_mock.side_effect = lambda email, allow: {"email": email, "status": "basic_pass", "campaign_ok": False}
        self.scan()
        self.a = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.b = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.call(self.a, "status")
        self.call(self.b, "status")

    def call(self, client, route, payload=None, credential="", ui=True, headers=None):
        supplied = {"Content-Type": "application/json", **(headers or {})}
        if credential:
            supplied["X-Mailbox-Agent-Secret"] = credential
        if ui:
            supplied["X-Mailbox-UI"] = "1"
        request = urllib.request.Request(self.url + personal.PREFIX + route,
            data=json.dumps(payload).encode() if payload is not None else None, headers=supplied)
        opener = getattr(client, "open", urllib.request.urlopen)
        with opener(request, timeout=5) as response:
            return json.load(response)

    def pair(self, client, name):
        code = self.call(client, "pair", {})["code"]
        return self.call(urllib.request, "claim", {"code": code, "name": name})["credential"]

    def device(self, credential, route, payload=None):
        return self.call(urllib.request, "device/" + route, payload or {}, credential=credential)

    def radar(self, client, suffix=""):
        with client.open(self.url + "/api/radar" + suffix) as response:
            return json.load(response)

    def test_two_helpers_are_independent_and_results_only_affect_their_browser_and_export(self):
        a, b = self.pair(self.a, "Alice PC"), self.pair(self.b, "Bob PC")
        self.assertNotEqual(a, b)
        self.assertIsNone(self.device(a, "work")["job"])
        self.call(self.a, "start", {})
        job = self.device(a, "work")["job"]
        self.assertIsNone(self.device(b, "work")["job"])
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.device(b, "result", {**job, "reacher": reacher(job["email"])})
        self.assertEqual(error.exception.code, 400)
        self.device(a, "result", {**job, "reacher": reacher(job["email"])})
        alice, bob = self.radar(self.a), self.radar(self.b)
        self.assertEqual(alice["summary"]["campaign_ready"], 2)
        self.assertEqual(bob["summary"]["campaign_ready"], 0)
        self.assertEqual(service.report(app)["summary"]["campaign_ready"], 0)
        with self.a.open(self.url + "/api/radar/export?ready=1") as response:
            self.assertIn(b"SMTP-supported", response.read())
        with self.b.open(self.url + "/api/radar/export?ready=1") as response:
            self.assertNotIn(b"lead@studio.example", response.read())
        self.assertNotIn("credential", json.dumps(alice["mailbox_helper"]))
        self.assertEqual(bob["mailbox_helper"]["device_name"], "Bob PC")

    def test_code_is_one_time_and_expired_code_cannot_be_claimed(self):
        code = self.call(self.a, "pair", {})["code"]
        self.call(urllib.request, "claim", {"code": code})
        with self.assertRaises(urllib.error.HTTPError):
            self.call(urllib.request, "claim", {"code": code})
        code = self.call(self.b, "pair", {})["code"]
        with closing(personal.connect(app)) as c, c:
            c.execute("UPDATE mailbox_pairs SET expires=?", (time.time() - 1,))
        with self.assertRaises(urllib.error.HTTPError):
            self.call(urllib.request, "claim", {"code": code})

    def test_repair_and_disconnect_do_not_revoke_other_users(self):
        a, b = self.pair(self.a, "Alice"), self.pair(self.b, "Bob")
        fresh = self.pair(self.a, "Alice new PC")
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.device(a, "work")
        self.assertEqual(error.exception.code, 401)
        self.device(b, "work")
        self.device(fresh, "work")
        self.call(self.a, "disconnect", {})
        with self.assertRaises(urllib.error.HTTPError):
            self.device(fresh, "work")
        self.device(b, "work")

    def test_browser_controls_require_cookie_custom_header_and_same_origin(self):
        for client, ui, headers in ((urllib.request, True, {}), (self.a, False, {}),
                                    (self.a, True, {"Origin": "https://attacker.example"})):
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.call(client, "pair", {}, ui=ui, headers=headers)
            self.assertEqual(error.exception.code, 403)

    def test_pause_and_new_scan_reject_in_flight_results(self):
        credential = self.pair(self.a, "Alice")
        self.call(self.a, "start", {})
        job = self.device(credential, "work")["job"]
        self.call(self.a, "pause", {})
        with self.assertRaises(urllib.error.HTTPError):
            self.device(credential, "result", {**job, "reacher": reacher(job["email"])})
        self.call(self.a, "start", {})
        self.scan()
        with self.assertRaises(urllib.error.HTTPError):
            self.device(credential, "result", {**job, "reacher": reacher(job["email"])})
        self.assertIsNone(self.device(credential, "work")["job"])

    def test_expired_session_revokes_device_access(self):
        credential = self.pair(self.a, "Alice")
        with closing(personal.connect(app)) as c, c:
            c.execute("UPDATE mailbox_sessions SET expires=?", (time.time() - 1,))
        self.call(self.b, "status")  # cleanup also removes expired devices and pending results
        with self.assertRaises(urllib.error.HTTPError):
            self.device(credential, "work")

    def test_catch_all_and_spoofed_safe_results_never_become_campaign_ready(self):
        credential = self.pair(self.a, "Alice")
        self.call(self.a, "start", {})
        job = self.device(credential, "work")["job"]
        raw = reacher(job["email"], "risky")
        raw["smtp"]["is_catch_all"] = True
        self.device(credential, "result", {**job, "reacher": raw, "campaign_ok": True})
        self.assertEqual(self.radar(self.a)["summary"]["campaign_ready"], 0)
        self.assertEqual(self.radar(self.a)["rows"][0]["contacts"]["companyemail"]["state"], "risky")

    def test_download_contains_only_packaged_bytes_and_not_cookie_or_credentials(self):
        with patch.object(app, "ROOT", self.root):
            folder = self.root / "downloads"
            folder.mkdir()
            (folder / "mailbox-helper-windows.zip").write_bytes(b"fake-public-package")
            with self.a.open(self.url + personal.PREFIX + "download") as response:
                self.assertEqual(response.read(), b"fake-public-package")
                self.assertEqual(response.headers["Content-Type"], "application/zip")

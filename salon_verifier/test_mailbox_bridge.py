"""PC mailbox worker security, snapshot isolation and campaign eligibility."""
import json
import time
import urllib.error
import urllib.request
import unittest
from contextlib import closing
from unittest.mock import patch

from salon_verifier import mailbox_bridge as bridge, radar_service as service
from salon_verifier.test_radar import reacher
from salon_verifier import test_radar_api as fixtures


class MailboxBridgeTests(unittest.TestCase):
    setUp = fixtures.RadarAPITests.setUp
    stop_server = fixtures.RadarAPITests.stop_server
    request = fixtures.RadarAPITests.request
    scan = fixtures.RadarAPITests.scan


def agent_request(self, suffix, payload=None, secret="a" * 48):
    request = urllib.request.Request(self.url + bridge.PREFIX + suffix,
        data=json.dumps(payload or {}).encode(), headers={"Content-Type": "application/json", "X-Mailbox-Agent-Secret": secret})
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.load(response)


def prepare(self):
    self.stack.enter_context(patch.dict("os.environ", {"MAILBOX_AGENT_SECRET": "a" * 48}))
    self.email_mock.side_effect = lambda email, allow: {"email": email, "status": "basic_pass", "campaign_ok": False}
    self.scan()


class PCMailboxTests(MailboxBridgeTests):
    def test_authenticated_unique_job_updates_both_rows_and_export(self):
        prepare(self)
        self.assertEqual(service.report(fixtures.app)["summary"]["campaign_ready"], 0)
        with self.assertRaises(urllib.error.HTTPError) as error:
            agent_request(self, "work", secret="bad")
        self.assertEqual(error.exception.code, 401)
        job = agent_request(self, "work")["job"]
        self.assertIsNone(agent_request(self, "work")["job"])
        result = agent_request(self, "result", {**job, "reacher": reacher(job["email"])})
        self.assertEqual(result["status"], "safe")
        report = service.report(fixtures.app)
        self.assertEqual(report["summary"]["campaign_ready"], 2)
        self.assertEqual(report["mailbox_helper"]["checked"], 1)
        self.assertTrue(report["mailbox_helper"]["online"])
        self.assertIn(b"SMTP-supported", self.request("/api/radar/export"))
        self.assertIsNone(agent_request(self, "work")["job"])
        self.assertTrue(agent_request(self, "result", {**job, "reacher": reacher(job["email"])})["duplicate"])

    def test_wrong_email_token_and_missing_delivery_evidence_do_not_pass(self):
        prepare(self)
        job = agent_request(self, "work")["job"]
        for payload in ({**job, "reacher": reacher("other@studio.example")},
                        {**job, "token": "bad", "reacher": reacher(job["email"])}):
            with self.assertRaises(urllib.error.HTTPError) as error:
                agent_request(self, "result", payload)
            self.assertEqual(error.exception.code, 400)
        result = agent_request(self, "result", {**job, "campaign_ok": True,
            "reacher": {"input": job["email"], "is_reachable": "safe"}})
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(service.report(fixtures.app)["summary"]["campaign_ready"], 0)

    def test_catch_all_stays_risky_and_source_conflict_still_blocks(self):
        prepare(self)
        job = agent_request(self, "work")["job"]
        raw = reacher(job["email"], "risky")
        raw["smtp"]["is_catch_all"] = True
        agent_request(self, "result", {**job, "reacher": raw})
        self.assertEqual(service.report(fixtures.app)["summary"]["campaign_ready"], 0)
        self.scan()
        job = agent_request(self, "work")["job"]
        with closing(fixtures.app.connect()) as c, c:
            c.execute("UPDATE checks SET status='reference_conflict' WHERE field='Company Email'")
        agent_request(self, "result", {**job, "reacher": reacher(job["email"])})
        report = service.report(fixtures.app)
        self.assertEqual(report["rows"][0]["contacts"]["companyemail"]["state"], "safe")
        self.assertEqual(report["summary"]["campaign_ready"], 0)

    def test_new_scan_rejects_previous_job_even_with_identical_completion_time(self):
        prepare(self)
        job = agent_request(self, "work")["job"]
        self.scan()
        with self.assertRaises(urllib.error.HTTPError) as error:
            agent_request(self, "result", {**job, "reacher": reacher(job["email"])})
        self.assertEqual(error.exception.code, 400)
        self.assertNotEqual(agent_request(self, "work")["job"]["snapshot"], job["snapshot"])

    def test_disabled_email_and_running_scan_offer_no_jobs(self):
        prepare(self)
        fixtures.app.set_job(state="running")
        self.assertIsNone(agent_request(self, "work")["job"])
        fixtures.app.set_job(state="complete")
        self.request("/api/radar/settings", {**service.report(fixtures.app)["settings"], "email": False})
        self.scan()
        self.assertIsNone(agent_request(self, "work")["job"])

    def test_expired_lease_reassigned_and_old_token_rejected(self):
        prepare(self)
        old = agent_request(self, "work")["job"]
        with closing(bridge.connect(fixtures.app)) as c, c:
            c.execute("UPDATE mailbox_jobs SET lease_until=?", (time.time() - 1,))
        fresh = agent_request(self, "work")["job"]
        self.assertNotEqual(fresh["token"], old["token"])
        with self.assertRaises(urllib.error.HTTPError):
            agent_request(self, "result", {**old, "reacher": reacher(old["email"])})
        agent_request(self, "result", {**fresh, "reacher": reacher(fresh["email"])})

    def test_worker_path_requires_secret_even_without_public_login(self):
        with patch.dict("os.environ", {"MAILBOX_AGENT_SECRET": ""}):
            with self.assertRaises(urllib.error.HTTPError) as error:
                agent_request(self, "work", secret="")
            self.assertEqual(error.exception.code, 401)

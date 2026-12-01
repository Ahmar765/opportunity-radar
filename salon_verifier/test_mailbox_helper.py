"""Local helper transport, SMTP destination guards, and failure handling."""
import io
import json
import socket
import tempfile
import unittest
import urllib.request
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from deployment.radar import start_mailbox_helper as helper
from salon_verifier import mailbox_bridge as bridge, radar_service as service
from salon_verifier.test_mailbox_bridge import MailboxBridgeTests, agent_request, prepare
from salon_verifier.test_radar import reacher
from salon_verifier import test_radar_api as fixtures


class HelperTests(unittest.TestCase):
    def test_smtp_guard_uses_mx_and_rejects_private_destinations_and_dns_failure(self):
        records = {"Status": 0, "Answer": [{"type": 15, "data": "10 mx.salon.com."}]}
        with patch.object(helper.providers, "dns_query", return_value=records) as query:
            for address, allowed in (("8.8.8.8", True), ("127.0.0.1", False), ("192.168.1.1", False)):
                addresses = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 25))]
                with patch.object(helper.socket, "getaddrinfo", return_value=addresses):
                    self.assertEqual(helper.public_target("info@salon.com"), allowed)
            query.assert_called_with("salon.com", 15)
        with patch.object(helper.providers, "dns_query", side_effect=ValueError("offline")):
            self.assertFalse(helper.public_target("info@salon.com"))

    def test_platform_transport_requires_https_and_cannot_redirect(self):
        for url in ("http://127.0.0.1/work", "https://u:p@platform.com/work", "https://platform.com/work?secret=x"):
            with self.assertRaises(ValueError):
                helper.request_json(url, {}, "private-secret")

    def test_failed_smtp_preflight_does_not_pair_or_deploy(self):
        with patch.object(helper, "binary_path", return_value=Path(__file__)), \
                patch.object(helper, "smtp_preflight", return_value=False), patch.object(helper, "setup") as setup, \
                redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                helper.main(["--setup"])
            self.assertIn("No deployment or pairing changes", str(error.exception))
            setup.assert_not_called()

    def test_backend_configuration_forces_smtp_and_keeps_secret_out_of_file(self):
        config = {"sender": "owner@salon.com", "hello": "mail.salon.com"}
        with tempfile.TemporaryDirectory() as directory, patch.object(helper, "WORKSPACE", Path(directory)):
            source = Path(directory) / "integrations/reacher/backend"
            source.mkdir(parents=True)
            (source / "backend_config.toml").write_text('[overrides]\n', encoding="utf-8")
            generated = helper.backend_directory(config)
            try:
                import tomllib
                data = tomllib.loads((Path(generated.name) / "backend_config.toml").read_text())
                self.assertEqual(set(data["overrides"]), {"gmail", "hotmailb2b", "hotmailb2c", "mimecast", "proofpoint", "yahoo"})
                for item in data["overrides"].values():
                    self.assertEqual(item["type"], "smtp")
                    self.assertEqual(item["smtp_timeout"]["secs"], 30)
            finally:
                generated.cleanup()
        env = helper.reacher_environment(config, 8080, "private-test-secret")
        self.assertEqual(env["RCH__HTTP_HOST"], "127.0.0.1")
        self.assertEqual(env["RCH__HEADER_SECRET"], "private-test-secret")


class WorkerDeliveryTests(MailboxBridgeTests):
    def test_helper_submits_raw_result_to_bridge_and_updates_the_report(self):
        prepare(self)
        job = agent_request(self, "work")["job"]
        calls = []
        def transport(url, payload, secret, local=False):
            calls.append((url, payload, local))
            if local:
                self.assertEqual(payload, {"to_email": job["email"]})
                return reacher(job["email"])
            return agent_request(self, "result", payload, secret)
        config = {"root": "https://platform.example", "secret": "a" * 48}
        with patch.object(helper, "public_target", return_value=True), \
                patch.object(helper, "request_json", side_effect=transport), redirect_stdout(io.StringIO()):
            helper.process_job(config, job, "http://127.0.0.1:18080", "local-secret")
        self.assertEqual(len(calls), 2)
        self.assertEqual(service.report(fixtures.app)["summary"]["campaign_ready"], 2)

    def test_blocked_mail_destination_never_contacts_reacher_or_claims_invalid_inbox(self):
        prepare(self)
        job = agent_request(self, "work")["job"]
        def transport(url, payload, secret, local=False):
            self.assertFalse(local)
            return agent_request(self, "result", payload, secret)
        with patch.object(helper, "public_target", return_value=False), \
                patch.object(helper, "request_json", side_effect=transport), redirect_stdout(io.StringIO()):
            helper.process_job({"root": "https://platform.example", "secret": "a" * 48}, job, "http://127.0.0.1:18080", "local-secret")
        email = service.report(fixtures.app)["rows"][0]["contacts"]["companyemail"]
        self.assertEqual(email["state"], "unknown")
        self.assertFalse(email["supported"])

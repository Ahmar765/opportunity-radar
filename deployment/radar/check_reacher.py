"""Smoke-test the real local Reacher HTTP contract without probing a real mailbox."""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKSPACE))
from salon_verifier import radar_providers  # noqa: E402
from start_mailbox_helper import reacher_environment, backend_directory


def main():
    candidates = [os.environ.get("REACHER_BINARY", ""),
                  str(WORKSPACE / "integrations/reacher/target/release/reacher_backend.exe"),
                  str(WORKSPACE.parent / "Email Verifier/check-if-email-exists/target/debug/reacher_backend.exe")]
    binary = next((value for value in candidates if value and Path(value).is_file()), None)
    if not binary:
        raise SystemExit("No local Reacher binary found; build the clone or set REACHER_BINARY")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    secret = "local-contract-test-only"
    config = {"hello": "contract.example.invalid", "sender": "contract@example.invalid"}
    env = reacher_environment(config, port, secret)
    directory = backend_directory(config)
    proc = subprocess.Popen([binary], cwd=directory.name, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(40):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=.5):
                    break
            except OSError:
                if proc.poll() is not None:
                    raise AssertionError("Reacher process exited")
                time.sleep(.1)
        bad_request = urllib.request.Request(url + "/v0/check_email", data=b'{"to_email":"not-an-email"}', headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(bad_request, timeout=5)
            raise AssertionError("Unauthenticated mailbox request was accepted")
        except urllib.error.HTTPError as error:
            assert error.code in (400, 401, 403, 404), error.code
        with patch.dict(os.environ, {"REACHER_URL": url, "REACHER_SECRET": secret}):
            # Valid syntax with a reserved invalid TLD exercises the HTTP adapter and DNS handling.
            result = radar_providers.check_email("contract-test@example.invalid")
            assert result["status"] in ("invalid", "unknown"), result
            assert result.get("raw_status") in ("invalid", "unknown"), result
            assert not result["campaign_ok"], result
        output = {"result": "PASS", "backend_started": True, "authentication_enforced": True,
                  "adapter_status": result["status"], "raw_status": result["raw_status"],
                  "real_mailbox_probed": False, "note": "Reserved .invalid domain; outbound SMTP deliverability is not proven by this smoke test."}
        target = WORKSPACE / "build/radar-qa/reacher.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(output, indent=2), encoding="utf-8")
        print(json.dumps(output))
    finally:
        proc.terminate()
        proc.wait(timeout=5)
        directory.cleanup()


if __name__ == "__main__":
    main()

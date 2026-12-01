"""Run Reacher on this computer and exchange mailbox jobs with Railway over HTTPS."""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKSPACE))
sys.path.insert(0, str(WORKSPACE / "deployment/railway"))
from salon_verifier import radar_providers as providers

CONFIG = WORKSPACE / ".runtime/mailbox-helper.private.json"
DEFAULT_ROOT = "https://spreadsheet-verifier-production.up.railway.app"


def request_json(url, payload, secret, local=False):
    parsed = urllib.parse.urlsplit(url)
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Use a plain server URL without credentials or query parameters")
    if parsed.scheme != "https" and not (local and parsed.scheme == "http" and parsed.hostname == "127.0.0.1"):
        raise ValueError("The platform connection must use HTTPS")
    request = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={
        "Content-Type": "application/json",
        "x-reacher-secret" if local else "X-Mailbox-Agent-Secret": secret})
    client = urllib.request.build_opener(providers.NoRedirect())
    with client.open(request, timeout=90 if local else 30) as response:
        return json.loads(response.read(200_001))


def binary_path():
    candidates = [os.environ.get("REACHER_BINARY", ""),
        str(WORKSPACE / "integrations/reacher/target/release/reacher_backend.exe"),
        str(WORKSPACE / "integrations/reacher/target/debug/reacher_backend.exe"),
        str(WORKSPACE / ".runtime/reacher/reacher_backend.exe"),
        str(WORKSPACE / "backend/reacher_backend.exe"),
        str(WORKSPACE.parent / "Email Verifier/check-if-email-exists/target/debug/reacher_backend.exe")]
    return next((Path(p) for p in candidates if p and Path(p).is_file()), None)


def smtp_preflight():
    """Only read an SMTP greeting and QUIT. No recipient or message is submitted."""
    for host in ("gmail-smtp-in.l.google.com", "outlook-com.olc.protection.outlook.com"):
        try:
            addresses = socket.getaddrinfo(host, 25, type=socket.SOCK_STREAM)
            for family, kind, proto, _, address in addresses[:4]:
                if not ipaddress.ip_address(address[0]).is_global:
                    continue
                try:
                    with socket.socket(family, kind, proto) as client:
                        client.settimeout(6)
                        client.connect(address)
                        if client.recv(1024).startswith(b"220"):
                            client.sendall(b"QUIT\r\n")
                            return True
                except OSError:
                    continue
        except OSError:
            continue
    return False


def validate_identity(sender, hello):
    if not providers.EMAIL_RE.fullmatch(sender) or "\r" in sender or "\n" in sender:
        raise ValueError("Enter your real sender email address")
    if (not hello or "." not in hello or any(not (c.isalnum() or c in ".-") for c in hello)
            or hello.endswith((".invalid", ".example", ".localhost"))):
        raise ValueError("Enter a real hostname/domain you control for the SMTP greeting")
    return sender, hello


def save_config(config):
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    temporary = CONFIG.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as output:
        if os.name != "nt":
            os.chmod(temporary, 0o600)
        json.dump(config, output, indent=2)
    temporary.replace(CONFIG)


def setup():
    from activate_tavily import PROJECT, ENVIRONMENT, SERVICE, request_json as public_request
    from prepare_verifier import main as prepare
    cached = Path(os.environ.get("LOCALAPPDATA", "")) / "npm-cache/_npx/79fa66f96c8fdacf/node_modules/@railway/cli/bin/railway.exe"
    cli = shutil.which("railway.exe") or (str(cached) if cached.is_file() else None)
    if not cli:
        raise SystemExit("Railway CLI not found. Install with npm.cmd install -g @railway/cli")
    if subprocess.run([cli, "whoami", "--json"], capture_output=True).returncode:
        raise SystemExit("Railway login/network check failed. Run this command in your ordinary terminal after railway login.")
    before = public_request(DEFAULT_ROOT + "/api/radar")
    if before["state"] == "running":
        raise SystemExit("Wait for the active platform scan to finish, then run setup again.")
    config = json.loads(CONFIG.read_text(encoding="utf-8")) if CONFIG.exists() else {}
    sender, hello = validate_identity(
        config.get("sender") or input("Your sender email (SMTP identity; no email will be sent): ").strip(),
        config.get("hello") or input("A real hostname/domain you control for SMTP EHLO: ").strip())
    config = {"root": DEFAULT_ROOT, "secret": config.get("secret") or secrets.token_urlsafe(48),
              "sender": sender, "hello": hello}
    # Save before deployment so an interrupted setup can reuse the same pairing secret.
    save_config(config)
    prepare()
    target = ["--project", PROJECT, "--environment", ENVIRONMENT, "--service", SERVICE]
    update = subprocess.run([cli, "variable", "set", "MAILBOX_AGENT_SECRET", "--stdin", "--skip-deploys", *target],
                            input=config["secret"], text=True, capture_output=True, cwd=WORKSPACE)
    if update.returncode:
        raise SystemExit("Railway did not confirm helper pairing. Retry setup; the secret was not printed.")
    deployment = subprocess.run([cli, "up", str(WORKSPACE / "deployment/railway/stage/verifier"),
        "--path-as-root", "--no-gitignore", *target, "--message", "Enable computer mailbox verification helper"], cwd=WORKSPACE)
    if deployment.returncode:
        raise SystemExit("Deployment did not finish successfully. Retry setup to deploy the saved pairing.")
    after = public_request(DEFAULT_ROOT + "/api/radar")
    if after.get("source_rows") != before["source_rows"] or not after.get("mailbox_helper", {}).get("configured"):
        raise SystemExit("Deployment needs review: source row count or helper configuration did not match.")
    print(f"Helper paired; {after['source_rows']} source rows retained. Search settings retained.", flush=True)
    return config


def public_target(email):
    """Reject non-public mail destinations before handing work to the local SMTP backend."""
    domain = email.rsplit("@", 1)[-1]
    try:
        records = providers.dns_query(domain, 15)
    except ValueError:
        return False
    if records.get("Status") != 0:
        return False
    hosts = [item.get("data", "").split()[-1].rstrip(".") for item in records.get("Answer", []) if item.get("type") == 15 and item.get("data", "").split()]
    hosts = hosts or [domain]
    try:
        for host in hosts:
            addresses = socket.getaddrinfo(host, 25, type=socket.SOCK_STREAM)
            if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
                return False
    except (OSError, ValueError):
        return False
    return True


def process_job(config, job, reacher_url, reacher_secret):
    email = job["email"]
    if not providers.EMAIL_RE.fullmatch(email) or not public_target(email):
        raw = {"input": email, "is_reachable": "unknown", "smtp": {"error": "Public mail destination could not be confirmed"}}
    else:
        try:
            raw = request_json(reacher_url + "/v0/check_email", {"to_email": email}, reacher_secret, local=True)
        except (OSError, ValueError, urllib.error.URLError):
            raw = {"input": email, "is_reachable": "unknown", "smtp": {"error": "Local Reacher request failed"}}
    path = "/api/radar/mailbox/device/result" if config.get("personal") else "/api/radar/mailbox/result"
    result = request_json(config["root"] + path, {**job, "reacher": raw}, config["secret"])
    print("Mailbox result: " + result.get("status", "already saved"), flush=True)


def reacher_environment(config, port, secret):
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("RCH__")}
    env.update(RCH__HTTP_HOST="127.0.0.1", RCH__HTTP_PORT=str(port), RCH__HEADER_SECRET=secret,
        RCH__SMTP_TIMEOUT="30", RCH__WORKER__ENABLE="false", RCH__HELLO_NAME=config["hello"], RCH__FROM_EMAIL=config["sender"])
    return env


def backend_directory(config):
    # This Reacher version requires Duration values in TOML, rather than string-valued env maps.
    runtime = WORKSPACE / ".runtime"
    runtime.mkdir(exist_ok=True)
    directory = tempfile.TemporaryDirectory(prefix="mailbox-reacher-", dir=runtime)
    template = (WORKSPACE / "integrations/reacher/backend/backend_config.toml").read_text(encoding="utf-8")
    for provider in ("gmail", "hotmailb2b", "hotmailb2c", "mimecast", "proofpoint", "yahoo"):
        template += (f'\n[overrides.{provider}]\ntype = "smtp"\n'
                     f'hello_name = {json.dumps(config["hello"])}\nfrom_email = {json.dumps(config["sender"])}\n'
                     'smtp_timeout = { secs = 30, nanos = 0 }\n')
    (Path(directory.name) / "backend_config.toml").write_text(template, encoding="utf-8")
    return directory


def pair_computer(server):
    parsed = urllib.parse.urlsplit(server)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Enter the HTTPS address of your platform")
    server = server.rstrip("/")
    print("On the website, open Opportunity Radar > Check emails on your computer > Connect my computer.")
    code = input("Enter the connection code shown in your browser: ").strip()
    sender, hello = validate_identity(input("Your sender email (no email will be sent): ").strip(),
        input("A hostname/domain you control for SMTP EHLO: ").strip())
    result = request_json(server + "/api/radar/mailbox/claim", {"code": code, "name": socket.gethostname()}, "")
    config = {"root": server, "secret": result["credential"], "sender": sender, "hello": hello, "personal": True}
    save_config(config)
    print("Your computer is connected. Other people's helpers are unchanged.", flush=True)
    return config


def run(config, binary, self_test=False):
    validate_identity(config["sender"], config["hello"])
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    secret = secrets.token_urlsafe(32)
    url = f"http://127.0.0.1:{port}"
    env = reacher_environment(config, port, secret)
    directory = backend_directory(config)
    proc = subprocess.Popen([str(binary)], cwd=directory.name, env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    try:
        for attempt in range(50):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=.2):
                    break
            except OSError:
                if proc.poll() is not None or attempt == 49:
                    raise SystemExit("Local Reacher could not start. Check the binary and its dependencies.")
                time.sleep(.1)
        probe = request_json(url + "/v0/check_email", {"to_email": "contract-test@example.invalid"}, secret, local=True)
        if probe.get("input") != "contract-test@example.invalid" or probe.get("is_reachable") not in ("invalid", "unknown"):
            raise SystemExit("Local Reacher contract check failed")
        if self_test:
            print("PASS: portable Python, local Reacher, and reserved-domain request. No real mailbox probed.")
            return
        print("Computer mailbox helper running. Keep this terminal open. Ctrl+C stops it.", flush=True)
        last = ""
        while True:
            try:
                path = "/api/radar/mailbox/device/work" if config.get("personal") else "/api/radar/mailbox/work"
                response = request_json(config["root"] + path, {}, config["secret"])
                if response.get("job"):
                    process_job(config, response["job"], url, secret)
                    last = ""
                    time.sleep(2)
                    continue
                reason = response.get("reason", "Waiting for work")
                if reason != last:
                    print(reason, flush=True)
                    last = reason
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403):
                    raise SystemExit("Helper pairing rejected. Run this script with --pair to reconnect this computer.") from None
                print("Platform job changed or request failed; checking again shortly.", flush=True)
            except (OSError, ValueError, urllib.error.URLError):
                print("Platform connection unavailable; retrying shortly.", flush=True)
            time.sleep(15)
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        directory.cleanup()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--setup", action="store_true", help="Pair this computer, deploy the bridge, then start checking")
    parser.add_argument("--pair", action="store_true", help="Connect this computer using a code from your browser; no Railway login")
    parser.add_argument("--server", default=DEFAULT_ROOT, help="HTTPS platform URL for connection codes")
    parser.add_argument("--self-test", action="store_true", help="Test local Reacher using a reserved domain; no real mailbox or deployment")
    parser.add_argument("--check-only", action="store_true", help="Check local files only; no network or deployment")
    parser.add_argument("--doctor", action="store_true", help="Test outbound SMTP greeting only; no mailbox probes or deployment")
    args = parser.parse_args(argv)
    binary = binary_path()
    if not binary:
        raise SystemExit("Reacher binary missing. Build integrations/reacher or set REACHER_BINARY to your own free Reacher binary.")
    if args.check_only:
        print("PASS: local Reacher binary found. SMTP access and live deployment have not been tested.")
        return
    if args.self_test:
        run({"sender": "contract@example.com", "hello": "mail.example.com"}, binary, self_test=True)
        return
    print("Testing outbound SMTP port 25 (greeting and QUIT only)...", flush=True)
    if not smtp_preflight():
        raise SystemExit("Cannot confirm outbound SMTP access from this process. Run in your normal Windows terminal. If it still fails, this computer/network cannot currently perform inbox checks. No deployment or pairing changes made.")
    print("PASS: outbound SMTP greeting received. Individual providers may still block mailbox checks.", flush=True)
    if args.doctor:
        return
    if args.pair or (not CONFIG.exists() and not args.setup):
        config = pair_computer(args.server)
    elif args.setup:
        config = setup()
    elif CONFIG.exists():
        config = json.loads(CONFIG.read_text(encoding="utf-8"))
    else:
        raise SystemExit("Connect this computer first: rerun this command with --pair")
    try:
        run(config, binary)
    except KeyboardInterrupt:
        print("Computer mailbox helper stopped.")


if __name__ == "__main__":
    main()

"""Deploy downloadable, individually paired helpers without changing search credentials."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess

from prepare_verifier import main as prepare_source
from activate_tavily import PROJECT, ENVIRONMENT, SERVICE, ROOT, WORKSPACE, request_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    prepare_source()
    cached = Path(os.environ.get("LOCALAPPDATA", "")) / "npm-cache/_npx/79fa66f96c8fdacf/node_modules/@railway/cli/bin/railway.exe"
    cli = shutil.which("railway.exe") or (str(cached) if cached.is_file() else None)
    if not cli:
        raise SystemExit("Railway CLI missing. Install with npm.cmd install -g @railway/cli")
    if args.check_only:
        print("PASS: server source and both credential-free helper downloads are staged. No live changes made.")
        return
    if subprocess.run([cli, "whoami", "--json"], capture_output=True).returncode:
        raise SystemExit("Railway login/network check failed. Run this command in your ordinary Windows terminal.")
    try:
        before = request_json(ROOT + "/api/radar")
    except Exception:
        raise SystemExit("Cannot read the live platform. Check your connection and Railway deployment status.") from None
    if before["state"] == "running":
        raise SystemExit("Wait for the active scan to finish, then deploy again.")
    target = ["--project", PROJECT, "--environment", ENVIRONMENT, "--service", SERVICE]
    result = subprocess.run([cli, "up", str(Path(__file__).parent / "stage/verifier"), "--path-as-root",
        "--no-gitignore", *target, "--message", "Enable downloadable helpers with individual browser pairing"], cwd=WORKSPACE)
    if result.returncode:
        raise SystemExit("Deployment did not complete successfully. Check Railway logs and retry.")
    after = request_json(ROOT + "/api/radar")
    status = request_json(ROOT + "/api/radar/mailbox/status")
    if (after.get("source_rows") != before.get("source_rows") or after.get("settings") != before.get("settings")
            or after.get("search_status", {}).get("policy") != before.get("search_status", {}).get("policy")
            or not status.get("personal") or not status.get("available")):
        raise SystemExit("Deployment finished but its report needs review: source/settings or helper availability did not match.")
    print(f"PASS: individual helpers are live; {after['source_rows']} source rows and all Radar settings retained.")
    print(f"Open {ROOT}/radar > Check emails on your computer.")


if __name__ == "__main__":
    main()

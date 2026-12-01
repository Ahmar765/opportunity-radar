"""Deploy the verifier's own crawler/index without configuring a search API."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess

from prepare_verifier import main as prepare_source
from activate_tavily import PROJECT, ENVIRONMENT, SERVICE, ROOT, WORKSPACE, request_json


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--mode", choices=("local", "hybrid"), default="local")
    args = parser.parse_args(argv)
    label = "Tavily-first hybrid search" if args.mode == "hybrid" else "Independent search"
    cached = Path(os.environ.get("LOCALAPPDATA", "")) / "npm-cache/_npx/79fa66f96c8fdacf/node_modules/@railway/cli/bin/railway.exe"
    railway = shutil.which("railway.exe") or (str(cached) if cached.is_file() else None)
    if not railway:
        raise SystemExit("Railway CLI not found. Install with: npm.cmd install -g @railway/cli")
    prepare_source()
    if args.check_only:
        print(f"PASS: {label} deployment source and Railway CLI are ready. No live changes made.")
        return
    auth = subprocess.run([railway, "whoami", "--json"], cwd=WORKSPACE, capture_output=True, text=True)
    if auth.returncode:
        raise SystemExit("Railway login/network check failed. Check your connection and Railway login, then retry.")
    try:
        before = request_json(ROOT + "/api/radar")
    except Exception:
        raise SystemExit("Cannot read the live verifier. Check its Railway deployment status and your connection.") from None
    if before.get("state") == "running":
        raise SystemExit("A scan is running. Wait for it to finish before deploying.")
    source_rows = before["source_rows"]
    target = ["--project", PROJECT, "--environment", ENVIRONMENT, "--service", SERVICE]
    update = subprocess.run([railway, "variable", "set", "RADAR_SEARCH_PROVIDER=" + args.mode, "--skip-deploys", *target],
                            cwd=WORKSPACE, capture_output=True, text=True)
    if update.returncode:
        raise SystemExit("Railway did not confirm independent search mode. No new code was deployed.")
    deployment = subprocess.run([railway, "up", str(Path(__file__).parent / "stage/verifier"),
        "--path-as-root", "--no-gitignore", *target, "--message", "Enable " + label], cwd=WORKSPACE)
    if deployment.returncode:
        raise SystemExit("Deployment failed. Check Railway logs and retry; the selected search mode is saved.")
    try:
        after = request_json(ROOT + "/api/radar")
    except Exception:
        raise SystemExit("Deployment finished, but its live report could not be read. Check Railway status.") from None
    expected = "Tavily first; independent index on credit limit" if args.mode == "hybrid" else "Independent index (collected pages only)"
    if after.get("capabilities", {}).get("search_provider") != expected:
        raise SystemExit("The live verifier is not reporting the selected search mode yet. Check deployment status.")
    if after.get("source_rows") != source_rows:
        raise SystemExit("The source row count changed. Review the selected sheet before scanning.")
    if not after["settings"]["search"]:
        try:
            request_json(ROOT + "/api/radar/settings", {**after["settings"], "search": True})
        except Exception:
            raise SystemExit("Independent search is deployed. Enable search in Radar settings before scanning.") from None
    if args.mode == "hybrid" and not after.get("search_status", {}).get("tavily_configured"):
        raise SystemExit("Hybrid mode is deployed, but no Tavily key is configured. Run activate_tavily.py to configure the key.")
    print(f"PASS: {label} is live; {source_rows} source rows retained.")
    print(f"Open {ROOT}/radar and click 'Scan opportunity radar'.")


if __name__ == "__main__":
    main()

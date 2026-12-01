"""Configure and deploy Tavily using an ordinary, network-enabled user terminal."""
import argparse
import getpass
import json
import os
from pathlib import Path
import shutil
import subprocess
import urllib.request
import urllib.error

from prepare_verifier import main as prepare_source

WORKSPACE = Path(__file__).resolve().parents[2]
PROJECT = "ec1c2741-9683-4c07-a16c-5dcc12be5daa"
ENVIRONMENT = "fb6f46c1-235c-4fe5-8a4e-90406be92f06"
SERVICE = "d4650741-cd63-40d1-80d3-bea40efa3c7d"
ROOT = "https://spreadsheet-verifier-production.up.railway.app"


def request_json(url, payload=None, headers=None):
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true", help="Validate local readiness without network requests or live changes")
    args = parser.parse_args()
    cached_cli = Path(os.environ.get("LOCALAPPDATA", "")) / "npm-cache/_npx/79fa66f96c8fdacf/node_modules/@railway/cli/bin/railway.exe"
    railway = shutil.which("railway.exe") or (str(cached_cli) if cached_cli.is_file() else None)
    if not railway:
        raise SystemExit("Railway CLI not found. Install it with: npm.cmd install -g @railway/cli")
    prepare_source()
    if args.check_only:
        print("PASS: Railway CLI and verifier deployment source are ready. No network requests or live changes made.")
        return
    auth = subprocess.run([railway, "whoami", "--json"], cwd=WORKSPACE, capture_output=True, text=True)
    if auth.returncode:
        raise SystemExit("Railway authentication/network check failed. Run Railway CLI login in this terminal, then retry.")
    try:
        before = request_json(ROOT + "/api/radar")
    except Exception:
        raise SystemExit("Cannot read the live verifier. Check network access and Railway service status.") from None
    if before.get("state") == "running":
        raise SystemExit("A scan is running. Wait for it to finish before deploying.")
    source_rows = before["source_rows"]
    token = (os.environ.get("TAVILY_API_KEY") or getpass.getpass("Paste your Tavily API key (input hidden): ")).strip()
    if not token.startswith("tvly-"):
        raise SystemExit("The supplied value is not a Tavily API key.")
    try:
        search = request_json("https://api.tavily.com/search", {
            "query": 'site:linkedin.com/company/ "Toni & Guy" London',
            "search_depth": "basic", "auto_parameters": False, "max_results": 6,
            "include_answer": False, "include_raw_content": False,
        }, {"Authorization": "Bearer " + token})
    except urllib.error.HTTPError as exc:
        if exc.code not in (432, 433):
            raise SystemExit("Tavily search failed. Check the key and network. No key was saved.") from None
        search = None
        print("Tavily reports a credit limit. The independent collection will be used until a quota retry succeeds.")
    except Exception:
        raise SystemExit("Tavily search failed. Check the key, remaining free credits, and network. No key was saved.") from None
    if search is not None and (not isinstance(search, dict) or not isinstance(search.get("results"), list)):
        raise SystemExit("Tavily did not return a results list. Deployment stopped.")
    if search is not None:
        print(f"Live Tavily search passed: {len(search['results'])} search result(s). One basic search credit used.")
    target = ["--project", PROJECT, "--environment", ENVIRONMENT, "--service", SERVICE]
    # Keep the key off disk, out of logs and out of command-line arguments.
    update = subprocess.run([railway, "variable", "set", "TAVILY_API_KEY", "--stdin", "--skip-deploys", *target],
                            input=token, text=True, capture_output=True, cwd=WORKSPACE)
    token = None
    if update.returncode:
        raise SystemExit("Railway did not confirm the variable update. Check Railway access and retry.")
    mode = subprocess.run([railway, "variable", "set", "RADAR_SEARCH_PROVIDER=hybrid", "--skip-deploys", *target],
                          capture_output=True, text=True, cwd=WORKSPACE)
    if mode.returncode:
        raise SystemExit("Railway did not confirm Tavily search mode. The key is saved; check service access and retry.")
    deployment = subprocess.run([railway, "up", str(Path(__file__).parent / "stage/verifier"),
        "--path-as-root", "--no-gitignore", *target, "--message", "Enable free Tavily basic search"], cwd=WORKSPACE)
    if deployment.returncode:
        raise SystemExit("Deployment failed. Check the build logs; the new variable is saved for the next deployment.")
    try:
        after = request_json(ROOT + "/api/radar")
    except Exception:
        raise SystemExit("Deployment finished, but the live report could not be read. Check Railway deployment status.") from None
    if after.get("capabilities", {}).get("search_provider") != "Tavily first; independent index on credit limit":
        raise SystemExit("The live service is not reporting Tavily-first hybrid search yet. Check Railway deployment status.")
    if after.get("source_rows") != source_rows:
        raise SystemExit("The live source row count changed. Review the selected sheet before scanning.")
    if not after["settings"]["search"]:
        settings = {**after["settings"], "search": True}
        try:
            request_json(ROOT + "/api/radar/settings", settings)
        except Exception:
            raise SystemExit("Tavily is deployed. Enable 'Search for app and LinkedIn candidates' on /radar before scanning.") from None
    print(f"PASS: Tavily-first hybrid search is configured on the live verifier; {source_rows} source rows retained.")
    print(f"Open {ROOT}/radar and click 'Scan opportunity radar' for fresh LinkedIn results.")


if __name__ == "__main__":
    main()

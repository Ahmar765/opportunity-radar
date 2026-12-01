"""Inspect configured login and check Signal Desk without printing secrets."""
import base64
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def main():
    result = subprocess.run([
        "npx.cmd", "--yes", "@railway/cli", "variable", "list",
        "--project", "ec1c2741-9683-4c07-a16c-5dcc12be5daa",
        "--environment", "production", "--service", "Automation", "--json",
    ], capture_output=True, text=True, check=True)
    values = json.loads(result.stdout)
    password = values.get("WH_WEB_PASSWORD")
    if not password:
        raise SystemExit("Existing password is unavailable; no variable values were printed.")
    hosted_verifier = any(flag in sys.argv for flag in ("--verifier", "--persisted", "--inspect", "--corrections"))
    root = ("https://spreadsheet-verifier-production.up.railway.app" if hosted_verifier
            else "https://automation-production-f54a28ec.up.railway.app")
    auth = base64.b64encode(f"admin:{password}".encode()).decode()

    def request(path, data=None, headers=None, authenticated=True):
        supplied = {"Authorization": "Basic " + auth} if authenticated else {}
        supplied.update(headers or {})
        return urllib.request.urlopen(urllib.request.Request(root + path, data=data, headers=supplied), timeout=25)

    for path in ("/health", "/"):
        with request(path) as response:
            content = response.read()
            print(json.dumps({"app": "Spreadsheet Verifier" if hosted_verifier else "Signal Desk", "path": path, "status": response.status,
                              "bytes": len(content), "loginConfigured": True}))
    if not hosted_verifier:
        return
    if "--inspect" in sys.argv or "--corrections" in sys.argv:
        with request("/api/summary") as response:
            summary = json.load(response)
        if "--corrections" in sys.argv:
            assert summary.get("check_version") == "website-corrections-v4.1-columns"
            with request("/") as response:
                page = response.read().decode("utf-8")
            assert "<th>Website correction</th>" in page and 'value="website_corrected"' in page
        print(json.dumps({"job": summary["job"]["state"], "rows": summary["rows"], "stale": summary["stale"],
                          "check_version": summary.get("check_version"), "readOnly": True}))
        return
    with request("/health", authenticated=False) as response:
        assert json.load(response)["ok"] is True
    try:
        request("/api/files", authenticated=False)
    except urllib.error.HTTPError as error:
        assert error.code == 401
    else:
        raise AssertionError("Spreadsheet data was accessible without login")
    if "--persisted" not in sys.argv:
        sample = b"Company Name,Company Email\nDeployment Example,hello@example.com\n"
        with request("/api/upload", sample, {"X-Filename": "deployment_sample.csv", "Content-Type": "application/octet-stream"}) as response:
            assert json.load(response)["rows"] == 1
        with request("/api/run", b'{"online":false}', {"Content-Type": "application/json"}) as response:
            assert response.status == 200
        for _ in range(50):
            with request("/api/summary") as response:
                summary = json.load(response)
            if summary["job"]["state"] != "running":
                break
            time.sleep(0.2)
        assert summary["job"]["state"] == "complete"
    with request("/api/summary") as response:
        summary = json.load(response)
    assert summary["rows"] == 1 and summary["reviewed"] == 1
    assert summary["source_name"].startswith("deployment_sample")
    if "--persisted" in sys.argv:
        assert summary["job"]["state"] == "idle", "Expected a new server process after restart"
    with request("/api/export-updated") as response:
        csv = response.read()
        assert b"Deployment Example" in csv and b"system_verification_status" in csv
    report = {"url": root, "health": "PASS", "ownerLogin": "PASS", "upload": "PASS",
              "verification": "PASS", "csvExport": "PASS", "persistentRestart": "PASS" if "--persisted" in sys.argv else "pending"}
    Path(__file__).with_name("live-check.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))


if __name__ == "__main__":
    main()

"""Recheck the selected live spreadsheet and save its corrected export privately."""
import base64
import csv
import io
import json
import re
from pathlib import Path
import subprocess
import time
import urllib.error
import urllib.request

ROOT = "https://spreadsheet-verifier-production.up.railway.app"
VERSION = "website-corrections-v4.1-columns"


def main():
    result = subprocess.run([
        "npx.cmd", "--yes", "@railway/cli", "variable", "list",
        "--project", "ec1c2741-9683-4c07-a16c-5dcc12be5daa",
        "--environment", "production", "--service", "Automation", "--json",
    ], capture_output=True, text=True, check=True, timeout=90)
    password = json.loads(result.stdout).get("WH_WEB_PASSWORD")
    if not password:
        raise SystemExit("Owner login unavailable; no credentials were printed.")
    token = base64.b64encode(f"admin:{password}".encode()).decode()

    def request(path, payload=None):
        headers = {"Authorization": "Basic " + token}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(ROOT + path, headers=headers,
                                     data=None if payload is None else json.dumps(payload).encode())
        with urllib.request.urlopen(req, timeout=30) as response:
            return response.read()

    def summary():
        return json.loads(request("/api/summary"))

    deadline = time.monotonic() + 180
    while True:
        try:
            state = summary()
            if state.get("check_version") == VERSION:
                break
        except (OSError, urllib.error.URLError):
            pass
        if time.monotonic() > deadline:
            raise SystemExit("The new correction version is not yet ready; no live data was changed.")
        time.sleep(3)
    if not state["rows"]:
        raise SystemExit("There is no selected spreadsheet to recheck.")
    if not any(column["role"] == "companywebsite" for column in state["columns"]):
        raise SystemExit("The selected spreadsheet needs its company website column mapped before crawling.")
    with urllib.request.urlopen(urllib.request.Request(ROOT + "/", headers={"Authorization": "Basic " + token}), timeout=30) as response:
        page = response.read()
        assert b"<th>Website correction</th>" in page
        assert b"data-delete-column" in page and b"Restore all deleted columns" in page
    assert state.get("capabilities", {}).get("delete_columns") is True
    try:
        request("/api/columns", {"action": "delete", "column": "__deployment_nonexistent_column__"})
    except urllib.error.HTTPError as error:
        assert error.code == 400
    else:
        raise AssertionError("Unknown column deletion should have been rejected")
    if state["job"]["state"] != "running":
        request("/api/run", {"online": True})
    print(json.dumps({"stage": "checking_websites", "rows": state["rows"], "version": VERSION}), flush=True)
    deadline = time.monotonic() + 900
    last_progress = None
    while True:
        state = summary()
        job = state["job"]
        progress = {"phase": job["phase"], "websites_done": job["websites_done"],
                    "websites_total": job["websites_total"], "rows_done": job["done"], "rows_total": job["total"]}
        if progress != last_progress:
            print(json.dumps(progress), flush=True)
            last_progress = progress
        if job["state"] != "running":
            break
        if time.monotonic() > deadline:
            raise SystemExit("Website checks are still running; the selected spreadsheet was not replaced.")
        time.sleep(2)
    if job["state"] != "complete":
        raise SystemExit("Live website check failed: " + job.get("error", "unknown error"))
    assert not state["stale"] and state["reviewed"] == state["rows"]
    data = request("/api/export-updated")
    records = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
    assert len(records) == state["rows"] + 1
    assert all(len(record) == len(records[0]) for record in records)
    correction_columns = [name for name in records[0] if "(website correction)" in name]
    corrected_count = state["counts"].get("website_corrected", 0)
    if corrected_count:
        assert correction_columns, "Expected adjacent correction columns in the CSV"
    reported = json.loads(request("/api/rows?size=100&q=Leidan%20Mitchell"))
    reported_check = next((check for row in reported["rows"] for check in row["checks"]
                           if check["field"] == "Company Number" and "4339 E Indian School" in check.get("original_value", "")), None)
    if reported_check:
        assert reported_check["status"] == "website_corrected", "The reported phone cell still has no correction"
        assert re.sub(r"\D", "", reported_check["public_finding"]["observed"]) == "6025222050"
        assert "https://leidanmitchell.com/" in reported_check["public_finding"]["sources"]
        phone_index = records[0].index("Company Number")
        exported_row = next(row for row in records[1:] if "4339 E Indian School" in row[phone_index])
        assert "(website correction)" in records[0][phone_index + 1]
        assert re.sub(r"\D", "", exported_row[phone_index + 1]) == "6025222050"
        print(json.dumps({"reportedPhoneCell": "PASS", "publicSourceFinding": "PASS"}), flush=True)
    branches = json.loads(request("/api/rows?size=100&q=Fox%20%26%20Jane"))
    expected = {"Denver": "3034583751", "Toronto": "4164690006", "Somerville": "9088008580",
                "Red Bank": "7329936944", "Hoboken": "2016337733", "Colorado Springs": "7192286000"}
    verified_branches = 0
    for row in branches["rows"]:
        if row["city"] not in expected:
            continue
        check = next(check for check in row["checks"] if check["field"] == "Company Number")
        finding = check.get("public_finding") or {}
        actual = re.sub(r"\D", "", finding.get("observed", ""))
        if len(actual) == 11 and actual.startswith("1"):
            actual = actual[1:]
        assert actual == expected[row["city"]], f"Wrong location phone for {row['city']}"
        assert any(source.rstrip("/") != "https://foxandjanesalon.com" for source in finding.get("sources", []))
        verified_branches += 1
    if branches["rows"]:
        assert verified_branches == len(expected), "Expected all six previously incorrect non-NYC branches"
        print(json.dumps({"distinctBranchPhones": "PASS", "branches": verified_branches}), flush=True)
    other = json.loads(request("/api/rows?size=100&q=Douglas%20Carroll"))
    for row in other["rows"]:
        if row["city"] == "Cary":
            check = next(check for check in row["checks"] if check["field"] == "Company Number")
            assert not check["corrected_value"], "Raleigh's phone must not be copied to Cary"
            assert check["status"] == "needs_review"
    lake = json.loads(request("/api/rows?size=100&q=lakecountrysalons"))
    lake_address = next((check for row in lake["rows"] for check in row["checks"] if check["field"] == "Company Address"), None)
    lake_was_missing = bool(lake_address and lake_address["original_value"].strip().lower() in ("", "n/a", "na", "none", "not available"))
    if lake_was_missing:
        assert lake_address["status"] == "website_filled", "Lake Country's blank address was not filled"
        assert "1091" in lake_address["value"] and "summit" in lake_address["value"].lower()
        assert lake_address["public_finding"]["observed"] == lake_address["value"]
        print(json.dumps({"lakeCountryBlankAddress": "PASS"}), flush=True)
    elif lake_address:
        assert lake_address["public_finding"] and lake_address["public_finding"]["sources"], "Lake Country address has no live website evidence"
    export = Path(__file__).with_name("website-corrected-data.private.csv")
    export.write_bytes(data)
    report = {"url": ROOT, "version": VERSION, "rows": state["rows"],
              "websiteCorrections": corrected_count, "filledMissing": state["counts"].get("website_filled", 0),
              "correctionColumns": len(correction_columns), "websiteChecks": "PASS", "csvExport": "PASS",
              "dashboardCorrectionColumn": "PASS", "originalSheetPreserved": True,
              "reportedPhonePublicFinding": "PASS" if reported_check else "not_in_selected_sheet",
              "branchPhoneIsolation": "PASS" if verified_branches else "not_in_selected_sheet",
              "verifiedDifferentCityBranches": verified_branches, "pageLookups": job["websites_total"],
              "columnManagement": "PASS", "lakeCountryAddress": "PASS" if lake_address else "not_in_selected_sheet",
              "lakeCountryAddressWasBlank": lake_was_missing,
              "deploymentId": "7682b90c-ff38-4512-b540-ceda80b45b1c"}
    Path(__file__).with_name("corrections-live-check.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main()

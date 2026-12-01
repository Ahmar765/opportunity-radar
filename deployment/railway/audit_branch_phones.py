"""Check repeated proposals against the relevant official branch pages."""
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from salon_verifier import app

root = Path(__file__).resolve().parent
with root.joinpath("website-corrected-data.private.csv").open(encoding="utf-8-sig", newline="") as handle:
    rows = [row for row in csv.DictReader(handle) if "Fox & Jane" in row.get("companyname", "") or "Douglas Carroll" in row.get("companyname", "")]
cache = {}
report = []
for row in rows:
    url = row["companywebsite"]
    if url not in cache:
        cache[url] = app.fetch_website(url)
    site = dict(cache[url], requires_location_match=True)
    target = app.location_page_url(row, site)
    if target:
        if target not in cache:
            cache[target] = app.fetch_website(target, max_pages=1)
        site = app.location_site(cache[target], target) or site
    fills = app.website_fills(row, site)
    item = {"company": row["companyname"], "city": row["city"], "branchPage": site.get("location_page"),
            "phone": fills.get("companyphone"), "address": fills.get("companyaddress"),
            "textBytes": sum(len(page["text"]) for page in site["pages"])}
    report.append(item)
    print(json.dumps(item), flush=True)
root.joinpath("branch-phone-audit.private.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

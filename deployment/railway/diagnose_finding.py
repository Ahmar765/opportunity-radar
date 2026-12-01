"""Inspect the website behind the reported phone-field correction failure."""
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from salon_verifier import app

root = Path(__file__).resolve().parent
with root.joinpath("website-corrected-data.private.csv").open(encoding="utf-8-sig", newline="") as source:
    row = next(row for row in csv.DictReader(source) if "4339 E Indian School" in row.get("Company Number", ""))
site = app.fetch_website(row["companywebsite"])
root.joinpath("reported-website.private.json").write_text(json.dumps(site, indent=2), encoding="utf-8")
root.joinpath("reported-row.private.json").write_text(json.dumps(row, indent=2), encoding="utf-8")
print(json.dumps({"website": row["companywebsite"],
                  "fills": {key: value for key, value in app.website_fills(row, site).items()
                            if key in ("companyphone", "companyaddress")},
                  "pages": [page["url"] for page in site["pages"]]}, indent=2))

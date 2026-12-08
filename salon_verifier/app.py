"""Local, evidence-first verifier for CSV and Excel workbooks.

Run: python salon_verifier/app.py
No third-party packages or external service credentials are required.
"""

from __future__ import annotations

import csv
import argparse
import difflib
import hashlib
import html
import io
import ipaddress
import json
import os
import re
import socket
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import nullcontext
from datetime import datetime
from html.parser import HTMLParser
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    from .address_reader import address_records, addresses, is_us_state, postal_codes
    from .source_reader import original_csv_headers, read_table, workbook_sheets
    from . import quality_scoring
    from . import radar_service
    from . import scan_control
    from . import search_settings
    from . import workspaces
except ImportError:
    from address_reader import address_records, addresses, is_us_state, postal_codes
    from source_reader import original_csv_headers, read_table, workbook_sheets
    import quality_scoring
    import radar_service
    import scan_control
    import search_settings
    import workspaces


ROOT = Path(__file__).resolve().parent
DATA_ROOT = Path(os.environ.get("VERIFIER_DATA_DIR") or ROOT.parent).resolve()
STATE_ROOT = DATA_ROOT if os.environ.get("VERIFIER_DATA_DIR") else ROOT
search_settings.store_path = lambda: STATE_ROOT / 'search_credentials.json'
UPLOADS = STATE_ROOT / "uploads"
SELECTION = STATE_ROOT / "selection.json"
DB = STATE_ROOT / "verifier.sqlite3"
REFERENCE = STATE_ROOT / "reference.csv"
PUBLIC_FINDINGS = STATE_ROOT / "public_findings.json"


def _ws():
    return workspaces.active_workspace()


def _state_get(ws_attr: str, global_name: str):
    ws = _ws()
    return getattr(ws, ws_attr) if ws is not None else globals()[global_name]


def _state_set(ws_attr: str, global_name: str, value) -> None:
    ws = _ws()
    if ws is not None:
        setattr(ws, ws_attr, value)
    else:
        globals()[global_name] = value


def _app_ref():
    ws = _ws()
    return ws.proxy() if ws is not None else sys.modules[__name__]


def available_files() -> list[Path]:
    uploads = _state_get("uploads", "UPLOADS")
    reference = _state_get("reference", "REFERENCE")
    folders = (uploads,) if os.environ.get("VERIFIER_DATA_DIR") else (DATA_ROOT, uploads)
    ref_resolved = reference.resolve()
    return sorted([path for folder in folders if folder.exists()
                   for path in folder.iterdir() if path.is_file() and not path.name.startswith("~$")
                   and path.suffix.casefold() in (".csv", ".xlsx", ".xlsm")
                   and path.resolve() != ref_resolved
                   and not (folder == DATA_ROOT and path.name.casefold() == "reference.csv")],
                  key=lambda path: path.name.casefold())


def file_token(path: Path) -> str:
    uploads = _state_get("uploads", "UPLOADS")
    if _ws() is not None:
        try:
            return "uploads/" + path.relative_to(uploads).as_posix()
        except ValueError:
            pass
    return path.relative_to(DATA_ROOT).as_posix()


def load_settings() -> dict:
    selection = _state_get("selection", "SELECTION")
    if not selection.exists():
        return {}
    try:
        value = json.loads(selection.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


SETTINGS = load_settings()


def choose_source() -> Path:
    configured = os.environ.get("SALON_SOURCE_CSV")
    if configured:
        return Path(configured).expanduser().resolve()
    candidates = available_files()
    selected = _state_get("settings", "SETTINGS").get("file", "")
    for path in candidates:
        if file_token(path) == selected:
            return path
    if len(candidates) == 1:
        return candidates[0]
    if candidates:
        return max(candidates, key=lambda path: path.stat().st_mtime)
    return DATA_ROOT / "No spreadsheet selected.csv"


SOURCE = choose_source()
SELECTED_SHEET = SETTINGS.get("sheet")
HEADER_ROW = int(SETTINGS.get("header_row", 0) or 0)
FIELD_OVERRIDES = SETTINGS.get("mapping", {}) if isinstance(SETTINGS.get("mapping"), dict) else {}
EXCLUDED_COLUMNS = {name for name in SETTINGS.get("excluded_columns", []) if isinstance(name, str)} if isinstance(SETTINGS.get("excluded_columns", []), list) else set()
TABLE_CACHE: tuple | None = None
OLD_SOURCE_HASH = "d945ce368a820453225f03a4b3578accc50bfc7ad455e540cdea96375ccbdff5"
CHECK_VERSION = "website-corrections-v4.2-radar"
ALIASES = {
    "date": "date", "companyname": "companyname", "companywebsite": "companywebsite",
    "businessname": "companyname", "salonname": "companyname",
    "website": "companywebsite", "businesswebsite": "companywebsite", "salonwebsite": "companywebsite",
    "companyemail": "companyemail", "companyemaildomain": "companyemaildomain",
    "businessemail": "companyemail", "emailaddress": "companyemail",
    "ownername": "ownername", "owneremail": "owneremail",
    "ownerphonenumber": "ownerphone", "ownernumber": "ownerphone",
    "companynumber": "companyphone", "companyphone": "companyphone",
    "businessphone": "companyphone", "telephone": "companyphone", "phonenumber": "companyphone",
    "linkedincompanypageurl": "linkedincompany", "linkedinownerpage": "linkedinowner",
    "ownerlinkedin": "linkedinowner", "painareas": "painareas", "comments": "painareas",
    "companyaddress": "companyaddress", "industry": "industry", "city": "city",
    "businessaddress": "companyaddress", "streetaddress": "companyaddress", "address": "companyaddress",
    "street": "companyaddress", "mailingaddress": "companyaddress", "physicaladdress": "companyaddress", "locationaddress": "companyaddress",
    "state": "state", "companycountry": "companycountry", "country": "companycountry",
    "zipcode": "zipcode", "postalcode": "zipcode", "zip": "zipcode", "postal": "zipcode", "postcode": "zipcode", "zippostalcode": "zipcode",
    "email": "companyemail", "phone": "companyphone", "zipcodes": "zipcode",
    "companylinkedin": "linkedincompany", "linkedincompany": "linkedincompany", "linkedinowner": "linkedinowner",
}
PLACEHOLDERS = {
    "not available", "no page", "none", "n/a", "na", "unknown",
    "not publicly listed", "not publicly found", "no official website",
    "no verified email found", "no verified linkedin company page found",
    "no verified linkedin page found", "same as above", "not verified", "#value!",
}
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
PHONE_RE = re.compile(r"\+?(?:\(\d{2,4}\)|\d)[\d\s().-]{6,}\d$")
ZIP_RE = re.compile(r"^\d{5}(?:-\d{4})?$")
DOMAIN_RE = re.compile(r"^(?:[a-z0-9-]+\.)+[a-z]{2,}$", re.I)


def missing(value: str) -> bool:
    s = value.strip().lower()
    return not s or s in PLACEHOLDERS or s.startswith(("not available ", "not verified "))


def norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.casefold())


def field_kind(field: str) -> str:
    overrides = _state_get("field_overrides", "FIELD_OVERRIDES")
    if field in overrides:
        return overrides[field]
    clean = re.sub(r"\s+\(\d+\)$", "", field.strip())
    return ALIASES.get(norm(clean), "internal")


def row_value(row: dict, kind: str) -> str:
    for field, value in row.items():
        if field_kind(field) == kind:
            return value or ""
    return ""


def source_table() -> tuple[str, list[str], list[dict], int]:
    source = _state_get("source", "SOURCE")
    if not source.exists():
        return "", [], [], 0
    selected_sheet = _state_get("selected_sheet", "SELECTED_SHEET")
    header_row = _state_get("header_row", "HEADER_ROW")
    table_cache = _state_get("table_cache", "TABLE_CACHE")
    stamp = (str(source), source.stat().st_mtime_ns, source.stat().st_size, selected_sheet, header_row)
    if table_cache is None or table_cache[0] != stamp:
        table_cache = (stamp, read_table(source, selected_sheet, header_row))
        _state_set("table_cache", "TABLE_CACHE", table_cache)
    return table_cache[1]


def current_table() -> tuple[str, list[str], list[dict], int]:
    sheet, fields, rows, header = source_table()
    excluded_columns = _state_get("excluded_columns", "EXCLUDED_COLUMNS")
    if not excluded_columns or not fields:
        return sheet, fields, rows, header
    excluded = tuple(sorted(excluded_columns))
    table_cache = _state_get("table_cache", "TABLE_CACHE")
    if len(table_cache) > 2 and table_cache[2] == excluded:
        return table_cache[3]
    active = [field for field in fields if field not in excluded_columns]
    view = sheet, active, [{field: row.get(field, "") for field in active} for row in rows], header
    _state_set("table_cache", "TABLE_CACHE", (table_cache[0], table_cache[1], excluded, view))
    return view


FIELDS = current_table()[1]


def source_fingerprint() -> str:
    source = _state_get("source", "SOURCE")
    if not source.exists():
        return ""
    digest = hashlib.sha256(source.read_bytes())
    excluded_columns = _state_get("excluded_columns", "EXCLUDED_COLUMNS")
    settings = {"sheet": _state_get("selected_sheet", "SELECTED_SHEET"),
                "header_row": _state_get("header_row", "HEADER_ROW"),
                "mapping": _state_get("field_overrides", "FIELD_OVERRIDES"),
                "checks": CHECK_VERSION}
    if excluded_columns:
        settings["excluded_columns"] = sorted(excluded_columns)
    digest.update(json.dumps(settings, sort_keys=True).encode())
    return digest.hexdigest()


def refresh_source() -> None:
    current = choose_source()
    job_lock = _state_get("job_lock", "JOB_LOCK")
    job = _state_get("job", "JOB")
    if not current.exists():
        with job_lock:
            if job["state"] == "running":
                return
            if not _state_get("source", "SOURCE").exists():
                _state_set("source", "SOURCE", current)
                _state_set("table_cache", "TABLE_CACHE", None)
                _state_set("fields", "FIELDS", [])
        return
    with job_lock:
        if job["state"] == "running":
            return
        if current != _state_get("source", "SOURCE"):
            _state_set("source", "SOURCE", current)
            _state_set("table_cache", "TABLE_CACHE", None)
        _state_set("fields", "FIELDS", current_table()[1])


def select_source(path: Path, sheet: str | None = None, header_row: int = 0) -> None:
    chosen_sheet, headers, _, _ = read_table(path, sheet, header_row)
    selected_sheet = chosen_sheet if path.suffix.casefold() != ".csv" else None
    settings = _state_get("settings", "SETTINGS")
    selection = _state_get("selection", "SELECTION")
    key = json.dumps([file_token(path), selected_sheet, header_row])
    views = settings.get("column_views", {})
    excluded = views.get(key, []) if isinstance(views, dict) else []
    excluded_columns = {field for field in excluded if field in headers} if isinstance(excluded, list) else set()
    field_overrides = {}
    fields = [field for field in headers if field not in excluded_columns]
    _state_set("source", "SOURCE", path)
    _state_set("selected_sheet", "SELECTED_SHEET", selected_sheet)
    _state_set("header_row", "HEADER_ROW", header_row)
    _state_set("excluded_columns", "EXCLUDED_COLUMNS", excluded_columns)
    _state_set("field_overrides", "FIELD_OVERRIDES", field_overrides)
    _state_set("table_cache", "TABLE_CACHE", None)
    _state_set("fields", "FIELDS", fields)
    settings.update({"file": file_token(path), "sheet": selected_sheet,
                     "header_row": header_row, "mapping": field_overrides,
                     "excluded_columns": [field for field in headers if field in excluded_columns]})
    selection.parent.mkdir(parents=True, exist_ok=True)
    selection.write_text(json.dumps(settings, indent=2), encoding="utf-8")


def set_mapping(mapping: dict[str, str]) -> None:
    fields = _state_get("fields", "FIELDS")
    excluded_columns = _state_get("excluded_columns", "EXCLUDED_COLUMNS")
    field_overrides = _state_get("field_overrides", "FIELD_OVERRIDES")
    settings = _state_get("settings", "SETTINGS")
    selection = _state_get("selection", "SELECTION")
    allowed = set(ALIASES.values()) | {"internal"}
    if not isinstance(mapping, dict) or any(field not in fields or role not in allowed for field, role in mapping.items()):
        raise ValueError("Mapping contains an unknown column or role")
    updated = {field: role for field, role in field_overrides.items() if field in excluded_columns} | mapping
    _state_set("field_overrides", "FIELD_OVERRIDES", updated)
    settings["mapping"] = updated
    selection.parent.mkdir(parents=True, exist_ok=True)
    selection.write_text(json.dumps(settings, indent=2), encoding="utf-8")


def change_columns(action: str, column: str | None = None) -> None:
    fields = source_table()[1]
    if action not in ("delete", "restore", "restore_all"):
        raise ValueError("Choose delete, restore, or restore_all")
    if action != "restore_all" and (not isinstance(column, str) or column not in fields):
        raise ValueError("Choose a column from the selected sheet")
    excluded = set(_state_get("excluded_columns", "EXCLUDED_COLUMNS"))
    if action == "delete":
        excluded.add(column)
    elif action == "restore":
        excluded.discard(column)
    else:
        excluded.clear()
    ordered = [field for field in fields if field in excluded]
    settings = dict(_state_get("settings", "SETTINGS"))
    views = dict(settings.get("column_views") or {})
    views[json.dumps([file_token(_state_get("source", "SOURCE")),
                      _state_get("selected_sheet", "SELECTED_SHEET"),
                      _state_get("header_row", "HEADER_ROW")])] = ordered
    settings.update({"excluded_columns": ordered, "column_views": views})
    selection = _state_get("selection", "SELECTION")
    selection.parent.mkdir(parents=True, exist_ok=True)
    pending = selection.with_name(selection.name + ".tmp")
    pending.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    os.replace(pending, selection)
    current_settings = _state_get("settings", "SETTINGS")
    current_settings.clear()
    current_settings.update(settings)
    _state_set("excluded_columns", "EXCLUDED_COLUMNS", excluded)
    _state_set("fields", "FIELDS", current_table()[1])


def domain(value: str) -> str:
    value = value.strip()
    if "@" in value:
        return value.rsplit("@", 1)[-1].lower()
    parsed = urllib.parse.urlsplit(value if "://" in value else "https://" + value)
    return (parsed.hostname or "").lower().removeprefix("www.")


def is_linkedin(value: str) -> bool:
    host = domain(value)
    return host == "linkedin.com" or host.endswith(".linkedin.com")


def valid_date(value: str) -> bool:
    try:
        datetime.fromisoformat(value)
        return True
    except ValueError:
        pass
    parts = value.split("/")
    if len(parts) != 3 or not all(x.isdigit() for x in parts):
        return False
    a, b, year = map(int, parts)
    for month, day in ((a, b), (b, a)):
        try:
            datetime(year, month, day)
            return True
        except ValueError:
            pass
    return False


def format_result(field: str, value: str, row: dict) -> tuple[str, str]:
    if missing(value):
        return "missing", "No usable value supplied"
    value = value.strip()
    if value.casefold().startswith("not verified"):
        return "needs_review", "Value itself says it has not been verified"
    kind = field_kind(field)
    if kind == "date":
        return ("format_valid", "Entry date parses, but the original entry log is needed to confirm it; format may be ambiguous") if valid_date(value) else ("invalid", "Entry date cannot be parsed")
    if kind in ("companyemail", "owneremail"):
        return ("format_valid", "Email syntax is valid") if EMAIL_RE.fullmatch(value) else ("invalid", "Invalid email syntax")
    if kind in ("companyphone", "ownerphone"):
        return ("format_valid", "Phone syntax is plausible") if PHONE_RE.fullmatch(value) else ("invalid", "Invalid phone syntax or a non-phone value")
    if kind in ("companywebsite", "linkedincompany", "linkedinowner"):
        parsed = urllib.parse.urlsplit(value if "://" in value else "https://" + value)
        good = parsed.scheme in ("http", "https") and bool(parsed.hostname) and "." in parsed.hostname
        if good and kind.startswith("linkedin") and not is_linkedin(value):
            good = False
        return ("format_valid", "URL syntax is valid") if good else ("invalid", "Invalid URL or wrong site for LinkedIn field")
    if kind == "companyemaildomain":
        if not DOMAIN_RE.fullmatch(value):
            return "invalid", "Invalid domain or spreadsheet error"
        email = row_value(row, "companyemail")
        if not missing(email) and EMAIL_RE.fullmatch(email.strip()):
            if domain(email) != value.lower().removeprefix("www."):
                return "conflict", "Does not match the company email domain"
            return "consistent", "Matches the company email domain"
        return "format_valid", "Domain syntax is valid"
    if kind == "zipcode":
        country = row_value(row, "companycountry").strip().upper()
        if country in ("USA", "UNITED STATES", "US") or (missing(country) and is_us_state(row_value(row, "state"))):
            return ("format_valid", "US ZIP syntax is valid") if ZIP_RE.fullmatch(value) else ("invalid", "Invalid US ZIP syntax")
    if kind == "internal":
        return "internal_unverified", "Unmapped or internal field; no public source rule is assigned"
    return "present", "Value is present; no independent confirmation yet"


def reference_key(row: dict) -> tuple[str, str, str]:
    name = norm(row_value(row, "companyname"))
    city = norm(row_value(row, "city"))
    state = norm(row_value(row, "state"))
    if city and state:
        return name, city, state
    return name, domain(row_value(row, "companywebsite")), norm(row_value(row, "companycountry"))


def read_source() -> list[dict]:
    return current_table()[2]


def read_reference() -> dict[tuple[str, str, str], list[dict]]:
    reference = _state_get("reference", "REFERENCE")
    if not reference.exists():
        return {}
    with reference.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
    result: dict[tuple[str, str, str], list[dict]] = {}
    for row in rows:
        key = reference_key(row)
        if all(key):
            result.setdefault(key, []).append(row)
    return result


def read_public_findings() -> dict[tuple[int, str], dict]:
    source = _state_get("source", "SOURCE")
    public_findings = _state_get("public_findings", "PUBLIC_FINDINGS")
    if not source.exists() or not public_findings.exists() or hashlib.sha256(source.read_bytes()).hexdigest() != OLD_SOURCE_HASH:
        return {}
    findings = json.loads(public_findings.read_text(encoding="utf-8"))
    return {(int(item["row_id"]), item["field"]): item for item in findings}


def public_finding_for_check(check: dict, saved: dict | None = None) -> dict | None:
    """Use this run's website evidence for the public finding displayed/exported."""
    status = check["status"]
    evidence = check.get("evidence", "")
    corrected = check.get("corrected_value", "")
    if evidence.startswith(("https://", "http://")):
        if corrected:
            verdict, observed = "conflict_website", corrected
        elif status == "website_filled":
            verdict, observed = "website_filled", check["value"]
        elif status in ("public_mention", "structured_match", "reachable"):
            verdict, observed = status, check["value"]
        else:
            verdict, observed = "needs_review", ""
        return {"verdict": verdict, "observed": observed,
                "note": check["reason"], "sources": [evidence]}
    if saved:
        return saved
    if status in ("invalid", "missing", "conflict", "fetch_failed", "needs_review"):
        return {"verdict": "not_found", "observed": "",
                "note": "No verified public replacement is available for this field.", "sources": []}
    return None


class TextOnly(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.links: list[tuple[str, str]] = []
        self._anchor: list[int] = []
        self.jsonld: list[str] = []
        self._jsonld_parts: list[str] | None = None
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("br", "p", "div", "address", "li", "section", "footer") and not self.skip:
            self.parts.append("\n")
        if tag == "a":
            properties = dict(attrs)
            href = properties.get("href", "")
            self.links.append((href, " ".join(filter(None, (properties.get("aria-label"), properties.get("title"))))))
            self._anchor.append(len(self.links) - 1)
        if tag == "img" and not self.skip:
            properties = dict(attrs)
            label = " ".join(filter(None, (properties.get("alt"), properties.get("title"))))
            src = properties.get("src", "")
            if re.search(r"google[-_\s]*play|app[-_\s]*store|android|iphone|ios", src, re.I):
                label += " " + src
            if label:
                self.parts.append(label)
                if self._anchor:
                    index = self._anchor[-1]
                    href, existing = self.links[index]
                    self.links[index] = (href, existing + " " + label)
        if tag == "script" and dict(attrs).get("type", "").casefold() == "application/ld+json":
            self._jsonld_parts = []
        if tag in ("script", "style", "noscript"):
            self.skip += 1

    def handle_endtag(self, tag):
        if tag in ("p", "div", "address", "li", "section", "footer") and not self.skip:
            self.parts.append("\n")
        if tag == "a" and self._anchor:
            self._anchor.pop()
        if tag == "script" and self._jsonld_parts is not None:
            self.jsonld.append("".join(self._jsonld_parts))
            self._jsonld_parts = None
        if tag in ("script", "style", "noscript") and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if self._jsonld_parts is not None:
            self._jsonld_parts.append(data)
        if not self.skip:
            self.parts.append(data)
            if self._anchor:
                index = self._anchor[-1]
                href, label = self.links[index]
                self.links[index] = (href, label + " " + data)


def public_url(url: str) -> bool:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    try:
        answers = socket.getaddrinfo(parsed.hostname, None)
        return bool(answers) and all(ipaddress.ip_address(item[4][0]).is_global for item in answers)
    except (OSError, ValueError):
        return False


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        if not public_url(newurl):
            raise urllib.error.URLError("Blocked non-public redirect")
        return super().redirect_request(request, fp, code, msg, headers, newurl)


OPENER = urllib.request.build_opener(SafeRedirect())


def flatten_jsonld(value):
    if isinstance(value, list):
        for item in value:
            yield from flatten_jsonld(item)
    elif isinstance(value, dict):
        if any(key in value for key in ("@type", "name", "address", "telephone")):
            yield value
        for key in ("@graph", "mainEntity", "itemListElement"):
            if key in value:
                yield from flatten_jsonld(value[key])


def fetch_page(url: str) -> tuple[str, str, list[tuple[str, str]], list[dict], str]:
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    if not public_url(url):
        return "", "", [], [], "Website URL is not a resolvable public address"
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "SalonVerifier/1.0 (+local review)"})
        with OPENER.open(request, timeout=6) as response:
            content_type = response.headers.get("Content-Type", "")
            if "text/html" not in content_type and "text/plain" not in content_type:
                return "", response.geturl(), [], [], "Website did not return text or HTML"
            # Builder-generated pages can put the visible footer after large
            # inline style/script blocks. Keep the read bounded without cutting
            # off ordinary Wix contact/address content.
            raw = response.read(1_500_000)
            charset = response.headers.get_content_charset() or "utf-8"
            parser = TextOnly()
            parser.feed(raw.decode(charset, errors="replace"))
            structured = []
            for block in parser.jsonld:
                try:
                    structured.extend(flatten_jsonld(json.loads(block)))
                except json.JSONDecodeError:
                    continue
            return html.unescape(" ".join(parser.parts)), response.geturl(), parser.links, structured, ""
    except (OSError, ValueError, UnicodeError, urllib.error.URLError) as exc:
        return "", "", [], [], f"Website fetch failed: {type(exc).__name__}"


PAGE_WORDS = ("contact", "location", "about", "team", "staff", "book", "appointment")
BOOKING_WORDS = ("book now", "book online", "book appointment", "schedule online", "appointments", "reserve now")
BOOKING_HOSTS = ("glossgenius.com", "fresha.com", "vagaro.com", "booksy.com", "schedulicity.com")


def fetch_website(url: str, loader=fetch_page, *, max_pages: int = 4) -> dict:
    """Crawl homepage and up to three relevant same-site pages, keeping source URLs."""
    text, final_url, links, structured, error = loader(url)
    if not final_url:
        return {"pages": [], "links": [], "contact_links": [], "structured": [], "error": error}
    pages = [{"url": final_url, "text": text}]
    records = [{"url": final_url, "data": item} for item in structured]
    found_links: list[dict] = []
    contact_links: list[dict] = []
    root_host = domain(final_url)
    candidates = []
    seen = {final_url.rstrip("/")}

    def collect(base: str, page_links: list[tuple[str, str]]):
        for href, label in page_links:
            if href.casefold().startswith(("mailto:", "tel:")):
                contact_links.append({"url": href, "label": " ".join(label.split()), "page": base})
                continue
            target = urllib.parse.urljoin(base, href)
            parsed = urllib.parse.urlsplit(target)
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                continue
            # Preserve functional app IDs and booking selections; strip only the fragment.
            target = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, ""))
            label = " ".join(label.split())
            found_links.append({"url": target, "label": label, "page": base})
            if domain(target) == root_host and target.rstrip("/") not in seen:
                if any(word in (parsed.path + " " + label).casefold() for word in PAGE_WORDS):
                    candidates.append(target)

    collect(final_url, links)
    priority = lambda target: (0 if "contact" in target.casefold() else
                               1 if any(word in target.casefold() for word in ("about", "team", "staff")) else 2)
    for target in sorted(dict.fromkeys(candidates), key=priority):
        if len(pages) >= max_pages:
            break
        if target.rstrip("/") in seen:
            continue
        seen.add(target.rstrip("/"))
        sub_text, sub_url, sub_links, sub_structured, _ = loader(target)
        if sub_url and domain(sub_url) == root_host and sub_text:
            pages.append({"url": sub_url, "text": sub_text})
            records.extend({"url": sub_url, "data": item} for item in sub_structured)
            collect(sub_url, sub_links)
    return {"pages": pages, "links": found_links, "contact_links": contact_links,
            "structured": records, "error": error}


def location_hint(row: dict) -> str:
    name = row_value(row, "companyname").strip()
    parts = re.split(r"\s+[—–-]\s+", name)
    return parts[-1].strip() if len(parts) > 1 else row_value(row, "city").strip()


def mentions_location(value: str, location: str) -> bool:
    words = re.findall(r"\w+", location.casefold())
    return bool(words and re.search(r"(?<!\w)" + r"[\W_]+".join(map(re.escape, words)) + r"(?!\w)", value.casefold()))


def requires_location_match(row: dict, site: dict) -> bool:
    name = row_value(row, "companyname")
    city = row_value(row, "city")
    return bool(site.get("requires_location_match") or re.search(r"\s+[—–-]\s+", name)
                or (city and mentions_location(name, city)))


def location_page_url(row: dict, site: dict) -> str | None:
    """Find a same-host official page naming this specific branch, not a directory."""
    if not site.get("pages"):
        return None
    hint = location_hint(row)
    if not hint:
        return None
    root_host = domain(site["pages"][0]["url"])
    choices = {}
    links = list(site.get("links", [])) + [
        {"url": site["pages"][0]["url"], "label": ""}]
    for link in links:
        parsed = urllib.parse.urlsplit(link["url"])
        path = urllib.parse.unquote(parsed.path)
        if domain(link["url"]) != root_host or not path.strip("/"):
            continue
        if norm(path) in {"locations", "location", "salons", "stores", "branches", "contact", "contactus", "about", "aboutus", "book", "booking", "storelocator"}:
            continue
        if re.search(r"(?:^|/)(?:team|staff|blog|news|careers?|shop|privacy|terms)(?:[-/]|$)", path, re.I):
            continue
        if re.search(r"(?:team|staff)", path, re.I):
            continue
        label = link.get("label", "")
        if mentions_location(label, hint) or mentions_location(path.replace("/", " "), hint):
            url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
            score = (0 if norm(label) == norm(hint) else 1, len(path))
            choices[url] = min(choices.get(url, score), score)
    return min(choices, key=lambda url: choices[url]) if choices else None


def location_site(site: dict, url: str) -> dict | None:
    """Restrict branch evidence to that page; never mix in another branch/footer."""
    expected = urllib.parse.urlsplit(url).path.rstrip("/")
    page = next((page for page in site.get("pages", [])
                 if domain(page["url"]) == domain(url)
                 and urllib.parse.urlsplit(page["url"]).path.rstrip("/") == expected), None)
    if not page:
        return None
    return {"pages": [page], "links": [item for item in site.get("links", []) if item.get("page") == page["url"]],
            "contact_links": [item for item in site.get("contact_links", []) if item.get("page") == page["url"]],
            "structured": [item for item in site.get("structured", []) if item["url"] == page["url"]],
            "error": site.get("error", ""), "requires_location_match": True, "location_page": page["url"]}


def structured_location_matches(row: dict, data: dict, site: dict) -> bool:
    if not requires_location_match(row, site):
        return True
    address = data.get("address")
    address = address if isinstance(address, dict) else {}
    city = norm(row_value(row, "city"))
    locality = norm(str(address.get("addressLocality", "")))
    if city and locality and city != locality:
        return False
    hint = location_hint(row)
    named_branch = mentions_location(str(data.get("name", "")), hint)
    if site.get("location_page"):
        declared = str(data.get("url") or data.get("@id") or "")
        declared_path = urllib.parse.urlsplit(declared).path.rstrip("/")
        page_path = urllib.parse.urlsplit(site["location_page"]).path.rstrip("/")
        if declared and declared_path != page_path and not named_branch:
            return False
        return bool(locality or named_branch or declared_path == page_path)
    if hint and norm(hint) != city:
        return named_branch and (not city or locality == city)
    return bool(city and locality == city)


_ADDRESS_ABBREV = {
    "street": "st", "avenue": "ave", "road": "rd", "boulevard": "blvd",
    "drive": "dr", "lane": "ln", "court": "ct", "circle": "cir",
    "parkway": "pkwy", "place": "pl", "terrace": "ter", "highway": "hwy",
    "trail": "trl", "floor": "fl", "building": "bldg", "plaza": "plz",
    "square": "sq", "center": "ctr",
    "suite": "ste", "apartment": "apt", "north": "n", "south": "s",
    "east": "e", "west": "w", "northeast": "ne", "northwest": "nw",
    "southeast": "se", "southwest": "sw",
}


def _address_tokens(value: str) -> list[str]:
    return [_ADDRESS_ABBREV.get(word, word) for word in re.findall(r"[a-z0-9]+", value.casefold())]


def same_website_value(kind: str, supplied: str, observed: str) -> bool:
    if kind.endswith("email"):
        return supplied.strip().casefold() == observed.strip().casefold()
    if kind.endswith("phone"):
        def digits(value):
            value = re.sub(r"\D", "", value)
            return value[1:] if len(value) == 11 and value.startswith("1") else value
        return digits(supplied) == digits(observed)
    if kind in ("linkedincompany", "linkedinowner"):
        def profile(value):
            parsed = urllib.parse.urlsplit(value if "://" in value else "https://" + value)
            return domain(value), parsed.path.rstrip("/").casefold()
        return profile(supplied) == profile(observed)
    if kind == "companycountry":
        aliases = {"usa": "us", "unitedstates": "us", "unitedstatesofamerica": "us",
                   "can": "ca", "canada": "ca", "uk": "gb", "gbr": "gb", "unitedkingdom": "gb"}
        return aliases.get(norm(supplied), norm(supplied)) == aliases.get(norm(observed), norm(observed))
    if kind == "state":
        regions = (
            "Alabama:AL|Alaska:AK|Arizona:AZ|Arkansas:AR|California:CA|Colorado:CO|Connecticut:CT|"
            "Delaware:DE|Florida:FL|Georgia:GA|Hawaii:HI|Idaho:ID|Illinois:IL|Indiana:IN|Iowa:IA|"
            "Kansas:KS|Kentucky:KY|Louisiana:LA|Maine:ME|Maryland:MD|Massachusetts:MA|Michigan:MI|"
            "Minnesota:MN|Mississippi:MS|Missouri:MO|Montana:MT|Nebraska:NE|Nevada:NV|New Hampshire:NH|"
            "New Jersey:NJ|New Mexico:NM|New York:NY|North Carolina:NC|North Dakota:ND|Ohio:OH|Oklahoma:OK|"
            "Oregon:OR|Pennsylvania:PA|Rhode Island:RI|South Carolina:SC|South Dakota:SD|Tennessee:TN|"
            "Texas:TX|Utah:UT|Vermont:VT|Virginia:VA|Washington:WA|West Virginia:WV|Wisconsin:WI|"
            "Wyoming:WY|District of Columbia:DC|Alberta:AB|British Columbia:BC|Manitoba:MB|New Brunswick:NB|"
            "Newfoundland and Labrador:NL|Nova Scotia:NS|Ontario:ON|Prince Edward Island:PE|Quebec:QC|"
            "Saskatchewan:SK|Northwest Territories:NT|Nunavut:NU|Yukon:YT"
        )
        aliases = {}
        for region in regions.split("|"):
            name, code = region.split(":")
            for label in (name, code, name + code):
                aliases[norm(label)] = code.casefold()
        return aliases.get(norm(supplied), norm(supplied)) == aliases.get(norm(observed), norm(observed))
    if kind == "zipcode" and all(re.fullmatch(r"\d{5}(?:-\d{4})?", value.strip()) for value in (supplied, observed)):
        return supplied.strip()[:5] == observed.strip()[:5]
    if kind == "companyaddress":
        left, right = _address_tokens(supplied), _address_tokens(observed)
        shorter, longer = sorted((left, right), key=len)
        return left == right or (len(shorter) >= 3 and shorter == longer[:len(shorter)])
    return norm(supplied) == norm(observed)


def website_fills(row: dict, site: dict) -> dict[str, tuple[str, str]]:
    """Return only unambiguous values from the supplied business website."""
    choices: dict[str, list[tuple[int, str, str]]] = {}

    def offer(kind: str, value, url: str, priority: int):
        if isinstance(value, list):
            for item in value:
                offer(kind, item, url, priority)
            return
        if not isinstance(value, (str, int, float)):
            return
        value = str(value).strip()
        if missing(value):
            return
        if kind in ("companyemail", "owneremail") and not EMAIL_RE.fullmatch(value):
            return
        if kind in ("companyphone", "ownerphone") and not PHONE_RE.fullmatch(value):
            return
        if kind in ("linkedincompany", "linkedinowner"):
            parsed = urllib.parse.urlsplit(value)
            if not parsed.hostname or not is_linkedin(value):
                return
        if kind == "zipcode" and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 -]{2,11}", value):
            return
        choices.setdefault(kind, []).append((priority, value, url))

    brand = norm(re.split(r"\s+[—–-]\s+", row_value(row, "companyname"), maxsplit=1)[0])
    row_city = norm(row_value(row, "city"))
    locations = set()
    for record in site.get("structured", []):
        data = record["data"]
        name = norm(str(data.get("name", "")))
        address = data.get("address")
        if (brand and name and difflib.SequenceMatcher(None, brand, name).ratio() >= 0.70
                and isinstance(address, dict)):
            location = tuple(norm(str(address.get(key, ""))) for key in
                             ("streetAddress", "addressLocality", "addressRegion", "postalCode"))
            if any(location):
                locations.add(location)
    single_location = len(locations) == 1
    for record in site.get("structured", []):
        data = record["data"]
        types = data.get("@type", "")
        if isinstance(types, list):
            types = " ".join(map(str, types))
        if "person" in str(types).casefold():
            title = str(data.get("jobTitle", "")).casefold()
            if any(word in title for word in ("owner", "founder", "proprietor")):
                offer("ownername", data.get("name"), record["url"], 0)
                offer("owneremail", data.get("email"), record["url"], 0)
                offer("ownerphone", data.get("telephone"), record["url"], 0)
                for link in data.get("sameAs", []) if isinstance(data.get("sameAs"), list) else [data.get("sameAs")]:
                    if isinstance(link, str) and "/in/" in link.casefold():
                        offer("linkedinowner", link, record["url"], 0)
            continue
        name = norm(str(data.get("name", "")))
        if not brand or not name or difflib.SequenceMatcher(None, brand, name).ratio() < 0.70:
            continue
        address = data.get("address", {})
        if not isinstance(address, dict):
            address = {}
        locality = norm(str(address.get("addressLocality", "")))
        same_location = (single_location or not (row_city and locality and row_city != locality)) and structured_location_matches(row, data, site)
        offer("companyname", data.get("name"), record["url"], 0)
        if same_location:
            offer("companyemail", data.get("email"), record["url"], 0)
            offer("companyphone", data.get("telephone"), record["url"], 0)
            if isinstance(data.get("address"), str):
                for address_value in addresses(data["address"], city=row_value(row, "city")):
                    offer("companyaddress", address_value, record["url"], 0)
                for rec in address_records(data["address"], city=row_value(row, "city"), state=row_value(row, "state")):
                    if rec["zipcode"]:
                        offer("zipcode", rec["zipcode"], record["url"], 0)
                    if rec["state"]:
                        offer("state", rec["state"], record["url"], 0)
                    if rec["city"]:
                        offer("city", rec["city"], record["url"], 0)
            for kind, key in (("companyaddress", "streetAddress"), ("city", "addressLocality"),
                              ("state", "addressRegion"), ("zipcode", "postalCode"),
                              ("companycountry", "addressCountry")):
                offer(kind, address.get(key), record["url"], 0)
            if not address.get("postalCode") and isinstance(address.get("streetAddress"), str):
                for found_zip in postal_codes(address["streetAddress"], city=row_value(row, "city"), state=row_value(row, "state")):
                    offer("zipcode", found_zip, record["url"], 0)
        for link in data.get("sameAs", []) if isinstance(data.get("sameAs"), list) else [data.get("sameAs")]:
            if isinstance(link, str) and "/company/" in link.casefold():
                offer("linkedincompany", link, record["url"], 0)

    city = row_value(row, "city").strip()
    hint = location_hint(row)
    strict_location = requires_location_match(row, site)
    city_pattern = r"(?<!\w)" + r"[\W_]+".join(re.escape(word) for word in city.split()) + r"(?!\w)" if city else None
    for link in site.get("contact_links", []):
        href = link["url"]
        if href.casefold().startswith("mailto:"):
            offer("companyemail", urllib.parse.unquote(href[7:].split("?", 1)[0]), link["page"], 1)
        elif href.casefold().startswith("tel:"):
            label = link.get("label", "")
            # Explicit branch labels outrank unrelated branches and staff mobiles.
            priority = (0 if mentions_location(label, hint) else
                        1 if re.search(r"\b(call|phone|telephone|contact)\b", label, re.I) else 2)
            if strict_location and not site.get("location_page") and priority != 0:
                continue
            offer("companyphone", urllib.parse.unquote(href[4:].split("?", 1)[0]), link["page"], priority)
    for link in site.get("links", []):
        href = link["url"]
        if "/company/" in href.casefold() and is_linkedin(href):
            offer("linkedincompany", href, link["page"], 1)
        if "/in/" in href.casefold() and any(word in link["label"].casefold() for word in ("owner", "founder", "proprietor")):
            offer("linkedinowner", href, link["page"], 1)

    if not choices.get("companyemail"):
        for page in site.get("pages", []):
            for email in set(re.findall(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", page["text"], re.I)):
                if domain(email) == domain(page["url"]):
                    offer("companyemail", email, page["url"], 2)
    if not choices.get("companyphone") and (not strict_location or site.get("location_page")):
        for page in site.get("pages", []):
            for phone in set(re.findall(r"(?:\+?1[\s().-]*)?\(?\d{3}\)?[\s().-]*\d{3}[\s().-]*\d{4}", page["text"])):
                offer("companyphone", phone, page["url"], 2)

    if not choices.get("companyaddress"):
        for page in site.get("pages", []):
            page_links = [link for link in site.get("links", []) if link.get("page") == page["url"]]
            for address_value in addresses(page["text"], page_links, row_value(row, "city")):
                matched_city = bool(city_pattern and re.search(city_pattern, address_value, re.I))
                if strict_location and not site.get("location_page") and not matched_city:
                    continue
                if (strict_location and not site.get("location_page") and norm(hint) != norm(city)
                        and not mentions_location(address_value, hint)):
                    continue
                priority = 0 if matched_city else 1
                offer("companyaddress", address_value, page["url"], priority)

    if not choices.get("zipcode"):
        row_address = row_value(row, "companyaddress")
        row_state = row_value(row, "state")
        for page in site.get("pages", []):
            page_links = [link for link in site.get("links", []) if link.get("page") == page["url"]]
            records = address_records(page["text"], page_links, city, row_state)
            page_zips = False
            for rec in records:
                if not rec["zipcode"]:
                    continue
                matched_city = bool(city_pattern and re.search(city_pattern, rec["address"], re.I))
                if strict_location and not site.get("location_page") and not matched_city:
                    continue
                if (strict_location and not site.get("location_page") and norm(hint) != norm(city)
                        and not mentions_location(rec["address"], hint)):
                    continue
                street_match = bool(row_address and not missing(row_address) and same_website_value("companyaddress", row_address, rec["street"]))
                priority = 0 if (street_match and (matched_city or not city)) else (1 if matched_city else 2)
                offer("zipcode", rec["zipcode"], page["url"], priority)
                if rec["state"] and not choices.get("state"):
                    offer("state", rec["state"], page["url"], priority)
                page_zips = True
            if not page_zips:
                if strict_location and not site.get("location_page") and not (city and mentions_location(page["text"], city)):
                    continue
                if strict_location and not site.get("location_page") and norm(hint) != norm(city) and not mentions_location(page["text"], hint):
                    continue
                for found_zip in postal_codes(page["text"], page_links, city, row_state):
                    offer("zipcode", found_zip, page["url"], 2)

    fills = {}
    for kind, candidates in choices.items():
        best = min(item[0] for item in candidates)
        winners = [item for item in candidates if item[0] == best]
        representative = winners[0]
        if all(same_website_value(kind, left[1], right[1])
               for index, left in enumerate(winners) for right in winners[index + 1:]):
            fills[kind] = (representative[1], representative[2])
    return fills


def structured_evidence(field: str, value: str, row: dict, site: dict) -> tuple[str, str, str] | None:
    kind = field_kind(field)
    relevant = {"companyname", "companyemail", "companyphone", "companyaddress",
                "city", "state", "zipcode", "industry"}
    if kind not in relevant:
        return None
    brand = norm(re.split(r"\s+[—–-]\s+", row_value(row, "companyname"), maxsplit=1)[0])
    for record in site.get("structured", []):
        data = record["data"]
        name = norm(str(data.get("name", "")))
        if not brand or not name or difflib.SequenceMatcher(None, brand, name).ratio() < 0.70:
            continue
        if kind in ("companyphone", "companyaddress", "city", "state", "zipcode") and not structured_location_matches(row, data, site):
            continue
        address = data.get("address", {})
        if not isinstance(address, dict):
            address = {}
        locality = str(address.get("addressLocality", ""))
        if kind in ("companyaddress", "city", "state", "zipcode"):
            row_city = row_value(row, "city")
            if row_city and locality and norm(row_city) != norm(locality):
                continue
        observed = {
            "companyname": data.get("name", ""),
            "companyemail": data.get("email", ""),
            "companyphone": data.get("telephone", ""),
            "companyaddress": address.get("streetAddress", ""),
            "city": locality,
            "state": address.get("addressRegion", ""),
            "zipcode": address.get("postalCode", ""),
            "industry": data.get("@type", ""),
        }[kind]
        if isinstance(observed, list):
            observed = ", ".join(map(str, observed))
        observed = str(observed).strip()
        if not observed:
            continue
        if kind in ("companyphone", "ownerphone"):
            same = re.sub(r"\D", "", value)[-10:] == re.sub(r"\D", "", observed)[-10:]
        elif kind == "companyname":
            same = difflib.SequenceMatcher(None, brand, norm(observed)).ratio() >= 0.70
        elif kind == "industry":
            same = "salon" in value.casefold() and "salon" in observed.casefold() and "supplier" not in value.casefold()
        elif kind in ("companyaddress", "zipcode", "state", "companycountry", "city"):
            same = same_website_value(kind, value, observed)
        else:
            same = norm(value) == norm(observed)
        if same:
            return "structured_match", f"Matches structured business data: {observed[:100]}", record["url"]
        if kind in ("companyaddress", "zipcode", "city", "industry"):
            return "needs_review", f"Structured business data lists {observed[:100]}", record["url"]
    return None


def evidence_for(field: str, value: str, row: dict, site: dict) -> tuple[str, str, str] | None:
    pages = site["pages"]
    links = site["links"]
    kind = field_kind(field)
    if kind == "companywebsite":
        if pages and pages[0]["text"]:
            return "reachable", "Website returned a readable page", pages[0]["url"]
        return "fetch_failed", site["error"] or "Website returned no readable text", ""
    if kind in ("linkedincompany", "linkedinowner"):
        supplied = value.rstrip("/").casefold()
        for link in links:
            if link["url"].rstrip("/").casefold() == supplied:
                return "public_mention", "LinkedIn URL is linked from the supplied company site", link["page"]
        return None
    if kind == "painareas":
        lower = value.casefold()
        if "booking" in lower and ("no " in lower or "needs " in lower):
            for link in links:
                label = link["label"].casefold()
                host = domain(link["url"])
                if any(word in label for word in BOOKING_WORDS) or any(host.endswith(x) for x in BOOKING_HOSTS):
                    return "needs_review", "A booking link exists; review the booking claim in this cell", link["url"]
        return None
    structured = structured_evidence(field, value, row, site)
    if structured:
        return structured
    if kind not in {"companyname", "companyemail", "ownername", "owneremail", "ownerphone",
                    "companyphone", "companyaddress", "city", "state", "zipcode"}:
        return None
    if kind in ("companyphone", "ownerphone"):
        digits = re.sub(r"\D", "", value)
        if len(digits) < 10:
            return None
        if kind == "companyphone" and requires_location_match(row, site) and not site.get("location_page"):
            for link in site.get("contact_links", []):
                if (link["url"].lower().startswith("tel:") and mentions_location(link.get("label", ""), location_hint(row))
                        and same_website_value(kind, value, urllib.parse.unquote(link["url"][4:].split("?", 1)[0]).strip())):
                    return "public_mention", "Phone is explicitly labelled for this location", link["page"]
            return None
        for page in pages:
            for phone in re.findall(r"(?:\+?1[\s().-]*)?\(?\d{3}\)?[\s().-]*\d{3}[\s().-]*\d{4}", page["text"]):
                candidate = re.sub(r"\D", "", phone)
                if candidate[-10:] == digits[-10:]:
                    return "public_mention", "Phone number appears on a company website page", page["url"]
        return None
    if kind == "companyaddress":
        city_val = row_value(row, "city")
        state_val = row_value(row, "state")
        strict_loc = requires_location_match(row, site) and not site.get("location_page")
        hint_val = location_hint(row)
        value_tokens = _address_tokens(value)
        for page in pages:
            page_links = [link for link in links if link.get("page") == page["url"]]
            for rec in address_records(page["text"], page_links, city_val, state_val):
                if strict_loc and city_val and not mentions_location(rec["address"], city_val):
                    continue
                if strict_loc and norm(hint_val) != norm(city_val) and not mentions_location(rec["address"], hint_val):
                    continue
                if same_website_value("companyaddress", value, rec["address"]) or same_website_value("companyaddress", value, rec["street"]):
                    return "public_mention", "Address matches a company website page or map link", page["url"]
            if len(value_tokens) >= 3:
                if strict_loc and not mentions_location(page["text"], hint_val):
                    continue
                page_tokens = _address_tokens(page["text"])
                span = len(value_tokens)
                if any(page_tokens[i:i + span] == value_tokens for i in range(len(page_tokens) - span + 1)):
                    return "public_mention", "Address appears on a company website page", page["url"]
        return None
    if kind == "zipcode":
        city_val = row_value(row, "city")
        state_val = row_value(row, "state")
        strict_loc = requires_location_match(row, site) and not site.get("location_page")
        hint_val = location_hint(row)
        clean_zip = value.strip()
        for page in pages:
            page_links = [link for link in links if link.get("page") == page["url"]]
            for rec in address_records(page["text"], page_links, city_val, state_val):
                if not rec["zipcode"]:
                    continue
                if strict_loc and city_val and not mentions_location(rec["address"], city_val):
                    continue
                if strict_loc and norm(hint_val) != norm(city_val) and not mentions_location(rec["address"], hint_val):
                    continue
                if same_website_value("zipcode", clean_zip, rec["zipcode"]):
                    return "public_mention", "ZIP/postal code appears with a business address on the website", page["url"]
            if not (strict_loc and not mentions_location(page["text"], hint_val)):
                for found_zip in postal_codes(page["text"], page_links, city_val, state_val):
                    if same_website_value("zipcode", clean_zip, found_zip):
                        return "public_mention", "ZIP/postal code appears with a business address on the website", page["url"]
                stripped = re.sub(r"(?<!\d)(?:\+?1[\s().-]*)?\(?\d{3}\)?[\s().-]*\d{3}[\s().-]*\d{4}(?!\d)", " ", page["text"])
                if re.fullmatch(r"\d{5}(?:-\d{4})?", clean_zip):
                    pattern = r"(?<!\d)" + re.escape(clean_zip[:5]) + r"(?:-\d{4})?(?!\d)"
                elif len(norm(clean_zip)) >= 5:
                    pattern = r"\b" + re.escape(clean_zip) + r"\b"
                else:
                    pattern = ""
                if pattern and (not city_val or mentions_location(stripped, city_val)) and re.search(pattern, stripped, re.I):
                    return "public_mention", "ZIP/postal code appears on a company website page", page["url"]
        return None
    needle = norm(value)
    if kind == "companyname":
        needle = norm(re.split(r"\s+[—–-]\s+", value, maxsplit=1)[0])
    if len(needle) < 5:
        return None
    for page in pages:
        if needle in norm(page["text"]):
            return "public_mention", "Value appears on a company website page", page["url"]
    return None


DB_SCHEMA_LOCK = threading.Lock()


def connect() -> sqlite3.Connection:
    db = _state_get("db", "DB")
    schema_lock = _state_get("db_schema_lock", "DB_SCHEMA_LOCK")
    db.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    with schema_lock:
        connection.execute("CREATE TABLE IF NOT EXISTS checks (row_id INTEGER, field TEXT, value TEXT, status TEXT, reason TEXT, evidence TEXT, corrected_value TEXT NOT NULL DEFAULT '', PRIMARY KEY (row_id, field))")
        if "corrected_value" not in {column[1] for column in connection.execute("PRAGMA table_info(checks)")}:
            connection.execute("ALTER TABLE checks ADD COLUMN corrected_value TEXT NOT NULL DEFAULT ''")
    connection.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    return connection


JOB = {"state": "idle", "done": 0, "total": 0, "phase": "", "websites_done": 0,
       "websites_total": 0, "error": ""}
JOB_LOCK = threading.RLock()
STOP_EVENT = threading.Event()
QUALITY_CACHE = {}
QUALITY_LOCK = threading.Lock()
WORKSPACE_MANAGER = workspaces.WorkspaceManager(sys.modules[__name__])


def quality_summary(rows, source_hash, reference_hash, meta, job, stale, connection, counts):
    with _state_get("quality_lock", "QUALITY_LOCK"):
        return _quality_summary(rows, source_hash, reference_hash, meta, job, stale, connection, counts)


def _quality_summary(rows, source_hash, reference_hash, meta, job, stale, connection, counts):
    quality_cache = _state_get("quality_cache", "QUALITY_CACHE")
    fields = _state_get("fields", "FIELDS")
    baseline_key = (source_hash, quality_scoring.VERSION)
    if quality_cache.get("baseline_key") != baseline_key:
        quality_cache.clear()
        roles = {field: field_kind(field) for field in fields}
        quality_cache.update(baseline_key=baseline_key, roles=roles,
                             before=quality_scoring.snapshot(rows, fields, roles, missing, format_result))
    before = quality_cache["before"]
    if not rows or not fields:
        state = "empty"
    elif job["state"] == "running" and not job.get("phase", "").startswith("radar"):
        state = "running"
    elif job["state"] == "error" and not job.get("phase", "").startswith("radar"):
        state = "error"
    elif stale:
        state = "stale"
    elif meta.get("verification_state", "complete") != "complete" or not meta.get("completed_at") or sum(counts.values()) != len(rows) * len(fields):
        state = "not_run"
    else:
        state = "complete"
    report = {"version": quality_scoring.VERSION, "state": state, "weights": quality_scoring.WEIGHTS,
              "before": before, "after": None, "with_suggestions": None, "gain": None, "changes": None,
              "completed_at": meta.get("completed_at") if state == "complete" else None}
    if state == "complete":
        key = (source_hash, reference_hash, meta.get("completed_at"), quality_scoring.VERSION)
        if quality_cache.get("comparison_key") != key:
            checks = [dict(check) for check in connection.execute(
                "SELECT row_id, field, value, status, reason, evidence, corrected_value FROM checks")]
            quality_cache.update(comparison_key=key, comparison=quality_scoring.comparison(
                rows, fields, quality_cache["roles"], missing, format_result, checks, before))
        report.update(quality_cache["comparison"])
    return report


def set_job(**values):
    with _state_get("job_lock", "JOB_LOCK"):
        _state_get("job", "JOB").update(values)


def verify_row(row_id: int, row: dict, refs: dict, website: dict | None):
    key = reference_key(row)
    matches = refs.get(key, []) if all(key) else []
    fills = website_fills(row, website) if website else {}
    results = []
    for field in _state_get("fields", "FIELDS"):
        value = row.get(field, "")
        kind = field_kind(field)
        if missing(value) and kind in fills:
            value, evidence = fills[kind]
            results.append((row_id, field, value, "website_filled", "Filled from the company website", evidence, ""))
            continue
        if kind in fills and not missing(value):
            observed, source_url = fills[kind]
            public_result = evidence_for(field, value, row, website)
            confirmed = public_result and public_result[0] in ("public_mention", "structured_match")
            if not same_website_value(kind, value, observed) and not confirmed:
                results.append((row_id, field, value, "website_corrected",
                                "Company website lists a different value; see the adjacent correction",
                                source_url, observed))
                continue
        status, reason = format_result(field, value, row)
        evidence = ""
        reference_value = row_value(matches[0], kind).strip() if len(matches) == 1 and kind != "internal" else ""
        if status not in ("missing", "invalid") and reference_value and not missing(reference_value):
            if kind in ("companywebsite", "linkedincompany", "linkedinowner"):
                same = domain(value) == domain(reference_value)
            elif kind in ("companyemail", "owneremail", "companyemaildomain"):
                same = value.strip().casefold() == reference_value.casefold()
            elif kind in ("ownerphone", "companyphone"):
                same = re.sub(r"\D", "", value) == re.sub(r"\D", "", reference_value)
            elif kind in ("companyaddress", "zipcode", "state", "companycountry", "city"):
                same = same_website_value(kind, value, reference_value)
            else:
                same = norm(value) == norm(reference_value)
            status = "reference_match" if same else "reference_conflict"
            reason = "Agrees with independent reference row" if same else "Disagrees with independent reference row"
            evidence = f"reference.csv: matched business row; source value: {reference_value[:160]}"
        elif status not in ("missing", "invalid", "conflict") and website:
            public_result = evidence_for(field, value, row, website)
            if public_result:
                status, reason, evidence = public_result
            elif kind in ("companyphone", "companyaddress", "zipcode") and requires_location_match(row, website) and kind not in fills:
                label = {"companyphone": "phone", "companyaddress": "address", "zipcode": "ZIP/postal code"}[kind]
                status, reason = "needs_review", f"No location-specific {label} confirmed; a website-wide value was not applied"
        results.append((row_id, field, value, status, reason, evidence, ""))
    return results


def phone_location_proven(row: dict, site: dict, value: str, evidence: str) -> bool:
    if site.get("location_page") and evidence.rstrip("/") == site["location_page"].rstrip("/"):
        return True
    for link in site.get("contact_links", []):
        if (link["url"].lower().startswith("tel:") and mentions_location(link.get("label", ""), location_hint(row))
                and same_website_value("companyphone", value, urllib.parse.unquote(link["url"][4:].split("?", 1)[0]).strip())):
            return True
    original_address = row_value(row, "companyaddress")
    brand = norm(re.split(r"\s+[—–-]\s+", row_value(row, "companyname"), maxsplit=1)[0])
    for record in site.get("structured", []):
        data = record["data"]
        address = data.get("address")
        name = norm(str(data.get("name", "")))
        if (not isinstance(address, dict) or missing(original_address) or not brand or not name
                or difflib.SequenceMatcher(None, brand, name).ratio() < 0.70
                or not structured_location_matches(row, data, site)):
            continue
        if (norm(str(address.get("addressLocality", ""))) == norm(row_value(row, "city"))
                and same_website_value("companyaddress", original_address, str(address.get("streetAddress", "")))
                and same_website_value("companyphone", value, str(data.get("telephone", "")))):
            return True
    return False


def repeated_phone_updates(rows: list[dict], checks: list[dict], row_sites: dict) -> list[tuple]:
    """Withhold repeated proposals unless each location has its own evidence."""
    groups = {}
    for check in checks:
        if check["status"] not in ("website_corrected", "website_filled", "public_mention", "structured_match"):
            continue
        value = check["corrected_value"] or check["value"]
        digits = re.sub(r"\D", "", value)
        if len(digits) == 11 and digits.startswith("1"):
            digits = digits[1:]
        if digits:
            groups.setdefault(digits, []).append(check)
    updates = []
    for group in groups.values():
        identities = {tuple(norm(row_value(rows[check["row_id"] - 1], kind)) for kind in
                            ("companyname", "city", "companyaddress")) for check in group}
        if len(identities) < 2:
            continue
        for check in group:
            row = rows[check["row_id"] - 1]
            site = row_sites.get(check["row_id"]) or {}
            proposed = check["corrected_value"] or check["value"]
            if phone_location_proven(row, site, proposed, check["evidence"]):
                reason = check["reason"] + "; shared contact independently confirmed for this location"
                updates.append((check["value"], check["status"], reason, check["evidence"], check["corrected_value"], check["row_id"], check["field"]))
            else:
                reason = "Same phone proposed for different businesses/locations; not applied without location-specific evidence"
                updates.append((row.get(check["field"], ""), "needs_review", reason, check["evidence"], "", check["row_id"], check["field"]))
    return updates


def run_verification(online: bool, radar: bool = False, resume: bool = False):
    checkpoint = None
    connection = None
    app_ref = _app_ref()
    job_lock = _state_get("job_lock", "JOB_LOCK")
    job = _state_get("job", "JOB")
    stop_event = _state_get("stop_event", "STOP_EVENT")
    quality_lock = _state_get("quality_lock", "QUALITY_LOCK")
    quality_cache = _state_get("quality_cache", "QUALITY_CACHE")
    reference = _state_get("reference", "REFERENCE")
    try:
        with job_lock:
            if job["state"] != "running":
                stop_event.clear()
        options = {"online": online, "radar": radar}
        run_source_hash = source_fingerprint()
        run_reference_hash = scan_control.reference_hash(app_ref)
        checkpoint = scan_control.Checkpoint(app_ref, "verification",
            [run_source_hash, run_reference_hash, options], options, resume)
        connection = connect()
        connection.execute("INSERT OR REPLACE INTO meta VALUES ('verification_state','running')")
        connection.commit()
        connection.close()
        connection = None
        with quality_lock:
            quality_cache.pop("comparison_key", None)
            quality_cache.pop("comparison", None)
        rows = read_source()
        refs = read_reference()
        row_sites = {}
        set_job(state="running", done=0, total=len(rows), phase="websites" if online else "profiles",
                websites_done=0, websites_total=0, error="")
        if online:
            websites = sorted({row_value(r, "companywebsite").strip() for r in rows
                               if not missing(row_value(r, "companywebsite"))})
            set_job(websites_total=len(websites))
            cache = checkpoint.map("websites", websites, fetch_website, workers=12,
                                   progress=lambda done, total: set_job(websites_done=done, websites_total=total))
        else:
            cache = {}
        if online:
            identities = {}
            for row in rows:
                key = domain(row_value(row, "companywebsite"))
                identities.setdefault(key, set()).add((norm(row_value(row, "companyname")), norm(row_value(row, "city"))))
            branch_jobs = {}
            for row_id, row in enumerate(rows, 1):
                website_url = row_value(row, "companywebsite").strip()
                base = cache.get(website_url)
                if base is None:
                    continue
                scoped = dict(base, requires_location_match=len(identities.get(domain(website_url), set())) > 1)
                row_sites[row_id] = scoped
                target = location_page_url(row, scoped)
                if target:
                    existing = location_site(scoped, target)
                    if existing:
                        row_sites[row_id] = existing
                    else:
                        branch_jobs.setdefault(target, []).append(row_id)
            if branch_jobs:
                set_job(websites_total=len(websites) + len(branch_jobs))
                branches = checkpoint.map("branches", branch_jobs, lambda target: fetch_website(target, max_pages=1), workers=8,
                    progress=lambda done, total: set_job(websites_done=len(websites) + done))
                for target, fetched in branches.items():
                    scoped = location_site(fetched, target)
                    if scoped:
                        for row_id in branch_jobs[target]:
                            row_sites[row_id] = scoped
        set_job(phase="profiles")
        checkpoint.state("running", "profiles")
        saved_profiles = checkpoint.items("profiles")
        connection = connect()
        connection.execute("DELETE FROM checks")
        connection.commit()
        batch = []
        for index, row in enumerate(rows, start=1):
            checkpoint.check_stop()
            key = str(index)
            results = saved_profiles.get(key)
            if results is None:
                results = verify_row(index, row, refs, row_sites.get(index))
                checkpoint.put("profiles", key, results)
            batch.extend(results)
            if index % 50 == 0 or index == len(rows):
                connection.executemany("INSERT OR REPLACE INTO checks (row_id, field, value, status, reason, evidence, corrected_value) VALUES (?,?,?,?,?,?,?)", batch)
                connection.commit()
                batch.clear()
                set_job(done=index)
        if source_fingerprint() != run_source_hash or scan_control.reference_hash(app_ref) != run_reference_hash:
            raise ValueError("Source or reference changed during verification; start a fresh scan")
        phone_fields = [field for field in _state_get("fields", "FIELDS") if field_kind(field) == "companyphone"]
        if phone_fields:
            placeholders = ",".join("?" for _ in phone_fields)
            phone_checks = [dict(check) for check in connection.execute(
                f"SELECT row_id, field, value, status, reason, evidence, corrected_value FROM checks WHERE field IN ({placeholders})", phone_fields)]
            connection.executemany("UPDATE checks SET value=?, status=?, reason=?, evidence=?, corrected_value=? WHERE row_id=? AND field=?",
                                   repeated_phone_updates(rows, phone_checks, row_sites))
        source_hash = source_fingerprint()
        reference_hash = hashlib.sha256(reference.read_bytes()).hexdigest() if reference.exists() else ""
        connection.executemany("INSERT OR REPLACE INTO meta VALUES (?,?)", [
            ("source_hash", source_hash), ("reference_hash", reference_hash),
            ("completed_at", datetime.now().isoformat(timespec="seconds")),
            ("run_id", str(time.time_ns())),
            ("online", str(online)),
            ("verification_state", "complete"),
        ])
        connection.commit()
        connection.close()
        connection = None
        checkpoint.state("complete", "profiles")
        if radar:
            radar_service.run(app_ref, row_sites=row_sites, website_cache=cache)
        else:
            set_job(state="complete")
    except scan_control.Paused:
        if checkpoint:
            checkpoint.state("paused")
        set_job(state="paused", stop_requested=False)
    except Exception as exc:
        if checkpoint:
            checkpoint.state("error")
        set_job(state="error", error=f"{type(exc).__name__}: {exc}")
    finally:
        if connection:
            connection.close()
        if checkpoint:
            checkpoint.close()


class Handler(BaseHTTPRequestHandler):
    def _bind_workspace(self):
        self._pending_session_cookie = None
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path in ("/settings.js", "/ui.js", "/ui.css", "/radar.js", "/radar.css", "/health",
                           "/api/radar/mailbox/claim", "/api/radar/mailbox/device/work", "/api/radar/mailbox/device/result"):
            return None
        token = ""
        try:
            cookie = SimpleCookie()
            cookie.load(self.headers.get("Cookie", ""))
            if workspaces.COOKIE_NAME in cookie:
                token = cookie[workspaces.COOKIE_NAME].value
        except (KeyError, ValueError, CookieError):
            token = ""
        if token:
            ws = WORKSPACE_MANAGER.resolve_token(STATE_ROOT, token)
            if ws is not None:
                return ws
        is_browser = (
            parsed.path in ("/", "/sources", "/verification", "/quality", "/radar", "/settings")
            or self.headers.get("X-Verifier-UI") == "1"
            or bool(self.headers.get("Sec-Fetch-Site"))
            or bool(self.headers.get("Origin"))
            or bool(self.headers.get("Referer"))
            or "text/html" in self.headers.get("Accept", "")
        )
        if token or is_browser:
            ws, new_token = WORKSPACE_MANAGER.create_workspace(STATE_ROOT)
            secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
            self._pending_session_cookie = (
                f"{workspaces.COOKIE_NAME}={new_token}; HttpOnly; SameSite=Lax; Path=/; "
                f"Max-Age={workspaces.SESSION_TTL}{secure}"
            )
            return ws
        return None

    def end_headers(self):
        pending = getattr(self, "_pending_session_cookie", None)
        if pending:
            self.send_header("Set-Cookie", pending)
            self._pending_session_cookie = None
        super().end_headers()

    def reply(self, payload, status=200):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        ws = self._bind_workspace()
        with (ws.activate() if ws is not None else nullcontext()):
            self._do_GET()

    def _do_GET(self):
        refresh_source()
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path in ('/settings.js', '/ui.js', '/ui.css'):
            data = (ROOT / parsed.path.lstrip('/')).read_bytes()
            self.send_response(200)
            self.send_header('Content-Type', 'text/css; charset=utf-8' if parsed.path.endswith('.css') else 'text/javascript; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-cache')
            self.end_headers()
            self.wfile.write(data)
            return
        app_ref = _app_ref()
        if search_settings.handle_get(app_ref, self, parsed):
            return
        if radar_service.handle_get(app_ref, self, parsed):
            return
        if parsed.path in ("/", "/sources", "/verification", "/quality", "/radar", "/settings"):
            try:
                from . import web_pages
            except ImportError:
                import web_pages
            data = web_pages.render((ROOT / "index.html").read_text(encoding="utf-8"), parsed.path)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        source = _state_get("source", "SOURCE")
        header_row = _state_get("header_row", "HEADER_ROW")
        fields = _state_get("fields", "FIELDS")
        excluded_columns = _state_get("excluded_columns", "EXCLUDED_COLUMNS")
        job_lock = _state_get("job_lock", "JOB_LOCK")
        job_dict = _state_get("job", "JOB")
        reference = _state_get("reference", "REFERENCE")
        if parsed.path == "/api/files":
            files = []
            for path in available_files():
                try:
                    sheets = [name for name, _ in workbook_sheets(path)]
                    files.append({"token": file_token(path), "name": path.name, "sheets": sheets})
                except (OSError, ValueError, KeyError, zipfile.BadZipFile):
                    files.append({"token": file_token(path), "name": path.name, "sheets": [], "error": "Cannot read workbook"})
            self.reply({"files": files, "selected": file_token(source) if source.exists() else "",
                        "sheet": current_table()[0] if source.exists() else "", "header_row": header_row,
                        "detected_header_row": current_table()[3] if source.exists() else 0})
            return
        if parsed.path == "/api/summary":
            connection = connect()
            counts = dict(connection.execute("SELECT status, COUNT(*) FROM checks GROUP BY status").fetchall())
            reviewed = connection.execute("SELECT COUNT(DISTINCT row_id) FROM checks").fetchone()[0]
            meta = dict(connection.execute("SELECT key, value FROM meta").fetchall())
            website_findings = {(row[0], row[1]) for row in connection.execute(
                "SELECT row_id, field FROM checks WHERE evidence LIKE 'http://%' OR evidence LIKE 'https://%'")}
            findings = read_public_findings()
            with job_lock:
                job = job_dict.copy()
            source_hash = source_fingerprint()
            reference_hash = hashlib.sha256(reference.read_bytes()).hexdigest() if reference.exists() else ""
            stale = bool(meta) and (meta.get("source_hash") != source_hash or meta.get("reference_hash") != reference_hash)
            rows = read_source()
            quality = quality_summary(rows, source_hash, reference_hash, meta, job, stale, connection, counts)
            connection.close()
            self.reply({"job": job, "rows": len(rows), "fields": len(fields), "check_version": CHECK_VERSION,
                        "source_name": source.name, "sheet_name": current_table()[0],
                        "columns": [{"name": field, "role": field_kind(field)} for field in fields],
                        "deleted_columns": [field for field in source_table()[1] if field in excluded_columns],
                        "capabilities": {"delete_columns": True, "restore_columns": True, "quality_scoring": True, "opportunity_radar": True},
                        "quality": quality, "scan": scan_control.status(app_ref),
                        "data_ready": (meta.get("verification_state", "complete") == "complete" and bool(meta.get("completed_at"))
                                       and not stale and sum(counts.values()) == len(rows) * len(fields)),
                        "reviewed": 0 if stale else reviewed,
                        "counts": {} if stale else counts, "reference_loaded": reference.exists(), "meta": meta,
                        "public_findings": len(set(findings) | (website_findings if not stale else set())), "stale": stale})
            return
        if parsed.path == "/api/rows":
            query = urllib.parse.parse_qs(parsed.query)
            page = max(1, int(query.get("page", ["1"])[0]))
            size = min(100, max(1, int(query.get("size", ["25"])[0])))
            status = query.get("status", [""])[0]
            term = query.get("q", [""])[0].casefold().strip()
            source_rows = read_source()
            findings = read_public_findings()
            connection = connect()
            meta = dict(connection.execute("SELECT key, value FROM meta").fetchall())
            stale = meta.get("source_hash") != source_fingerprint()
            if status == "public_conflict":
                ids = {row_id for (row_id, _), finding in findings.items() if finding["verdict"].startswith("conflict")}
                if not stale:
                    ids.update(row[0] for row in connection.execute(
                        "SELECT DISTINCT row_id FROM checks WHERE status='website_corrected'"))
            elif status:
                ids = set() if stale else {x[0] for x in connection.execute("SELECT DISTINCT row_id FROM checks WHERE status=?", (status,))}
            else:
                ids = None
            filtered = [(i, row) for i, row in enumerate(source_rows, 1) if (ids is None or i in ids)
                        and (not term or any(term in str(value).casefold() for value in row.values()))]
            selected = filtered[(page - 1) * size:page * size]
            result = []
            for row_id, row in selected:
                checks = [] if stale else [dict(x) for x in connection.execute(
                    "SELECT field, value, status, reason, evidence, corrected_value FROM checks WHERE row_id=? ORDER BY rowid", (row_id,))]
                for check in checks:
                    check["original_value"] = row.get(check["field"], "")
                    check["public_finding"] = public_finding_for_check(check, findings.get((row_id, check["field"])))
                display = row_value(row, "companyname") or next((value for value in row.values() if value.strip()), "(blank row)")
                result.append({"id": row_id, "company": display,
                               "city": row_value(row, "city") or row_value(row, "companycountry"),
                               "state": row_value(row, "state"), "checks": checks})
            connection.close()
            self.reply({"total": len(filtered), "page": page, "size": size, "rows": result})
            return
        if parsed.path == "/api/export":
            connection = connect()
            meta = dict(connection.execute("SELECT key, value FROM meta").fetchall())
            if meta.get("source_hash") != source_fingerprint() or meta.get("verification_state", "complete") != "complete":
                connection.close()
                self.reply({"error": "Run checks on the current CSV before downloading results"}, 409)
                return
            output = io.StringIO()
            writer = csv.writer(output)
            writer.writerow(["row_id", "field", "original_value", "value", "corrected_value", "status", "reason", "evidence",
                             "public_verdict", "public_observed", "public_sources", "public_note"])
            findings = read_public_findings()
            source_rows = read_source()
            for row in connection.execute("SELECT row_id, field, value, status, reason, evidence, corrected_value FROM checks ORDER BY row_id, rowid"):
                finding = public_finding_for_check(dict(row), findings.get((row["row_id"], row["field"]))) or {}
                original = source_rows[row["row_id"] - 1].get(row["field"], "")
                writer.writerow([row["row_id"], row["field"], original, row["value"], row["corrected_value"], row["status"], row["reason"], row["evidence"]]
                                + [finding.get("verdict", ""), finding.get("observed", ""),
                                             " | ".join(finding.get("sources", [])), finding.get("note", "")])
            connection.close()
            data = output.getvalue().encode("utf-8-sig")
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="verification_results.csv"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if parsed.path == "/api/export-updated":
            with job_lock:
                job_state = job_dict["state"]
                job_phase = job_dict.get("phase", "")
            connection = connect()
            meta = dict(connection.execute("SELECT key, value FROM meta").fetchall())
            reference_hash = hashlib.sha256(reference.read_bytes()).hexdigest() if reference.exists() else ""
            source_rows = read_source()
            check_count = connection.execute("SELECT COUNT(*) FROM checks").fetchone()[0]
            if (meta.get("verification_state", "complete") != "complete"
                    or (job_state in ("running", "error") and not job_phase.startswith("radar"))
                    or meta.get("source_hash") != source_fingerprint()
                    or meta.get("reference_hash") != reference_hash
                    or check_count != len(source_rows) * len(fields)):
                connection.close()
                self.reply({"error": "Run checks on the current spreadsheet before downloading updated data"}, 409)
                return
            checks = {(row["row_id"], row["field"]): row for row in connection.execute(
                "SELECT row_id, field, value, status, reason, evidence, corrected_value FROM checks")}
            connection.close()
            output = io.StringIO()
            writer = csv.writer(output)
            source_headers = original_csv_headers(source, header_row) if source.suffix.casefold() == ".csv" else list(fields)
            if source.suffix.casefold() == ".csv":
                source_headers = [header for header, field in zip(source_headers, source_table()[1]) if field in fields]
            correction_fields = {check["field"] for check in checks.values() if check["corrected_value"]}
            used_headers = set(source_headers)
            export_headers = []
            for header, field in zip(source_headers, fields):
                export_headers.append(header)
                if field in correction_fields:
                    base = f"{field} (website correction)"
                    label, suffix = base, 2
                    while label in used_headers:
                        label, suffix = f"{base} ({suffix})", suffix + 1
                    used_headers.add(label)
                    export_headers.append(label)
            writer.writerow(export_headers + ["system_verification_status", "system_verification_flags",
                                             "system_verification_checks", "system_verification_evidence",
                                             "system_verified_at"])
            for row_id, source_row in enumerate(source_rows, 1):
                row_checks = [checks[(row_id, field)] for field in fields]
                flags = [f"{check['field']}: {check['status']} ({check['reason']})" for check in row_checks
                         if check["status"] in ("missing", "invalid", "conflict", "reference_conflict",
                                                "needs_review", "fetch_failed", "website_corrected")]
                check_summary = [f"{check['field']}: {check['status']}" for check in row_checks]
                evidence = [f"{check['field']}: {check['evidence']}" for check in row_checks if check["evidence"]]
                values = []
                for field in fields:
                    check = checks[(row_id, field)]
                    values.append(check["value"] if check["status"] == "website_filled"
                                  else "" if missing(source_row.get(field, "")) else source_row.get(field, ""))
                    if field in correction_fields:
                        values.append(check["corrected_value"])
                writer.writerow(values
                                + ["Review needed" if flags else "Checked", " | ".join(flags),
                                   " | ".join(check_summary), " | ".join(evidence), meta["completed_at"]])
            data = output.getvalue().encode("utf-8-sig")
            source_name = re.sub(r"[^A-Za-z0-9._-]+", "_", source.stem).strip("._") or "spreadsheet"
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{source_name}_updated.csv"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self.reply({"error": "Not found"}, 404)

    def do_POST(self):
        ws = self._bind_workspace()
        with (ws.activate() if ws is not None else nullcontext()):
            self._do_POST()

    def _do_POST(self):
        refresh_source()
        app_ref = _app_ref()
        if search_settings.handle_post(app_ref, self, self.path):
            return
        if scan_control.handle_post(app_ref, self, self.path):
            return
        if radar_service.handle_post(app_ref, self, self.path):
            return
        job_lock = _state_get("job_lock", "JOB_LOCK")
        job_dict = _state_get("job", "JOB")
        stop_event = _state_get("stop_event", "STOP_EVENT")
        if self.path == "/api/columns":
            with job_lock:
                if job_dict["state"] == "running":
                    self.reply({"error": "Wait for the current run to finish before deleting or restoring columns"}, 409)
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if length < 1 or length > 10_000:
                        raise ValueError("Column request must be between 1 byte and 10 KB")
                    payload = json.loads(self.rfile.read(length))
                    if not isinstance(payload, dict):
                        raise ValueError("Column request must be a JSON object")
                    change_columns(payload.get("action"), payload.get("column"))
                    fields = _state_get("fields", "FIELDS")
                    excluded_columns = _state_get("excluded_columns", "EXCLUDED_COLUMNS")
                    self.reply({"columns": [{"name": field, "role": field_kind(field)} for field in fields],
                                "deleted_columns": [field for field in source_table()[1] if field in excluded_columns]})
                except (ValueError, OSError, json.JSONDecodeError) as exc:
                    self.reply({"error": str(exc)}, 400)
            return
        if self.path == "/api/select":
            with job_lock:
                if job_dict["state"] == "running":
                    self.reply({"error": "Wait for the current run to finish before changing files"}, 409)
                    return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length > 10_000:
                    raise ValueError("Selection request is too large")
                choice = json.loads(self.rfile.read(length) or b"{}")
                path = next((item for item in available_files() if file_token(item) == choice.get("file")), None)
                if path is None:
                    raise ValueError("Select a listed spreadsheet file")
                header_row = int(choice.get("header_row", 0) or 0)
                if header_row < -1:
                    raise ValueError("Header row must be -1, zero, or a positive row number")
                select_source(path, choice.get("sheet") or None, header_row)
                self.reply({"selected": file_token(_state_get("source", "SOURCE")), "sheet": current_table()[0],
                            "rows": len(read_source()), "fields": _state_get("fields", "FIELDS")})
            except (ValueError, OSError, KeyError, zipfile.BadZipFile, json.JSONDecodeError) as exc:
                self.reply({"error": str(exc)}, 400)
            return
        if self.path == "/api/upload":
            with job_lock:
                if job_dict["state"] == "running":
                    self.reply({"error": "Wait for the current run to finish before uploading"}, 409)
                    return
            filename = Path(urllib.parse.unquote(self.headers.get("X-Filename", ""))).name
            if not filename or Path(filename).suffix.casefold() not in (".csv", ".xlsx", ".xlsm"):
                self.reply({"error": "Upload a CSV, XLSX, or XLSM file"}, 400)
                return
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > 25_000_000:
                self.reply({"error": "File must be between 1 byte and 25 MB"}, 413)
                return
            uploads = _state_get("uploads", "UPLOADS")
            uploads.mkdir(parents=True, exist_ok=True)
            path = uploads / filename
            number = 2
            while path.exists():
                path = uploads / f"{Path(filename).stem}_{number}{Path(filename).suffix}"
                number += 1
            path.write_bytes(self.rfile.read(length))
            try:
                select_source(path)
            except (ValueError, OSError, KeyError, zipfile.BadZipFile) as exc:
                path.unlink(missing_ok=True)
                self.reply({"error": f"Cannot read spreadsheet: {exc}"}, 400)
                return
            self.reply({"selected": file_token(_state_get("source", "SOURCE")), "sheet": current_table()[0],
                        "rows": len(read_source()), "fields": _state_get("fields", "FIELDS")})
            return
        if self.path == "/api/mapping":
            with job_lock:
                if job_dict["state"] == "running":
                    self.reply({"error": "Wait for the current run to finish before changing column roles"}, 409)
                    return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length > 20_000:
                    raise ValueError("Mapping request is too large")
                payload = json.loads(self.rfile.read(length) or b"{}")
                set_mapping(payload.get("mapping", {}))
                fields = _state_get("fields", "FIELDS")
                self.reply({"mapping": {field: field_kind(field) for field in fields}})
            except (ValueError, json.JSONDecodeError) as exc:
                self.reply({"error": str(exc)}, 400)
            return
        if self.path == "/api/run":
            source = _state_get("source", "SOURCE")
            fields = _state_get("fields", "FIELDS")
            if not source.exists():
                self.reply({"error": "Choose or upload a spreadsheet first"}, 400)
                return
            if not fields:
                self.reply({"error": "Restore at least one column before running checks"}, 400)
                return
            with job_lock:
                running = job_dict["state"] == "running"
            if running:
                self.reply({"error": "A verification run is already active"}, 409)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 <= length <= 1000:
                    raise ValueError("Run request is too large")
                options = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(options, dict):
                    raise ValueError("Expected a JSON object")
                radar = options.get("radar") is True
                online = bool(options.get("online")) or radar
            except (ValueError, TypeError) as exc:
                self.reply({"error": str(exc)}, 400)
                return
            if online and not any(field_kind(field) == "companywebsite" for field in fields):
                self.reply({"error": "Map a website column to Company website before checking public websites"}, 400)
                return
            with job_lock:
                if job_dict["state"] == "running":
                    self.reply({"error": "A verification run is already active"}, 409)
                    return
                set_job(state="running", done=0, total=0, phase="starting", error="")
                stop_event.clear()
                job_dict["stop_requested"] = False
            active_ws = _ws()
            def _run_job():
                with (active_ws.activate() if active_ws is not None else nullcontext()):
                    run_verification(online, radar)
            threading.Thread(target=_run_job, daemon=True).start()
            self.reply({"started": True, "online": online, "radar": radar})
            return
        if self.path == "/api/reference":
            source = _state_get("source", "SOURCE")
            if not source.exists():
                self.reply({"error": "Choose or upload a spreadsheet first"}, 400)
                return
            with job_lock:
                running = job_dict["state"] == "running"
            if running:
                self.reply({"error": "Wait for the current verification run to finish before changing reference data"}, 409)
                return
            length = int(self.headers.get("Content-Length", "0"))
            if length > 10_000_000:
                self.reply({"error": "Reference CSV must be under 10 MB"}, 413)
                return
            data = self.rfile.read(length)
            if hashlib.sha256(data).hexdigest() == hashlib.sha256(source.read_bytes()).hexdigest():
                self.reply({"error": "The source CSV cannot verify itself. Upload an independent reference CSV."}, 400)
                return
            try:
                decoded = data.decode("utf-8-sig")
                reader = csv.DictReader(io.StringIO(decoded))
                headers = {field_kind(name) for name in (reader.fieldnames or [])}
                source_rows = read_source()
                if not source_rows:
                    raise ValueError("Selected sheet has no data rows")
                required = {"companyname", "city", "state"} if row_value(source_rows[0], "city") else {"companyname", "companywebsite", "companycountry"}
                if not required.issubset(headers):
                    raise ValueError("Reference needs columns for: " + ", ".join(sorted(required)))
                count = sum(1 for _ in reader)
                if not count:
                    raise ValueError("Reference CSV has no rows")
            except (UnicodeError, csv.Error, ValueError) as exc:
                self.reply({"error": str(exc)}, 400)
                return
            reference = _state_get("reference", "REFERENCE")
            reference.parent.mkdir(parents=True, exist_ok=True)
            reference.write_bytes(data)
            self.reply({"loaded": count, "matched_by": " + ".join(sorted(required))})
            return
        self.reply({"error": "Not found"}, 404)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="Local spreadsheet verification dashboard")
    cli.add_argument("--port", type=int, default=8770, help="Local HTTP port (default: 8770)")
    arguments = cli.parse_args()
    with connect():
        pass
    print(f"Salon Verifier: http://127.0.0.1:{arguments.port}", flush=True)
    try:
        ThreadingHTTPServer(("127.0.0.1", arguments.port), Handler).serve_forever()
    except OSError as exc:
        raise SystemExit(f"Could not start on port {arguments.port}: {exc}. Try --port 8771.") from exc

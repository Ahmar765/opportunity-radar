"""Persistent opportunity radar, API and campaign exports for the verifier."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

try:
    from . import radar_browser, radar_core as core, radar_providers as providers
    from . import scan_control
    from . import audit_rules
    from . import independent_search
except ImportError:
    import radar_browser
    import radar_core as core
    import radar_providers as providers
    import scan_control
    import audit_rules
    import independent_search


def connect(app):
    connection = app.connect()
    connection.executescript("""
      CREATE TABLE IF NOT EXISTS radar_settings (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS radar_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS radar_leads (row_id INTEGER PRIMARY KEY, payload TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS radar_reviews (source_hash TEXT, row_id INTEGER, dimension TEXT,
        payload TEXT NOT NULL, PRIMARY KEY(source_hash,row_id,dimension));
    """)
    return connection


def settings_for(connection):
    saved = connection.execute("SELECT payload FROM radar_settings WHERE id=1").fetchone()
    return core.validate_settings(json.loads(saved[0]) if saved else {})


def reference_hash(app):
    return hashlib.sha256(app.REFERENCE.read_bytes()).hexdigest() if app.REFERENCE.exists() else ""


def config_hash(settings):
    # Changes to provider credentials/settings require a fresh run without exposing secrets.
    env = {key: os.environ.get(key, "") for key in ("REACHER_URL", "REACHER_TIMEOUT", "RADAR_CHROMIUM_PATH")}
    env["search_provider"] = providers.search_provider()
    if env["search_provider"] in ("local", "hybrid"):
        env["index_version"] = independent_search.VERSION
    if env["search_provider"] == "hybrid":
        env["search_strategy_version"] = "tavily-quota-fallback-v1"
    search_key = (providers.search_settings.tavily_key() if env['search_provider'] in ('hybrid', 'tavily') else
                  os.environ.get('BRAVE_SEARCH_API_KEY', '').strip() if env['search_provider'] == 'brave' else '')
    if search_key:
        env["search_credential"] = hashlib.sha256(search_key.encode()).hexdigest()
    return hashlib.sha256(json.dumps([core.VERSION, settings, env], sort_keys=True).encode()).hexdigest()


def prerequisites(app, connection):
    meta = dict(connection.execute("SELECT key,value FROM meta"))
    count = connection.execute("SELECT COUNT(*) FROM checks").fetchone()[0]
    if (not app.read_source() or not app.FIELDS or meta.get("source_hash") != app.source_fingerprint()
            or meta.get("reference_hash", "") != reference_hash(app) or not meta.get("completed_at")
            or meta.get("verification_state", "complete") != "complete"
            or count != len(app.read_source()) * len(app.FIELDS)):
        return False, meta
    return True, meta


def state_for(app, connection, settings):
    meta = dict(connection.execute("SELECT key,value FROM radar_meta"))
    valid, checks_meta = prerequisites(app, connection)
    with app.JOB_LOCK:
        job = dict(app.JOB)
    if job["state"] == "running":
        return "running", meta
    if not valid:
        return "needs_checks", meta
    if not meta:
        return "not_run", meta
    if (meta.get("source_hash") != app.source_fingerprint()
            or meta.get("reference_hash", "") != reference_hash(app)
            or meta.get("checks_at") != checks_meta.get("completed_at")
            or meta.get("checks_run_id", "") != checks_meta.get("run_id", "")
            or meta.get("config_hash") != config_hash(settings)):
        return "stale", meta
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(meta["completed_at"])).total_seconds()
        if age > settings["fresh_days"] * 86400:
            return "expired", meta
    except (ValueError, KeyError):
        return "stale", meta
    if meta.get("state") == "paused":
        return "paused", meta
    if meta.get("state") != "complete":
        return "interrupted" if meta.get("state") == "running" else "error", meta
    count = connection.execute("SELECT COUNT(*) FROM radar_leads").fetchone()[0]
    return ("complete" if count == len(app.read_source()) else "incomplete"), meta


def report(app, query=None, mailbox_owner=""):
    try:
        from . import mailbox_bridge, mailbox_personal
    except ImportError:
        import mailbox_bridge
        import mailbox_personal
    query = query or {}
    connection = connect(app)
    try:
        settings = settings_for(connection)
        index = independent_search.Index(app.STATE_ROOT / "search_index.sqlite3") if providers.search_provider() in ("local", "hybrid") else None
        search = providers.search_status(index)
        state, meta = state_for(app, connection, settings)
        with app.JOB_LOCK:
            progress = {key: app.JOB.get(key, False) for key in ("phase", "done", "total", "stop_requested")}
        partial = state in ("running", "paused", "interrupted") and meta.get("state") in ("running", "paused")
        records = [json.loads(row[0]) for row in connection.execute("SELECT payload FROM radar_leads ORDER BY row_id")] if state == "complete" else []
        cursor = ""
        if partial:
            valid, check_meta = prerequisites(app, connection)
            if (valid and meta.get("source_hash") == app.source_fingerprint()
                    and meta.get("reference_hash", "") == reference_hash(app)
                    and meta.get("checks_run_id", "") == check_meta.get("run_id", "")
                    and meta.get("config_hash") == config_hash(settings)):
                cache = scan_control.connect(app)
                try:
                    records = [json.loads(row[0]) for row in cache.execute("SELECT payload FROM scan_items WHERE kind='radar' AND group_name='leads'")]
                    last = cache.execute("SELECT payload FROM scan_items WHERE kind='radar' AND group_name='cursor' AND item_key='last_email'").fetchone()
                    cursor = json.loads(last[0])["email"] if last else ""
                finally:
                    cache.close()
            else:
                partial = False
        if mailbox_owner and state == "complete":
            records = mailbox_personal.overlay(app, mailbox_owner, records)
        selected = core.filter_records(records, query, settings)
        if query.get("dedupe", ["0"])[0] == "1":
            seen, unique = set(), []
            for item in selected:
                email = item["contacts"]["companyemail"]["value"].casefold()
                if not email or email not in seen:
                    unique.append(item)
                    if email:
                        seen.add(email)
            selected = unique
        return {"version": core.VERSION, "state": state, "settings": settings, "progress": progress,
                "audit_policy": {"version": audit_rules.VERSION, "rules": audit_rules.RULES, "manual_rules": audit_rules.MANUAL_RULES},
                "partial": partial, "processed_leads": len(records), "source_rows": len(app.read_source()),
                "last_verified_email": cursor, "scan": scan_control.status(app),
                "completed_at": meta.get("completed_at") if state == "complete" else None,
                "error": meta.get("error", "") if state == "error" else "",
                "capabilities": {"browser_installed": radar_browser.available(),
                                 "reacher_configured": bool(os.environ.get("REACHER_URL")),
                                 "email_mode": "mailbox" if os.environ.get("REACHER_URL") else "format_domain",
                                 "search_provider": {"hybrid": "Tavily first; independent index on credit limit", "local": "Independent index (collected pages only)", "tavily": "Tavily (basic search)", "brave": "Brave",
                                                     "bing": "Bing RSS (best effort)"}[providers.search_provider()]},
                "search_status": search,
                "mailbox_helper": mailbox_personal.helper_status(app, mailbox_owner) if mailbox_owner else mailbox_bridge.public_status(app),
                "search_index": index.stats() if index is not None else None,
                "summary": core.aggregate(records), "filtered": core.aggregate(selected), "rows": selected,
                "source_fields": list(app.FIELDS)}
    finally:
        connection.close()


def row_input(app, row_id, row, checks):
    values = {role: app.row_value(row, role).strip() for role in set(app.ALIASES.values())}
    row_checks = []
    for item in checks:
        if item["row_id"] != row_id:
            continue
        check = dict(item, role=app.field_kind(item["field"]))
        row_checks.append(check)
        if check["status"] == "website_filled" and app.missing(values.get(check["role"], "")):
            values[check["role"]] = check["value"]
    for key, value in list(values.items()):
        if app.missing(value):
            values[key] = ""
    return values, row_checks


def apply_reviews(record, reviews, settings):
    for key, review in reviews.items():
        try:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(review["at"])).total_seconds()
        except (KeyError, ValueError):
            continue
        if age > settings["fresh_days"] * 86400:
            continue
        if key in core.DIMENSIONS:
            original = record["observations"].get(key, core.observation())
            if key == "booking" and original["state"] == "issue" or key == "apps":
                continue
            try:
                strict_review = audit_rules.validate_review(key, review)
            except ValueError:
                continue
            record["observations"][key] = core.observation(review["state"], review["note"], [review["url"]],
                manual=True, reviewed_at=review["at"], automatic=original, **strict_review,
                findings=[{"rule": audit_rules.MANUAL_RULES.get(key, {}).get(strict_review.get("review_rule"), "Owner review"),
                           "observed": review["note"], "impact": strict_review.get("impact", "Owner-confirmed business evidence."),
                           "width": strict_review.get("viewport"), "confidence": "Owner reviewed; observation repeated" if strict_review else "Owner reviewed"}])
        elif key in ("linkedin_company", "linkedin_owner"):
            record["linkedin"][key.removeprefix("linkedin_")] = {"status": "manually_confirmed", "url": review["url"],
                "reason": review["note"], "evidence": [review["url"]], "reviewed_at": review["at"], "candidates": []}
    return core.finalize(record, settings)


def run(app, row_sites=None, website_cache=None, resume=False):
    connection = None
    checkpoint = None
    stack = ExitStack()
    try:
        if hasattr(app, "use_workspace"):
            stack.enter_context(app.use_workspace())
        with app.JOB_LOCK:
            if app.JOB["state"] != "running":
                app.STOP_EVENT.clear()
        connection = connect(app)
        valid, checks_meta = prerequisites(app, connection)
        if not valid:
            raise ValueError("Complete current spreadsheet verification before running the radar")
        settings = settings_for(connection)
        source_hash = app.source_fingerprint()
        checks = [dict(r) for r in connection.execute("SELECT * FROM checks")]
        reviews = {}
        for row in connection.execute("SELECT row_id,dimension,payload FROM radar_reviews WHERE source_hash=?", (source_hash,)):
            reviews.setdefault(row[0], {})[row[1]] = json.loads(row[2])
        checkpoint = scan_control.Checkpoint(app, "radar", [source_hash, reference_hash(app), checks_meta.get("run_id", ""),
            checks_meta["completed_at"], config_hash(settings)], {"config_hash": config_hash(settings), "fresh_days": settings["fresh_days"]}, resume)
        connection.executemany("INSERT OR REPLACE INTO radar_meta VALUES (?,?)", [
            ("state", "running"), ("radar_run_id", uuid.uuid4().hex), ("source_hash", source_hash), ("reference_hash", reference_hash(app)),
            ("checks_at", checks_meta["completed_at"]), ("checks_run_id", checks_meta.get("run_id", "")),
            ("config_hash", config_hash(settings)), ("completed_at", core.now()), ("error", "")])
        connection.commit()
        rows = app.read_source()
        app.set_job(state="running", phase="radar", done=0, total=len(rows), error="")
        index = independent_search.Index(app.STATE_ROOT / "search_index.sqlite3") if providers.search_provider() in ("local", "hybrid") else None
        grouped_checks = {}
        for item in checks:
            grouped_checks.setdefault(item["row_id"], []).append(item)
        inputs = {i: row_input(app, i, row, grouped_checks.get(i, [])) for i, row in enumerate(rows, 1)}
        def prepare_index():
            seeds = list(dict.fromkeys(independent_search.normalize_url(item[0].get("companywebsite", "")) for item in inputs.values()))
            seeds = [seed for seed in seeds if seed]
            if providers.search_provider() == "hybrid":
                independent_search.explore(index, seeds, app.OPENER, app.public_url, max_pages=min(200, max(25, len(seeds) * 4)),
                    fresh_days=settings["fresh_days"], stop=app.STOP_EVENT,
                    progress=lambda done, total: app.set_job(phase="search_index", done=done, total=total))
                checkpoint.check_stop()
                return
            for done, seed in enumerate(seeds):
                checkpoint.check_stop()
                app.set_job(phase="search_index", done=done, total=len(seeds))
                independent_search.crawl(index, seed, app.OPENER, app.public_url,
                                         fresh_days=settings["fresh_days"], stop=app.STOP_EVENT)
                checkpoint.check_stop()
            app.set_job(phase="search_index", done=len(seeds), total=len(seeds))
        if index is not None and settings["search"] and providers.search_provider() == "local":
            prepare_index()
        api = providers.Providers(app.OPENER, app.public_url, index=index, fresh_days=settings["fresh_days"],
                                  prepare_local=prepare_index if index is not None and settings["search"] and providers.search_provider() == "hybrid" else None)
        # One mailbox request per unique email, including when multiple branches share a contact.
        emails = sorted({v[0].get("companyemail", "") for v in inputs.values() if v[0].get("companyemail")})
        email_results = checkpoint.items("emails")
        app.set_job(phase="radar", done=0, total=len(rows))
        site_cache = checkpoint.items("websites")
        site_cache.update(website_cache or {})
        if row_sites:
            for key, value in row_sites.items():
                checkpoint.put("row_sites", key, value)
        else:
            row_sites = {int(key): value for key, value in checkpoint.items("row_sites").items()}
        for key, value in site_cache.items():
            checkpoint.put("websites", key, value)
        site_lock = threading.Lock()
        audit_cache, audit_lock = {}, threading.Lock()
        run_id = uuid.uuid4().hex[:12]
        evidence_root = app.STATE_ROOT / "radar_evidence"
        def site_for(row_id, row, values):
            if row_sites and row_id in row_sites:
                return row_sites[row_id]
            url = values.get("companywebsite", "")
            if not url:
                return {"pages": [], "links": [], "structured": [], "error": "No website supplied"}
            with site_lock:
                if url not in site_cache:
                    site_cache[url] = app.fetch_website(url)
                base = site_cache[url]
            target = app.location_page_url(row, base)
            if target:
                scoped = app.location_site(base, target)
                if not scoped:
                    scoped = app.location_site(app.fetch_website(target, max_pages=1), target)
                if scoped:
                    return scoped
            return base
        def build(row_id):
            row, (values, row_checks) = rows[row_id - 1], inputs[row_id]
            site = site_for(row_id, row, values)
            pages = site.get("pages", [])
            url = pages[0]["url"] if pages else values.get("companywebsite", "")
            if url and not url.startswith(("https://", "http://")):
                url = "https://" + url
            browser_result = {"status": "unavailable", "reason": "Browser checks disabled"}
            if settings["browser"] and pages:
                # Share rendered samples between duplicate rows without sharing Playwright objects across threads.
                with audit_lock:
                    if url not in audit_cache:
                        folder = evidence_root / (run_id + "-" + hashlib.sha256(url.encode()).hexdigest()[:12])
                        audit_cache[url] = radar_browser.audit(url, folder, app.public_url)
                    browser_result = audit_cache[url]
            links = list(site.get("links", [])) + browser_result.get("links", [])
            brand_site = site_cache.get(values.get("companywebsite", "")) or site
            discovery_links = list(brand_site.get("links", [])) + links
            brand_fills = app.website_fills(row, brand_site) if brand_site.get("pages") else {}
            company_profile = brand_fills.get("linkedincompany")
            if company_profile:
                discovery_links.append({"url": company_profile[0], "page": company_profile[1]})
            # Owner links are only confirmed when the existing crawler explicitly tied the profile to an owner.
            owner_fills = app.website_fills(row, site) if pages else {}
            owner_profile = owner_fills.get("linkedinowner")
            owner_name = owner_fills.get("ownername", ("", ""))[0]
            if (owner_profile and owner_name and values.get("ownername")
                    and app.same_website_value("ownername", values["ownername"], owner_name)):
                discovery_links.append({"url": owner_profile[0], "page": owner_profile[1], "owner_confirmed": True})
            app_pages = list(brand_site.get("pages", [])) + list(pages)
            if browser_result.get("status") == "complete":
                for sample in browser_result.get("metrics", []):
                    app_pages.append({"url": sample.get("url", url), "text": sample.get("title", ""), "checked": True})
                    app_pages.extend({"url": label.get("page", url), "text": label.get("label", "")} for label in sample.get("app_labels", []))
            obs = {"apps": core.classify_app_availability(values.get("companywebsite", ""), discovery_links, app_pages)}
            obs.update(radar_browser.observations(browser_result, url))
            landing = browser_result.get("landing") or {}
            obs["booking"] = core.classify_booking(url, links, browser_result.get("frames", []), landing.get("url", "")) if pages else core.observation(reason="Website could not be assessed")
            if landing.get("appointment_form") and core.on_host(core.host(landing["url"]), core.host(url)):
                embedded = landing.get("frames", [])
                observed = core.classify_booking(url, [], embedded)
                if obs["booking"]["state"] != "issue":
                    obs["booking"] = observed if embedded and observed["data"].get("mode") == "embedded_third_party" else core.observation(
                        "clear", "Appointment form observed on the business website; completion not submitted", [url, landing["url"]], mode="onsite_form")
            email = values.get("companyemail", "")
            email_result = email_results.get(email, {"email": email, "status": "not_checked", "campaign_ok": False,
                                                    "provider": "self-hosted Reacher", "reason": "Email checks disabled or no email supplied"})
            contacts = core.contact_status(values, row_checks, email_result)
            browser_summary = {key: value for key, value in browser_result.items() if key not in ("metrics", "links", "frames", "landing")}
            browser_summary["metrics"] = [{key: value for key, value in metric.items() if key not in ("links", "frames")}
                                          for metric in browser_result.get("metrics", [])]
            browser_summary["landing"] = {key: value for key, value in landing.items() if key not in ("links", "frames")}
            linkedin = api.linkedin(values, discovery_links, settings["search"])
            record = {"row_id": row_id, "company": values.get("companyname", "") or "(unnamed)",
                      "city": values.get("city", ""), "state": values.get("state", ""),
                      "observations": obs, "contacts": contacts, "browser": browser_summary,
                      "linkedin": linkedin, "automatic_linkedin": {role: dict(item) for role, item in linkedin.items()},
                      "checked_at": core.now(),
                      "source_values": row, "effective_values": values}
            return apply_reviews(record, reviews.get(row_id, {}), settings)
        records_by_id = checkpoint.map("leads", inputs, lambda key: build(int(key)), workers=4,
            progress=lambda done, total: app.set_job(phase="radar", done=done, total=total))
        def apply_email(email, result):
            result = dict(result, verified_at=core.now())
            for key, record in records_by_id.items():
                values, row_checks = inputs[int(key)]
                if values.get("companyemail", "") == email:
                    record["contacts"]["companyemail"] = core.contact_status(values, row_checks, result)["companyemail"]
                    core.finalize(record, settings)
                    checkpoint.put("leads", key, record)
            checkpoint.put("cursor", "last_email", {"email": email, "at": result["verified_at"]})
        for email, result in email_results.items():
            apply_email(email, result)
        if settings["email"]:
            checkpoint.map("emails", emails, lambda email: providers.check_email(email, settings["allow_role_accounts"]), workers=2,
                progress=lambda done, total: app.set_job(phase="radar_email", done=done, total=total), on_result=apply_email)
        checkpoint.check_stop()
        records = list(records_by_id.values())
        if app.source_fingerprint() != source_hash or reference_hash(app) != checks_meta.get("reference_hash", ""):
            raise ValueError("Source or reference changed during radar scan; rerun checks")
        # Publish one complete snapshot. Partial/failed runs never replace the exportable snapshot.
        connection.execute("DELETE FROM radar_leads")
        connection.executemany("INSERT INTO radar_leads VALUES (?,?)", [(r["row_id"], json.dumps(r)) for r in records])
        connection.executemany("INSERT OR REPLACE INTO radar_meta VALUES (?,?)", [
            ("state", "complete"), ("source_hash", source_hash), ("reference_hash", reference_hash(app)),
            ("checks_at", checks_meta["completed_at"]), ("config_hash", config_hash(settings)),
            ("checks_run_id", checks_meta.get("run_id", "")),
            ("completed_at", core.now()), ("error", "")])
        connection.commit()
        checkpoint.state("complete", "complete")
        app.set_job(state="complete", done=len(records), total=len(rows), phase="radar_complete", stop_requested=False)
    except scan_control.Paused:
        if connection:
            connection.execute("INSERT OR REPLACE INTO radar_meta VALUES ('state','paused')")
            connection.commit()
        if checkpoint:
            checkpoint.state("paused")
        app.set_job(state="paused", stop_requested=False)
    except Exception as exc:
        if checkpoint:
            checkpoint.state("error")
        if connection:
            connection.rollback()
            connection.executemany("INSERT OR REPLACE INTO radar_meta VALUES (?,?)", [("state", "error"), ("error", f"{type(exc).__name__}: {exc}")])
            connection.commit()
        app.set_job(state="error", error=f"{type(exc).__name__}: {exc}")
    finally:
        if connection:
            connection.close()
        if checkpoint:
            checkpoint.close()
        stack.close()


def save_review(app, payload):
    row_id = payload.get("row_id")
    dimension = payload.get("dimension")
    if type(row_id) is not int or not 1 <= row_id <= len(app.read_source()):
        raise ValueError("Choose a current lead")
    if dimension not in (*core.DIMENSIONS, "linkedin_company", "linkedin_owner"):
        raise ValueError("Unknown review dimension")
    if dimension == "apps":
        raise ValueError("App points follow website labels automatically. Run a fresh scan after the website changes.")
    note, url, state = payload.get("note", ""), payload.get("url", ""), payload.get("state", "")
    remove = payload.get("remove") is True
    strict_review = {} if remove else audit_rules.validate_review(dimension, payload)
    if not remove:
        if not isinstance(note, str) or not 10 <= len(note.strip()) <= 1000:
            raise ValueError("Add a review explanation of 10 to 1000 characters")
        if not isinstance(url, str) or len(url) > 2000 or not app.public_url(url):
            raise ValueError("Review evidence must be a public HTTP(S) URL")
        if dimension in core.DIMENSIONS and state not in ("issue", "clear", "unknown"):
            raise ValueError("Choose confirmed issue, sampled checks passed, or unknown")
        if dimension.startswith("linkedin_"):
            expected = "/company/" if dimension == "linkedin_company" else "/in/"
            if not core.on_host(core.host(url), "linkedin.com") or not urlsplit(url).path.startswith(expected):
                raise ValueError("Use the matching LinkedIn company/person URL")
    connection = connect(app)
    try:
        settings = settings_for(connection)
        current_state, _ = state_for(app, connection, settings)
        if current_state != "complete":
            raise ValueError("Complete a fresh radar run before reviewing its evidence")
        source_hash = app.source_fingerprint()
        raw = connection.execute("SELECT payload FROM radar_leads WHERE row_id=?", (row_id,)).fetchone()
        record = json.loads(raw[0])
        if dimension == "booking" and record["observations"]["booking"]["state"] == "issue" and not remove:
            raise ValueError("Third-party booking is scored automatically; it does not need manual review")
        if remove:
            connection.execute("DELETE FROM radar_reviews WHERE source_hash=? AND row_id=? AND dimension=?", (source_hash, row_id, dimension))
            if dimension in core.DIMENSIONS:
                item = record["observations"][dimension]
                if item.get("data", {}).get("manual"):
                    record["observations"][dimension] = item["data"]["automatic"]
            else:
                role = dimension.removeprefix("linkedin_")
                record["linkedin"][role] = record.get("automatic_linkedin", {}).get(role, {
                    "status": "unknown", "url": "", "reason": "Review removed; rerun discovery for fresh candidates", "evidence": [], "candidates": []})
        else:
            review = {"state": state, "note": note.strip(), "url": url.strip(), "at": core.now(), **strict_review}
            # Preserve the original automatic observation when editing an existing review.
            if dimension in core.DIMENSIONS:
                item = record["observations"][dimension]
                if item.get("data", {}).get("manual"):
                    record["observations"][dimension] = item["data"]["automatic"]
            connection.execute("INSERT OR REPLACE INTO radar_reviews VALUES (?,?,?,?)", (source_hash, row_id, dimension, json.dumps(review)))
            apply_reviews(record, {dimension: review}, settings)
        core.finalize(record, settings)
        connection.execute("UPDATE radar_leads SET payload=? WHERE row_id=?", (json.dumps(record), row_id))
        connection.commit()
    finally:
        connection.close()


def export_csv(report):
    out = io.StringIO()
    writer = csv.writer(out)
    records = report["rows"]
    source_fields = report.get("source_fields") or (list(records[0]["source_values"]) if records else [])
    extra = ["radar_row_id", "radar_scan_status", "radar_partial", "radar_score", "radar_coverage", "campaign_ready", "golden_opportunity", "eligibility_reasons",
             "verified_business_email", "checked_business_email", "email_status", "email_reason", "business_phone", "website", "zip_postal_code",
             "company_linkedin", "company_linkedin_status", "owner_linkedin", "owner_linkedin_status",
             "pain_points", "score_breakdown", "evidence", "radar_checked_at", "radar_version",
             "app_availability", "android_website_status", "ios_website_status"]
    extra += [f"radar_{key}_{suffix}" for key in core.DIMENSIONS for suffix in ("state", "points", "reason", "sources")]
    # System columns cannot collide silently with uploaded column names.
    used = set(source_fields)
    labels = []
    for name in extra:
        label, i = name, 2
        while label in used:
            label = f"{name} ({i})"
            i += 1
        used.add(label)
        labels.append(label)
    writer.writerow([core.csv_safe(x) for x in source_fields + labels])
    for r in records:
        c = r["contacts"]
        email = c["companyemail"]
        values = [r["source_values"].get(f, "") for f in source_fields]
        values += [r["row_id"], report["state"], report.get("partial", False), r["score"], r["coverage"], r["campaign_ready"], r["golden"], " | ".join(r["eligibility_reasons"]),
                   email["value"] if email["supported"] else "", email["value"], email["state"], email["verification"].get("reason", ""),
                   c["companyphone"]["value"], c["companywebsite"]["value"], c["zipcode"]["value"],
                   r["linkedin"]["company"]["url"], r["linkedin"]["company"]["status"],
                   r["linkedin"]["owner"]["url"], r["linkedin"]["owner"]["status"], " | ".join(r["pain_points"]),
                   " | ".join(f"{b['label']}: {b['points']} of {b['weight']} points" for b in r["breakdown"]),
                   " | ".join(dict.fromkeys(e for b in r["breakdown"] for e in b["evidence"])), r["checked_at"], core.VERSION]
        app_data = r["observations"].get("apps", {}).get("data", {})
        values += [app_data.get("availability", "unknown"), app_data.get("platforms", {}).get("android", "unknown"),
                   app_data.get("platforms", {}).get("ios", "unknown")]
        values += [x for b in r["breakdown"] for x in (b["state"], b["points"], b["reason"], " | ".join(b["evidence"]))]
        writer.writerow([core.csv_safe(x) for x in values])
    return out.getvalue().encode("utf-8-sig")


def handle_get(app, handler, parsed):
    try:
        from . import mailbox_personal
    except ImportError:
        import mailbox_personal
    if mailbox_personal.handle_get(app, handler, parsed):
        return True
    if parsed.path == "/api/radar/search":
        try:
            query = parse_qs(parsed.query).get("q", [""])[0]
            index = independent_search.Index(app.STATE_ROOT / "search_index.sqlite3")
            connection = connect(app)
            try:
                fresh_days = settings_for(connection)["fresh_days"]
            finally:
                connection.close()
            handler.reply({"query": query, "scope": index.stats()["scope"],
                           "results": index.search(query, limit=20, fresh_days=fresh_days)})
        except (ValueError, TypeError) as exc:
            handler.reply({"error": str(exc)}, 400)
        return True
    if parsed.path in ("/radar.js", "/radar.css"):
        data = (app.ROOT / parsed.path.lstrip("/")).read_bytes()
        handler.send_response(200)
        handler.send_header("Content-Type", "text/javascript; charset=utf-8" if parsed.path.endswith(".js") else "text/css; charset=utf-8")
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)
        return True
    if parsed.path == "/api/radar/evidence":
        name = parse_qs(parsed.query).get("file", [""])[0]
        if not re.fullmatch(r"[a-f0-9]{12}-[a-f0-9]{12}/(320|390|768|1024|1440)\.png", name):
            handler.reply({"error": "Invalid screenshot identifier"}, 400)
            return True
        path = app.STATE_ROOT / "radar_evidence" / name
        if not path.is_file():
            handler.reply({"error": "Screenshot is unavailable"}, 404)
            return True
        data = path.read_bytes()
        handler.send_response(200)
        handler.send_header("Content-Type", "image/png")
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)
        return True
    if parsed.path not in ("/api/radar", "/api/radar/export"):
        return False
    try:
        query = parse_qs(parsed.query)
        data = report(app, query, mailbox_owner=mailbox_personal.owner_for(app, handler.headers))
        if parsed.path.endswith("/export"):
            if data["state"] != "complete" and not data.get("partial"):
                handler.reply({"error": "Complete fresh checks and radar scan before exporting"}, 409)
            else:
                content = export_csv(data)
                handler.send_response(200)
                handler.send_header("Content-Type", "text/csv; charset=utf-8")
                handler.send_header("Content-Disposition", 'attachment; filename="opportunity_radar.csv"')
                handler.send_header("Content-Length", str(len(content)))
                handler.end_headers()
                handler.wfile.write(content)
        else:
            page = max(1, int(query.get("page", ["1"])[0]))
            size = min(100, max(1, int(query.get("size", ["20"])[0])))
            data["total"] = len(data["rows"])
            data["rows"] = data["rows"][(page - 1) * size:page * size]
            data.update(page=page, size=size)
            handler.reply(data)
    except (ValueError, TypeError) as exc:
        handler.reply({"error": str(exc)}, 400)
    return True


def mailbox_paths():
    try:
        from . import mailbox_bridge, mailbox_personal
    except ImportError:
        import mailbox_bridge
        import mailbox_personal
    return mailbox_bridge.PATHS + mailbox_personal.WORKER_PATHS


def handle_post(app, handler, path):
    try:
        from . import mailbox_bridge, mailbox_personal
    except ImportError:
        import mailbox_bridge
        import mailbox_personal
    if mailbox_personal.handle_post(app, handler, path):
        return True
    if mailbox_bridge.handle_post(app, handler, path):
        return True
    if path not in ("/api/radar/run", "/api/radar/settings", "/api/radar/review"):
        return False
    try:
        length = int(handler.headers.get("Content-Length", "0"))
        if not 0 <= length <= 12000:
            raise ValueError("Radar request is too large")
        payload = json.loads(handler.rfile.read(length) or b"{}")
        if not isinstance(payload, dict):
            raise ValueError("Expected a JSON object")
        with app.JOB_LOCK:
            if app.JOB["state"] == "running":
                handler.reply({"error": "Wait for the active scan to finish"}, 409)
                return True
        if path.endswith("/run"):
            connection = connect(app)
            try:
                valid, _ = prerequisites(app, connection)
            finally:
                connection.close()
            if not valid:
                handler.reply({"error": "Run verification on the current sheet before starting the radar"}, 409)
                return True
            with app.JOB_LOCK:
                if app.JOB["state"] == "running":
                    handler.reply({"error": "A scan has already started"}, 409)
                    return True
                app.JOB.update(state="running", phase="radar", done=0, total=len(app.read_source()), error="")
                app.STOP_EVENT.clear()
                app.JOB["stop_requested"] = False
            threading.Thread(target=run, args=(app,), daemon=True).start()
            handler.reply({"started": True})
        elif path.endswith("/settings"):
            settings = core.validate_settings(payload)
            with app.JOB_LOCK:
                if app.JOB["state"] == "running":
                    handler.reply({"error": "Wait for the active scan to finish"}, 409)
                    return True
                connection = connect(app)
                try:
                    connection.execute("INSERT OR REPLACE INTO radar_settings VALUES (1,?)", (json.dumps(settings),))
                    connection.commit()
                finally:
                    connection.close()
            handler.reply({"settings": settings, "message": "Saved. Run the radar again to apply these settings."})
        else:
            with app.JOB_LOCK:
                if app.JOB["state"] == "running":
                    handler.reply({"error": "Wait for the active scan to finish"}, 409)
                    return True
                save_review(app, payload)
            handler.reply({"saved": True})
    except (ValueError, TypeError) as exc:
        handler.reply({"error": str(exc)}, 400)
    return True

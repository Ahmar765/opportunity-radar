"""Evidence-based opportunity scoring and campaign eligibility (no network I/O)."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

VERSION = "radar-v1.4-website-app-labels"
DIMENSIONS = {
    "apps": "Mobile app availability", "booking": "Third-party booking",
    "mobile": "Responsive layout", "ui": "Visual usability", "ux": "User experience",
}
DEFAULT_WEIGHTS = {"apps": 30, "booking": 25, "mobile": 20, "ui": 15, "ux": 10}
DEFAULT_SETTINGS = {"weights": DEFAULT_WEIGHTS, "golden_score": 60, "minimum_coverage": 60,
                    "fresh_days": 7, "browser": True, "search": True, "email": True,
                    "allow_role_accounts": False}
SUPPORTED = {"website_filled", "public_mention", "structured_match", "reference_match", "reachable"}
BOOKING_HOSTS = ("glossgenius.com", "fresha.com", "vagaro.com", "booksy.com", "schedulicity.com",
                 "square.site", "squareup.com", "acuityscheduling.com", "as.me", "mindbodyonline.com",
                 "gettimely.com", "zenoti.com", "phorest.com", "salonrunner.com", "mangomint.com")
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
NON_BOOKING_PATH = re.compile(r"/(?:terms|privacy|help|support|about|careers|pricing|features|blog|resources|solutions|learn|press|security|accessibility|contact)(?:[/_-]|$)", re.I)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def host(url):
    try:
        return (urlsplit(url if "://" in url else "https://" + url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def on_host(value, expected):
    return value == expected or value.endswith("." + expected)


def booking_provider_url(url):
    target = host(url)
    provider = next((candidate for candidate in BOOKING_HOSTS if on_host(target, candidate)), "")
    path = urlsplit(url).path.casefold()
    if (not provider or NON_BOOKING_PATH.search(path)
            or target == provider and path in ("", "/")):
        return ""
    return provider


def observation(state="unknown", reason="Not assessed", evidence=(), **data):
    return {"state": state, "reason": reason, "evidence": list(dict.fromkeys(evidence)), "data": data}


def validate_settings(payload):
    if not isinstance(payload, dict) or set(payload) - set(DEFAULT_SETTINGS):
        raise ValueError("Unknown radar setting")
    result = {**DEFAULT_SETTINGS, **payload}
    weights = result["weights"]
    legacy_keys = {"android", "ios", "booking", "mobile", "ui", "ux"}
    if isinstance(weights, dict) and set(weights) == legacy_keys:
        if any(type(w) is not int or not 0 <= w <= 100 for w in weights.values()) or sum(weights.values()) != 100:
            raise ValueError("Legacy app weights must be valid integers totalling 100")
        weights = {"apps": weights["android"] + weights["ios"], **{key: weights[key] for key in ("booking", "mobile", "ui", "ux")}}
        result["weights"] = weights
    if (not isinstance(weights, dict) or set(weights) != set(DIMENSIONS)
            or any(type(w) is not int or not 0 <= w <= 100 for w in weights.values())
            or sum(weights.values()) != 100):
        raise ValueError("All five integer weights are required and must total 100")
    for key in ("golden_score", "minimum_coverage"):
        if type(result[key]) is not int or not 0 <= result[key] <= 100:
            raise ValueError(key + " must be an integer from 0 to 100")
    if type(result["fresh_days"]) is not int or not 1 <= result["fresh_days"] <= 90:
        raise ValueError("fresh_days must be from 1 to 90")
    for key in ("browser", "search", "email", "allow_role_accounts"):
        if type(result[key]) is not bool:
            raise ValueError(key + " must be true or false")
    return result


def score(observations, weights):
    breakdown = []
    for key, label in DIMENSIONS.items():
        item = observations.get(key, observation())
        # No points and no assessed coverage for negative searches or uncertain results.
        supported = bool(item.get("evidence"))
        assessed = supported and item["state"] in ("issue", "clear")
        points = weights[key] if assessed and item["state"] == "issue" else 0
        breakdown.append({"key": key, "label": label, "weight": weights[key], "points": points,
                          "assessed": assessed, **item})
    return {"score": sum(x["points"] for x in breakdown),
            "coverage": sum(x["weight"] for x in breakdown if x["assessed"]),
            "pain_points": [x["key"] for x in breakdown if x["assessed"] and x["state"] == "issue"], "breakdown": breakdown}


def classify_app_availability(site_url, links, pages):
    """One website-label rule: any advertised platform scores zero; neither earns the app weight."""
    checked = []
    labels = {"android": [], "ios": []}
    root = host(site_url)
    for page in pages:
        url, text = str(page.get("url") or ""), str(page.get("text") or "")
        try:
            valid = urlsplit(url).scheme in ("http", "https") and bool(host(url))
        except ValueError:
            valid = False
        if not valid or not (text.strip() or page.get("checked")):
            continue
        if len(text) < 2000 and re.search(r"^(?:\s*just a moment|\s*access denied|\s*verify you are human|\s*checking your browser)", text, re.I):
            continue
        checked.append(page)
    source_urls = {p["url"] for p in checked}
    source_hosts = {host(url) for url in source_urls} | ({root} if root else set())

    def marker(text, source):
        text = re.sub(r"[-_]", " ", html_text(text)).casefold()
        # Negated statements are evidence of non-advertising, not an app badge.
        text = re.sub(r"\b(?:no|without)\s+(?:an?\s+)?(?:android|ios|iphone)\s+app\b|\b(?:android|ios|iphone)\s+app\s+(?:is\s+)?not\s+available\b", "", text)
        text = re.sub(r"\b(?:don't|do not|doesn't|does not)\s+(?:currently\s+)?(?:have|offer|provide)\s+(?:an?\s+)?(?:android|ios|iphone|ipad)\s+app\b|\b(?:android|ios|iphone|ipad)\s+app\s+(?:is\s+)?(?:coming soon|under development)\b", "", text)
        for platform, pattern in (
            ("android", r"\bgoogle\s*play\b|\bandroid\s+(?:mobile\s+)?app\b|\bapp\s+for\s+android\b"),
            ("ios", r"\bapp\s*store\b|\b(?:ios|iphone|ipad)\s+(?:mobile\s+)?app\b|\bapp\s+for\s+(?:ios|iphone|ipad)\b")):
            if re.search(pattern, text):
                labels[platform].append(source)

    for page in checked:
        marker(page.get("text", ""), page["url"])
    for item in links:
        url, source = item.get("url", ""), item.get("page", "")
        if not source or urlsplit(source).scheme not in ("http", "https") or host(source) not in source_hosts:
            continue
        try:
            p = urlsplit(url)
        except ValueError:
            continue
        if host(url) == "play.google.com" or p.scheme == "market" and bool(p.query) or p.path.casefold().endswith(".apk"):
            labels["android"].append(source)
        elif host(url) in ("apps.apple.com", "itunes.apple.com"):
            labels["ios"].append(source)
        marker(item.get("label", ""), source)
    found = {platform: bool(sources) for platform, sources in labels.items()}
    evidence = list(dict.fromkeys([source for sources in labels.values() for source in sources]))
    data = {"rule": "website_app_labels_v1", "platforms": {}, "availability": "unknown",
            "scope": "App links and labels on checked business website pages; this does not prove global app-store absence."}
    if not checked and not evidence:
        data["platforms"] = {"android": "unknown", "ios": "unknown"}
        return observation(reason="Website could not be assessed; app availability is unknown", **data)
    data["platforms"] = {platform: "listed" if present else "not_listed" for platform, present in found.items()}
    data["availability"] = "both" if all(found.values()) else "android_only" if found["android"] else "ios_only" if found["ios"] else "none"
    descriptions = {
        "both": "Android and iOS apps are listed on the website. No app points apply.",
        "android_only": "Android app listed; iOS app not listed on checked website pages. No app points apply because an app is advertised.",
        "ios_only": "iOS app listed; Android app not listed on checked website pages. No app points apply because an app is advertised.",
        "none": "Neither Android nor iOS app is listed on the checked website pages. The combined app points apply once.",
    }
    return observation("clear" if any(found.values()) else "issue", descriptions[data["availability"]],
                       evidence or [p["url"] for p in checked], **data)


def html_text(value):
    # Badge labels can contain HTML entities and hyphenated image names.
    import html
    return html.unescape(str(value or ""))


def classify_booking(site_url, links, frames=(), final_url=""):
    root = host(site_url)
    candidates = []
    for item in links:
        url = item.get("url", "")
        if urlsplit(url).scheme not in ("http", "https"):
            continue
        target = host(url)
        known = next((provider for provider in BOOKING_HOSTS if on_host(target, provider)), "")
        label = item.get("label", "").casefold()
        path = urlsplit(url).path.casefold()
        if (NON_BOOKING_PATH.search(path) and (known or not on_host(target, root))) or re.search(r"\b(powered|designed|built|website)\s+by\b", label):
            continue
        provider_route = booking_provider_url(url)
        intent = label.strip() in ("book", "schedule", "reserve") or re.search(r"\b(book\s+(now|online|with|your|an?\s+(appointment|visit|session)|appointment)|schedule\s+(online|an?\s+appointment|now)|reserve\s+(now|an?\s+appointment)|appointments)\b", label)
        if provider_route or intent:
            candidates.append({"url": url, "provider": known, "external": not on_host(target, root),
                               "source": item.get("page", site_url)})
    embedded = [url for url in frames if booking_provider_url(url)]
    external = [c for c in candidates if c["external"]]
    internal = [c for c in candidates if not c["external"]]
    if final_url and not on_host(host(final_url), root) and candidates:
        external.append({"url": final_url, "source": candidates[0]["url"],
                         "provider": host(final_url), "external": True})
        # The browser followed the first on-site entry and observed its redirect.
        internal = internal[1:]
    if embedded:
        return observation("issue", "A third-party booking widget is embedded on the business website; booking points apply automatically",
                           [site_url, *embedded], mode="embedded_third_party", providers=[host(u) for u in embedded],
                           candidates=candidates)
    if external and internal:
        return observation("issue", "A third-party booking route is available alongside on-site booking; booking points apply automatically",
                           [c["url"] for c in candidates], mode="mixed", candidates=candidates)
    if external:
        return observation("issue", "Booking link takes visitors to a different website",
                           [external[0]["source"], external[0]["url"]], mode="external",
                           providers=sorted({c["provider"] or host(c["url"]) for c in external}), candidates=candidates)
    if internal:
        return observation("review", "On-site booking entry found; completion inside the website is not yet confirmed",
                           [c["url"] for c in internal], mode="onsite_entry", candidates=candidates)
    return observation("not_found", "No booking entry found in assessed pages; absence is not confirmed",
                       [site_url] if site_url else [], mode="not_found", candidates=[])


def contact_status(values, checks, email_result):
    by_role = {}
    for check in checks:
        by_role.setdefault(check["role"], []).append(check)
    result = {}
    for role in ("companyphone", "companywebsite", "zipcode"):
        value = values.get(role, "").strip()
        evidence = [c.get("evidence", "") for c in by_role.get(role, [])
                    if c["status"] in SUPPORTED and c.get("value", "").strip() == value and c.get("evidence")]
        conflict = any(c["status"] in ("website_corrected", "reference_conflict", "conflict", "invalid", "needs_review")
                       for c in by_role.get(role, []))
        if role == "companyphone":
            plausible = 7 <= len(re.sub(r"\D", "", value)) <= 15
        elif role == "companywebsite":
            plausible = bool(host(value)) and "." in host(value)
        else:
            country = values.get("companycountry", "").strip().upper()
            plausible = bool(re.fullmatch(r"\d{5}(?:-\d{4})?", value)) if country in ("US", "USA", "UNITED STATES") else bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 -]{1,11}", value))
        result[role] = {"value": value, "supported": bool(value and plausible and evidence and not conflict),
                        "evidence": evidence, "state": "review" if conflict else "supported" if evidence and plausible else "unverified"}
    email_value = values.get("companyemail", "").strip()
    email_conflict = any(c["status"] in ("website_corrected", "reference_conflict", "conflict", "invalid", "needs_review")
                         for c in by_role.get("companyemail", []))
    email_sources = [c.get("evidence", "") for c in by_role.get("companyemail", [])
                     if c["status"] in SUPPORTED and c.get("value", "").strip().casefold() == email_value.casefold()
                     and c.get("evidence")]
    result["companyemail"] = {"value": email_value, "state": email_result.get("status", "unknown"),
                               "supported": bool(EMAIL_RE.fullmatch(email_value) and email_sources and not email_conflict
                                                 and email_result.get("campaign_ok")),
                               "evidence": email_sources, "verification": email_result}
    return result


def finalize(record, settings):
    record.update(score(record["observations"], settings["weights"]))
    missing = [role for role, item in record["contacts"].items() if not item["supported"]]
    record["campaign_ready"] = not missing
    record["eligibility_reasons"] = ["Needs verified " + {
        "companyemail": "email", "companyphone": "business phone", "companywebsite": "website", "zipcode": "ZIP/postal code"}[r] for r in missing]
    record["golden"] = (record["campaign_ready"] and record["score"] >= settings["golden_score"]
                        and record["coverage"] >= settings["minimum_coverage"])
    return record


def filter_records(records, query, settings):
    def one(key, default=""):
        value = query.get(key, [default])
        return value[0] if isinstance(value, list) else value
    def number(key, default):
        try:
            value = float(one(key, str(default)))
        except (TypeError, ValueError):
            raise ValueError("Invalid " + key)
        if not 0 <= value <= 100:
            raise ValueError(key + " must be from 0 to 100")
        return value
    lower, upper = number("min_score", 0), number("max_score", 100)
    coverage = number("min_coverage", 0)
    if lower > upper:
        raise ValueError("Minimum score exceeds maximum score")
    pain = one("pain")
    if pain and pain not in DIMENSIONS:
        raise ValueError("Unknown pain-point filter")
    term, location, email = one("q").casefold().strip(), one("location").casefold().strip(), one("email_status")
    if email and email not in ("safe", "risky", "basic_pass", "invalid", "unknown", "not_configured", "not_checked"):
        raise ValueError("Unknown email status")
    ready, golden = one("ready") == "1", one("golden") == "1"
    selected = [r for r in records if lower <= r["score"] <= upper and r["coverage"] >= coverage
                and (not ready or r["campaign_ready"]) and (not golden or r["golden"])
                and (not pain or pain in r["pain_points"])
                and (not email or r["contacts"]["companyemail"]["state"] == email)
                and (not term or term in (r["company"] + " " + r["city"] + " " + r["state"]).casefold())
                and (not location or location in (r["city"] + " " + r["state"] + " " + r["contacts"]["zipcode"]["value"]).casefold())]
    return sorted(selected, key=lambda r: (-r["score"], -r["coverage"], r["row_id"]))


def aggregate(records):
    dimensions = []
    for key, label in DIMENSIONS.items():
        assessed = sum(any(b["key"] == key and b["assessed"] for b in r["breakdown"]) for r in records)
        issues = sum(key in r["pain_points"] for r in records)
        dimensions.append({"key": key, "label": label, "assessed": assessed, "issues": issues,
                           "unknown": len(records) - assessed,
                           "percent": round(issues * 100 / assessed, 1) if assessed else None})
    return {"total": len(records), "campaign_ready": sum(r["campaign_ready"] for r in records),
            "golden": sum(r["golden"] for r in records), "dimensions": dimensions,
            "mean_coverage": round(sum(r["coverage"] for r in records) / len(records), 1) if records else 0}


def csv_safe(value):
    """Prevent campaign data and crawled text becoming executable spreadsheet formulas."""
    value = str(value if value is not None else "")
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")) else value

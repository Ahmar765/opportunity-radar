"""Bounded public discovery and a self-hosted Reacher adapter."""
from __future__ import annotations

import html
import hashlib
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
import urllib.parse
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

try:
    from .radar_core import EMAIL_RE, host, observation, on_host
    from . import search_settings
except ImportError:
    from radar_core import EMAIL_RE, host, observation, on_host
    import search_settings


def search_provider():
    configured = search_settings.provider_override() or os.environ.get("RADAR_SEARCH_PROVIDER", "hybrid").strip().casefold() or "hybrid"
    if configured not in ("hybrid", "local", "auto", "tavily", "brave", "bing"):
        raise ValueError("RADAR_SEARCH_PROVIDER must be hybrid, local, tavily, brave, bing or auto")
    if configured != "auto":
        return configured
    if search_settings.tavily_key():
        return "tavily"
    return "brave" if os.environ.get("BRAVE_SEARCH_API_KEY", "").strip() else "bing"


def quota_key():
    token = search_settings.tavily_key()
    return "tavily_quota_" + hashlib.sha256(token.encode()).hexdigest()


def search_status(index=None):
    policy = search_provider()
    configured = bool(search_settings.tavily_key())
    status = {"policy": policy, "active_provider": policy, "tavily_configured": configured,
              "fallback_reason": "", "retry_at": None}
    if policy == "hybrid":
        blocked_until = index.get_state(quota_key()).get("blocked_until", 0) if index else 0
        if not configured:
            status.update(active_provider="local", fallback_reason="No Tavily key configured; using the independent collection")
        elif blocked_until > time.time():
            status.update(active_provider="local", fallback_reason="Tavily credit limit reached; using the independent collection",
                          retry_at=datetime.fromtimestamp(blocked_until, timezone.utc).isoformat())
        else:
            status["active_provider"] = "tavily"
    return status


class Providers:
    def __init__(self, opener, public_url, index=None, fresh_days=7, prepare_local=None):
        self.opener, self.public_url = opener, public_url
        self.index, self.fresh_days = index, fresh_days
        self.search_lock = threading.Lock()
        self.last_search_provider = ""
        self.prepare_local = prepare_local
        self.local_ready = False
        self.prepare_lock = threading.Lock()

    def local_search(self, query):
        if self.index is None:
            raise ValueError("Independent search index is not configured")
        with self.prepare_lock:
            if not self.local_ready:
                if self.prepare_local:
                    self.prepare_local()
                self.local_ready = True
        self.last_search_provider = "local"
        return [{**item, "search_provider": "local"} for item in self.index.search(query, fresh_days=self.fresh_days)], ""

    def get(self, url, headers=None, timeout=12):
        if not self.public_url(url):
            raise ValueError("Only public HTTP(S) addresses can be fetched")
        request = urllib.request.Request(url, headers={"User-Agent": "OpportunityRadar/1.0", **(headers or {})})
        with self.opener.open(request, timeout=timeout) as response:
            return response.read(2_000_000).decode("utf-8", errors="replace"), response.geturl()

    def search(self, query):
        provider = search_provider()
        if provider == "local":
            return self.local_search(query)
        if provider == "hybrid":
            # One in-flight Tavily request: concurrent leads cannot each probe
            # an exhausted account before its quota state has been saved.
            with self.search_lock:
                if search_status(self.index)["active_provider"] == "local":
                    return self.local_search(query)
                try:
                    return self.tavily_search(query)
                except urllib.error.HTTPError as exc:
                    if exc.code not in (432, 433):
                        raise
                    now = datetime.fromtimestamp(time.time(), timezone.utc)
                    reset = (now.replace(year=now.year + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
                             if now.month == 12 else now.replace(month=now.month + 1, day=1, hour=0, minute=0, second=0, microsecond=0))
                    if self.index is None:
                        raise ValueError("Credit limit reached but independent search is not configured") from None
                    # Avoid suppressing Tavily for another month if the reset
                    # is later than UTC midnight on the first day.
                    retry = min(reset.timestamp(), time.time() + 3600) if now.day == 1 else reset.timestamp()
                    self.index.set_state(quota_key(), {"blocked_until": retry})
                    return self.local_search(query)
        if provider == "tavily":
            return self.tavily_search(query)
        token = os.environ.get("BRAVE_SEARCH_API_KEY", "").strip()
        if provider == "brave":
            if not token:
                raise ValueError("Brave search key is not configured")
            url = "https://api.search.brave.com/res/v1/web/search?" + urllib.parse.urlencode({"q": query, "count": 6})
            raw, _ = self.get(url, {"X-Subscription-Token": token})
            results = json.loads(raw).get("web", {}).get("results", [])
            self.last_search_provider = "brave"
            return [{"url": r.get("url", ""), "title": r.get("title", ""),
                     "description": r.get("description", ""), "search_provider": "brave"} for r in results], url
        url = "https://www.bing.com/search?" + urllib.parse.urlencode({"q": query, "format": "rss"})
        raw, _ = self.get(url)
        tree = ET.fromstring(raw)
        if tree.tag != "rss":
            raise ValueError("Search provider did not return a search feed")
        self.last_search_provider = "bing"
        return [{"url": item.findtext("link", ""), "title": item.findtext("title", ""),
                 "description": item.findtext("description", ""), "search_provider": "bing"} for item in tree.findall("./channel/item")[:6]], url

    def tavily_search(self, query):
        url = "https://api.tavily.com/search"
        if not self.public_url(url):
            raise ValueError("Only public HTTP(S) addresses can be fetched")
        payload = {"query": query, "search_depth": "basic", "auto_parameters": False,
                   "max_results": 6, "include_answer": False, "include_raw_content": False}
        request = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
            headers={"User-Agent": "OpportunityRadar/1.0", "Content-Type": "application/json",
                     "Authorization": "Bearer " + search_settings.tavily_key()})
        with self.opener.open(request, timeout=12) as response:
            result = json.loads(response.read(2_000_000).decode("utf-8"))
        if not isinstance(result, dict) or not isinstance(result.get("results"), list):
            raise ValueError("Search provider did not return a results list")
        self.last_search_provider = "tavily"
        results = [{"url": r["url"], "title": r.get("title") or "",
                    "description": r.get("content") or "", "search_provider": "tavily"} for r in result["results"][:6]
                   if isinstance(r, dict) and isinstance(r.get("url"), str) and r["url"]]
        if self.index is not None:
            self.index.enqueue([item["url"] for item in results], source_url=url)
        return results, url

    def apps(self, values, links, do_search=True):
        result = {}
        for platform, store in (("android", "play.google.com"), ("ios", "apps.apple.com")):
            official = []
            for link in links:
                url = link.get("url", "")
                if host(url) != store:
                    continue
                parsed = urllib.parse.urlsplit(url)
                if platform == "android":
                    valid = parsed.path == "/store/apps/details" and bool(urllib.parse.parse_qs(parsed.query).get("id"))
                else:
                    valid = bool(re.search(r"/id\d+", parsed.path))
                if valid:
                    official.append(link)
            if official:
                item = official[0]
                try:
                    _, final_url = self.get(item["url"])
                    if host(final_url) != store:
                        raise ValueError("Store link redirected away from the app store")
                    result[platform] = observation("clear", "App listing reachable and linked from the supplied business website",
                                                   [item.get("page", ""), final_url], app_url=final_url,
                                                   identity="official_website_link", candidates=[])
                except Exception:
                    result[platform] = observation("review", "Official website links to an app; listing could not be checked",
                                                   [item.get("page", ""), item["url"]], app_url=item["url"], candidates=[])
                continue
            if not do_search:
                result[platform] = observation(reason="No official store link found; wider search is disabled")
                continue
            try:
                query = 'site:' + store + ' "' + values.get("companyname", "").replace('"', '') + '" ' + values.get("city", "")
                candidates, source = self.search(query)
                candidates = [r for r in candidates if host(r["url"]) == store]
                result[platform] = observation("review" if candidates else "not_found",
                                               "Store candidates need business-identity review" if candidates else
                                               ("No matching app in collected pages and links; absence is not confirmed" if (not source and search_provider() in ("local", "hybrid")) else
                                                "No matching app found in this search; absence is not confirmed"),
                                               list(dict.fromkeys([r.get("source_url", "") for r in candidates] + [source])), candidates=candidates)
            except Exception:
                result[platform] = observation(reason="App discovery unavailable or blocked; retry or review manually")
        return result

    def linkedin(self, values, links, do_search=True):
        result = {}
        for role, path in (("company", "/company/"), ("owner", "/in/")):
            explicit = [link for link in links if on_host(host(link.get("url", "")), "linkedin.com")
                        and urllib.parse.urlsplit(link["url"]).path.startswith(path)
                        and (role == "company" or link.get("owner_confirmed"))]
            if explicit:
                item = explicit[0]
                result[role] = {"status": "official_link", "url": item["url"],
                                "reason": "Linked from official business evidence" if role == "company" else "Explicit owner evidence on official website",
                                "evidence": [item.get("page", ""), item["url"]], "candidates": []}
                continue
            name = values.get("ownername" if role == "owner" else "companyname", "").strip()
            if not name or not do_search:
                result[role] = {"status": "unknown", "url": "", "reason": ("Owner identity missing" if role == "owner" else "Business name missing") if not name else "Search disabled",
                                "evidence": [], "candidates": []}
                continue
            try:
                query = "site:linkedin.com" + path + ' "' + name.replace('"', '') + '" ' + values.get("city", "")
                if role == "owner":
                    query += " " + values.get("companyname", "")
                items, source = self.search(query)
                candidates = []
                tokens = re.findall(r"[a-z0-9]+", name.casefold())
                for item in items:
                    if not (on_host(host(item["url"]), "linkedin.com") and urllib.parse.urlsplit(item["url"]).path.startswith(path)):
                        continue
                    text = html.unescape(item["title"] + " " + item["description"]).casefold()
                    name_match = bool(tokens) and all(re.search(r"\b" + re.escape(t) + r"\b", text) for t in tokens)
                    city = values.get("city", "").strip().casefold()
                    location_match = bool(city) and city in text
                    business_domain = host(values.get("companywebsite", ""))
                    domain_match = bool(business_domain) and business_domain in text
                    candidates.append({**item, "name_match": name_match, "location_match": location_match,
                                       "domain_match": domain_match, "confidence": "probable" if name_match and (location_match or domain_match) else "needs_review"})
                candidates.sort(key=lambda c: (c["confidence"] != "probable", not c["domain_match"]))
                local = not source and search_provider() in ("local", "hybrid")
                result[role] = {"status": "candidate" if candidates else "not_found", "url": "",
                                "reason": ("Review candidates from collected links; linked profiles may not have been fetched" if local else
                                           "Review candidates; search position alone does not confirm identity") if candidates else
                                          ("No match in collected pages and links; the wider web was not searched" if local else "No matching public result found"),
                                "evidence": list(dict.fromkeys(filter(None, [c.get("source_url", "") for c in candidates] + [source]))),
                                "candidates": candidates}
            except Exception:
                result[role] = {"status": "unknown", "url": "", "reason": "Search unavailable or blocked",
                                "evidence": [], "candidates": []}
        return result


def normalize_reacher(email, payload, allow_role=False):
    output = {"email": email, "status": "unknown", "campaign_ok": False, "provider": "self-hosted Reacher"}
    if not isinstance(payload, dict) or str(payload.get("input", "")).strip().casefold() != email.casefold():
        return {**output, "reason": "Verifier response did not identify the requested email"}
    syntax, mx, smtp, misc = (payload.get(k, {}) for k in ("syntax", "mx", "smtp", "misc"))
    if not all(isinstance(x, dict) for x in (syntax, mx, smtp, misc)):
        return {**output, "reason": "Incomplete verifier response"}
    raw = payload.get("is_reachable")
    output.update(raw_status=raw, syntax=syntax, mx=mx, smtp=smtp, misc=misc)
    if raw not in ("safe", "risky", "invalid", "unknown"):
        return {**output, "reason": "Unrecognized verifier status"}
    if raw == "invalid":
        return {**output, "status": "invalid", "reason": "Verifier reports invalid address; see detailed SMTP/DNS result"}
    if raw == "unknown" or "error" in smtp:
        return {**output, "reason": "SMTP verification was inconclusive or blocked"}
    flags_present = (syntax.get("is_valid_syntax") is True and mx.get("accepts_mail") is True
                     and smtp.get("can_connect_smtp") is True and smtp.get("is_deliverable") is True
                     and smtp.get("is_catch_all") is False and smtp.get("is_disabled") is False
                     and smtp.get("has_full_inbox") is False and misc.get("is_disposable") is False)
    if raw == "safe" and flags_present:
        return {**output, "status": "safe", "campaign_ok": True, "reason": "SMTP-supported address; delivery is not guaranteed"}
    if raw == "risky":
        only_role = flags_present and misc.get("is_role_account") is True
        return {**output, "status": "risky", "campaign_ok": bool(only_role and allow_role),
                "role_only_risk": only_role, "reason": "Role-account exception allowed" if only_role and allow_role else "Risky address; catch-all/disposable/full/role details retained"}
    return {**output, "reason": "Required delivery evidence missing; not promoted to safe"}


def check_email(email, allow_role=False, opener=None):
    email = email.strip()
    if not EMAIL_RE.fullmatch(email):
        return {"email": email, "status": "invalid" if email else "not_checked", "campaign_ok": False,
                "reason": "Invalid email format" if email else "No business email supplied", "provider": "local syntax check"}
    url = os.environ.get("REACHER_URL", "").rstrip("/")
    if not url:
        return basic_email(email, opener)
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise ValueError("REACHER_URL must use HTTP or HTTPS")
    headers = {"Content-Type": "application/json"}
    secret = os.environ.get("REACHER_SECRET", "")
    if secret:
        headers["x-reacher-secret"] = secret
    request = urllib.request.Request(url + "/v0/check_email", data=json.dumps({"to_email": email}).encode(), headers=headers)
    try:
        # This endpoint is administrator-configured and can intentionally be on localhost/private service networking.
        client = opener or urllib.request.build_opener(NoRedirect())
        timeout = min(90, max(5, int(os.environ.get("REACHER_TIMEOUT", "35"))))
        with client.open(request, timeout=timeout) as response:
            payload = json.loads(response.read(1_000_000))
        return normalize_reacher(email, payload, allow_role)
    except Exception:
        return {"email": email, "status": "unknown", "campaign_ok": False,
                "reason": "Reacher unreachable, timed out, or returned an invalid response; retry after checking service/network",
                "provider": "self-hosted Reacher"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("Verifier endpoint redirects are not followed")


def dns_query(domain, record_type, opener=None):
    """Query fixed HTTPS resolvers. Only the domain is sent, never the mailbox."""
    client = opener or urllib.request.build_opener(NoRedirect())
    for endpoint in ("https://cloudflare-dns.com/dns-query", "https://dns.google/resolve"):
        try:
            query = urllib.parse.urlencode({"name": domain, "type": record_type})
            request = urllib.request.Request(endpoint + "?" + query,
                headers={"Accept": "application/dns-json", "User-Agent": "OpportunityRadar/1.0"})
            with client.open(request, timeout=6) as response:
                payload = json.loads(response.read(200_000))
            if (not isinstance(payload, dict) or payload.get("TC") or
                    type(payload.get("Status")) is not int or payload["Status"] not in (0, 3)):
                continue
            questions = payload.get("Question", [])
            if not any(q.get("name", "").rstrip(".").casefold() == domain.casefold()
                       and q.get("type") == record_type for q in questions if isinstance(q, dict)):
                continue
            return payload
        except Exception:
            continue
    raise ValueError("Domain lookup was unavailable")


def basic_email(email, opener=None):
    """Format and domain routing checks; never claim a mailbox exists."""
    result = {"email": email, "status": "unknown", "campaign_ok": False,
              "provider": "Basic format and domain checks", "verification_level": "format_domain",
              "syntax": {"is_valid_syntax": False}, "mx": {}, "smtp": {}, "misc": {}}
    local, _, raw_domain = email.rpartition("@")
    try:
        domain = raw_domain.encode("idna").decode("ascii").lower()
        valid = (0 < len(local.encode("utf-8")) <= 64 and len(email.encode("utf-8")) <= 254
                 and bool(re.fullmatch(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]+", local))
                 and not local.startswith(".") and not local.endswith(".") and ".." not in local
                 and len(domain) <= 253 and "." in domain
                 and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                         for label in domain.split(".")))
    except (UnicodeError, ValueError):
        valid = False
    if not valid:
        return {**result, "status": "invalid", "reason": "Invalid email format for the supported unquoted address format"}
    result["syntax"]["is_valid_syntax"] = True
    result["domain"] = domain
    if domain.split(".")[-1] in ("invalid", "test", "example", "localhost"):
        return {**result, "status": "invalid", "reason": "Reserved test domain; not a public business email domain"}
    try:
        reply = dns_query(domain, 15, opener)
        if reply["Status"] == 3:
            return {**result, "status": "invalid", "reason": "The email domain does not exist in public DNS"}
        # Accept only records for the queried name or its explicit CNAME chain.
        answers = reply.get("Answer", [])
        names = {domain}
        for _ in range(8):
            names.update(str(a.get("data", "")).rstrip(".").casefold() for a in answers
                         if isinstance(a, dict) and a.get("type") == 5
                         and str(a.get("name", "")).rstrip(".").casefold() in names)
        records = [a.get("data", "") for a in answers if isinstance(a, dict) and a.get("type") == 15
                   and str(a.get("name", "")).rstrip(".").casefold() in names]
        parsed = [re.fullmatch(r"(\d+)\s+(\S+)", record) for record in records]
        if any(not match for match in parsed):
            raise ValueError("Malformed mail routing record")
        nulls = [match for match in parsed if match[2] == "."]
        if nulls:
            if len(parsed) == 1 and int(nulls[0][1]) == 0:
                result["mx"] = {"accepts_mail": False, "records": records}
                return {**result, "status": "invalid", "reason": "The domain explicitly declares that it does not accept email (null MX)"}
            raise ValueError("Conflicting mail routing records")
        if records:
            result["mx"] = {"records": records, "routing_found": True}
            return {**result, "status": "basic_pass", "reason": "Address format passed and domain mail-routing (MX) records were found. Inbox existence, catch-all status and deliverability were not checked; not campaign-ready."}
        # SMTP permits implicit routing to the domain address when MX is absent.
        address_replies = [dns_query(domain, kind, opener) for kind in (1, 28)]
        has_address = any(a.get("type") in (1, 28) and str(a.get("name", "")).rstrip(".").casefold() in names
                          for reply in address_replies for a in reply.get("Answer", []) if isinstance(a, dict))
        if has_address:
            result["mx"] = {"records": [], "routing_found": True, "implicit": True}
            return {**result, "status": "basic_pass", "reason": "Address format passed. No MX records were found; domain address records provide possible fallback routing. Inbox existence and deliverability were not checked; not campaign-ready."}
        return {**result, "status": "invalid", "reason": "No MX or fallback domain address records were found for receiving email"}
    except Exception:
        return {**result, "reason": "Address format passed, but the domain lookup was unavailable or inconclusive. Retry later; inbox existence was not checked."}

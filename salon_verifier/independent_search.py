"""Own crawler and SQLite search index. No search engines, API keys or SDKs."""
from __future__ import annotations

import argparse
from collections import deque
from contextlib import closing
from datetime import datetime, timezone
from html.parser import HTMLParser
import ipaddress
import json
from pathlib import Path
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser

VERSION = "independent-search-v2-business-discovery"
USER_AGENT = "IndependentSearch/1.0"
MAX_BYTES = 1_500_000
ASSET = re.compile(r"\.(?:png|jpe?g|gif|webp|svg|ico|pdf|zip|mp4|mp3|woff2?|ttf|css|js)(?:$|\?)", re.I)
ACTION_PATH = re.compile(r"/(?:logout|signout|delete|remove|checkout|login|signin|wp-admin|wp-login)(?:/|\.|$)", re.I)
SEARCH_HOSTS = {"google.com", "www.google.com", "bing.com", "www.bing.com", "duckduckgo.com", "www.duckduckgo.com",
                "api.tavily.com", "api.search.brave.com", "search.brave.com"}


def normalize_url(value):
    value = str(value or "").strip()
    if not value:
        return ""
    if "://" not in value:
        value = "https://" + value
    try:
        p = urllib.parse.urlsplit(value)
        if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
            return ""
        hostname = p.hostname.casefold().rstrip(".")
        if hostname == "localhost" or hostname.endswith((".localhost", ".local")):
            return ""
        try:
            if not ipaddress.ip_address(hostname).is_global:
                return ""
        except ValueError:
            pass
        port = p.port
        netloc = ("[" + hostname + "]") if ":" in hostname else hostname
        if port and (p.scheme, port) not in (("http", 80), ("https", 443)):
            netloc += ":" + str(port)
        return urllib.parse.urlunsplit((p.scheme, netloc, p.path or "/", p.query, ""))
    except ValueError:
        return ""


def site_host(url):
    hostname = urllib.parse.urlsplit(url).hostname or ""
    return hostname.removeprefix("www.").casefold()


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text, self.titles, self.links = [], [], []
        self.hidden = 0
        self.in_title = False
        self.anchor = None
        self.noindex = self.nofollow = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("script", "style", "noscript", "template"):
            self.hidden += 1
        if tag == "title":
            self.in_title = True
        if tag == "meta" and attrs.get("name", "").casefold() in ("robots", "independentsearch"):
            directives = re.findall(r"[a-z]+", attrs.get("content", "").casefold())
            self.noindex |= "noindex" in directives or "none" in directives
            self.nofollow |= "nofollow" in directives or "none" in directives
        if tag == "a" and not self.hidden:
            self.anchor = [attrs.get("href", ""), [], "nofollow" in attrs.get("rel", "").casefold().split()]

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "template"):
            self.hidden = max(0, self.hidden - 1)
        if tag == "title":
            self.in_title = False
        if tag == "a" and self.anchor is not None:
            href, parts, nofollow = self.anchor
            self.links.append((href, " ".join(parts), nofollow))
            self.anchor = None

    def handle_data(self, text):
        if self.hidden:
            return
        text = " ".join(text.split())
        if text:
            self.text.append(text)
            if self.in_title:
                self.titles.append(text)
            if self.anchor is not None:
                self.anchor[1].append(text)


class Index:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as c, c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript("""
                CREATE TABLE IF NOT EXISTS documents (
                    id INTEGER PRIMARY KEY, url TEXT NOT NULL, source_url TEXT NOT NULL,
                    title TEXT NOT NULL, body TEXT NOT NULL, kind TEXT NOT NULL,
                    host TEXT NOT NULL, path TEXT NOT NULL, fetched_at REAL NOT NULL,
                    UNIQUE(url, source_url, kind));
                CREATE INDEX IF NOT EXISTS documents_source ON documents(source_url);
                CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(title, body);
                CREATE TABLE IF NOT EXISTS crawls (
                    seed TEXT PRIMARY KEY, completed_at REAL, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS search_state (key TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS frontier (
                    url TEXT PRIMARY KEY, host TEXT NOT NULL, depth INTEGER NOT NULL,
                    source_url TEXT NOT NULL, priority INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
                    last_attempt REAL NOT NULL DEFAULT 0, reason TEXT NOT NULL DEFAULT '');
                CREATE INDEX IF NOT EXISTS frontier_work ON frontier(state,depth,priority,last_attempt);
            """)

    def connect(self):
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        return c

    def replace_page(self, url, title, text, links, *, noindex=False, fetched_at=None):
        url = normalize_url(url)
        if not url:
            raise ValueError("Page URL must be public HTTP(S)")
        stamp = time.time() if fetched_at is None else fetched_at
        with closing(self.connect()) as c, c:
            c.execute("DELETE FROM documents_fts WHERE rowid IN (SELECT id FROM documents WHERE source_url=?)", (url,))
            c.execute("DELETE FROM documents WHERE source_url=?", (url,))
            if noindex:
                return
            documents = [(url, title[:500] or url, text[:200_000], "page")]
            seen = {url}
            for href, label in links[:500]:
                target = normalize_url(urllib.parse.urljoin(url, href))
                if not target or target in seen:
                    continue
                seen.add(target)
                # Anchor/URL text describes a link; the whole source page must
                # not make every employee profile match the same owner name.
                slug = urllib.parse.unquote(urllib.parse.urlsplit(target).path)
                documents.append((target, label[:500] or target, (label + " " + slug)[:2000], "link"))
            for target, heading, body, kind in documents:
                p = urllib.parse.urlsplit(target)
                cursor = c.execute("INSERT INTO documents(url,source_url,title,body,kind,host,path,fetched_at) VALUES(?,?,?,?,?,?,?,?)",
                    (target, url, heading, body, kind, p.hostname, p.path.casefold(), stamp))
                c.execute("INSERT INTO documents_fts(rowid,title,body) VALUES(?,?,?)", (cursor.lastrowid, heading, body))

    def search(self, query, limit=6, fresh_days=7):
        if not isinstance(query, str) or len(query) > 500:
            raise ValueError("Search must be at most 500 characters")
        if not 1 <= limit <= 50:
            raise ValueError("Search limit must be between 1 and 50")
        scope = re.search(r"(?:^|\s)site:([^\s]+)", query, re.I)
        site = urllib.parse.urlsplit("https://" + scope.group(1)) if scope else None
        if site and (not site.hostname or site.username or site.password or site.query or site.fragment):
            raise ValueError("Invalid site filter")
        terms_query = re.sub(r"(?:^|\s)site:[^\s]+", " ", query, flags=re.I)
        quoted = re.findall(r'"([^"]+)"', terms_query)
        # Name in quotes is required. Unquoted city/company words rank later
        # through existing identity checks, rather than hiding name matches.
        tokens = list(dict.fromkeys(re.findall(r"[^\W_]+", " ".join(quoted) if quoted else terms_query, re.UNICODE)))[:24]
        if not tokens:
            return []
        match = " AND ".join('"' + token.replace('"', '""') + '"' for token in tokens)
        sql = """SELECT d.*, bm25(documents_fts) AS rank,
                    snippet(documents_fts,1,'','', ' ... ',32) AS excerpt
                 FROM documents_fts JOIN documents d ON d.id=documents_fts.rowid
                 WHERE documents_fts MATCH ? AND d.fetched_at >= ?"""
        params = [match, time.time() - fresh_days * 86400]
        if site:
            hostname = site.hostname.casefold().removeprefix("www.")
            suffix = "." + hostname
            sql += " AND (d.host=? OR substr(d.host,-?)=?)"
            params += [hostname, len(suffix), suffix]
            if site.path:
                # No SQL wildcard interpretation of user input.
                sql += " AND substr(d.path,1,?)=?"
                params += [len(site.path), site.path.casefold()]
        sql += " ORDER BY d.kind='link', rank, d.url LIMIT ?"
        params.append(min(500, limit * 8))
        with closing(self.connect()) as c:
            rows = c.execute(sql, params).fetchall()
        results, seen = [], set()
        for row in rows:
            if row["url"] in seen:
                continue
            seen.add(row["url"])
            results.append({"url": row["url"], "title": row["title"], "description": row["excerpt"] or row["body"][:300],
                "source_url": row["source_url"], "source_kind": row["kind"],
                "collected_at": datetime.fromtimestamp(row["fetched_at"], timezone.utc).isoformat(),
                "target_fetched": row["kind"] == "page"})
            if len(results) == limit:
                break
        return results

    def stats(self):
        with closing(self.connect()) as c:
            counts = {r[0]: r[1] for r in c.execute("SELECT kind,COUNT(*) FROM documents GROUP BY kind")}
            crawls = c.execute("SELECT COUNT(*),MAX(completed_at) FROM crawls").fetchone()
            queue = {r[0]: r[1] for r in c.execute("SELECT state,COUNT(*) FROM frontier GROUP BY state")}
        return {"pages": counts.get("page", 0), "links": counts.get("link", 0), "sites": crawls[0],
                "last_crawled_at": datetime.fromtimestamp(crawls[1], timezone.utc).isoformat() if crawls[1] else None,
                "queue": queue,
                "scope": "Only collected public pages and links. No live web-wide search or search API."}

    def saved_crawl(self, seed, fresh_days):
        with closing(self.connect()) as c:
            row = c.execute("SELECT completed_at,payload FROM crawls WHERE seed=?", (seed,)).fetchone()
        if row and row[0] > time.time() - fresh_days * 86400:
            return {**json.loads(row[1]), "cached": True}

    def save_crawl(self, seed, report):
        with closing(self.connect()) as c, c:
            c.execute("INSERT OR REPLACE INTO crawls VALUES(?,?,?)", (seed, time.time(), json.dumps(report)))

    def get_state(self, key):
        with closing(self.connect()) as c:
            row = c.execute("SELECT payload FROM search_state WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else {}

    def set_state(self, key, payload):
        with closing(self.connect()) as c, c:
            c.execute("INSERT OR REPLACE INTO search_state VALUES(?,?)", (key, json.dumps(payload)))

    def enqueue(self, urls, depth=0, source_url="", max_frontier=5000):
        with closing(self.connect()) as c, c:
            slots = max(0, max_frontier - c.execute("SELECT COUNT(*) FROM frontier").fetchone()[0])
            added = 0
            for value in urls:
                url = normalize_url(value)
                if not url:
                    continue
                p = urllib.parse.urlsplit(url)
                # The discovery graph never delegates queries to web search
                # services. It follows public business/directory pages only.
                if p.hostname in SEARCH_HOSTS or p.query or ASSET.search(url) or ACTION_PATH.search(p.path):
                    continue
                existing = c.execute("SELECT depth FROM frontier WHERE url=?", (url,)).fetchone()
                if existing:
                    if depth < existing[0]:
                        c.execute("UPDATE frontier SET depth=? WHERE url=?", (depth, url))
                    continue
                if added >= slots:
                    break
                priority = 0 if any(word in p.path.casefold() for word in ("about", "team", "contact", "owner", "member", "directory", "location")) else 1
                c.execute("INSERT INTO frontier(url,host,depth,source_url,priority) VALUES(?,?,?,?,?)",
                          (url, site_host(url), depth, source_url, priority))
                added += 1
        return added

    def next_url(self, max_depth, excluded_hosts=()):
        sql = "SELECT * FROM frontier WHERE state IN ('pending','failed') AND last_attempt<? AND depth<=?"
        args = [time.time() - 60, max_depth]
        if excluded_hosts:
            sql += " AND host NOT IN (" + ",".join("?" for _ in excluded_hosts) + ")"
            args.extend(excluded_hosts)
        with closing(self.connect()) as c:
            row = c.execute(sql + " ORDER BY depth,priority,last_attempt,url LIMIT 1", args).fetchone()
        return dict(row) if row else None

    def finish_url(self, url, state, reason=""):
        with closing(self.connect()) as c, c:
            c.execute("UPDATE frontier SET state=?,last_attempt=?,reason=? WHERE url=?", (state, time.time(), reason, url))

    def refresh_queue(self, fresh_days):
        with closing(self.connect()) as c, c:
            c.execute("UPDATE frontier SET state='pending',last_attempt=0 WHERE state IN ('done','blocked') AND last_attempt<?",
                      (time.time() - fresh_days * 86400,))


class Robots:
    def __init__(self, opener, public_url):
        self.opener, self.public_url = opener, public_url
        self.cache = {}

    def check(self, url):
        p = urllib.parse.urlsplit(url)
        origin = p.scheme + "://" + p.netloc
        if origin not in self.cache:
            robot_url = origin + "/robots.txt"
            parser = urllib.robotparser.RobotFileParser(robot_url)
            try:
                if not self.public_url(robot_url):
                    raise ValueError("Non-public robots address")
                request = urllib.request.Request(robot_url, headers={"User-Agent": USER_AGENT})
                with self.opener.open(request, timeout=8) as response:
                    final = normalize_url(response.geturl())
                    if not final or not self.public_url(final) or site_host(final) != site_host(robot_url):
                        raise ValueError("Non-public robots redirect")
                    raw = response.read(256_001)
                    if len(raw) > 256_000:
                        raise ValueError("Robots file exceeds read limit")
                    if "text/html" in response.headers.get("Content-Type", "").casefold():
                        raise ValueError("Robots file returned HTML")
                    parser.parse(raw.decode("utf-8", errors="replace").splitlines())
            except urllib.error.HTTPError as exc:
                parser.parse(["User-agent: *", "Allow: /" if exc.code == 404 else "Disallow: /"])
            except (OSError, ValueError):
                parser.parse(["User-agent: *", "Disallow: /"])
            self.cache[origin] = parser
        parser = self.cache[origin]
        delay = parser.crawl_delay(USER_AGENT) or parser.crawl_delay("*") or 1
        return parser.can_fetch(USER_AGENT, url), delay


class CrawlRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, seed, public_url, robots, stop=None, last_request=None):
        self.seed, self.public_url, self.robots = seed, public_url, robots
        self.stop = stop or threading.Event()
        self.last_request = last_request if last_request is not None else {}

    def redirect_request(self, request, fp, code, msg, headers, newurl):
        target = normalize_url(urllib.parse.urljoin(request.full_url, newurl))
        if not target or site_host(target) != site_host(self.seed) or not self.public_url(target):
            raise urllib.error.URLError("Crawl redirect leaves the public seed website")
        allowed, delay = self.robots.check(target)
        if not allowed or delay > 30:
            raise urllib.error.URLError("Crawl redirect is disallowed by robots.txt")
        origin = urllib.parse.urlsplit(target).netloc
        remaining = max(0, self.last_request.get(origin, 0) + max(1, delay) - time.monotonic())
        if self.stop.wait(remaining):
            raise urllib.error.URLError("Crawl stopped before following redirect")
        self.last_request[origin] = time.monotonic()
        return super().redirect_request(request, fp, code, msg, headers, target)


def fetch_document(url, opener, public_url):
    if not public_url(url):
        raise ValueError("Only public HTTP(S) pages can be crawled")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with opener.open(request, timeout=8) as response:
        final = normalize_url(response.geturl())
        if not final or not public_url(final):
            raise ValueError("Non-public page redirect")
        if not any(kind in response.headers.get("Content-Type", "").casefold() for kind in ("text/html", "text/plain")):
            raise ValueError("Page did not return HTML or text")
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("Page exceeds read limit")
        parser = PageParser()
        parser.feed(raw.decode(response.headers.get_content_charset() or "utf-8", errors="replace"))
        directives = re.findall(r"[a-z]+", response.headers.get("X-Robots-Tag", "").casefold())
        return {"url": final, "title": " ".join(parser.titles), "text": " ".join(parser.text),
                "links": parser.links, "noindex": parser.noindex or "noindex" in directives or "none" in directives,
                "nofollow": parser.nofollow or "nofollow" in directives or "none" in directives}


def crawl(index, seed, opener, public_url, *, max_pages=8, max_depth=2, fresh_days=7, stop=None, loader=None, robots=None):
    seed = normalize_url(seed)
    if not seed:
        raise ValueError("Supply a public HTTP(S) seed URL")
    if not 1 <= max_pages <= 50 or not 0 <= max_depth <= 4:
        raise ValueError("Crawl limit must be 1-50 pages and depth 0-4")
    saved = index.saved_crawl(seed, fresh_days)
    if saved:
        return saved
    stop = stop or threading.Event()
    robots = robots or Robots(opener, public_url)
    last_request = {}
    safe_opener = urllib.request.build_opener(CrawlRedirect(seed, public_url, robots, stop, last_request))
    loader = loader or (lambda url: fetch_document(url, safe_opener, public_url))
    queue, seen, visited = deque([(seed, 0)]), set(), set()
    report = {"seed": seed, "pages": 0, "blocked": 0, "failed": 0, "noindex": 0, "stopped": False}
    attempts = 0
    while queue and attempts < max_pages:
        if stop.is_set():
            report["stopped"] = True
            break
        url, depth = queue.popleft()
        if url in seen:
            continue
        seen.add(url)
        attempts += 1
        try:
            if not public_url(url):
                report["blocked"] += 1
                continue
            allowed, delay = robots.check(url)
            if not allowed or delay > 30:
                report["blocked"] += 1
                continue
            origin = urllib.parse.urlsplit(url).netloc
            remaining = max(0, last_request.get(origin, 0) + max(1, delay) - time.monotonic())
            if stop.wait(remaining):
                report["stopped"] = True
                break
            last_request[origin] = time.monotonic()
            page = loader(url)
            final = normalize_url(page["url"])
            # www and HTTPS redirects are allowed; another business's host is not.
            if not final or site_host(final) != site_host(seed) or not public_url(final):
                report["blocked"] += 1
                continue
            allowed_final, _ = robots.check(final)
            if not allowed_final:
                report["blocked"] += 1
                continue
            if final in visited:
                continue
            visited.add(final)
            links = [] if page["nofollow"] else [(href, label) for href, label, nofollow in page["links"] if not nofollow]
            index.replace_page(final, page["title"], page["text"], links, noindex=page["noindex"])
            report["noindex"] += bool(page["noindex"])
            report["pages"] += not page["noindex"]
            if depth < max_depth:
                priority = lambda link: (not any(word in (link[0] + " " + link[1]).casefold()
                                                for word in ("about", "team", "owner", "contact", "location", "staff")))
                for href, _ in sorted(links[:500], key=priority):
                    target = normalize_url(urllib.parse.urljoin(final, href))
                    if (target and site_host(target) == site_host(seed) and target not in seen
                            and not ASSET.search(target) and not urllib.parse.urlsplit(target).query and len(queue) < 500):
                        queue.append((target, depth + 1))
        except (OSError, ValueError, UnicodeError):
            report["failed"] += 1
    if not report["stopped"] and not report["failed"]:
        index.save_crawl(seed, report)
    return report


def explore(index, seeds, opener, public_url, *, max_pages=100, max_depth=2, max_frontier=5000,
            fresh_days=7, stop=None, progress=None, loader=None, robots=None):
    """Grow a persistent business discovery graph across public linked websites.

    Unlike the bounded per-site crawl, the queue survives each batch and crosses
    domains. It is a small growing index, not a pre-existing internet-wide index.
    """
    if not 1 <= max_pages <= 500 or not 0 <= max_depth <= 4 or not 100 <= max_frontier <= 50_000:
        raise ValueError("Discovery limits: 1-500 pages, depth 0-4, and frontier 100-50000 URLs")
    index.refresh_queue(fresh_days)
    index.enqueue(seeds, max_frontier=max_frontier)
    stop = stop or threading.Event()
    robots = robots or Robots(opener, public_url)
    last_request, host_counts = {}, {}
    result = {"attempted": 0, "pages": 0, "blocked": 0, "failed": 0, "stopped": False}
    for _ in range(max_pages):
        if stop.is_set():
            result["stopped"] = True
            break
        row = index.next_url(max_depth, [host for host, count in host_counts.items() if count >= 8])
        if row is None:
            break
        url = row["url"]
        host_counts[row["host"]] = host_counts.get(row["host"], 0) + 1
        result["attempted"] += 1
        try:
            if not public_url(url):
                index.finish_url(url, "blocked", "Non-public address")
                result["blocked"] += 1
                continue
            allowed, delay = robots.check(url)
            if not allowed or delay > 30:
                index.finish_url(url, "blocked", "Robots restriction or crawl delay exceeds batch limit")
                result["blocked"] += 1
                continue
            origin = urllib.parse.urlsplit(url).netloc
            wait = max(0, last_request.get(origin, 0) + max(1, delay) - time.monotonic())
            if stop.wait(wait):
                result["stopped"] = True
                break
            last_request[origin] = time.monotonic()
            if loader:
                page = loader(url)
            else:
                transport = urllib.request.build_opener(CrawlRedirect(url, public_url, robots, stop, last_request))
                page = fetch_document(url, transport, public_url)
            final = normalize_url(page["url"])
            if not final or site_host(final) != site_host(url) or not public_url(final) or not robots.check(final)[0]:
                index.finish_url(url, "blocked", "Redirect leaves the permitted source or destination is blocked")
                result["blocked"] += 1
                continue
            links = [] if page["nofollow"] else [(href, label) for href, label, nofollow in page["links"] if not nofollow]
            index.replace_page(final, page["title"], page["text"], links, noindex=page["noindex"])
            if row["depth"] < max_depth:
                index.enqueue([urllib.parse.urljoin(final, href) for href, _ in links[:500]], row["depth"] + 1,
                              final, max_frontier=max_frontier)
            index.finish_url(url, "done")
            result["pages"] += not page["noindex"]
        except (OSError, ValueError, UnicodeError) as exc:
            index.finish_url(url, "failed", type(exc).__name__)
            result["failed"] += 1
        finally:
            if progress:
                progress(result["attempted"], max_pages)
    result["queue"] = index.stats()["queue"]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, help="Index database (defaults to the verifier data directory)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    query_parser = commands.add_parser("query")
    query_parser.add_argument("query")
    crawl_parser = commands.add_parser("crawl")
    crawl_parser.add_argument("urls", nargs="*")
    crawl_parser.add_argument("--sheet", action="store_true", help="Seed from the selected spreadsheet's company websites")
    crawl_parser.add_argument("--max-pages", type=int, default=8)
    crawl_parser.add_argument("--refresh", action="store_true")
    discovery_parser = commands.add_parser("explore", help="Grow the business index across linked public sites; resume the same queue on the next batch")
    discovery_parser.add_argument("urls", nargs="*", help="Business/directory seed URLs")
    discovery_parser.add_argument("--sheet", action="store_true")
    discovery_parser.add_argument("--max-pages", type=int, default=100)
    discovery_parser.add_argument("--max-depth", type=int, default=2)
    discovery_parser.add_argument("--max-frontier", type=int, default=5000)
    discovery_parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    try:
        from . import app
    except ImportError:
        import app
    index = Index(args.db or app.STATE_ROOT / "search_index.sqlite3")
    if args.command == "status":
        result = index.stats()
    elif args.command == "query":
        result = {"scope": index.stats()["scope"], "results": index.search(args.query)}
    else:
        seeds = list(args.urls)
        if args.sheet:
            seeds.extend(app.row_value(row, "companywebsite") for row in app.read_source())
        seeds = list(dict.fromkeys(normalize_url(url) for url in seeds if url))
        seeds = [url for url in seeds if url]
        if not seeds and args.command != "explore":
            parser.error("Provide seed URLs or use --sheet with a mapped company website column")
        if args.command == "explore":
            result = explore(index, seeds, app.OPENER, app.public_url, max_pages=args.max_pages,
                             max_depth=args.max_depth, max_frontier=args.max_frontier, fresh_days=0 if args.refresh else 7)
        else:
            result = [crawl(index, seed, app.OPENER, app.public_url, max_pages=args.max_pages,
                            fresh_days=0 if args.refresh else 7) for seed in seeds]
    print(json.dumps(result, indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()

import json
from email.message import Message
from pathlib import Path
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import socket
import urllib.error
import urllib.request
from unittest.mock import MagicMock, patch

from salon_verifier import independent_search as own, radar_providers as providers


def document(url, text="Studio One Boston", links=(), **kwargs):
    return {"url": url, "title": "Studio One", "text": text, "links": list(links),
            "noindex": False, "nofollow": False, **kwargs}


class FastStop(threading.Event):
    def wait(self, timeout=None):
        return self.is_set()


class IndexFixture:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "search.sqlite3"
        self.index = own.Index(self.path)


class IndexTests(IndexFixture, unittest.TestCase):

    def test_pages_links_and_source_provenance_survive_restart(self):
        self.index.replace_page("https://studio.example/about", "Studio One", "Studio One is in Boston", [
            ("https://linkedin.com/company/studio-one", "Studio One on LinkedIn"),
            ("https://linkedin.com/company/studio-one#about", "Repeated link"),
        ])
        restarted = own.Index(self.path)
        page = restarted.search("Studio Boston")[0]
        self.assertTrue(page["target_fetched"])
        link = restarted.search('site:linkedin.com/company/ "Studio One" Boston')[0]
        self.assertFalse(link["target_fetched"])
        self.assertEqual(link["source_url"], "https://studio.example/about")
        self.assertEqual(restarted.stats()["pages"], 1)
        self.assertEqual(restarted.stats()["links"], 1)

    def test_update_removes_vanished_links_and_noindex_removes_page(self):
        self.index.replace_page("https://studio.example/", "Studio One", "Original owner Alice", [("/alice", "Alice")])
        self.index.replace_page("https://studio.example/", "Studio One", "New owner Jane", [])
        self.assertEqual(self.index.search("Alice"), [])
        self.assertEqual(len(self.index.search("Jane")), 1)
        self.index.replace_page("https://studio.example/", "Studio One", "Jane", [], noindex=True)
        self.assertEqual(self.index.search("Jane"), [])
        self.assertEqual(self.index.stats()["pages"], 0)

    def test_expired_evidence_and_unrelated_profile_are_not_returned(self):
        self.index.replace_page("https://studio.example/", "Studio One", "Owner Jane Smith manages employee Alice Brown", [
            ("https://linkedin.com/in/alice-brown", "Alice Brown"),
            ("https://linkedin.com.evil.example/in/jane-smith", "Jane Smith"),
        ])
        self.assertEqual(self.index.search('site:linkedin.com/in/ "Jane Smith" Studio One'), [])
        self.index.replace_page("https://old.example/", "Expired", "Expired offer", [], fetched_at=time.time() - 9 * 86400)
        self.assertEqual(self.index.search("Expired", fresh_days=7), [])

    def test_query_operators_are_literal_and_urls_are_restricted(self):
        self.index.replace_page("https://studio.example/", "Studio One", "Jane Smith", [])
        self.assertEqual(self.index.search('"Jane" OR (anything:* -) "missing"'), [])
        self.assertEqual(self.index.search(""), [])
        with self.assertRaises(ValueError):
            self.index.search("a" * 501)
        with self.assertRaises(ValueError):
            self.index.search("Jane", limit=51)
        for url in ("http://127.0.0.1/", "http://[::1]/", "http://localhost/", "file:///secret", "https://user:secret@example.com/"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.index.replace_page(url, "Secret", "Secret", [])

    def test_local_provider_never_uses_api_even_with_existing_keys(self):
        self.index.replace_page("https://studio.example/", "Studio One", "Studio One Boston", [
            ("https://linkedin.com/company/studio-one", "Studio One Boston"),
        ])
        opener = MagicMock()
        api = providers.Providers(opener, lambda url: True, index=self.index)
        with patch.dict("os.environ", {"RADAR_SEARCH_PROVIDER": "local", "TAVILY_API_KEY": "unused", "BRAVE_SEARCH_API_KEY": "unused"}):
            company = api.linkedin({"companyname": "Studio One", "city": "Boston"}, [])["company"]
            self.assertEqual(company["status"], "candidate")
            self.assertEqual(company["url"], "")
            self.assertEqual(company["evidence"], ["https://studio.example/"])
            self.assertEqual(company["candidates"][0]["confidence"], "probable")
            opener.open.assert_not_called()
            empty = api.linkedin({"companyname": "Not In Collection"}, [])["company"]
            self.assertIn("wider web was not searched", empty["reason"])

    def test_default_is_hybrid_and_local_mode_never_uses_existing_keys(self):
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(providers.search_provider(), "hybrid")
            self.assertEqual(providers.search_status(self.index)["active_provider"], "local")
        with patch.dict("os.environ", {"RADAR_SEARCH_PROVIDER": "local", "TAVILY_API_KEY": "unused"}):
            self.assertEqual(providers.search_provider(), "local")
        with patch.dict("os.environ", {"RADAR_SEARCH_PROVIDER": "invalid"}), self.assertRaises(ValueError):
            providers.search_provider()


class CrawlerTests(IndexFixture, unittest.TestCase):
    def test_boundaries_depth_robots_and_completed_site_cache(self):
        allowed = MagicMock()
        allowed.check.side_effect = lambda url: (not url.endswith("/private"), 1)
        pages = {
            "https://studio.example/": document("https://studio.example/", links=[
                ("/about", "About", False), ("/private", "Private", False), ("/style.css", "Styles", False),
                ("/search?q=x", "Dynamic search", False), ("https://other.example/", "Other", False),
                ("/ignored", "No follow", True)]),
            "https://studio.example/about": document("https://studio.example/about", links=[("/deep", "Deeper", False)]),
        }
        loader = MagicMock(side_effect=lambda url: pages[url])
        report = own.crawl(self.index, "https://studio.example/", None, lambda url: True,
                           max_pages=5, max_depth=1, robots=allowed, loader=loader, stop=FastStop())
        self.assertEqual(report["pages"], 2)
        self.assertEqual(report["blocked"], 1)
        self.assertEqual([x.args[0] for x in loader.call_args_list], list(pages))
        again = own.crawl(self.index, "https://studio.example/", None, lambda url: True, robots=allowed, loader=loader)
        self.assertTrue(again["cached"])
        self.assertEqual(loader.call_count, 2)
        self.assertEqual(self.index.search("Ignored"), [])

    def test_stop_saves_pages_and_only_caches_completed_roots(self):
        stop = FastStop()
        robots = MagicMock()
        robots.check.return_value = (True, 1)
        def loader(url):
            stop.set()
            return document(url, links=[("/about", "About", False)])
        report = own.crawl(self.index, "https://studio.example/", None, lambda url: True, robots=robots, loader=loader, stop=stop)
        self.assertTrue(report["stopped"])
        self.assertEqual(self.index.stats()["pages"], 1)
        self.assertIsNone(self.index.saved_crawl("https://studio.example/", 7))

    def test_page_limit_and_private_or_cross_host_redirects(self):
        robots = MagicMock()
        robots.check.return_value = (True, 1)
        loader = MagicMock(return_value=document("https://studio.example/", links=[("/about", "About", False)]))
        report = own.crawl(self.index, "https://studio.example/", None, lambda url: True, max_pages=1,
                           robots=robots, loader=loader, stop=FastStop())
        self.assertEqual(report["pages"], 1)
        self.assertEqual(loader.call_count, 1)
        handler = own.CrawlRedirect("https://studio.example/", lambda url: True, robots)
        request = urllib.request.Request("https://studio.example/")
        for target in ("http://127.0.0.1/", "https://other.example/", "file:///secret"):
            with self.subTest(target=target), self.assertRaises(urllib.error.URLError):
                handler.redirect_request(request, None, 302, "", {}, target)
        robots.check.return_value = (False, 1)
        with self.assertRaises(urllib.error.URLError):
            handler.redirect_request(request, None, 302, "", {}, "/private")

    def test_parser_omits_scripts_and_obeys_noindex_nofollow(self):
        parser = own.PageParser()
        parser.feed('<title>Studio One</title><script>Secret script content</script><style>Invisible CSS</style>'
                    '<meta name="robots" content="noindex,nofollow"><p>Visible text</p>'
                    '<a href="/team" rel="nofollow">Team &amp; owners</a>')
        self.assertEqual(parser.titles, ["Studio One"])
        self.assertNotIn("Secret", " ".join(parser.text))
        self.assertTrue(parser.noindex)
        self.assertTrue(parser.nofollow)
        self.assertEqual(parser.links, [("/team", "Team & owners", True)])


class BusinessDiscoveryTests(IndexFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.robots = MagicMock()
        self.robots.check.side_effect = lambda url: (not url.startswith('https://linkedin.com/'), 1)

    def test_persistent_graph_crosses_business_domains_and_discovers_owner_link(self):
        pages = {
            'https://directory.example/': document('https://directory.example/', links=[('https://studio.example/', 'Studio One', False)]),
            'https://studio.example/': document('https://studio.example/', links=[('/team', 'Our team', False), ('https://api.tavily.com/search', 'Search API', False)]),
            'https://studio.example/team': document('https://studio.example/team', links=[('https://linkedin.com/in/jane-smith', 'Jane Smith owner', False)]),
        }
        loader = MagicMock(side_effect=lambda url: pages[url])
        own.explore(self.index, ['https://directory.example/'], None, lambda url: True, max_pages=2,
                    max_depth=3, robots=self.robots, loader=loader, stop=FastStop())
        restarted = own.Index(self.path)
        report = own.explore(restarted, [], None, lambda url: True, max_pages=10, max_depth=3,
                             robots=self.robots, loader=loader, stop=FastStop())
        self.assertEqual(report['pages'], 1)
        self.assertEqual(report['blocked'], 1)
        self.assertEqual([call.args[0] for call in loader.call_args_list], list(pages))
        match = restarted.search('site:linkedin.com/in/ "Jane Smith"')[0]
        self.assertEqual(match['source_url'], 'https://studio.example/team')
        self.assertFalse(match['target_fetched'])
        self.assertEqual(restarted.stats()['queue']['done'], 3)

    def test_stop_resumes_at_next_page_instead_of_restarting_root(self):
        stop = FastStop()
        def first(url):
            stop.set()
            return document(url, links=[('https://other.example/team', 'Owners', False)])
        own.explore(self.index, ['https://studio.example/'], None, lambda url: True, max_pages=10,
                    robots=self.robots, loader=first, stop=stop)
        second = MagicMock(side_effect=lambda url: document(url))
        own.explore(self.index, [], None, lambda url: True, robots=self.robots, loader=second, stop=FastStop())
        self.assertEqual([call.args[0] for call in second.call_args_list], ['https://other.example/team'])

    def test_depth_host_and_queue_limits_bound_discovery(self):
        def page(url):
            return document(url, links=[('/team/' + str(i), 'Team ' + str(i), False) for i in range(20)] if url.endswith('/') else [])
        report = own.explore(self.index, ['https://studio.example/'], None, lambda url: True, max_pages=50,
                             robots=self.robots, loader=page, stop=FastStop())
        self.assertEqual(report['pages'], 8)
        self.assertEqual(report['queue']['pending'], 13)
        own.explore(self.index, ['https://elsewhere.example/'], None, lambda url: True, max_pages=1, max_depth=0,
                    robots=self.robots, loader=page, stop=FastStop())
        self.assertIsNone(self.index.next_url(0))
        self.index.enqueue(['https://new.example/' + str(i) for i in range(150)], max_frontier=100)
        self.assertEqual(sum(self.index.stats()['queue'].values()), 100)

    def test_failed_fetch_is_retryable_and_private_addresses_never_load(self):
        fail = MagicMock(side_effect=urllib.error.URLError('Offline'))
        own.explore(self.index, ['https://studio.example/'], None, lambda url: True, robots=self.robots, loader=fail, stop=FastStop())
        self.assertIsNone(self.index.next_url(2))
        later = time.time() + 61
        success = MagicMock(side_effect=lambda url: document(url))
        with patch.object(own.time, 'time', return_value=later):
            own.explore(self.index, [], None, lambda url: True, robots=self.robots, loader=success, stop=FastStop())
        self.assertEqual(success.call_count, 1)
        self.index.enqueue(['http://127.0.0.1/', 'https://private.example/'])
        own.explore(self.index, [], None, lambda url: False, robots=self.robots, loader=success, stop=FastStop())
        self.assertEqual(success.call_count, 1)


class TransportTests(unittest.TestCase):
    def response(self, url, body, content_type="text/plain"):
        response = MagicMock()
        response.geturl.return_value = url
        response.read.return_value = body
        response.headers = Message()
        response.headers["Content-Type"] = content_type
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = response
        return opener, response

    def test_robots_allow_disallow_crawl_delay_and_failure(self):
        opener, _ = self.response("https://studio.example/robots.txt", b"User-agent: *\nDisallow: /private\nCrawl-delay: 2")
        policy = own.Robots(opener, lambda url: True)
        self.assertEqual(policy.check("https://studio.example/about"), (True, 2))
        self.assertEqual(policy.check("https://studio.example/private"), (False, 2))
        self.assertEqual(opener.open.call_count, 1)
        for code, allowed in ((404, True), (403, False), (500, False)):
            with self.subTest(code=code):
                opener.open.side_effect = urllib.error.HTTPError("https://studio.example/robots.txt", code, "Failed", {}, None)
                self.assertEqual(own.Robots(opener, lambda url: True).check("https://studio.example/")[0], allowed)
        opener.open.side_effect = urllib.error.URLError("Network blocked")
        self.assertFalse(own.Robots(opener, lambda url: True).check("https://studio.example/")[0])

    def test_document_fetch_checks_size_content_type_and_response_directives(self):
        opener, response = self.response("https://studio.example/", b"<title>Studio</title><p>Public page</p>", "text/html")
        response.headers["X-Robots-Tag"] = "noindex"
        result = own.fetch_document("https://studio.example/", opener, lambda url: True)
        self.assertEqual(result["title"], "Studio")
        self.assertTrue(result["noindex"])
        response.read.return_value = b"x" * (own.MAX_BYTES + 1)
        with self.assertRaises(ValueError):
            own.fetch_document("https://studio.example/", opener, lambda url: True)
        opener.open.reset_mock()
        with self.assertRaises(ValueError):
            own.fetch_document("https://studio.example/", opener, lambda url: False)
        opener.open.assert_not_called()


class CrawlHTTPTests(IndexFixture, unittest.TestCase):
    def test_real_http_crawl_indexes_link_and_blocks_disallowed_redirect(self):
        calls = []
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                calls.append(self.path)
                if self.path == '/redirect':
                    self.send_response(302)
                    self.send_header('Location', '/private')
                    self.end_headers()
                    return
                pages = {
                    '/robots.txt': 'User-agent: *\nDisallow: /private',
                    '/': '<title>Studio One</title><a href="/team">Our team</a><a href="/redirect">Redirect</a>'
                         '<a href="https://api.tavily.com/search">External URL</a>',
                    '/team': '<title>Studio One team</title><p>Owner Jane Smith</p>'
                             '<a href="https://linkedin.com/in/jane-smith">Jane Smith</a>',
                }
                body = pages.get(self.path, '').encode()
                self.send_response(200 if self.path in pages else 404)
                self.send_header('Content-Type', 'text/plain' if self.path == '/robots.txt' else 'text/html')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        original_resolve = socket.getaddrinfo
        def resolve(host, port, *args, **kwargs):
            return original_resolve('127.0.0.1' if host == 'crawler.fixture.example' else host, port, *args, **kwargs)
        root = f'http://crawler.fixture.example:{server.server_port}/'
        try:
            with patch('socket.getaddrinfo', side_effect=resolve), patch('urllib.request.getproxies', return_value={}):
                opener = urllib.request.build_opener()
                report = own.crawl(self.index, root, opener, lambda url: urllib.parse.urlsplit(url).hostname == 'crawler.fixture.example', stop=FastStop())
            self.assertEqual(report['pages'], 2)
            self.assertEqual(report['failed'], 1)
            self.assertNotIn('/private', calls)
            self.assertEqual(set(calls), {'/robots.txt', '/', '/team', '/redirect'})
            matches = self.index.search('site:linkedin.com/in/ "Jane Smith"')
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0]['source_url'], root + 'team')
            self.assertFalse(matches[0]['target_fetched'])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()

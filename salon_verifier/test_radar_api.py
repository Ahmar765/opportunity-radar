"""Exercise persisted snapshots, review, campaign filters and stale export protection."""
import csv
import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import ExitStack, closing
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock, patch

from salon_verifier import app, radar_service as service, radar_core as core, radar_providers as providers
from salon_verifier.test_radar import reacher
from salon_verifier import independent_search


class RadarAPITests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "leads.csv"
        self.source.write_text("Company Name,Company Email,Company Phone,Company Website,ZIP Code,City,State,Country\n"
                               "Studio One,lead@studio.example,+12125550123,https://studio.example,10001,New York,NY,USA\n"
                               "Studio Two,lead@studio.example,+12125550124,https://studio.example,10002,New York,NY,USA\n", encoding="utf-8")
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        settings = {**core.DEFAULT_SETTINGS, "browser": False, "search": False}
        self.headers = self.source.read_text().splitlines()[0].split(",")
        values = {"SOURCE": self.source, "DB": self.root / "checks.sqlite3", "REFERENCE": self.root / "reference.csv",
                  "STATE_ROOT": self.root, "DATA_ROOT": self.root, "UPLOADS": self.root / "uploads", "PUBLIC_FINDINGS": self.root / "findings.json",
                  "TABLE_CACHE": None, "SELECTED_SHEET": None, "HEADER_ROW": 0, "FIELD_OVERRIDES": {},
                  "EXCLUDED_COLUMNS": set(), "FIELDS": self.headers}
        for key, value in values.items():
            self.stack.enter_context(patch.object(app, key, value))
        self.stack.enter_context(patch.object(app, "choose_source", return_value=self.source))
        self.stack.enter_context(patch.object(app, "public_url", return_value=True))
        self.stack.enter_context(patch.dict("os.environ", {"REACHER_URL": "http://127.0.0.1:8080"}))
        app.set_job(state="idle", error="")
        app.run_verification(False)
        with closing(app.connect()) as c, c:
            c.execute("UPDATE checks SET status='public_mention',evidence='https://studio.example/contact'")
        with closing(service.connect(app)) as c, c:
            c.execute("INSERT INTO radar_settings VALUES (1,?)", (json.dumps(settings),))
        site = {"pages": [{"url": "https://studio.example", "text": "Studio One Studio Two"}],
                "links": [{"url": "https://studio.glossgenius.com/services", "label": "Book now", "page": "https://studio.example"},
                          {"url":"https://play.google.com/store/apps/details?id=studio", "label":"Google Play", "page":"https://studio.example"},
                          {"url":"https://apps.apple.com/app/id123", "label":"App Store", "page":"https://studio.example"}],
                "contact_links": [], "structured": [], "error": ""}
        self.stack.enter_context(patch.object(app, "fetch_website", return_value=site))
        self.email_mock = self.stack.enter_context(patch.object(providers, "check_email", side_effect=lambda email, allow: providers.normalize_reacher(email, reacher(email))))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def request(self, path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(self.url + path, data=data, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.read()

    def scan(self):
        service.run(app)
        self.assertEqual(app.JOB["state"], "complete", app.JOB["error"])
        result = json.loads(self.request("/api/radar"))
        self.assertEqual(result["state"], "complete")
        return result

    def test_persistent_report_and_export_match_filters_and_deduplicate(self):
        result = self.scan()
        self.assertEqual(result["summary"]["total"], 2)
        self.assertEqual(result["summary"]["campaign_ready"], 2)
        self.assertEqual(result["rows"][0]["score"], 25)
        self.assertEqual(self.email_mock.call_count, 1)
        query = "?min_score=20&max_score=30&ready=1&dedupe=1&pain=booking"
        preview = json.loads(self.request("/api/radar" + query))
        self.assertEqual(preview["total"], 1)
        content = list(csv.DictReader(io.StringIO(self.request("/api/radar/export" + query).decode("utf-8-sig"))))
        self.assertEqual(len(content), preview["total"])
        self.assertEqual(content[0]["radar_row_id"], str(preview["rows"][0]["row_id"]))
        self.assertEqual(content[0]["verified_business_email"], "lead@studio.example")
        self.assertEqual(content[0]["business_phone"], "'+12125550123")
        app.set_job(state="idle")  # a process restart has no in-memory job history
        self.assertEqual(json.loads(self.request("/api/radar"))["state"], "complete")

    def test_search_provider_and_key_changes_require_fresh_results(self):
        with patch.dict("os.environ", {"RADAR_SEARCH_PROVIDER": "auto", "TAVILY_API_KEY": "", "BRAVE_SEARCH_API_KEY": ""}):
            self.scan()
            with patch.dict("os.environ", {"TAVILY_API_KEY": "test-private-key"}):
                result = json.loads(self.request("/api/radar"))
                self.assertEqual(result["state"], "stale")
                self.assertEqual(result["capabilities"]["search_provider"], "Tavily (basic search)")
                self.assertNotIn("test-private-key", json.dumps(result))
                first_hash = service.config_hash(core.DEFAULT_SETTINGS)
                with patch.dict("os.environ", {"TAVILY_API_KEY": "replacement-key"}):
                    self.assertNotEqual(first_hash, service.config_hash(core.DEFAULT_SETTINGS))

    def test_independent_search_endpoint_keeps_links_unconfirmed_and_rejects_large_queries(self):
        with patch.dict("os.environ", {"RADAR_SEARCH_PROVIDER": "local", "TAVILY_API_KEY": "unused"}):
            index = independent_search.Index(self.root / "search_index.sqlite3")
            index.replace_page("https://studio.example/team", "Studio One", "Studio One team", [
                ("https://linkedin.com/in/jane-smith", "Jane Smith")])
            result = json.loads(self.request('/api/radar/search?q=Jane'))
            self.assertEqual(result["results"][0]["source_url"], "https://studio.example/team")
            self.assertFalse(result["results"][0]["target_fetched"])
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.request('/api/radar/search?q=' + 'a' * 501)
            self.assertEqual(error.exception.code, 400)
            report = json.loads(self.request('/api/radar'))
            self.assertEqual(report["search_index"]["pages"], 1)
            self.assertIn("Independent index", report["capabilities"]["search_provider"])

    def test_independent_scan_crawls_deduplicated_seeds_and_uses_only_own_index(self):
        with patch.dict("os.environ", {"RADAR_SEARCH_PROVIDER": "local", "TAVILY_API_KEY": "unused"}):
            self.request('/api/radar/settings', {**core.DEFAULT_SETTINGS, "browser": False, "search": True})
            def collect(index, seed, *args, **kwargs):
                index.replace_page(seed, "Studio One", "Boston", [("https://linkedin.com/company/studio-one", "Studio One")])
                return {"pages": 1}
            with patch.object(independent_search, "crawl", side_effect=collect) as crawler, patch.object(providers.Providers, "get") as external:
                result = self.scan()
                self.assertEqual(crawler.call_count, 1)
                external.assert_not_called()
            company = result["rows"][0]["linkedin"]["company"]
            self.assertEqual(company["status"], "candidate")
            self.assertEqual(company["url"], "")
            self.assertEqual(result["search_index"]["pages"], 1)

    def test_stop_during_independent_collection_resumes_without_recrawling_completed_sites(self):
        import collections
        from salon_verifier.test_independent_search import document
        self.addCleanup(app.STOP_EVENT.clear)
        source = self.source.read_text().replace('https://studio.example,10002', 'https://second.example,10002')
        self.source.write_text(source, encoding='utf-8')
        app.run_verification(False)
        calls = collections.Counter()
        stopped = False
        real_crawl = independent_search.crawl
        robots = MagicMock()
        robots.check.return_value = (True, 1)
        def loader(url):
            nonlocal stopped
            calls[url] += 1
            if 'second.example' in url and not stopped:
                stopped = True
                app.STOP_EVENT.set()
            return document(url, links=[('/about', 'About', False)] if not url.endswith('/about') else [])
        def collect(index, seed, opener, public_url, **kwargs):
            return real_crawl(index, seed, opener, public_url, loader=loader, robots=robots, **kwargs)
        with patch.dict('os.environ', {'RADAR_SEARCH_PROVIDER':'local'}), patch.object(independent_search, 'crawl', side_effect=collect):
            self.request('/api/radar/settings', {**core.DEFAULT_SETTINGS, 'browser':False, 'search':True, 'email':False})
            service.run(app)
            self.assertEqual(app.JOB['state'], 'paused', app.JOB)
            self.assertTrue(json.loads(self.request('/api/radar'))['scan']['resumable'])
            app.set_job(state='idle')
            service.run(app, resume=True)
            self.assertEqual(app.JOB['state'], 'complete', app.JOB)
            self.assertEqual(calls['https://studio.example/'], 1)
            self.assertEqual(calls['https://second.example/'], 2)
        app.STOP_EVENT.clear()

    def test_hybrid_scan_switches_on_quota_and_preserves_provider_state(self):
        with patch.dict('os.environ', {'RADAR_SEARCH_PROVIDER':'hybrid', 'TAVILY_API_KEY':'test-key'}):
            self.request('/api/radar/settings', {**core.DEFAULT_SETTINGS, 'browser':False, 'search':True})
            transport = MagicMock()
            transport.open.side_effect = urllib.error.HTTPError('https://api.tavily.com/search', 432, 'Limit', {}, None)
            def collect(index, seeds, *args, **kwargs):
                index.replace_page(seeds[0], 'Studio One', 'Studio One', [('https://linkedin.com/company/studio-one','Studio One')])
                return {'pages':1}
            with patch.object(app, 'OPENER', transport), patch.object(independent_search, 'explore', side_effect=collect) as explorer:
                result = self.scan()
                self.assertEqual(explorer.call_count, 1)
                self.assertEqual(transport.open.call_count, 1)
                self.assertEqual(result['search_status']['active_provider'], 'local')
                self.assertIn('credit limit', result['search_status']['fallback_reason'])
                self.assertEqual(result['rows'][0]['linkedin']['company']['status'], 'candidate')
                self.assertEqual(result['rows'][0]['linkedin']['company']['candidates'][0]['search_provider'], 'local')
                self.scan()
                self.assertEqual(transport.open.call_count, 1)
                self.assertNotIn('test-key', json.dumps(result))

    def test_healthy_tavily_does_not_crawl_the_fallback_during_the_scan(self):
        with patch.dict('os.environ', {'RADAR_SEARCH_PROVIDER':'hybrid', 'TAVILY_API_KEY':'test-key'}):
            self.request('/api/radar/settings', {**core.DEFAULT_SETTINGS, 'browser':False, 'search':True})
            transport = MagicMock()
            transport.open.return_value.__enter__.return_value.read.return_value = b'{"results":[]}'
            with patch.object(app, 'OPENER', transport), patch.object(independent_search, 'explore') as explorer:
                result = self.scan()
                explorer.assert_not_called()
                self.assertGreater(transport.open.call_count, 0)
                self.assertEqual(result['search_status']['active_provider'], 'tavily')

    def test_automatic_app_availability_cannot_be_overridden_by_manual_absence(self):
        self.scan()
        review = {"row_id": 1, "dimension": "apps", "state": "issue", "url": "https://studio.example/apps",
                  "note": "Business confirmed it has no Android application."}
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.request("/api/radar/review", review)
        self.assertEqual(caught.exception.code, 400)
        record = json.loads(self.request("/api/radar"))["rows"][0]
        self.assertEqual(record["score"], 25)
        self.assertEqual(record["observations"]["apps"]["data"]["availability"], "both")

    def test_no_website_app_labels_awards_combined_weight_and_exports_platform_status(self):
        site = {'pages':[{'url':'https://studio.example','text':'Studio One salon'}], 'links':[],
                'contact_links':[], 'structured':[], 'error':''}
        with patch.object(app, 'fetch_website', return_value=site), patch.object(providers.Providers, 'search') as search:
            result = self.scan()
            search.assert_not_called()
        row = result['rows'][0]
        self.assertEqual(row['score'], 30)
        self.assertEqual(row['pain_points'], ['apps'])
        self.assertEqual(len(row['breakdown']), 5)
        exported = list(csv.DictReader(io.StringIO(self.request('/api/radar/export').decode('utf-8-sig'))))
        self.assertEqual(exported[0]['radar_apps_points'], '30')
        self.assertEqual(exported[0]['app_availability'], 'none')
        self.assertEqual(exported[0]['android_website_status'], 'not_listed')
        self.assertEqual(exported[0]['ios_website_status'], 'not_listed')
        self.assertNotIn('radar_android_points', exported[0])

    def test_android_only_is_zero_app_points_and_missing_ios_is_reported(self):
        site = {'pages':[{'url':'https://studio.example','text':'Studio One salon'}],
                'links':[{'url':'https://play.google.com/store/apps/details?id=studio','page':'https://studio.example','label':'Google Play'}],
                'contact_links':[], 'structured':[], 'error':''}
        with patch.object(app, 'fetch_website', return_value=site):
            row = self.scan()['rows'][0]
        self.assertEqual(row['score'], 0)
        self.assertEqual(row['observations']['apps']['data']['availability'], 'android_only')
        self.assertIn('iOS app not listed', row['observations']['apps']['reason'])

    def test_review_requires_evidence_and_linkedin_correct_profile_kind(self):
        self.scan()
        payload = {"row_id": 1, "dimension": "apps", "state": "issue", "note": "No app", "url": "https://studio.example"}
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.request("/api/radar/review", payload)
        self.assertEqual(caught.exception.code, 400)
        payload.update(dimension="linkedin_owner", note="Owner identity confirmed from company team page.", url="https://linkedin.com/company/wrong")
        with self.assertRaises(urllib.error.HTTPError):
            self.request("/api/radar/review", payload)
        payload["url"] = "https://linkedin.com/in/jane-smith"
        self.request("/api/radar/review", payload)
        record = next(r for r in json.loads(self.request("/api/radar"))["rows"] if r["row_id"] == 1)
        self.assertEqual(record["linkedin"]["owner"]["status"], "manually_confirmed")
        self.request("/api/radar/review", {"row_id": 1, "dimension": "linkedin_owner", "remove": True})
        record = next(r for r in json.loads(self.request("/api/radar"))["rows"] if r["row_id"] == 1)
        self.assertEqual(record["linkedin"]["owner"]["status"], "unknown")
        self.assertEqual(record["linkedin"]["owner"]["url"], "")

    def test_confirmed_third_party_booking_is_automatic_and_cannot_be_cleared_by_review(self):
        result = self.scan()
        self.assertTrue(all(row['observations']['booking']['state'] == 'issue' for row in result['rows']))
        self.assertTrue(all(next(b for b in row['breakdown'] if b['key']=='booking')['points']==25 for row in result['rows']))
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.request('/api/radar/review', {'row_id':1,'dimension':'booking','state':'clear','url':'https://studio.example','note':'This platform also embeds booking on the website.'})
        self.assertEqual(caught.exception.code, 400)

    def test_manual_ui_finding_requires_a_specific_reproduced_rule_and_impact(self):
        self.scan()
        payload = {'row_id':1,'dimension':'ui','state':'issue','url':'https://studio.example','note':'The booking action text is hard to read.'}
        with self.assertRaises(urllib.error.HTTPError):
            self.request('/api/radar/review', payload)
        payload.update(review_rule='text_contrast', impact='Customers may be unable to read the booking action.', viewport=390, repeat_checked=True)
        self.request('/api/radar/review', payload)
        record = next(r for r in json.loads(self.request('/api/radar'))['rows'] if r['row_id']==1)
        self.assertEqual(record['score'], 40)
        self.assertIn('Customers', record['observations']['ui']['data']['findings'][0]['impact'])

    def test_on_site_form_with_embedded_provider_scores_without_review(self):
        with closing(service.connect(app)) as c, c:
            settings = dict(core.DEFAULT_SETTINGS, browser=True, search=False)
            c.execute('UPDATE radar_settings SET payload=? WHERE id=1', (json.dumps(settings),))
        site = {'pages':[{'url':'https://studio.example','text':'Studio business'}], 'links':[], 'contact_links':[], 'structured':[], 'error':''}
        browser = {'status':'complete','reason':'Read-only sample','metrics':[],'links':[],'frames':[],
                   'landing':{'url':'https://studio.example/book','appointment_form':True,'frames':['https://studio.glossgenius.com/services']}}
        with patch.object(app, 'fetch_website', return_value=site), patch.object(service.radar_browser, 'audit', return_value=browser):
            result = self.scan()
        booking = result['rows'][0]['observations']['booking']
        self.assertEqual(booking['state'], 'issue')
        self.assertEqual(booking['data']['mode'], 'embedded_third_party')
        self.assertEqual(result['rows'][0]['score'], 55)

    def test_settings_and_reviews_are_blocked_during_a_scan(self):
        self.scan()
        app.set_job(state="running", phase="radar")
        for path, payload in (("/api/radar/settings", {}), ("/api/radar/review", {"row_id": 1, "dimension": "apps", "remove": True})):
            with self.subTest(path=path), self.assertRaises(urllib.error.HTTPError) as caught:
                self.request(path, payload)
            self.assertEqual(caught.exception.code, 409)
        app.set_job(state="complete")

    def test_new_verification_run_invalidates_radar_even_with_same_timestamp(self):
        self.scan()
        app.run_verification(False)
        result = json.loads(self.request("/api/radar"))
        self.assertEqual(result["state"], "stale")
        self.assertEqual(result["rows"], [])

    def test_stale_settings_source_reference_and_running_block_export(self):
        for mutation in ("settings", "source", "reference", "running"):
            with self.subTest(mutation=mutation):
                if mutation == "settings":
                    self.scan()
                    settings = dict(core.DEFAULT_SETTINGS, browser=False, search=False, golden_score=75)
                    self.request("/api/radar/settings", settings)
                else:
                    self.setUpFreshSnapshot()
                    if mutation == "source":
                        self.source.write_text(self.source.read_text() + "\n", encoding="utf-8")
                    elif mutation == "reference":
                        app.REFERENCE.write_text("changed", encoding="utf-8")
                    else:
                        app.set_job(state="running", phase="radar")
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    self.request("/api/radar/export")
                self.assertEqual(caught.exception.code, 409)
                self.assertEqual(json.loads(self.request("/api/radar"))["rows"], [])
                app.set_job(state="complete")

    def setUpFreshSnapshot(self):
        app.REFERENCE.unlink(missing_ok=True)
        self.source.write_text("Company Name,Company Email,Company Phone,Company Website,ZIP Code,City,State,Country\n"
                               "Studio One,lead@studio.example,+12125550123,https://studio.example,10001,New York,NY,USA\n"
                               "Studio Two,lead@studio.example,+12125550124,https://studio.example,10002,New York,NY,USA\n", encoding="utf-8")
        app.run_verification(False)
        with closing(app.connect()) as c, c:
            c.execute("UPDATE checks SET status='public_mention',evidence='https://studio.example/contact'")
        self.scan()

    def test_expiry_and_interruption_hide_old_results(self):
        self.scan()
        with closing(service.connect(app)) as c, c:
            c.execute("UPDATE radar_meta SET value=? WHERE key='completed_at'", ((datetime.now(timezone.utc)-timedelta(days=91)).isoformat(),))
        self.assertEqual(json.loads(self.request("/api/radar"))["state"], "expired")
        with self.assertRaises(urllib.error.HTTPError):
            self.request("/api/radar/export")
        with closing(service.connect(app)) as c, c:
            c.execute("UPDATE radar_meta SET value='running' WHERE key='state'")
            c.execute("UPDATE radar_meta SET value=? WHERE key='completed_at'", (core.now(),))
        app.set_job(state="idle")
        self.assertEqual(json.loads(self.request("/api/radar"))["state"], "interrupted")

    def test_bad_requests_and_evidence_path_traversal_are_rejected(self):
        self.scan()
        for path in ("/api/radar?min_score=nan", "/api/radar?min_score=101", "/api/radar?pain=madeup",
                     "/api/radar/evidence?file=../../selection.json"):
            with self.subTest(path=path), self.assertRaises(urllib.error.HTTPError) as caught:
                self.request(path)
            self.assertEqual(caught.exception.code, 400)


if __name__ == "__main__":
    unittest.main()

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
import urllib.error
from unittest.mock import MagicMock, patch

from salon_verifier import independent_search as own, radar_providers as providers, radar_service


class HybridTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'index.sqlite3'
        self.index = own.Index(self.path)
        self.index.replace_page('https://studio.example/team', 'Studio One', 'Jane Smith Boston', [
            ('https://linkedin.com/in/jane-smith', 'Jane Smith Boston')])
        self.env = patch.dict('os.environ', {'RADAR_SEARCH_PROVIDER':'hybrid', 'TAVILY_API_KEY':'test-secret'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.opener = MagicMock()
        self.ready = MagicMock()
        self.api = providers.Providers(self.opener, lambda url: True, index=self.index, prepare_local=self.ready)
        self.respond([{'url':'https://linkedin.com/in/jane-smith-web', 'title':'Jane Smith', 'content':'Boston'}])

    def respond(self, results):
        self.opener.open.side_effect = None
        self.opener.open.return_value.__enter__.return_value.read.return_value = json.dumps({'results':results}).encode()

    def exhaust(self, code=432):
        self.opener.open.side_effect = urllib.error.HTTPError('https://api.tavily.com/search', code, 'Credit limit', {}, None)

    def test_tavily_is_first_and_empty_results_do_not_trigger_local_crawl(self):
        result, source = self.api.search('Jane Smith')
        self.assertEqual(result[0]['search_provider'], 'tavily')
        self.assertEqual(source, 'https://api.tavily.com/search')
        self.ready.assert_not_called()
        self.respond([])
        self.assertEqual(self.api.search('Nobody')[0], [])
        self.ready.assert_not_called()
        self.assertEqual(providers.search_status(self.index)['active_provider'], 'tavily')

    def test_quota_falls_back_and_survives_restart_without_repeated_api_requests(self):
        self.exhaust()
        result, source = self.api.search('site:linkedin.com/in/ "Jane Smith"')
        self.assertEqual(result[0]['search_provider'], 'local')
        self.assertEqual(source, '')
        self.api.search('Jane Smith')
        self.assertEqual(self.opener.open.call_count, 1)
        self.ready.assert_called_once()
        restarted_opener = MagicMock()
        restarted = providers.Providers(restarted_opener, lambda url: True, index=own.Index(self.path))
        self.assertTrue(restarted.search('Jane Smith')[0])
        restarted_opener.open.assert_not_called()
        status = providers.search_status(self.index)
        self.assertEqual(status['active_provider'], 'local')
        self.assertIn('credit limit', status['fallback_reason'])
        self.assertNotIn('test-secret', json.dumps(status))

    def test_quota_exhaustion_under_concurrency_makes_only_one_failed_probe(self):
        self.exhaust(433)
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda _: self.api.search('Jane Smith'), range(6)))
        self.assertTrue(all(result[0] for result in results))
        self.assertEqual(self.opener.open.call_count, 1)
        self.ready.assert_called_once()

    def test_auth_rate_limit_network_and_server_errors_do_not_masquerade_as_credit_exhaustion(self):
        for error in [urllib.error.HTTPError('https://api.tavily.com/search', code, 'Error', {}, None) for code in (401,403,429,500)] + [urllib.error.URLError('Network blocked')]:
            with self.subTest(error=str(error)):
                self.opener.open.side_effect = error
                result = self.api.linkedin({'companyname':'Studio One'}, [])['company']
                self.assertEqual(result['status'], 'unknown')
                self.assertEqual(providers.search_status(self.index)['active_provider'], 'tavily')
                self.ready.assert_not_called()

    def test_monthly_retry_and_key_rotation_reenable_tavily(self):
        self.exhaust()
        original_hash = radar_service.config_hash({})
        self.api.search('Jane Smith')
        self.assertEqual(original_hash, radar_service.config_hash({}))
        reset = self.index.get_state(providers.quota_key())['blocked_until']
        self.respond([{'url':'https://example.com/jane','title':'Jane','content':'Owner'}])
        with patch.object(providers.time, 'time', return_value=reset + 1):
            self.assertEqual(providers.search_status(self.index)['active_provider'], 'tavily')
            self.assertEqual(self.api.search('Jane')[0][0]['search_provider'], 'tavily')
        with patch.dict('os.environ', {'TAVILY_API_KEY':'new-secret'}):
            self.assertEqual(providers.search_status(self.index)['active_provider'], 'tavily')
            self.assertNotEqual(original_hash, radar_service.config_hash({}))

    def test_missing_key_uses_collection_without_a_request(self):
        with patch.dict('os.environ', {'TAVILY_API_KEY':''}):
            self.assertTrue(self.api.search('Jane Smith')[0])
            self.opener.open.assert_not_called()
            self.assertIn('No Tavily key', providers.search_status(self.index)['fallback_reason'])

    def test_december_quota_reset_rolls_into_next_year(self):
        self.exhaust()
        now = datetime(2026,12,31,23,59,tzinfo=timezone.utc).timestamp()
        with patch.object(providers.time, 'time', return_value=now):
            self.api.search('Jane Smith')
        expected = datetime(2027,1,1,tzinfo=timezone.utc).timestamp()
        self.assertEqual(self.index.get_state(providers.quota_key())['blocked_until'], expected)

    def test_first_day_reset_window_retries_hourly_instead_of_blocking_another_month(self):
        self.exhaust()
        now = datetime(2027,1,1,tzinfo=timezone.utc).timestamp()
        with patch.object(providers.time, 'time', return_value=now):
            self.api.search('Jane Smith')
        self.assertEqual(self.index.get_state(providers.quota_key())['blocked_until'], now + 3600)


if __name__ == '__main__':
    unittest.main()

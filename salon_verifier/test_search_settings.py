"""Shared credential persistence, public secrecy, validation and real API routing."""
import base64
import json
import os
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from salon_verifier import app, search_settings as settings, radar_providers, radar_service
from salon_verifier.test_radar_api import RadarAPITests


def usage_payload(key_limit=1000, key_used=150):
    return {'key': {'usage': key_used, 'limit': key_limit},
            'account': {'current_plan': 'Researcher', 'plan_usage': 200, 'plan_limit': 1000,
                        'paygo_usage': 0, 'paygo_limit': 0}, 'secret_ignored': 'never-return-this'}


class SearchSettingsTests(unittest.TestCase):
    def setUp(self):
        self.base = RadarAPITests()
        self.base.setUp()
        self.addCleanup(self.base.doCleanups)
        self.base.stack.enter_context(patch.dict(os.environ, {'TAVILY_API_KEY': '', 'RADAR_SEARCH_PROVIDER': 'local', 'VERIFIER_WEB_PASSWORD': ''}))
        self.base.stack.enter_context(patch.object(app.Handler, 'log_message', lambda *args: None))
        self.network = self.base.stack.enter_context(patch.object(app, 'OPENER'))
        self.respond(usage_payload())
        settings.USAGE_CACHE.clear()
        self.addCleanup(settings.USAGE_CACHE.clear)

    def respond(self, payload):
        self.network.open.side_effect = None
        self.network.open.return_value.__enter__.return_value.read.return_value = json.dumps(payload).encode()

    def request(self, path='/api/settings/search', payload=None, headers=None):
        request = urllib.request.Request(self.base.url + path, data=json.dumps(payload).encode() if payload is not None else None,
                                         headers={'Content-Type': 'application/json', 'X-Settings-UI': '1', **(headers or {})})
        with urllib.request.urlopen(request, timeout=5) as response:
            self.assertEqual(response.headers.get('Cache-Control'), 'no-store')
            return json.load(response)

    def save(self, key='tvly-test-shared-secret'):
        return self.request(payload={'action': 'save', 'api_key': key})

    def test_key_persists_and_is_used_by_other_clients_without_exposure(self):
        before = radar_service.config_hash({})
        reply = self.save()
        self.assertTrue(reply['configured'])
        self.assertTrue(reply['shared'])
        self.assertEqual(radar_providers.search_provider(), 'hybrid')
        self.assertNotEqual(before, radar_service.config_hash({}))
        self.assertEqual(json.loads((self.base.root / 'search_credentials.json').read_text())['tavily_api_key'], 'tvly-test-shared-secret')
        self.assertEqual(settings.tavily_key(), 'tvly-test-shared-secret')
        self.assertNotIn('tvly-test-shared-secret', json.dumps(self.request()))
        self.assertNotIn('tvly-test-shared-secret', json.dumps(reply))
        with radar_service.connect(app) as connection:
            self.assertTrue(radar_service.settings_for(connection)['search'])
        self.respond({'results': [{'url': 'https://linkedin.com/company/studio-one', 'title': 'Studio One', 'content': 'New York'}]})
        client = radar_providers.Providers(app.OPENER, app.public_url)
        results, _ = client.search('Studio One')
        self.assertEqual(results[0]['search_provider'], 'tavily')
        self.assertEqual(self.network.open.call_args.args[0].get_header('Authorization'), 'Bearer tvly-test-shared-secret')

    def test_usage_respects_key_and_account_limits_and_caches_public_requests(self):
        self.save()
        self.assertEqual(self.network.open.call_args.args[0].full_url, 'https://api.tavily.com/usage')
        initial_calls = self.network.open.call_count
        for _ in range(2):
            report = self.request('/api/settings/search/usage')
            self.assertEqual(report['remaining'], 800)
            self.assertNotIn('secret_ignored', report)
            self.assertNotIn('tvly-test-shared-secret', json.dumps(report))
        self.assertEqual(initial_calls, self.network.open.call_count)
        settings.USAGE_CACHE.clear()
        self.respond(usage_payload(300, 250))
        self.assertEqual(self.request('/api/settings/search/usage')['remaining'], 50)
        settings.USAGE_CACHE.clear()
        self.respond(usage_payload(None))
        self.assertEqual(self.request('/api/settings/search/usage')['remaining'], 800)

    def test_plan_remainder_is_visible_when_key_and_paygo_limits_are_unspecified(self):
        self.respond({'key': {'usage': 603, 'limit': None},
                      'account': {'current_plan': 'Researcher', 'plan_usage': 603, 'plan_limit': 1000,
                                  'paygo_usage': 0, 'paygo_limit': None}})
        self.save()
        report = self.request('/api/settings/search/usage')
        self.assertEqual(report['included_remaining'], 397)
        self.assertIsNone(report['remaining'])

    def test_invalid_key_keeps_existing_configuration_and_never_echoes_upstream_error(self):
        self.save()
        self.network.open.side_effect = urllib.error.HTTPError('https://api.tavily.com/usage', 401, 'tvly-invalid-secret', {}, None)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.save('tvly-invalid-secret')
        body = caught.exception.read().decode()
        self.assertNotIn('tvly-invalid-secret', body)
        self.assertIn('rejected', body)
        self.assertEqual(settings.tavily_key(), 'tvly-test-shared-secret')

    def test_owner_password_protects_writes_but_visitors_can_read_usage(self):
        with patch.dict(os.environ, {'VERIFIER_WEB_PASSWORD': 'owner-password'}):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.save()
            self.assertEqual(caught.exception.code, 403)
            self.assertFalse(settings.tavily_key())
            auth = 'Basic ' + base64.b64encode(b'owner:owner-password').decode()
            self.request(payload={'action': 'save', 'api_key': 'tvly-test-shared-secret'}, headers={'Authorization': auth})
            self.assertTrue(self.request('/api/settings/search/usage')['available'])

    def test_active_scan_and_cross_origin_form_cannot_replace_key(self):
        app.set_job(state='running')
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.save()
        self.assertEqual(caught.exception.code, 409)
        self.network.open.assert_not_called()
        app.set_job(state='idle')
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.request(payload={'action': 'save', 'api_key': 'tvly-test-shared-secret'}, headers={'X-Settings-UI': ''})
        self.assertEqual(caught.exception.code, 403)

    def test_reset_restores_environment_key_and_provider(self):
        with patch.dict(os.environ, {'TAVILY_API_KEY': 'tvly-server-secret', 'RADAR_SEARCH_PROVIDER': 'bing'}):
            self.save()
            result = self.request(payload={'action': 'reset'})
            self.assertFalse(result['saved_in_settings'])
            self.assertTrue(result['configured'])
            self.assertEqual(settings.tavily_key(), 'tvly-server-secret')
            self.assertEqual(radar_providers.search_provider(), 'bing')

    def test_usage_failure_is_unknown_and_not_zero(self):
        self.save()
        settings.USAGE_CACHE.clear()
        self.network.open.side_effect = urllib.error.URLError('unavailable')
        report = self.request('/api/settings/search/usage')
        self.assertFalse(report['available'])
        self.assertNotIn('remaining', report)


if __name__ == '__main__':
    unittest.main()

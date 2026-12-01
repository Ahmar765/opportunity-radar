import csv
import io
import unittest
from unittest.mock import patch

from salon_verifier import radar_providers as providers, radar_core as core
from salon_verifier import test_radar_api as fixtures


def dns(records=(), status=0):
    return {"Status": status, "Answer": [{"name": "salon.com.", "type": kind, "data": value} for kind, value in records]}


class BasicEmailTests(unittest.TestCase):
    def test_mx_pass_never_qualifies_mailbox(self):
        with patch.object(providers, 'dns_query', return_value=dns([(15, '10 mx.salon.com.')])):
            result = providers.basic_email('info@salon.com')
        self.assertEqual(result['status'], 'basic_pass')
        self.assertFalse(result['campaign_ok'])
        self.assertNotIn('accepts_mail', result['mx'])
        self.assertEqual(result['smtp'], {})
        self.assertIn('Inbox existence', result['reason'])

    def test_null_mx_and_nxdomain_are_invalid(self):
        for reply in (dns([(15, '0 .')]), dns(status=3)):
            with self.subTest(reply=reply), patch.object(providers, 'dns_query', return_value=reply):
                self.assertEqual(providers.basic_email('info@salon.com')['status'], 'invalid')

    def test_failure_is_unknown(self):
        with patch.object(providers, 'dns_query', side_effect=TimeoutError):
            result = providers.basic_email('info@salon.com')
        self.assertEqual(result['status'], 'unknown')
        self.assertFalse(result['campaign_ok'])

    def test_implicit_address_routing(self):
        with patch.object(providers, 'dns_query', side_effect=[dns(), dns([(1, '192.0.2.1')]), dns()]):
            result = providers.basic_email('info@salon.com')
        self.assertEqual(result['status'], 'basic_pass')
        self.assertTrue(result['mx']['implicit'])

    def test_no_mail_routing(self):
        with patch.object(providers, 'dns_query', return_value=dns()):
            self.assertEqual(providers.basic_email('info@salon.com')['status'], 'invalid')

    def test_unrelated_mx_cannot_pass(self):
        reply = dns([(15, '10 mx.attacker.com.')])
        reply['Answer'][0]['name'] = 'attacker.com.'
        with patch.object(providers, 'dns_query', side_effect=[reply, dns(), dns()]):
            self.assertEqual(providers.basic_email('info@salon.com')['status'], 'invalid')

    def test_cname_mail_routing(self):
        reply = dns([(5, 'alias.salon.com.')])
        reply['Answer'].append({'name': 'alias.salon.com.', 'type': 15, 'data': '10 mx.salon.com.'})
        with patch.object(providers, 'dns_query', return_value=reply):
            self.assertEqual(providers.basic_email('info@salon.com')['status'], 'basic_pass')

    def test_malformed_or_conflicting_mx_is_unknown(self):
        for records in ([(15, 'garbage')], [(15, '0 .'), (15, '10 mx.salon.com.')]):
            with self.subTest(records=records), patch.object(providers, 'dns_query', return_value=dns(records)):
                self.assertEqual(providers.basic_email('info@salon.com')['status'], 'unknown')

    def test_invalid_syntax_and_reserved_domains_need_no_lookup(self):
        with patch.object(providers, 'dns_query') as query:
            for email in ('a..b@salon.com', '.a@salon.com', 'a@-salon.com', 'a@salon..com', 'a@salon.invalid'):
                with self.subTest(email=email):
                    self.assertEqual(providers.basic_email(email)['status'], 'invalid')
        query.assert_not_called()

    def test_default_adapter_uses_basic_checks_without_reacher(self):
        with patch.dict('os.environ', {'REACHER_URL': ''}), patch.object(providers, 'dns_query', return_value=dns([(15, '10 mx.salon.com.')])):
            self.assertEqual(providers.check_email('info@salon.com', True)['status'], 'basic_pass')


class BasicEmailAPITests(unittest.TestCase):
    setUp = fixtures.RadarAPITests.setUp
    stop_server = fixtures.RadarAPITests.stop_server
    request = fixtures.RadarAPITests.request
    scan = fixtures.RadarAPITests.scan
    def test_basic_results_filter_export_without_campaign_promotion(self):
        self.email_mock.side_effect = lambda email, allow: {'email': email, 'status': 'basic_pass',
            'campaign_ok': False, 'provider': 'Basic format and domain checks', 'reason': 'Inbox existence not checked'}
        result = self.scan()
        self.assertEqual(result['summary']['campaign_ready'], 0)
        selected = __import__('json').loads(self.request('/api/radar?email_status=basic_pass'))
        self.assertEqual(selected['total'], 2)
        rows = list(csv.DictReader(io.StringIO(self.request('/api/radar/export?email_status=basic_pass').decode('utf-8-sig'))))
        self.assertEqual(rows[0]['checked_business_email'], 'lead@studio.example')
        self.assertEqual(rows[0]['verified_business_email'], '')
        self.assertEqual(rows[0]['campaign_ready'], 'False')

    def test_pages_contain_only_their_workflow(self):
        for path, title, included, excluded in (
            ('/sources', 'Spreadsheets', 'id="source-file"', 'id="quality-scores"'),
            ('/verification', 'Website verification', 'id="run"', 'id="source-file"'),
            ('/quality', 'Data quality', 'id="quality-scores"', 'id="rows"'),
            ('/radar', 'Opportunity Radar', 'src="/radar.js"', 'id="run"')):
            with self.subTest(path=path):
                html = self.request(path).decode()
                self.assertIn(f'<h1>{title}</h1>', html)
                self.assertIn(included, html)
                self.assertNotIn(excluded, html)
                self.assertIn(f'href="{path}" aria-current="page"', html)

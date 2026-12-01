import sqlite3
import unittest
from unittest.mock import patch

from salon_verifier import app, quality_scoring as scoring


class QualityScoringTests(unittest.TestCase):
    def setUp(self):
        self.fields = ['Company Name', 'Company Email', 'Company Number', 'Company Address', 'Notes']
        self.roles = dict(zip(self.fields, ['companyname', 'companyemail', 'companyphone', 'companyaddress', 'internal']))
        self.rows = [{'Company Name': 'Salon', 'Company Email': 'hello@example.com',
                      'Company Number': 'bad-phone', 'Company Address': '', 'Notes': ''}]

    def check(self, field, status, value='', corrected='', evidence='https://example.com/contact'):
        return dict(row_id=1, field=field, status=status, value=value, corrected_value=corrected,
                    reason='', evidence=evidence)

    def compare(self, checks, fields=None):
        return scoring.comparison(self.rows, fields or self.fields, self.roles, app.missing, app.format_result, checks)

    def test_weights_actual_export_and_conditional_suggestions(self):
        before = scoring.snapshot(self.rows, self.fields, self.roles, app.missing, app.format_result)
        checks = [self.check('Company Name', 'public_mention'),
                  self.check('Company Email', 'reference_match', evidence='reference.csv'),
                  self.check('Company Number', 'website_corrected', corrected='(602) 522-2050'),
                  self.check('Company Address', 'website_filled', value='1091 E. Summit Avenue')]
        result = self.compare(checks)
        self.assertEqual(before['score'], 52.5)
        self.assertEqual(before['scored_cells'], 4)
        self.assertEqual(before['unscored_columns'], 1)
        self.assertEqual(result['after']['score'], 80)
        self.assertEqual(result['with_suggestions']['score'], 100)
        self.assertEqual(result['gain'], 27.5)
        self.assertEqual(result['after']['invalid_cells'], 1)
        self.assertEqual(result['changes'], dict(filled_fields=1, suggested_corrections=1,
            source_supported_fields=3, fields_to_review=1, rows_updated=1,
            rows_with_suggestions=1, rows_with_fills_or_suggestions=1, affected_rows_percent=100.0))
        self.assertEqual(self.rows[0]['Company Address'], '')
        self.assertEqual(self.rows[0]['Company Number'], 'bad-phone')

    def test_unapplied_correction_does_not_inflate_actual_score(self):
        result = self.compare([self.check('Company Number', 'website_corrected', corrected='6025222050')])
        self.assertEqual(result['gain'], 0)
        self.assertEqual(result['after']['metrics']['evidence']['passed'], 0)
        self.assertEqual(result['changes']['rows_updated'], 0)
        self.assertGreater(result['with_suggestions']['score'], result['after']['score'])

    def test_unsupported_and_excluded_fields_are_not_counted(self):
        result = self.compare([self.check('Notes', 'website_filled', value='Note'),
                               self.check('Company Number', 'website_corrected', corrected='6025222050'),
                               self.check('Company Email', 'public_mention', evidence='')],
                              fields=['Company Name', 'Company Email', 'Notes'])
        self.assertEqual(result['changes']['filled_fields'], 0)
        self.assertEqual(result['changes']['suggested_corrections'], 0)
        self.assertEqual(result['changes']['source_supported_fields'], 0)
        self.assertEqual(result['after']['scored_columns'], 2)

    def test_no_applicable_format_rules_and_no_mapped_columns(self):
        snap = scoring.snapshot([{'Address': '123 Main St'}], ['Address'], {'Address': 'companyaddress'}, app.missing, app.format_result)
        self.assertEqual(snap['score'], 71.4)  # 50 / (50 + 20), before evidence.
        self.assertIsNone(snap['metrics']['validity']['percent'])
        snap = scoring.snapshot(self.rows, ['Notes'], {'Notes': 'internal'}, app.missing, app.format_result)
        self.assertIsNone(snap['score'])
        self.assertEqual(snap['scored_cells'], 0)
        snap = scoring.snapshot([], self.fields, self.roles, app.missing, app.format_result)
        self.assertIsNone(snap['score'])

    def test_international_postal_code_without_rule_is_not_invalid(self):
        row = {'Company Country': 'Canada', 'Zip Code': 'M5V 2T6'}
        roles = {'Company Country': 'companycountry', 'Zip Code': 'zipcode'}
        with patch.object(app, 'FIELD_OVERRIDES', roles):
            snap = scoring.snapshot([row], list(roles), roles, app.missing, app.format_result)
        self.assertEqual(snap['invalid_cells'], 0)
        self.assertEqual(snap['metrics']['validity']['total'], 0)


class QualityFreshnessTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(':memory:')
        self.connection.row_factory = sqlite3.Row
        self.connection.execute('CREATE TABLE checks (row_id INTEGER, field TEXT, value TEXT, status TEXT, reason TEXT, evidence TEXT, corrected_value TEXT)')
        self.connection.execute("INSERT INTO checks VALUES (1, 'Company Email', 'hello@example.com', 'format_valid', '', '', '')")
        self.rows = [{'Company Email': 'hello@example.com'}]
        self.meta = {'completed_at': '2026-11-19 00:00:00'}
        self.patches = [patch.object(app, 'FIELDS', ['Company Email']), patch.object(app, 'FIELD_OVERRIDES', {}),
                        patch.object(app, 'QUALITY_CACHE', {})]
        for p in self.patches:
            p.start()

    def tearDown(self):
        self.connection.close()
        for p in reversed(self.patches):
            p.stop()

    def report(self, state='idle', stale=False, counts=None, meta=None, source='source-1'):
        return app.quality_summary(self.rows, source, '', self.meta if meta is None else meta,
                                   {'state': state}, stale, self.connection,
                                   {'format_valid': 1} if counts is None else counts)

    def test_incomplete_or_stale_run_never_shows_old_comparison(self):
        self.assertIsNotNone(self.report()['after'])
        for kwargs, expected in [({'state': 'running'}, 'running'), ({'state': 'error'}, 'error'),
                                  ({'stale': True}, 'stale'), ({'meta': {}}, 'not_run'),
                                  ({'counts': {}}, 'not_run')]:
            with self.subTest(expected=expected):
                report = self.report(**kwargs)
                self.assertEqual(report['state'], expected)
                self.assertIsNone(report['after'])
                self.assertIsNone(report['changes'])

    def test_source_change_and_new_run_refresh_cached_scores(self):
        before = self.report()['before']['score']
        self.rows[0]['Company Email'] = 'bad'
        report = self.report(source='source-2', stale=True)
        self.assertLess(report['before']['score'], before)
        self.connection.execute("UPDATE checks SET status='public_mention', evidence='https://example.com'")
        self.rows[0]['Company Email'] = 'hello@example.com'
        self.meta['completed_at'] = '2026-11-19 00:01:00'
        report = self.report(source='source-3')
        self.assertEqual(report['after']['score'], 100)


if __name__ == '__main__':
    unittest.main()

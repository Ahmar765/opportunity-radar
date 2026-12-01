"""Stop during real worker stages, retain downloadable results and skip completed requests."""
import collections
import csv
import io
import json
import threading
import time
import unittest
import urllib.error
from contextlib import closing
from unittest.mock import patch

from salon_verifier import app, radar_service as radar, scan_control
from salon_verifier import test_radar_api as fixtures
from salon_verifier.test_radar import reacher
from salon_verifier import radar_providers


class ScanResumeTests(fixtures.RadarAPITests):
    # Reuse only the isolated API fixture, without duplicating its test methods.
    def setUp(self):
        super().setUp()
        app.STOP_EVENT.clear()
        self.addCleanup(app.STOP_EVENT.clear)

    def wait_paused(self, thread):
        thread.join(timeout=8)
        self.assertFalse(thread.is_alive())
        self.assertEqual(app.JOB["state"], "paused", app.JOB)

    def test_email_stop_exposes_website_data_and_resume_skips_completed_addresses(self):
        header = self.source.read_text().splitlines()[0]
        self.source.write_text(header + "\n" + "\n".join(
            f"Studio {i},lead{i}@studio.example,+12125550{i:03},https://studio.example,10001,New York,NY,USA" for i in range(6)) + "\n", encoding="utf-8")
        app.run_verification(False)
        with closing(app.connect()) as c, c:
            c.execute("UPDATE checks SET status='public_mention',evidence='https://studio.example/contact'")
        started, release = threading.Event(), threading.Event()
        calls = collections.Counter()
        def email(email, allow):
            calls[email] += 1
            started.set()
            self.assertTrue(release.wait(5))
            return radar_providers.normalize_reacher(email, reacher(email))
        with patch.object(radar_providers, "check_email", side_effect=email):
            worker = threading.Thread(target=radar.run, args=(app,))
            worker.start()
            self.assertTrue(started.wait(5))
            before = json.loads(self.request('/api/radar'))
            self.assertTrue(before['partial'])
            self.assertEqual(before['total'], 6)
            self.assertEqual(before['summary']['campaign_ready'], 0)
            self.assertEqual(len(list(csv.DictReader(io.StringIO(self.request('/api/export-updated').decode('utf-8-sig'))))), 6)
            self.request('/api/scan/stop', {})
            self.assertTrue(app.JOB['stop_requested'])
            release.set()
            self.wait_paused(worker)
            paused = json.loads(self.request('/api/radar'))
            self.assertEqual(paused['state'], 'paused')
            self.assertTrue(paused['scan']['resumable'])
            self.assertGreaterEqual(paused['summary']['campaign_ready'], 1)
            self.assertLess(paused['summary']['campaign_ready'], 6)
            partial = list(csv.DictReader(io.StringIO(self.request('/api/radar/export').decode('utf-8-sig'))))
            self.assertEqual(len(partial), 6)
            self.assertTrue(all(row['radar_partial'] == 'True' for row in partial))
            checked = set(calls)
            # Lose the in-memory job state to simulate a server restart.
            app.set_job(state='idle')
            self.assertTrue(scan_control.status(app)['resumable'])
            self.request('/api/scan/resume', {})
            for _ in range(100):
                if app.JOB['state'] != 'running':
                    break
                time.sleep(.03)
            self.assertEqual(app.JOB['state'], 'complete', app.JOB)
            self.assertEqual(app.JOB['done'], app.JOB['total'])
            self.assertEqual(set(calls), {f'lead{i}@studio.example' for i in range(6)})
            self.assertTrue(all(count == 1 for count in calls.values()), calls)
            self.assertTrue(checked.issubset(calls))
            complete = json.loads(self.request('/api/radar'))
            self.assertEqual(complete['summary']['campaign_ready'], 6)
            self.assertFalse(complete['partial'])

    def test_website_stop_and_resume_reuses_saved_crawls(self):
        self.source.write_text('Company Name,Company Website\n' + '\n'.join(
            f'Studio {i},https://studio{i}.example' for i in range(18)) + '\n', encoding='utf-8')
        app.FIELDS = ['Company Name', 'Company Website']
        calls = collections.Counter()
        started, release = threading.Event(), threading.Event()
        def fetch(url):
            calls[url] += 1
            started.set()
            self.assertTrue(release.wait(5))
            return {'pages':[{'url':url,'text':'Studio website'}],'links':[],'contact_links':[],'structured':[],'error':''}
        with patch.object(app, 'fetch_website', side_effect=fetch):
            worker = threading.Thread(target=app.run_verification, args=(True, False))
            worker.start()
            self.assertTrue(started.wait(5))
            self.request('/api/scan/stop', {})
            release.set()
            self.wait_paused(worker)
            self.assertLess(len(calls), 18)
            app.set_job(state='idle')
            self.request('/api/scan/resume', {})
            for _ in range(150):
                if app.JOB['state'] != 'running':
                    break
                time.sleep(.03)
            self.assertEqual(app.JOB['state'], 'complete', app.JOB)
            self.assertEqual(len(calls), 18)
            self.assertTrue(all(count == 1 for count in calls.values()), calls)

    def test_source_or_settings_changes_block_resume(self):
        self.scan()
        # A completed scan cannot be resumed.
        with self.assertRaises(urllib.error.HTTPError):
            self.request('/api/scan/resume', {})
        with closing(scan_control.connect(app)) as c, c:
            c.execute("UPDATE scan_sessions SET state='paused' WHERE kind='radar'")
        self.assertTrue(scan_control.status(app)['resumable'])
        self.source.write_text(self.source.read_text() + '\n', encoding='utf-8')
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.request('/api/scan/resume', {})
        self.assertEqual(caught.exception.code, 409)


# Inherited tests live in their own class/file; only run the new worker scenarios here.
for _name in list(fixtures.RadarAPITests.__dict__):
    if _name.startswith('test_'):
        setattr(ScanResumeTests, _name, None)


if __name__ == '__main__':
    unittest.main()

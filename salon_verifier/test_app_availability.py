import unittest
from salon_verifier import app, radar_core as core


class AppAvailabilityTests(unittest.TestCase):
    def classify(self, links=(), text='Studio One salon in Boston', pages=None):
        return core.classify_app_availability('https://studio.example/', list(links),
            pages if pages is not None else [{'url':'https://studio.example/', 'text':text}])

    def test_combined_category_scores_once_and_reports_each_platform(self):
        android = {'url':'https://play.google.com/store/apps/details?id=studio','page':'https://studio.example/'}
        ios = {'url':'https://apps.apple.com/app/id123','page':'https://studio.example/'}
        for links, availability, expected in (([], 'none', 30), ([android], 'android_only', 0), ([ios], 'ios_only', 0), ([android, ios], 'both', 0)):
            with self.subTest(availability=availability):
                finding = self.classify(links)
                self.assertEqual(finding['data']['availability'], availability)
                result = core.score({'apps':finding}, core.DEFAULT_WEIGHTS)
                self.assertEqual(result['score'], expected)
                self.assertEqual(len(result['breakdown']), 5)
                self.assertEqual(sum(b['key']=='apps' for b in result['breakdown']), 1)
                self.assertEqual(result['coverage'], 30)
        partial = self.classify([android])
        self.assertEqual(partial['data']['platforms'], {'android':'listed','ios':'not_listed'})
        self.assertIn('iOS app not listed', partial['reason'])

    def test_unknown_or_blocked_website_does_not_earn_app_points(self):
        for pages in ([], [{'url':'https://studio.example/','text':''}], [{'url':'https://studio.example/','text':'Just a moment... Checking your browser'}]):
            with self.subTest(pages=pages):
                finding = self.classify(pages=pages)
                self.assertEqual(finding['state'], 'unknown')
                self.assertEqual(core.score({'apps':finding}, core.DEFAULT_WEIGHTS)['score'], 0)
                self.assertEqual(finding['data']['platforms']['ios'], 'unknown')

    def test_badges_labels_and_legacy_store_urls_count_without_fetching_store(self):
        cases = [('Download our Android app', 'android_only'), ('Download on the App Store', 'ios_only'),
                 ('google-play-badge.svg', 'android_only'), ('Our iPhone app', 'ios_only')]
        for label, expected in cases:
            with self.subTest(label=label):
                finding = self.classify([{'url':'https://studio.example/download','page':'https://studio.example/','label':label}])
                self.assertEqual(finding['data']['availability'], expected)
                self.assertEqual(finding['state'], 'clear')
        self.assertEqual(self.classify([{'url':'https://itunes.apple.com/app/id123','page':'https://studio.example/'}])['data']['availability'], 'ios_only')

    def test_other_sites_and_lookalike_store_hosts_cannot_supply_app_evidence(self):
        links = [{'url':'https://play.google.com/store/apps/details?id=other','page':'https://other.example/'},
                 {'url':'https://play.google.com.evil.example/app','page':'https://studio.example/'},
                 {'url':'https://[malformed','page':'https://studio.example/'}]
        self.assertEqual(self.classify(links)['data']['availability'], 'none')

    def test_static_badge_image_and_aria_label_are_read(self):
        parser = app.TextOnly()
        parser.feed('<p>Studio One</p><a href="/download" aria-label="Download our Android app"><img src="/badge.svg" alt="Android app"></a>'
                    '<img src="/download-on-app-store.svg" alt="Download on the App Store">')
        site = app.fetch_website('https://studio.example/', loader=lambda url: (
            ' '.join(parser.parts), 'https://studio.example/', parser.links, [], ''), max_pages=1)
        self.assertEqual(core.classify_app_availability('https://studio.example/', site['links'], site['pages'])['data']['availability'], 'both')

    def test_negative_app_statements_are_not_download_labels(self):
        for text in ('We have no Android app.', 'Our iOS app is not available.', "We don't have an Android app.", 'Our iPhone app is coming soon.'):
            with self.subTest(text=text):
                self.assertEqual(self.classify(text=text)['data']['availability'], 'none')

    def test_legacy_weights_merge_without_changing_total(self):
        settings = core.validate_settings({'weights':{'android':7,'ios':13,'booking':35,'mobile':20,'ui':15,'ux':10}})
        self.assertEqual(settings['weights']['apps'], 20)
        self.assertEqual(sum(settings['weights'].values()), 100)
        self.assertNotIn('android', settings['weights'])
        with self.assertRaises(ValueError):
            core.validate_settings({'weights':{'android':True,'ios':29,'booking':25,'mobile':20,'ui':15,'ux':10}})


if __name__ == '__main__':
    unittest.main()

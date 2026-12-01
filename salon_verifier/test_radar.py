import copy
import json
import unittest
import urllib.error
from unittest.mock import MagicMock, patch

from salon_verifier import radar_core as core, radar_providers as providers


def reacher(email="lead@studio.example", status="safe"):
    return {"input": email, "is_reachable": status, "syntax": {"is_valid_syntax": True},
            "mx": {"accepts_mail": True, "records": ["mx.studio.example"]},
            "smtp": {"can_connect_smtp": True, "is_deliverable": True, "is_catch_all": False,
                     "is_disabled": False, "has_full_inbox": False},
            "misc": {"is_disposable": False, "is_role_account": False}}


class RadarScoringTests(unittest.TestCase):
    def test_unknown_and_not_found_never_raise_score_or_coverage(self):
        observations = {key: core.observation("not_found", "No result", ["https://search.example"]) for key in core.DIMENSIONS}
        result = core.score(observations, core.DEFAULT_WEIGHTS)
        self.assertEqual((result["score"], result["coverage"]), (0, 0))

    def test_supported_issues_add_weight_without_normalizing_unknowns(self):
        observations = {"booking": core.observation("issue", "External booking", ["https://studio.example"]),
                        "mobile": core.observation("clear", "No overflow", ["https://studio.example"])}
        result = core.score(observations, core.DEFAULT_WEIGHTS)
        self.assertEqual((result["score"], result["coverage"]), (25, 45))
        self.assertEqual(result["pain_points"], ["booking"])

    def test_unsupported_claims_do_not_score(self):
        self.assertEqual(core.score({"apps": core.observation("issue", "Missing app")}, core.DEFAULT_WEIGHTS)["score"], 0)

    def test_zero_weight_issues_still_appear_in_prevalence(self):
        weights = {**core.DEFAULT_WEIGHTS, "apps": 0, "booking": 55}
        result = core.score({"apps": core.observation("issue", "No labels", ["https://studio.example"])}, weights)
        self.assertEqual(result["score"], 0)
        self.assertEqual(result["pain_points"], ["apps"])

    def test_settings_require_complete_weights_and_real_booleans(self):
        for payload in ({"weights": {"ui": 100}}, {"golden_score": True}, {"search": "false"}, {"fresh_days": 0}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                core.validate_settings(payload)

    def test_booking_distinguishes_external_embedded_internal_and_mixed(self):
        url = "https://studio.example/"
        external = {"url": "https://salon.glossgenius.com/services", "label": "Book now", "page": url}
        internal = {"url": url + "book", "label": "Book online", "page": url}
        self.assertEqual(core.classify_booking(url, [external])["state"], "issue")
        embedded = core.classify_booking(url, [external], [external["url"]])
        self.assertEqual(embedded["data"]["mode"], "embedded_third_party")
        self.assertEqual(embedded["state"], "issue")
        self.assertEqual(core.score({"booking": embedded}, core.DEFAULT_WEIGHTS)["score"], 25)
        self.assertEqual(core.classify_booking(url, [internal])["state"], "review")
        self.assertEqual(core.classify_booking(url, [internal, external])["state"], "issue")
        self.assertEqual(core.classify_booking(url, [internal], final_url=external["url"])["state"], "issue")
        self.assertEqual(core.classify_booking(url, [])["state"], "not_found")

    def test_provider_suffix_spoof_is_not_trusted(self):
        self.assertFalse(core.on_host("fakeglossgenius.com", "glossgenius.com"))
        self.assertFalse(core.on_host("linkedin.com.evil.example", "linkedin.com"))

    def test_owned_booking_subdomains_and_vendor_footer_are_not_external_pain(self):
        url = "https://studio.example"
        own = {"url": "https://booking.studio.example/appointments", "label": "Book now", "page": url}
        self.assertEqual(core.classify_booking(url, [own])["state"], "review")
        footer = [{"url": "https://glossgenius.com/", "label": "Powered by GlossGenius", "page": url},
                  {"url": "https://salon.glossgenius.com/privacy", "label": "Privacy policy", "page": url}]
        self.assertEqual(core.classify_booking(url, footer)["state"], "not_found")
        self.assertEqual(core.classify_booking(url, [], ["https://fresha.com/privacy"])["state"], "not_found")
        marketing = [{"url":"https://glossgenius.com/privacy-policy","label":"Privacy policy"},
                     {"url":"https://vagaro.com/terms-of-service","label":"Terms of service"},
                     {"url":"https://fresha.com/help/book-online","label":"How to book online"},
                     {"url":"https://vagaro.com/pro","label":"Powered by Vagaro"},
                     {"url":"https://amazon.example/design-guide","label":"Book design guide"}]
        self.assertEqual(core.classify_booking(url, marketing)["state"], "not_found")
        self.assertEqual(core.classify_booking(url, [], ["https://fresha.com/privacy-policy"])["state"], "not_found")
        own_contact = [{"url":url+'/contact',"label":"Book now","page":url}]
        self.assertEqual(core.classify_booking(url, own_contact)["state"], "review")

    def test_contact_eligibility_requires_identity_evidence_and_preserves_corrections(self):
        values = {"companyemail": "lead@studio.example", "companyphone": "+1 212 555 0123", "companywebsite": "https://studio.example",
                  "zipcode": "10001", "companycountry": "USA"}
        checks = [{"role": role, "value": value, "status": "public_mention", "evidence": "https://studio.example/contact"}
                  for role, value in values.items()]
        email = providers.normalize_reacher(values["companyemail"], reacher())
        self.assertTrue(all(c["supported"] for c in core.contact_status(values, checks, email).values()))
        self.assertFalse(core.contact_status(values, [], email)["companyemail"]["supported"])
        checks[0]["status"] = "website_corrected"
        self.assertFalse(core.contact_status(values, checks, email)["companyemail"]["supported"])
        values["zipcode"] = "1000"
        self.assertFalse(core.contact_status(values, checks, email)["zipcode"]["supported"])

    def test_filters_and_formula_protection(self):
        record = {"row_id": 1, "score": 70, "coverage": 80, "campaign_ready": True, "golden": True,
                  "company": "Studio One", "city": "New York", "state": "NY", "pain_points": ["booking"],
                  "contacts": {"zipcode": {"value": "10001"}, "companyemail": {"state": "safe"}}}
        self.assertEqual(len(core.filter_records([record], {"min_score": ["60"], "ready": ["1"], "pain": ["booking"], "location": ["10001"]}, {})), 1)
        self.assertEqual(core.filter_records([record], {"min_score": ["80"]}, {}), [])
        for query in ({"min_score": ["NaN"]}, {"min_score": ["90"], "max_score": ["10"]}, {"pain": ["fake"]}):
            with self.assertRaises(ValueError):
                core.filter_records([record], query, {})
        self.assertEqual(core.csv_safe("=HYPERLINK(1)"), "'=HYPERLINK(1)")
        self.assertEqual(core.csv_safe("+12125550123"), "'+12125550123")


class ReacherTests(unittest.TestCase):
    def test_requires_complete_matching_delivery_response(self):
        self.assertTrue(providers.normalize_reacher("lead@studio.example", reacher())["campaign_ok"])
        self.assertFalse(providers.normalize_reacher("someoneelse@studio.example", reacher())["campaign_ok"])
        payload = reacher()
        del payload["smtp"]["is_catch_all"]
        self.assertEqual(providers.normalize_reacher("lead@studio.example", payload)["status"], "unknown")

    def test_catchall_and_disposable_stay_risky_even_with_role_exception(self):
        for group, flag in (("smtp", "is_catch_all"), ("misc", "is_disposable"), ("smtp", "has_full_inbox")):
            payload = reacher(status="risky")
            payload["misc"]["is_role_account"] = True
            payload[group][flag] = True
            self.assertFalse(providers.normalize_reacher("lead@studio.example", payload, True)["campaign_ok"])

    def test_role_only_exception_is_explicit(self):
        payload = reacher(status="risky")
        payload["misc"]["is_role_account"] = True
        self.assertFalse(providers.normalize_reacher("lead@studio.example", payload)["campaign_ok"])
        result = providers.normalize_reacher("lead@studio.example", payload, True)
        self.assertTrue(result["campaign_ok"])
        self.assertEqual(result["status"], "risky")

    def test_unknown_and_missing_configuration_never_become_valid(self):
        payload = reacher(status="unknown")
        payload["smtp"] = {"error": {"type": "Timeout"}}
        self.assertFalse(providers.normalize_reacher("lead@studio.example", payload)["campaign_ok"])
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(providers.check_email("lead@studio.invalid")["status"], "invalid")
        self.assertEqual(providers.check_email("invalid")["status"], "invalid")


class SearchProviderTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict("os.environ", {"RADAR_SEARCH_PROVIDER": "auto", "TAVILY_API_KEY": "test-private-key", "BRAVE_SEARCH_API_KEY": "brave-key"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.opener = MagicMock()
        self.api = providers.Providers(self.opener, lambda url: True)

    def respond(self, payload):
        self.opener.open.return_value.__enter__.return_value.read.return_value = json.dumps(payload).encode()

    def test_tavily_results_reach_linkedin_matching_without_auto_confirmation(self):
        self.respond({"results": [{"url": "https://linkedin.com/company/studio-one", "title": "Studio One",
                                    "content": "New York studio.example"}]})
        result = self.api.linkedin({"companyname": "Studio One", "city": "New York",
                                    "companywebsite": "https://studio.example"}, [])
        company = result["company"]
        self.assertEqual(company["status"], "candidate")
        self.assertEqual(company["url"], "")
        self.assertEqual(company["candidates"][0]["confidence"], "probable")
        request = self.opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.tavily.com/search")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-private-key")
        body = json.loads(request.data)
        self.assertEqual(body["search_depth"], "basic")
        self.assertFalse(body["auto_parameters"])
        self.assertFalse(body["include_answer"])
        self.assertNotIn("test-private-key", json.dumps(result))

    def test_empty_results_and_provider_errors_remain_distinct(self):
        values = {"companyname": "Studio One"}
        self.respond({"results": []})
        self.assertEqual(self.api.linkedin(values, [])["company"]["status"], "not_found")
        self.respond({"error": "quota exceeded"})
        self.assertEqual(self.api.linkedin(values, [])["company"]["status"], "unknown")
        for code in (401, 429, 432):
            with self.subTest(code=code):
                self.opener.open.side_effect = urllib.error.HTTPError("https://api.tavily.com/search", code, "Unavailable", {}, None)
                self.opener.open.reset_mock()
                result = self.api.linkedin(values, [])["company"]
                self.assertEqual(result["status"], "unknown")
                self.assertEqual(result["candidates"], [])
                self.assertEqual(self.opener.open.call_count, 1)

    def test_public_url_guard_applies_to_tavily(self):
        api = providers.Providers(self.opener, lambda url: False)
        with self.assertRaises(ValueError):
            api.search("Studio One")
        self.opener.open.assert_not_called()

    def test_without_tavily_existing_brave_and_bing_routes_still_work(self):
        with patch.dict("os.environ", {"TAVILY_API_KEY": " "}):
            with patch.object(self.api, "get", return_value=(json.dumps({"web": {"results": [{"url": "https://example.com", "title": "Example"}]}}), "")):
                rows, source = self.api.search("Example")
                self.assertEqual(rows[0]["title"], "Example")
                self.assertIn("api.search.brave.com", source)
            with patch.dict("os.environ", {"BRAVE_SEARCH_API_KEY": ""}), patch.object(self.api, "get", return_value=(
                    '<rss><channel><item><link>https://example.com</link><title>Example</title></item></channel></rss>', "")):
                rows, source = self.api.search("Example")
                self.assertEqual(rows[0]["url"], "https://example.com")
                self.assertIn("bing.com", source)


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.api = providers.Providers(None, lambda url: True)
        self.values = {"companyname": "Studio One", "city": "New York", "companywebsite": "https://studio.example", "ownername": "Jane Smith"}

    def test_apps_require_official_detail_links_and_reachable_listing(self):
        links = [{"url": "https://play.google.com/store/apps/details?id=com.studio.app", "page": "https://studio.example", "label": "Android"}]
        with patch.object(self.api, "get", return_value=("App", links[0]["url"])), patch.object(self.api, "search", return_value=([], "https://search.example")):
            result = self.api.apps(self.values, links)
        self.assertEqual(result["android"]["state"], "clear")
        self.assertEqual(result["ios"]["state"], "not_found")
        self.assertIn("id=com.studio.app", result["android"]["data"]["app_url"])

    def test_store_search_result_is_candidate_not_verified(self):
        candidate = {"url": "https://apps.apple.com/us/app/studio-one/id12345", "title": "Studio One", "description": "New York"}
        with patch.object(self.api, "search", return_value=([candidate], "https://search.example")):
            self.assertEqual(self.api.apps(self.values, [])["ios"]["state"], "review")

    def test_linkedin_first_result_is_never_automatically_confirmed(self):
        candidates = [{"url": "https://www.linkedin.com/company/wrong-studio", "title": "Studio One", "description": "London"},
                      {"url": "https://www.linkedin.com/company/studio-one", "title": "Studio One", "description": "New York studio.example"}]
        with patch.object(self.api, "search", return_value=(candidates, "https://search.example")):
            result = self.api.linkedin(self.values, [])
        self.assertEqual(result["company"]["status"], "candidate")
        self.assertEqual(result["company"]["url"], "")
        self.assertEqual(result["company"]["candidates"][0]["confidence"], "probable")

    def test_employee_profile_is_not_automatically_owner(self):
        link = {"url": "https://linkedin.com/in/employee", "page": "https://studio.example", "label": "Stylist"}
        result = self.api.linkedin(self.values, [link], False)
        self.assertEqual(result["owner"]["status"], "unknown")


if __name__ == "__main__":
    unittest.main()

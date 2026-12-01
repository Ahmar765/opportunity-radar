import copy
import unittest

from salon_verifier import audit_rules as rules, radar_core as core


def sample(width):
    return {"width": width, "scroll_width": width, "overflow_elements": [], "text_candidates": 5,
            "text_elements_checked": 5, "low_contrast": [], "broken_images": [], "unconfirmed_images": 0,
            "small_text_count": 0, "unlabelled_fields": [], "unnamed_control_items": [], "placeholder_only_fields": 0,
            "small_targets": 0, "control_count": 3}


def audit():
    metrics = []
    for width in rules.WIDTHS:
        item = sample(width)
        item["repeat"] = sample(width)
        metrics.append(item)
    return {"status": "complete", "metrics": metrics}


class StrictAuditTests(unittest.TestCase):
    def classify(self, result):
        return rules.observations(result, "https://studio.example")

    def change(self, result, width, **fields):
        item = next(m for m in result["metrics"] if m["width"] == width)
        item.update(copy.deepcopy(fields))
        item["repeat"].update(copy.deepcopy(fields))
        return item

    def test_clean_repeated_samples_pass_only_the_stated_scope(self):
        findings = self.classify(audit())
        self.assertTrue(all(x["state"] == "clear" for x in findings.values()))
        self.assertIn("does not certify", findings["ux"]["data"]["limitations"])

    def test_one_reading_cannot_score_or_pass(self):
        result = audit()
        for metric in result["metrics"]:
            del metric["repeat"]
            metric["scroll_width"] += 100
        findings = self.classify(result)
        self.assertTrue(all(x["state"] == "unknown" for x in findings.values()))
        self.assertEqual(core.score(findings, core.DEFAULT_WEIGHTS)["coverage"], 0)

    def test_responsive_failure_requires_repeat_and_non_exempt_content(self):
        result = audit()
        self.change(result, 320, scroll_width=360, overflow_elements=[{"key": "Main text"}])
        finding = self.classify(result)["mobile"]
        self.assertEqual(finding["state"], "issue")
        self.assertIn("40px", finding["reason"])
        self.assertIn("scroll sideways", finding["data"]["findings"][0]["impact"])
        self.change(result, 320, scroll_width=360, overflow_elements=[])
        self.assertEqual(self.classify(result)["mobile"]["state"], "review")

    def test_transient_and_small_overflow_does_not_score(self):
        result = audit()
        item = self.change(result, 390, scroll_width=410, overflow_elements=[{"key": "text"}])
        item["repeat"]["scroll_width"] = 390
        self.assertEqual(self.classify(result)["mobile"]["state"], "review")
        self.change(result, 390, scroll_width=398, overflow_elements=[{"key": "text"}])
        self.assertEqual(self.classify(result)["mobile"]["state"], "clear")

    def test_missing_tablet_reading_cannot_pass_responsiveness(self):
        result = audit()
        result["metrics"] = [m for m in result["metrics"] if m["width"] != 768]
        self.assertEqual(self.classify(result)["mobile"]["state"], "unknown")

    def test_isolated_noncritical_contrast_concern_needs_review(self):
        result = audit()
        self.change(result, 390, low_contrast=[{"key": "paragraph", "text": "Service details", "ratio": 2.5, "minimum": 4.5, "primary": False}])
        self.assertEqual(self.classify(result)["ui"]["state"], "review")
        self.assertEqual(core.score(self.classify(result), core.DEFAULT_WEIGHTS)["score"], 0)

    def test_primary_action_contrast_is_automatic_and_explained(self):
        result = audit()
        self.change(result, 390, low_contrast=[{"key": "book", "text": "Book now", "ratio": 2.1, "minimum": 4.5, "primary": True}])
        finding = self.classify(result)["ui"]
        self.assertEqual(finding["state"], "issue")
        self.assertIn("2.1:1", finding["reason"])
        self.assertIn("4.5:1", finding["reason"])
        self.assertTrue(finding["data"]["findings"][0]["confirmed"])

    def test_inadequate_contrast_coverage_does_not_pass(self):
        result = audit()
        self.change(result, 390, text_candidates=20, text_elements_checked=4)
        self.assertEqual(self.classify(result)["ui"]["state"], "unknown")

    def test_small_text_targets_and_placeholder_labels_never_score_alone(self):
        result = audit()
        self.change(result, 390, small_text_count=8, small_targets=2, placeholder_only_fields=1)
        findings = self.classify(result)
        self.assertEqual(findings["ui"]["state"], "review")
        self.assertEqual(findings["ux"]["state"], "review")
        self.assertEqual(core.score(findings, core.DEFAULT_WEIGHTS)["score"], 0)

    def test_slow_image_and_unreproduced_error_need_review(self):
        result = audit()
        self.change(result, 390, unconfirmed_images=1)
        self.assertEqual(self.classify(result)["ui"]["state"], "review")

    def test_repeated_missing_field_name_scores_with_customer_impact(self):
        result = audit()
        self.change(result, 390, unlabelled_fields=[{"key": "email-field"}])
        finding = self.classify(result)["ux"]
        self.assertEqual(finding["state"], "issue")
        self.assertIn("what to enter", finding["data"]["findings"][0]["impact"])

    def test_security_blocks_are_not_broken_booking_failures(self):
        result = audit()
        result["landing"] = {"url": "https://studio.example/book", "http_statuses": [403, 403], "blocked": True}
        self.assertEqual(self.classify(result)["ux"]["state"], "review")
        result["landing"] = {"url": "https://studio.example/book", "http_statuses": [404]}
        self.assertEqual(self.classify(result)["ux"]["state"], "review")
        result["landing"]["http_statuses"] = [404, 404]
        self.assertEqual(self.classify(result)["ux"]["state"], "issue")

    def test_manual_ui_review_needs_rule_impact_screen_and_repeat(self):
        with self.assertRaises(ValueError):
            rules.validate_review("ui", {"state": "issue"})
        review = {"state": "issue", "review_rule": "text_contrast", "impact": "Booking text is difficult to read.", "viewport": 390, "repeat_checked": True}
        self.assertEqual(rules.validate_review("ui", review)["review_rule"], "text_contrast")
        review["repeat_checked"] = False
        with self.assertRaises(ValueError):
            rules.validate_review("ui", review)
        self.assertEqual(rules.validate_review("android", {"state": "issue"}), {})


if __name__ == "__main__":
    unittest.main()

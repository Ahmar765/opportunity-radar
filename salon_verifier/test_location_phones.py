import csv
from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from salon_verifier import app


def site(url="https://sample.example/", phone="+12125550123", city="New York", *, links=()):
    return {"pages": [{"url": url, "text": f"Sample Salon {city} Contact {phone}"}],
            "links": [{"url": target, "label": label, "page": url} for target, label in links],
            "contact_links": [{"url": "tel:" + phone, "label": "Call us", "page": url}],
            "structured": [{"url": url, "data": {"@type": "HairSalon", "name": "Sample Salon",
                "url": "https://sample.example/", "telephone": "+12125550123",
                "address": {"streetAddress": "10 Main St", "addressLocality": "New York"}}}],
            "error": ""}


class LocationPhoneTests(unittest.TestCase):
    def test_shared_homepage_contact_is_not_applied_to_another_branch(self):
        row = {"Company Name": "Sample Salon — Denver", "City": "Denver", "Company Number": "old-number"}
        root = site()
        with patch.object(app, "FIELDS", list(row)):
            check = app.verify_row(1, row, {}, root)[2]
        self.assertEqual(check[2], "old-number")
        self.assertNotIn(check[3], ("website_corrected", "website_filled", "public_mention", "structured_match"))
        self.assertEqual(check[6], "")
        self.assertNotIn("companyphone", app.website_fills(row, root))
        self.assertNotIn("city", app.website_fills(row, root))

    def test_named_branch_page_phone_wins_over_global_seo_contact(self):
        row = {"Company Name": "Sample Salon — Denver", "City": "Denver", "Company Number": "+12125550123"}
        branch = app.location_site(site("https://sample.example/denver/", "+13035550123", "Denver"), "https://sample.example/denver/")
        with patch.object(app, "FIELDS", list(row)):
            check = app.verify_row(1, row, {}, branch)[2]
        self.assertEqual(check[3], "website_corrected")
        self.assertEqual(check[6], "+13035550123")
        self.assertEqual(check[5], "https://sample.example/denver/")

    def test_branch_link_label_works_with_abbreviated_slug_and_staff_is_skipped(self):
        row = {"Company Name": "Sample Salon — Lower East Side", "City": "New York"}
        root = site(links=(("https://sample.example/les/", "Lower East Side"),
                           ("https://sample.example/team/lower-east-side/", "Lower East Side"),
                           ("https://other.example/les/", "Lower East Side")))
        self.assertEqual(app.location_page_url(row, root), "https://sample.example/les/")
        self.assertIsNone(app.location_site(site(), "https://sample.example/les/"))

    def test_a_directory_is_not_proof_of_a_specific_branch(self):
        row = {"Company Name": "Sample Salon — Denver", "City": "Denver"}
        self.assertIsNone(app.location_page_url(row, site(links=(("https://sample.example/locations/", "Denver"),))))

    def test_downtown_is_not_inferred_from_a_city_wide_contact(self):
        row = {"Company Name": "Sample Salon — Downtown", "City": "New York", "Company Number": "2125559999"}
        root = site()
        root["pages"][0]["text"] += " 10 Main St New York NY 10013"
        self.assertNotIn("companyphone", app.website_fills(row, root))
        self.assertNotIn("companyaddress", app.website_fills(row, root))

    def test_duplicate_proposals_without_location_evidence_are_withheld(self):
        rows = [{"Company Name": "Salon A", "City": "Denver", "Company Number": ""},
                {"Company Name": "Salon B", "City": "Toronto", "Company Number": "bad"}]
        checks = [{"row_id": index, "field": "Company Number", "value": "+12125550123" if index == 1 else "bad",
                   "status": "website_filled" if index == 1 else "website_corrected", "reason": "Website contact",
                   "evidence": "https://sample.example/", "corrected_value": "" if index == 1 else "+12125550123"}
                  for index in (1, 2)]
        updates = app.repeated_phone_updates(rows, checks, {1: site(), 2: site()})
        self.assertEqual(len(updates), 2)
        self.assertEqual([item[0] for item in updates], ["", "bad"])
        self.assertTrue(all(item[1] == "needs_review" and item[4] == "" for item in updates))

    def test_shared_booking_number_confirmed_on_separate_branch_pages_is_allowed(self):
        rows = [{"Company Name": "Sample Salon — Brooklyn", "City": "Brooklyn", "Company Number": ""},
                {"Company Name": "Sample Salon — Lower East Side", "City": "New York", "Company Number": ""}]
        checks, row_sites = [], {}
        for index, slug in enumerate(("brooklyn", "les"), 1):
            url = f"https://sample.example/{slug}/"
            row_sites[index] = app.location_site(site(url), url)
            checks.append({"row_id": index, "field": "Company Number", "value": "+12125550123",
                           "status": "website_filled", "reason": "Branch contact", "evidence": url, "corrected_value": ""})
        updates = app.repeated_phone_updates(rows, checks, row_sites)
        self.assertTrue(all(item[1] == "website_filled" and "independently confirmed" in item[2] for item in updates))

    def test_run_fetches_each_branch_once_and_keeps_row_contacts_separate(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            root = Path(directory)
            source = root / "leads.csv"
            with source.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(["Company Name", "Company Website", "City", "Company Number"])
                for city in ("Denver", "Toronto", "Denver"):
                    writer.writerow(["Sample Salon — " + city, "https://sample.example/", city, "old-number"])
            fields = ["Company Name", "Company Website", "City", "Company Number"]
            for name, value in {"SOURCE": source, "DB": root / "checks.sqlite3", "REFERENCE": root / "reference.csv",
                                "FIELDS": fields, "TABLE_CACHE": None, "SELECTED_SHEET": None,
                                "HEADER_ROW": 0, "FIELD_OVERRIDES": {}}.items():
                stack.enter_context(patch.object(app, name, value))
            stack.enter_context(patch.object(app, "choose_source", return_value=source))
            rootsite = site(links=(("https://sample.example/denver/", "Denver"), ("https://sample.example/toronto/", "Toronto")))
            def fetch(url, **kwargs):
                if url == "https://sample.example/":
                    return rootsite
                city, phone = ("Denver", "+13035550123") if "denver" in url else ("Toronto", "+14165550123")
                self.assertEqual(kwargs.get("max_pages"), 1)
                return site(url, phone, city)
            mock = stack.enter_context(patch.object(app, "fetch_website", side_effect=fetch))
            app.run_verification(True)
            self.assertEqual(app.JOB["state"], "complete", app.JOB["error"])
            connection = app.connect()
            try:
                phones = connection.execute("SELECT corrected_value, evidence FROM checks WHERE field='Company Number' ORDER BY row_id").fetchall()
                self.assertEqual([row[0] for row in phones], ["+13035550123", "+14165550123", "+13035550123"])
                self.assertTrue(all(row[1] != "https://sample.example/" for row in phones))
            finally:
                connection.close()
            self.assertEqual(mock.call_count, 3)


if __name__ == "__main__":
    unittest.main()

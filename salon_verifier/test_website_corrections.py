import csv
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
import urllib.request
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from salon_verifier import app


def website():
    return {
        "pages": [{"url": "https://sample.example/contact", "text": "Sample Salon contact details"}],
        "links": [], "contact_links": [], "error": "",
        "structured": [{"url": "https://sample.example/contact", "data": {
            "@type": "HairSalon", "name": "Sample Salon", "email": "hello@sample.example",
            "telephone": "+12125550123", "address": {
                "streetAddress": "10 Main Street", "addressLocality": "Boston", "postalCode": "02101"}}}],
    }


class WebsiteCorrectionTests(unittest.TestCase):
    def test_reported_address_in_phone_field_gets_phoenix_number_and_public_finding(self):
        row = {"Company Name": "Sample Salon", "City": "Phoenix",
               "Company Number": "4339 E Indian School Rd, Suite 9"}
        site = {"pages": [], "links": [], "structured": [], "error": "", "contact_links": [
            {"url": "tel:(480)857-4200", "label": "Call Chandler", "page": "https://sample.example/"},
            {"url": "tel:(602)522-2050", "label": "Call Phoenix", "page": "https://sample.example/"},
            {"url": "tel:602-555-0102", "label": "602-555-0102", "page": "https://sample.example/team"},
        ]}
        with patch.object(app, "FIELDS", list(row)):
            check = app.verify_row(1, row, {}, site)[2]
        self.assertEqual(check[2], row["Company Number"])
        self.assertEqual(check[3], "website_corrected")
        self.assertEqual(check[6], "(602)522-2050")
        record = dict(zip(("row_id", "field", "value", "status", "reason", "evidence", "corrected_value"), check))
        finding = app.public_finding_for_check(record)
        self.assertEqual(finding["observed"], "(602)522-2050")
        self.assertEqual(finding["sources"], ["https://sample.example/"])
        self.assertEqual(finding["verdict"], "conflict_website")
        row["City"] = "Chandler"
        self.assertEqual(app.website_fills(row, site)["companyphone"][0], "(480)857-4200")

    def test_branch_selection_stays_ambiguous_without_a_matching_city(self):
        site = {"pages": [], "links": [], "structured": [], "contact_links": [
            {"url": "tel:(480)857-4200", "label": "Call Chandler", "page": "https://sample.example/"},
            {"url": "tel:(602)522-2050", "label": "Call Phoenix", "page": "https://sample.example/"},
        ]}
        self.assertNotIn("companyphone", app.website_fills({"City": "Tempe"}, site))
        self.assertNotIn("companyphone", app.website_fills({}, site))
        site["contact_links"].append({"url": "tel:(602)555-0110", "label": "Call Phoenix", "page": "https://sample.example/"})
        self.assertNotIn("companyphone", app.website_fills({"City": "Phoenix"}, site))

    def test_parenthesized_phone_numbers_are_accepted_and_addresses_are_rejected(self):
        self.assertEqual(app.format_result("Company Number", "(602) 522-2050", {})[0], "format_valid")
        self.assertEqual(app.format_result("Company Number", "4339 E Indian School Rd, Suite 9", {})[0], "invalid")

    def test_main_call_link_is_preferred_over_individual_staff_numbers(self):
        site = {"pages": [], "links": [], "structured": [], "contact_links": [
            {"url": "tel:(602)522-2050", "label": "Call us", "page": "https://sample.example/"},
            {"url": "tel:602-555-0102", "label": "602-555-0102", "page": "https://sample.example/team"},
        ]}
        self.assertEqual(app.website_fills({}, site)["companyphone"][0], "(602)522-2050")

    def test_unavailable_replacement_is_explicit_and_old_findings_are_preserved(self):
        check = {"status": "invalid", "value": "address in phone field", "reason": "Invalid phone",
                 "evidence": "", "corrected_value": ""}
        finding = app.public_finding_for_check(check)
        self.assertEqual(finding["verdict"], "not_found")
        self.assertEqual(finding["observed"], "")
        self.assertEqual(finding["sources"], [])
        saved = {"verdict": "conflict_saved", "observed": "old finding"}
        self.assertEqual(app.public_finding_for_check(check, saved), saved)

    def test_existing_incorrect_values_get_a_separate_correction_with_evidence(self):
        row = {"Company Name": "Sample Salon", "Company Email": "bad-email",
               "Company Phone": "2125559999", "Company Address": "11 Main Street",
               "City": "Cambridge", "ZIP Code": "02100", "Owner Email": "owner@unknown.example"}
        with patch.object(app, "FIELDS", list(row)):
            checks = {check[1]: check for check in app.verify_row(1, row, {}, website())}
        for field, corrected in (("Company Email", "hello@sample.example"), ("Company Phone", "+12125550123"),
                                 ("Company Address", "10 Main Street"), ("City", "Boston"), ("ZIP Code", "02101")):
            self.assertEqual(checks[field][2], row[field])
            self.assertEqual(checks[field][3], "website_corrected")
            self.assertEqual(checks[field][5:], ("https://sample.example/contact", corrected))
        self.assertEqual(checks["Owner Email"][6], "")

    def test_equivalent_phone_address_and_email_do_not_get_false_corrections(self):
        row = {"Company Name": "Sample Salon", "Company Email": "HELLO@sample.example",
               "Company Phone": "(212) 555-0123", "Company Address": "10 Main St."}
        with patch.object(app, "FIELDS", list(row)):
            checks = app.verify_row(1, row, {}, website())
        self.assertTrue(all(check[3] != "website_corrected" and check[6] == "" for check in checks))

    def test_ambiguous_and_unavailable_sources_do_not_produce_corrections(self):
        site = website()
        site["structured"] = []
        site["contact_links"] = [
            {"url": "mailto:first@sample.example", "page": "https://sample.example/contact"},
            {"url": "mailto:second@sample.example", "page": "https://sample.example/contact"}]
        row = {"Company Email": "old@sample.example"}
        with patch.object(app, "FIELDS", list(row)):
            self.assertEqual(app.verify_row(1, row, {}, site)[0][6], "")
            self.assertEqual(app.verify_row(1, row, {}, None)[0][6], "")

    def test_country_region_and_expanded_addresses_are_equivalent(self):
        for kind, original, observed in (
            ("companycountry", "USA", "US"), ("state", "New York (NY)", "NY"),
            ("state", "British Columbia", "BC"), ("zipcode", "10013-1234", "10013"),
            ("companyaddress", "800 Bellevue Way NE, Suite 150", "800 Bellevue Way Northeast #Suite 150"),
            ("companyaddress", "313 Court Street", "313 Court St, Woodland, CA 95695"),
            ("companyaddress", "4280 Lavon Drive, Suite 280", "4280 Lavon Dr"),
            ("companyaddress", "10 Broadway", "10 Broadway"),
        ):
            with self.subTest(kind=kind, original=original):
                self.assertTrue(app.same_website_value(kind, original, observed))
        self.assertFalse(app.same_website_value("state", "British Columbia", "MD"))
        self.assertFalse(app.same_website_value("companyaddress", "10 Main St Suite 4", "10 Main St Suite 5"))

    def test_short_address_does_not_hide_conflicting_full_addresses(self):
        site = website()
        site["structured"] = [{"url": "https://sample.example/contact", "data": {
            "@type": "HairSalon", "name": "Sample Salon", "address": {
                "streetAddress": ["10 Main St", "10 Main St Boston MA 02110", "10 Main St Cambridge MA 02139"]}}}]
        self.assertNotIn("companyaddress", app.website_fills({"Company Name": "Sample Salon"}, site))

    def test_known_additional_email_on_website_is_preserved(self):
        site = website()
        site["pages"][0]["text"] += " For billing: billing@sample.example"
        row = {"Company Name": "Sample Salon", "Company Email": "billing@sample.example"}
        with patch.object(app, "FIELDS", list(row)):
            check = app.verify_row(1, row, {}, site)[1]
        self.assertEqual(check[6], "")
        self.assertEqual(check[3], "public_mention")

    def test_location_correction_does_not_select_another_branch(self):
        site = website()
        site["structured"].append({"url": "https://sample.example/new-york", "data": {
            "@type": "HairSalon", "name": "Sample Salon", "telephone": "+12125559999",
            "address": {"streetAddress": "20 Other Street", "addressLocality": "New York"}}})
        row = {"Company Name": "Sample Salon", "City": "Boston", "Company Address": "11 Main St",
               "Company Phone": "2125557777"}
        with patch.object(app, "FIELDS", list(row)):
            checks = {check[1]: check for check in app.verify_row(1, row, {}, site)}
        self.assertEqual(checks["Company Address"][6], "10 Main Street")
        self.assertEqual(checks["Company Phone"][6], "+12125550123")

    def test_existing_database_migrates_and_api_and_csv_preserve_original_beside_correction(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            root = Path(directory)
            source = root / "leads.csv"
            source.write_text("Company Name,Company Website,Company Email,Company Email (website correction)\n"
                              "Sample Salon,https://sample.example,wrong@sample.example,keep this note\n"
                              "Sample Salon,https://sample.example,hello@sample.example,keep the other note\n", encoding="utf-8")
            database = root / "old.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE checks (row_id INTEGER, field TEXT, value TEXT, status TEXT, reason TEXT, evidence TEXT, PRIMARY KEY (row_id, field))")
                connection.execute("INSERT INTO checks VALUES (1, 'Company Email', 'old', 'present', '', '')")
            connection.close()
            overrides = {"SOURCE": source, "DB": database, "REFERENCE": root / "reference.csv",
                         "PUBLIC_FINDINGS": root / "findings.json", "TABLE_CACHE": None,
                         "SELECTED_SHEET": None, "HEADER_ROW": 0, "FIELD_OVERRIDES": {},
                         "FIELDS": ["Company Name", "Company Website", "Company Email", "Company Email (website correction)"]}
            for name, value in overrides.items():
                stack.enter_context(patch.object(app, name, value))
            stack.enter_context(patch.object(app, "choose_source", return_value=source))
            stack.enter_context(patch.object(app, "fetch_website", return_value=website()))
            connection = app.connect()
            self.assertEqual(connection.execute("SELECT corrected_value FROM checks").fetchone()[0], "")
            connection.close()
            before = source.read_bytes()
            app.run_verification(True)
            self.assertEqual(app.JOB["state"], "complete")
            self.assertEqual(source.read_bytes(), before)
            server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                with urllib.request.urlopen(base + "/api/rows?status=website_corrected") as response:
                    data = json.load(response)
                self.assertEqual(data["total"], 1)
                check = next(item for item in data["rows"][0]["checks"] if item["field"] == "Company Email")
                self.assertEqual(check["original_value"], "wrong@sample.example")
                self.assertEqual(check["corrected_value"], "hello@sample.example")
                self.assertEqual(check["public_finding"]["observed"], "hello@sample.example")
                self.assertEqual(check["public_finding"]["sources"], ["https://sample.example/contact"])
                with urllib.request.urlopen(base + "/api/rows?status=public_conflict") as response:
                    self.assertEqual(json.load(response)["total"], 1)
                with urllib.request.urlopen(base + "/api/summary") as response:
                    self.assertGreater(json.load(response)["public_findings"], 0)
                with urllib.request.urlopen(base + "/api/export-updated") as response:
                    records = list(csv.reader(io.StringIO(response.read().decode("utf-8-sig"))))
                self.assertEqual(records[0][2:5], ["Company Email", "Company Email (website correction) (2)", "Company Email (website correction)"])
                self.assertEqual(records[1][2:5], ["wrong@sample.example", "hello@sample.example", "keep this note"])
                self.assertEqual(records[2][2:5], ["hello@sample.example", "", "keep the other note"])
                self.assertEqual(records[1][5], "Review needed")
                with urllib.request.urlopen(base + "/api/export") as response:
                    records = list(csv.DictReader(io.StringIO(response.read().decode("utf-8-sig"))))
                check = next(item for item in records if item["row_id"] == "1" and item["field"] == "Company Email")
                self.assertEqual(check["original_value"], "wrong@sample.example")
                self.assertEqual(check["corrected_value"], "hello@sample.example")
                self.assertEqual(check["evidence"], "https://sample.example/contact")
                self.assertEqual(check["public_observed"], "hello@sample.example")
                self.assertEqual(check["public_sources"], "https://sample.example/contact")
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()

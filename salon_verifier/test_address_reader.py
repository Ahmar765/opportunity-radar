import unittest
import io
from email.message import Message
from unittest.mock import patch

from salon_verifier.address_reader import addresses
from salon_verifier import app


class AddressTests(unittest.TestCase):
    def test_lake_country_hours_do_not_create_a_second_conflicting_address(self):
        text = "Address 1091 E. Summit Avenue Oconomowoc, Wisconsin 53066 Opening Hours 9:00 am - 3:00 pm CLOSED Address 1091 E. Summit Ave Oconomowoc, Wisconsin 53066"
        site = {"pages": [{"url": "https://sample.example/", "text": text}], "links": [], "structured": []}
        row = {"Company Name": "Lake Country Salons", "City": "Oconomowoc", "Company Address": ""}
        self.assertEqual(app.website_fills(row, site)["companyaddress"][0], "1091 E. Summit Avenue")

    def test_large_builder_page_footer_is_read_and_fills_the_blank_address(self):
        html = ("<html><head><style>" + "x" * 350_000 + "</style></head><body>Address 1091 E. Summit Avenue Oconomowoc, Wisconsin 53066</body></html>").encode()
        response = io.BytesIO(html)
        response.headers = Message()
        response.headers["Content-Type"] = "text/html; charset=utf-8"
        response.geturl = lambda: "https://sample.example/"
        with patch.object(app, "public_url", return_value=True), patch.object(app.OPENER, "open", return_value=response):
            text, url, links, structured, error = app.fetch_page("https://sample.example/")
        self.assertFalse(error)
        site = {"pages": [{"url": url, "text": text}], "links": [], "structured": []}
        row = {"Company Name": "Lake Country Salons", "City": "Oconomowoc", "Company Address": ""}
        with patch.object(app, "FIELDS", list(row)):
            check = app.verify_row(1, row, {}, site)[2]
        self.assertEqual(check[2:4], ("1091 E. Summit Avenue", "website_filled"))
    def test_visible_address_with_suite_and_locality(self):
        text = "Contact us\n123 Main Street\nSuite 4\nBoston, MA 02110\nHours Monday-Friday"
        self.assertEqual(addresses(text), ["123 Main Street Suite 4 Boston, MA 02110"])

    def test_map_query_and_encoded_place_path(self):
        links = [{"url": "https://www.google.com/maps?q=123+Main+St,+Boston,+MA+02110"}]
        self.assertEqual(addresses("", links), ["123 Main St, Boston, MA 02110"])
        links = [{"url": "https://www.google.com/maps/place/123+Main+St,+Boston,+MA+02110/"}]
        self.assertEqual(addresses("", links), ["123 Main St, Boston, MA 02110"])

    def test_ambiguous_branches_are_blank_and_city_selects_branch(self):
        site = {"pages": [{"url": "https://sample.example/contact", "text":
                          "10 Main St Boston MA 02110 | 20 Main St Cambridge MA 02139"}], "links": []}
        self.assertNotIn("companyaddress", app.website_fills({"Company name": "Sample Salon"}, site))
        fills = app.website_fills({"Company name": "Sample Salon", "city": "Boston"}, site)
        self.assertEqual(fills["companyaddress"][0], "10 Main St Boston MA 02110")

    def test_live_crawl_keeps_map_query_and_fills_address(self):
        def loader(url):
            return ("Contact us", "https://sample.example/", [
                ("https://maps.google.com/?q=10+Main+St,+Boston,+MA+02110", "Directions")], [], "")
        site = app.fetch_website("https://sample.example/", loader)
        fills = app.website_fills({"Company name": "Sample Salon"}, site)
        self.assertEqual(fills["companyaddress"], ("10 Main St, Boston, MA 02110", "https://sample.example/"))

    def test_phone_and_hours_are_not_addresses(self):
        self.assertEqual(addresses("Phone 212-555-0123 Open Monday 9-5"), [])

    def test_phone_number_is_not_prepended_to_following_address(self):
        self.assertEqual(addresses("Call 239-800-5207 2311 Santa Barbara Blvd Unit Ste 105 Cape Coral, FL 33991"),
                         ["2311 Santa Barbara Blvd Unit Ste 105 Cape Coral, FL 33991"])

    def test_same_street_in_different_cities_is_ambiguous(self):
        site = {"pages": [{"url": "https://sample.example", "text":
                          "10 Main St Boston MA 02110 | 10 Main St Cambridge MA 02139"}], "links": []}
        self.assertNotIn("companyaddress", app.website_fills({}, site))

    def test_plain_text_and_map_links_verify_correct_and_fill_address_and_zip(self):
        site = {
            "pages": [{"url": "https://sample.example/contact",
                       "text": "Visit us at 4339 East Indian School Road, Phoenix, Arizona 85018"}],
            "links": [], "contact_links": [], "structured": [], "error": "",
        }
        matching_row = {
            "Company Name": "Sample Salon", "Company Address": "4339 E Indian School Rd",
            "City": "Phoenix", "State": "AZ", "ZIP Code": "85018-1234",
        }
        with patch.object(app, "FIELDS", list(matching_row)):
            checks = {c[1]: c for c in app.verify_row(1, matching_row, {}, site)}
        self.assertEqual(checks["Company Address"][3], "public_mention")
        self.assertEqual(checks["ZIP Code"][3], "public_mention")
        self.assertEqual(checks["ZIP Code"][5], "https://sample.example/contact")

        wrong_row = {
            "Company Name": "Sample Salon", "Company Address": "4345 E Indian School Rd",
            "City": "Phoenix", "State": "AZ", "ZIP Code": "85019",
        }
        with patch.object(app, "FIELDS", list(wrong_row)):
            checks = {c[1]: c for c in app.verify_row(1, wrong_row, {}, site)}
        self.assertEqual(checks["Company Address"][3], "website_corrected")
        self.assertEqual(checks["Company Address"][6], "4339 East Indian School Road")
        self.assertEqual(checks["ZIP Code"][3], "website_corrected")
        self.assertEqual(checks["ZIP Code"][6], "85018")

        blank_row = {"Company Name": "Sample Salon", "Company Address": "", "City": "Phoenix", "State": "AZ", "ZIP Code": ""}
        with patch.object(app, "FIELDS", list(blank_row)):
            checks = {c[1]: c for c in app.verify_row(1, blank_row, {}, site)}
        self.assertEqual(checks["Company Address"][2:4], ("4339 East Indian School Road", "website_filled"))
        self.assertEqual(checks["ZIP Code"][2:4], ("85018", "website_filled"))

    def test_map_link_verifies_and_fills_zip_and_address_without_page_text(self):
        site = {
            "pages": [{"url": "https://sample.example/", "text": "Book your visit today"}],
            "links": [{"url": "https://www.google.com/maps?q=10+Main+St,+Boston,+MA+02110",
                       "label": "Directions", "page": "https://sample.example/"}],
            "contact_links": [], "structured": [], "error": "",
        }
        row = {"Company Name": "Sample Salon", "Company Address": "10 Main Street",
               "City": "Boston", "State": "MA", "ZIP Code": "02110"}
        with patch.object(app, "FIELDS", list(row)):
            checks = {c[1]: c for c in app.verify_row(1, row, {}, site)}
        self.assertEqual(checks["Company Address"][3], "public_mention")
        self.assertEqual(checks["ZIP Code"][3], "public_mention")

    def test_us_zip_validated_from_state_and_phones_do_not_false_match_zip(self):
        self.assertEqual(app.format_result("ZIP Code", "2110", {"State": "Massachusetts"})[0], "invalid")
        self.assertEqual(app.format_result("ZIP Code", "02110", {"State": "Massachusetts"})[0], "format_valid")
        site = {
            "pages": [{"url": "https://sample.example/", "text": "Call us at (555) 021-1000 in Boston"}],
            "links": [], "contact_links": [], "structured": [], "error": "",
        }
        row = {"Company Name": "Sample Salon", "City": "Boston", "State": "MA", "ZIP Code": "02110"}
        with patch.object(app, "FIELDS", list(row)):
            checks = {c[1]: c for c in app.verify_row(1, row, {}, site)}
        self.assertEqual(checks["ZIP Code"][3], "format_valid")

    def test_structured_abbreviated_address_and_zip_plus_4_are_structured_match(self):
        site = {
            "pages": [{"url": "https://sample.example/", "text": "Sample Salon"}],
            "links": [], "contact_links": [], "error": "",
            "structured": [{"url": "https://sample.example/", "data": {
                "@type": "HairSalon", "name": "Sample Salon",
                "address": {"streetAddress": "10 Main Street", "addressLocality": "Boston",
                            "addressRegion": "MA", "postalCode": "02110"}}}],
        }
        row = {"Company Name": "Sample Salon", "Company Address": "10 Main St.",
               "City": "Boston", "State": "Massachusetts", "ZIP Code": "02110-1234"}
        with patch.object(app, "FIELDS", list(row)):
            checks = {c[1]: c for c in app.verify_row(1, row, {}, site)}
        self.assertEqual(checks["Company Address"][3], "structured_match")
        self.assertEqual(checks["State"][3], "structured_match")
        self.assertEqual(checks["ZIP Code"][3], "structured_match")

    def test_multi_location_page_does_not_leak_other_branch_zip(self):
        site = {
            "pages": [{"url": "https://sample.example/", "text": "Sample Salon 10 Main St Boston MA 02110"}],
            "links": [], "contact_links": [], "structured": [], "error": "",
        }
        row = {"Company Name": "Sample Salon — Denver", "Company Address": "99 Peak Blvd",
               "City": "Denver", "State": "CO", "ZIP Code": "80202"}
        with patch.object(app, "FIELDS", list(row)):
            checks = {c[1]: c for c in app.verify_row(1, row, {}, site)}
        self.assertEqual(checks["Company Address"][3], "needs_review")
        self.assertEqual(checks["ZIP Code"][3], "needs_review")
        self.assertEqual(checks["ZIP Code"][6], "")


if __name__ == "__main__":
    unittest.main()

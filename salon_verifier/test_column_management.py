import csv
from contextlib import ExitStack
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from salon_verifier import app
from salon_verifier.test_api_upload import sample_workbook


class ColumnManagementTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        directory = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.root = Path(directory)
        self.source = self.root / "leads.csv"
        self.source.write_text("Company Name,Company Email,Company Email,Company Website\n"
                               "Example,one@example.com,two@example.com,https://example.com\n", encoding="utf-8")
        self.original = self.source.read_bytes()
        for name, value in {"SOURCE": self.source, "DATA_ROOT": self.root, "DB": self.root / "checks.sqlite3",
                            "SELECTION": self.root / "selection.json", "SETTINGS": {}, "FIELD_OVERRIDES": {},
                            "EXCLUDED_COLUMNS": set(), "TABLE_CACHE": None, "SELECTED_SHEET": None,
                            "HEADER_ROW": 0, "REFERENCE": self.root / "reference.csv", "PUBLIC_FINDINGS": self.root / "findings.json",
                            "FIELDS": ["Company Name", "Company Email", "Company Email (2)", "Company Website"]}.items():
            self.stack.enter_context(patch.object(app, name, value))
        self.stack.enter_context(patch.object(app, "choose_source", side_effect=lambda: app.SOURCE))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def call(self, path, payload=None):
        request = urllib.request.Request(self.base + path, data=None if payload is None else json.dumps(payload).encode(),
                                         headers={"Content-Type": "application/json"})
        return urllib.request.urlopen(request, timeout=5)

    def column(self, action, name=None):
        with self.call("/api/columns", {"action": action, "column": name}) as response:
            return json.load(response)

    def test_delete_duplicate_named_column_preserves_other_values_and_export_order(self):
        app.run_verification(False)
        self.column("delete", "Company Email")
        self.assertEqual(app.FIELDS, ["Company Name", "Company Email (2)", "Company Website"])
        self.assertEqual(app.read_source()[0]["Company Email (2)"], "two@example.com")
        with self.call("/api/summary") as response:
            data = json.load(response)
        self.assertTrue(data["stale"])
        self.assertEqual(data["deleted_columns"], ["Company Email"])
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.call("/api/export-updated")
        self.assertEqual(error.exception.code, 409)
        app.run_verification(False)
        with self.call("/api/export-updated") as response:
            records = list(csv.reader(io.StringIO(response.read().decode("utf-8-sig"))))
        self.assertEqual(records[0][:3], ["Company Name", "Company Email", "Company Website"])
        self.assertEqual(records[1][:3], ["Example", "two@example.com", "https://example.com"])
        with self.call("/api/export") as response:
            records = list(csv.DictReader(io.StringIO(response.read().decode("utf-8-sig"))))
        self.assertNotIn("Company Email", [row["field"] for row in records])
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_deletion_persists_for_this_file_and_can_be_restored(self):
        self.column("delete", "Company Website")
        settings = app.load_settings()
        self.assertEqual(settings["excluded_columns"], ["Company Website"])
        other = self.root / "other.csv"
        other.write_text("Company Name,Company Website\nOther,https://example.com\n", encoding="utf-8")
        app.select_source(other)
        self.assertIn("Company Website", app.FIELDS)
        app.select_source(self.source)
        self.assertNotIn("Company Website", app.FIELDS)
        self.column("restore", "Company Website")
        self.assertIn("Company Website", app.FIELDS)
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_deleted_website_column_is_not_crawled(self):
        self.column("delete", "Company Website")
        with patch.object(app, "fetch_website", side_effect=AssertionError("Deleted website must not be fetched")):
            app.run_verification(True)
        self.assertEqual(app.JOB["state"], "complete", app.JOB["error"])

    def test_all_columns_can_be_deleted_and_restored(self):
        fields = list(app.FIELDS)
        for name in fields:
            self.column("delete", name)
        self.assertEqual(app.FIELDS, [])
        with self.call("/api/summary") as response:
            self.assertEqual(json.load(response)["rows"], 1)
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.call("/api/run", {"online": False})
        self.assertEqual(error.exception.code, 400)
        self.column("restore_all")
        self.assertEqual(app.FIELDS, fields)

    def test_invalid_column_and_changes_during_run_are_rejected(self):
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.column("delete", "not a column")
        self.assertEqual(error.exception.code, 400)
        with patch.dict(app.JOB, {"state": "running"}):
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.column("delete", "Company Name")
            self.assertEqual(error.exception.code, 409)
        self.assertIn("Company Name", app.FIELDS)

    def test_excel_deletion_is_scoped_to_the_selected_worksheet(self):
        workbook = self.root / "workbook.xlsx"
        workbook.write_bytes(sample_workbook())
        app.select_source(workbook, "Leads")
        self.column("delete", "Business Name")
        self.assertEqual(app.FIELDS, ["Website"])
        app.run_verification(False)
        with self.call("/api/export-updated") as response:
            records = list(csv.reader(io.StringIO(response.read().decode("utf-8-sig"))))
        self.assertEqual(records[0][0], "Website")
        self.assertEqual(records[1][0], "https://example.com")
        app.select_source(workbook, "Notes")
        self.assertEqual(app.FIELDS, ["Notes"])
        app.select_source(workbook, "Leads")
        self.assertEqual(app.FIELDS, ["Website"])


if __name__ == "__main__":
    unittest.main()

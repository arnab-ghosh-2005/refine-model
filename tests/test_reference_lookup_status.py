"""Reference lookup: no title-only replacements; HTTP/network errors are not treated as invalid references."""
import unittest
import urllib.error

from engine import refine_refs as RR


class LookupStatusTests(unittest.TestCase):
    def tearDown(self):
        RR.set_fetcher(None)

    def test_no_title_only_suggestions_offered(self):
        def fake(url):
            if "query.bibliographic" in url:
                return {"message": {"items": [{"DOI": "10.1/gas", "title": ["Gas market outlook"],
                                               "author": [{"family": "X", "given": "Y"}],
                                               "issued": {"date-parts": [[2025]]}}]}}
            return {"message": {}}
        RR.set_fetcher(fake)
        rows, _ = RR.check_references(["Wesfarmers Limited. (2025). 2025 annual report."], email="", max_age=10, log=lambda *a: None)
        self.assertEqual(rows[0]["suggestions"], [])

    def test_network_error_is_lookup_unavailable_not_not_found(self):
        def boom(url):
            raise OSError("connection reset")
        RR.set_fetcher(boom)
        rows, note = RR.check_references(["Smith, J. (2020). A study. https://doi.org/10.1000/xyz"],
                                         email="", max_age=10, log=lambda *a: None)
        self.assertTrue(rows[0]["status"].startswith("Lookup unavailable"), rows[0]["status"])
        self.assertNotIn("Not found", rows[0]["status"])
        self.assertNotIn("DOI not found", rows[0]["status"])

    def test_doi_server_error_is_not_reported_as_doi_not_found(self):
        def fake(url):
            if "10.1000%2Fxyz" in url:
                raise urllib.error.HTTPError(url, 503, "unavailable", None, None)
            return {"message": {"items": []}}
        RR.set_fetcher(fake)
        rows, _ = RR.check_references(["Smith, J. (2020). A study. https://doi.org/10.1000/xyz"],
                                      email="", max_age=10, log=lambda *a: None)
        self.assertTrue(rows[0]["status"].startswith("Lookup unavailable"), rows[0]["status"])

    def test_doi_404_is_doi_not_found(self):
        def fake(url):
            if "10.1000%2Fxyz" in url:
                raise urllib.error.HTTPError(url, 404, "not found", None, None)
            return {"message": {"items": []}}
        RR.set_fetcher(fake)
        rows, _ = RR.check_references(["Smith, J. (2020). A study. https://doi.org/10.1000/xyz"],
                                      email="", max_age=10, log=lambda *a: None)
        self.assertIn(rows[0]["status"], ("DOI not found", "DOI not found: verify manually"), rows[0]["status"])


class SourceTypeTests(unittest.TestCase):
    def test_annual_report_is_corporate_report(self):
        self.assertEqual(RR.source_type("Wesfarmers Limited. (2025). 2025 annual report (including Appendix 4E)."),
                         "corporate report")

    def test_standard_is_accounting_standard(self):
        self.assertEqual(RR.source_type("AASB. (2019). AASB 16 Leases."), "accounting standard")

    def test_journal_article_is_journal(self):
        self.assertEqual(RR.source_type("Chen, L., & Roy, S. (2019). A study. Journal of Things, 2(1), 5-6."), "journal")

    def test_unindexed_corporate_report_reports_not_indexed_not_not_found(self):
        def fake(url):
            return {"message": {"items": []}}
        RR.set_fetcher(fake)
        rows, _ = RR.check_references(["Wesfarmers Limited. (2025). 2025 annual report."], email="", max_age=None,
                                      log=lambda *a: None)
        self.assertTrue(rows[0]["status"].startswith("Not indexed on Crossref"), rows[0]["status"])
        self.assertEqual(rows[0]["source_type"], "corporate report")

    def test_journal_not_found_says_verify_manually(self):
        RR.set_fetcher(lambda url: {"message": {"items": []}})
        rows, _ = RR.check_references(["Chen, L., & Roy, S. (2019). A study. Journal of Things, 2(1), 5-6."],
                                      email="", max_age=None, log=lambda *a: None)
        self.assertEqual(rows[0]["status"], "Not found on Crossref: verify manually")

    def test_no_age_requirement_sets_no_age_flag(self):
        RR.set_fetcher(lambda url: {"message": {"items": []}})
        rows, _ = RR.check_references(["Chen, L. (1990). Old study. Journal, 1, 1."], email="", max_age=None,
                                      log=lambda *a: None)
        self.assertFalse(rows[0]["old"])


if __name__ == "__main__":
    unittest.main()

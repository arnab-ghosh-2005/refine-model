"""Citation integrity: corporate author matching and false-citation rejection (general rules, not sample-specific)."""
import unittest

from engine import refine_engine as E


class CorporateCitationTests(unittest.TestCase):
    def test_corporate_parenthetical_with_page_matches_bibliography_key(self):
        parsed = E.parse_text_citations("Revenue grew strongly (Wesfarmers Limited, 2025, p. 171).")
        self.assertEqual(parsed[0][0], "wesfarmers limited")
        self.assertEqual(parsed[0][1], "2025")
        keys = E.parse_reference_keys(["Wesfarmers Limited. (2025). 2025 annual report (including Appendix 4E)."])
        names, year, _ = keys[0]
        self.assertIn("wesfarmers limited", names)
        self.assertEqual(year, "2025")

    def test_other_corporate_name_matches_its_own_entry(self):
        parsed = E.parse_text_citations("Growth was flagged (Northwind Traders Pty Ltd, 2023).")
        self.assertEqual(parsed[0][0], "northwind traders pty ltd")

    def test_person_citation_still_keys_on_surname(self):
        parsed = E.parse_text_citations("This is shown (Chen & Roy, 2019).")
        self.assertEqual(parsed[0][0], "chen")


class FalseCitationTests(unittest.TestCase):
    def test_currency_date_bracket_is_not_a_citation(self):
        self.assertEqual(E.parse_text_citations("The base was $1.2 billion ($M, 30 June 2025)."), [])

    def test_unit_date_bracket_is_not_a_citation(self):
        self.assertEqual(E.parse_text_citations("Results (A$m, 30 June 2025) are in the table."), [])

    def test_month_led_bracket_is_not_a_citation(self):
        self.assertEqual(E.parse_text_citations("Figures were restated (June 2025) by management."), [])

    def test_real_author_year_still_a_citation_next_to_data(self):
        parsed = E.parse_text_citations("Capital was $1.2 billion (Chen & Roy, 2019).")
        self.assertEqual(parsed[0][0], "chen")


class APAFormTests(unittest.TestCase):
    def test_narrative_and_parenthetical_forms_both_parse(self):
        n = E.parse_text_citations("Patel and Morgan (2021) argue this.")
        p = E.parse_text_citations("This was shown (Chen & Roy, 2019).")
        self.assertEqual(n[0][0], "patel")
        self.assertEqual(p[0][0], "chen")


if __name__ == "__main__":
    unittest.main()

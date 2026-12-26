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


class SavedCitationStructureTests(unittest.TestCase):
    class _Para:
        kind = "body"
        in_table = False

        def __init__(self, text):
            self.text = text

    class _Doc:
        def __init__(self, text):
            self.paras = [SavedCitationStructureTests._Para(text)]

    def test_parenthetical_multi_citation_is_not_malformed(self):
        text = ("Evidence is shown (Beckel & Fisher, 2022; "
                "Parent-Lamarche et al., 2026).")
        result = E.final_citation_structure_check(self._Doc(text))
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["malformed"], [])

    def test_unbracketed_multi_citation_is_still_rejected(self):
        text = ("Evidence is shown Beckel & Fisher, 2022; "
                "Parent-Lamarche et al., 2026.")
        result = E.final_citation_structure_check(self._Doc(text))
        self.assertFalse(result["passed"])
        self.assertEqual(result["malformed"], [text])


class CurrencyPlaceholderSpacingTests(unittest.TestCase):
    """Punctuation spacing cleanup must not join a lost-currency placeholder to its amount."""

    def test_correct_citations_keeps_space_before_currency_placeholder(self):
        text = "The final report states that the budget is 120 units and the cost is ?20 million."
        out, changes, unresolved = E.correct_citations(text, [], "Harvard")
        self.assertEqual(out, text)
        self.assertEqual(changes, [])
        self.assertEqual(unresolved, [])

    def test_deduplicate_citations_keeps_space_before_placeholder(self):
        out, removed = E.deduplicate_citations("The cost is ?20 million.")
        self.assertEqual(out, "The cost is ?20 million.")
        self.assertEqual(removed, 0)

    def test_currency_symbol_spacing_is_not_rewritten(self):
        text = "The cost is $ 20 million and the fee is £ 5 million."
        out, _, _ = E.correct_citations(text, [], "Harvard")
        self.assertEqual(out, text)

    def test_real_punctuation_spacing_is_still_normalised(self):
        out, removed = E.deduplicate_citations("The claim (Smith, 2020) .")
        self.assertEqual(out, "The claim (Smith, 2020).")
        self.assertEqual(removed, 0)


class APAFormTests(unittest.TestCase):
    def test_narrative_and_parenthetical_forms_both_parse(self):
        n = E.parse_text_citations("Patel and Morgan (2021) argue this.")
        p = E.parse_text_citations("This was shown (Chen & Roy, 2019).")
        self.assertEqual(n[0][0], "patel")
        self.assertEqual(p[0][0], "chen")


if __name__ == "__main__":
    unittest.main()

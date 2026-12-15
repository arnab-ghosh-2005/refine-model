"""Regression tests: valid humanised wording preservation and citation-related grammar."""
import re
import unittest

from engine.citation_recovery import _rewrite_sentence
from engine.refine_engine import correct_citations, parse_text_citations

SENT = "Institutional evidence found that public transport investment improves access."


class CitationRecoveryMinimumEditTests(unittest.TestCase):
    def test_valid_humanised_wording_kept_verbatim(self):
        out = _rewrite_sentence(SENT, [("ico", "2023", "ICO (2023)"), ("tuc", "2023", "TUC (2023)")], [])
        self.assertTrue(out.startswith(SENT[:-1]))
        self.assertEqual(out, SENT[:-1] + " (ICO, 2023; TUC, 2023).")

    def test_no_dangling_narrative_citation_after_predicate(self):
        out = _rewrite_sentence(SENT, [("ico", "2023", "ICO (2023)"), ("tuc", "2023", "TUC (2023)")], [])
        self.assertNotRegex(out, r"access\s+[A-Z]{2,}\s*\(\d{4}\)")
        self.assertEqual(out.count("("), 1)

    def test_parenthetical_raw_form_unchanged(self):
        out = _rewrite_sentence("Costs fell sharply.", [("smith", "2020", "(Smith et al., 2020)")], [])
        self.assertEqual(out, "Costs fell sharply (Smith et al., 2020).")

    def test_identity_preserved_and_parses(self):
        out = _rewrite_sentence(SENT, [("ico", "2023", "ICO (2023)"), ("tuc", "2023", "TUC (2023)")], [])
        self.assertEqual(sorted((a, y) for a, y, _ in parse_text_citations(out)),
                         [("ico", "2023"), ("tuc", "2023")])

    def test_repeated_calls_identical(self):
        outs = {_rewrite_sentence(SENT, [("ico", "2023", "ICO (2023)")], []) for _ in range(5)}
        self.assertEqual(len(outs), 1)

    def test_no_restore_means_no_change(self):
        self.assertEqual(_rewrite_sentence(SENT, [], []), SENT)


class CitationNormalisationGrammarTests(unittest.TestCase):
    def test_malformed_repair_leaves_grammatical_sentence(self):
        t = ("Reflection is connected to this paper by Rolfe et al., 2025; UWA, 2026 "
             "(Rolfe et al., 2025) (UWA, 2026).")
        out, _, _ = correct_citations(t, [], "Harvard")
        self.assertNotRegex(out, r"\)\s*\(")
        self.assertNotRegex(out, r"\s[.,;]")
        self.assertTrue(out.endswith("."))

    def test_damaged_tail_reconstructed_with_minimum_edit(self):
        from engine.dual_document_recovery import _missing_original_suffix
        orig = "The policy improves access for residents in rural areas."
        cur = "The policy improves access for residents"
        self.assertEqual(_missing_original_suffix(orig, cur), "in rural areas.")


if __name__ == "__main__":
    unittest.main()

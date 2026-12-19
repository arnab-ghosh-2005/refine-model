"""Bare author-year citation repair (e.g. "He is a good boy Arnab 2026.") and duplicate prevention.

Offline: no model, no network. Run from service/:  python -m unittest tests.test_bare_citation_repair -v
Test data is synthetic and does not come from any client document."""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))

from docx import Document  # noqa: E402
import refine_engine as E  # noqa: E402

REFS = [
    "Thakran, A. (2026). Battery workforce development. Journal X.",
    "Rolfe, G. et al. (2025). Reflective practice. Journal R.",
    "Wesfarmers Limited (2025). Annual report. Wesfarmers.",
]
# Original (pre-humanisation) document evidence for the bracketed forms.
ORIGINAL = ["He is a good boy (Arnab, 2026).", "(Thakran, 2026)", "(Rolfe et al., 2025)",
            "(Wesfarmers Limited, 2025)"]


class StubBackend:
    """Deterministic stand-in: never rewrites, scores everything as meaning-preserving."""
    def __init__(self):
        self.lt = None
        self.rw = None
        self.st = None
        self.tok = None
        self.rewrite_all = False
        self.status = {}
        self.nli = None

    def similarity(self, A, B):
        return [1.0] * len(A)

    def entailment(self, A, B):
        return [1.0] * len(A)

    def lt_matches(self, s):
        return []


class BareCitationRepairUnit(unittest.TestCase):
    def fix(self, text, refs=REFS, orig=ORIGINAL):
        return E.correct_citations(text, refs, "Harvard", original_texts=orig)

    # Reported regression: the bare form must become the bracketed original, not gain a second copy.
    def test_reported_case_is_bracketed_in_place(self):
        out, changes, unresolved = self.fix("He is a good boy Arnab 2026.")
        self.assertEqual(out, "He is a good boy (Arnab, 2026).")
        self.assertEqual(unresolved, [])
        self.assertEqual(len(changes), 1)

    def test_reported_case_is_idempotent(self):
        once, _, _ = self.fix("He is a good boy Arnab 2026.")
        twice, changes, _ = self.fix(once)
        self.assertEqual(twice, once)
        self.assertEqual(changes, [])

    def test_bare_citation_without_evidence_is_flagged_not_guessed(self):
        out, changes, unresolved = self.fix("Smith 2020 found an effect.", refs=[], orig=[])
        self.assertEqual(out, "Smith 2020 found an effect.")
        self.assertEqual(changes, [])
        self.assertEqual(len(unresolved), 1)

    def test_reference_list_confirms_bare_et_al_and_corporate_author(self):
        out, _, _ = self.fix("Growth was shown Rolfe et al. 2025.")
        self.assertEqual(out, "Growth was shown (Rolfe et al., 2025).")
        out, _, _ = self.fix("Revenue was reported Wesfarmers Limited 2025.")
        self.assertEqual(out, "Revenue was reported (Wesfarmers Limited, 2025).")

    # Financial years, currency, months and ordinary dates are data, never citations.
    def test_financial_year_currency_month_and_date_are_not_citations(self):
        for text in ("Revenue in FY2025 rose by 4 percent.",
                     "Sales were $2026 million.",
                     "Revenue in March 2025 rose.",
                     "The report was filed on 30 June 2025."):
            out, changes, unresolved = self.fix(text, refs=REFS, orig=ORIGINAL)
            self.assertEqual(out, text, text)
            self.assertEqual(changes, [], text)

    # Valid citations must be preserved untouched.
    def test_valid_forms_are_preserved(self):
        for text in ("Rolfe et al. (2025) describe reflection.",
                     "A valid parenthetical (Thakran, 2026) is kept.",
                     "Two sources (Thakran, 2026; Rolfe et al., 2025) agree.",
                     "A page locator (Wesfarmers Limited, 2025, p. 145) holds."):
            out, changes, _ = self.fix(text)
            self.assertEqual(out, text, text)
            self.assertEqual(changes, [], text)

    def test_grouped_bare_citations_are_each_bracketed_once(self):
        out, _, _ = self.fix("Grouped Thakran 2026 and Rolfe et al. 2025 both apply.")
        self.assertEqual(out.count("(Thakran, 2026)"), 1)
        self.assertEqual(out.count("(Rolfe et al., 2025)"), 1)


class BareCitationRepairDocx(unittest.TestCase):
    """The reported case through the full refinery, with the original document as baseline."""

    def test_saved_docx_has_no_duplicate_citation_for_reported_case(self):
        d = tempfile.mkdtemp()
        baseline = os.path.join(d, "original.docx")
        src = os.path.join(d, "humanised.docx")
        b = Document()
        b.add_paragraph("He is a good boy (Arnab, 2026).")
        b.save(baseline)
        h = Document()
        h.add_paragraph("He is a good boy Arnab 2026.")
        h.save(src)
        cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0,
                       use_languagetool=False, use_model_rewrite=False)
        result = E.refine_file(src, tempfile.mkdtemp(), cfg, StubBackend(), log=lambda *a: None,
                               baseline_path=baseline)
        body = " ".join(p.text for p in Document(result["docx"]).paragraphs)
        self.assertIn("He is a good boy (Arnab, 2026).", body)
        self.assertNotIn("Arnab 2026 (Arnab, 2026)", body)
        self.assertEqual(body.count("Arnab, 2026"), 1, body)


if __name__ == "__main__":
    unittest.main()

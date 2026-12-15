"""Focused tests for conservative original -> humanised recovery."""
import os
import sys
import tempfile
import unittest

from docx import Document

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))

import dual_document_recovery as DR  # noqa: E402
import refine_engine as E  # noqa: E402


def _docx(texts, refs=None):
    path = os.path.join(tempfile.mkdtemp(), "doc.docx")
    d = Document()
    d.add_heading("1. Introduction", 1)
    for text in texts:
        d.add_paragraph(text)
    if refs:
        d.add_heading("References", 1)
        for ref in refs:
            d.add_paragraph(ref)
    d.save(path)
    return path


class DualDocumentRecovery(unittest.TestCase):
    def test_missing_sentence_is_restored_at_verified_location(self):
        original = _docx(["First point is established. Missing evidence is preserved. Final point follows."])
        humanised = _docx(["First point is established. Final point follows."])
        base, cur = E.Docx(original), E.Docx(humanised)
        rows, repairs, summary = DR.analyse(base, cur)
        self.assertGreater(summary["sentences_inserted"], 0)
        DR.apply(base, cur, repairs, iter(range(100)).__next__)
        self.assertIn("Missing evidence is preserved.", cur.paras[1].text)
        self.assertIn("restored", [r["outcome"] for r in rows])

    def test_negation_change_is_corrected(self):
        original = _docx(["The policy improves access for residents."])
        humanised = _docx(["The policy does not improve access for residents."])
        base, cur = E.Docx(original), E.Docx(humanised)
        rows, repairs, summary = DR.analyse(base, cur)
        self.assertGreater(summary["sentences_replaced"], 0)
        DR.apply(base, cur, repairs, iter(range(100)).__next__)
        self.assertEqual(cur.paras[1].text, "The policy improves access for residents.")
        self.assertIn("negation changed", [r["reason"] for r in rows])

    def test_complete_reference_entry_is_restored(self):
        ref = "Smith, A. (2023). Complete title of the study. Journal of Testing, 12(3), 45-67."
        original = _docx([], refs=[ref])
        humanised = _docx([], refs=["Smith, A. (2023). Journal of Testing."])
        base, cur = E.Docx(original), E.Docx(humanised)
        rows, repairs, summary = DR.analyse(base, cur)
        self.assertGreater(summary["paragraphs_replaced"], 0)
        DR.apply(base, cur, repairs, iter(range(100)).__next__)
        self.assertEqual(cur.paras[-1].text, ref)
        self.assertTrue(any("reference entry differs" in r["reason"] for r in rows))

    def test_truncated_sentence_tail_is_restored_without_replacing_humanised_prefix(self):
        original = _docx(["This House believes that the government should fund public transport."])
        humanised = _docx(["This House believes that the government"])
        base, cur = E.Docx(original), E.Docx(humanised)
        rows, repairs, summary = DR.analyse(base, cur)
        self.assertGreater(summary["sentences_replaced"], 0)
        DR.apply(base, cur, repairs, iter(range(100)).__next__)
        self.assertEqual(
            cur.paras[1].text,
            "This House believes that the government should fund public transport.")
        self.assertTrue(any("sentence tail" in r["reason"] for r in rows))


class SentenceAlignment(unittest.TestCase):
    """Positive, negative and ambiguous alignment cases for the sentence matcher."""

    def test_positive_clear_best_match_is_aligned(self):
        base = "Public transport investment improves access to jobs for residents."
        cur = "Public transport investment improves access to jobs for residents. Unrelated note about schools."
        bs, cs, matches, missing, ambiguous = DR._sentence_matches(base, cur)
        self.assertEqual(matches, {0: 0})
        self.assertEqual(missing, [])
        self.assertEqual(ambiguous, [])

    def test_negative_unrelated_sentence_is_missing_not_aligned(self):
        base = "Public transport investment improves access to jobs for residents."
        cur = "Quantum chromodynamics describes gluon interactions in hadron physics."
        bs, cs, matches, missing, ambiguous = DR._sentence_matches(base, cur)
        self.assertEqual(matches, {})
        self.assertEqual([bi for bi, _ in missing], [0])
        self.assertEqual(ambiguous, [])

    def test_ambiguous_near_tie_is_reported_not_aligned(self):
        # Two current sentences are equally close to the baseline sentence, so the match is ambiguous.
        base = "Public transport investment improves access to jobs."
        cur = ("Public transport investment improves access to jobs for residents. "
               "Public transport investment improves access to jobs for students.")
        bs, cs, matches, missing, ambiguous = DR._sentence_matches(base, cur)
        self.assertEqual(matches, {})
        self.assertEqual(missing, [])
        self.assertEqual([bi for bi, _ in ambiguous], [0])

    def test_ambiguous_sentence_is_not_restored_into_document(self):
        base_text = "Public transport investment improves access to jobs."
        cur_text = ("Public transport investment improves access to jobs for residents. "
                    "Public transport investment improves access to jobs for students.")
        original = _docx([base_text])
        humanised = _docx([cur_text])
        base, cur = E.Docx(original), E.Docx(humanised)
        before = cur.paras[1].text
        rows, repairs, summary = DR.analyse(base, cur)
        self.assertEqual(summary["sentences_inserted"], 0)
        self.assertEqual(summary["sentences_replaced"], 0)
        self.assertTrue(any(r["outcome"] == "unresolved" and "ambiguous" in r["reason"] for r in rows))
        DR.apply(base, cur, repairs, iter(range(100)).__next__)
        self.assertEqual(cur.paras[1].text, before)


if __name__ == "__main__":
    unittest.main()

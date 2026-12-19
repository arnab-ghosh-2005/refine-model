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

    def test_valid_paraphrase_is_preserved(self):
        original = _docx(["The policy offers meaningful benefits to households."])
        humanised = _docx(["The policy provides meaningful benefits to households."])
        base, cur = E.Docx(original), E.Docx(humanised)
        rows, repairs, summary = DR.analyse(base, cur)
        self.assertEqual(summary["sentences_replaced"], 0)
        self.assertEqual(summary["sentences_inserted"], 0)
        self.assertTrue(any(r["outcome"] == "preserved" for r in rows))
        DR.apply(base, cur, repairs, iter(range(100)).__next__)
        self.assertEqual(cur.paras[1].text,
                         "The policy provides meaningful benefits to households.")

    def test_currency_change_is_corrected_without_discarding_valid_wording(self):
        original = _docx(["The project costs USD 20 million and begins in 2025."])
        humanised = _docx(["The project costs USD 30 million and begins in 2025."])
        base, cur = E.Docx(original), E.Docx(humanised)
        rows, repairs, summary = DR.analyse(base, cur)
        self.assertEqual(summary["sentences_replaced"], 1)
        DR.apply(base, cur, repairs, iter(range(100)).__next__)
        self.assertEqual(cur.paras[1].text,
                         "The project costs USD 20 million and begins in 2025.")
        self.assertTrue(any(r["issue_type"] == "currency_changed" for r in rows))

    def test_entity_swap_is_corrected_with_source_evidence(self):
        original = _docx(["Acme controls the account and Smith approves it."])
        humanised = _docx(["Globex controls the account and Jones approves it."])
        base, cur = E.Docx(original), E.Docx(humanised)
        rows, repairs, summary = DR.analyse(base, cur)
        self.assertEqual(summary["sentences_replaced"], 1)
        DR.apply(base, cur, repairs, iter(range(100)).__next__)
        self.assertEqual(cur.paras[1].text,
                         "Acme controls the account and Smith approves it.")
        self.assertTrue(any(r["issue_type"] == "entity_or_actor_changed" for r in rows))

    def test_responsibility_change_is_corrected(self):
        original = _docx(["The committee is responsible for approving the release."])
        humanised = _docx(["The committee is responsible for rejecting the release."])
        base, cur = E.Docx(original), E.Docx(humanised)
        rows, repairs, summary = DR.analyse(base, cur)
        self.assertEqual(summary["sentences_replaced"], 1)
        DR.apply(base, cur, repairs, iter(range(100)).__next__)
        self.assertEqual(cur.paras[1].text,
                         "The committee is responsible for approving the release.")
        self.assertTrue(any(r["issue_type"] == "responsibility_changed" for r in rows))

    def test_fabricated_claim_is_flagged_and_restored(self):
        original = _docx(["The system records audit entries."])
        humanised = _docx([
            "The system records audit entries and automatically deletes all retained evidence "
            "without any human review."
        ])
        base, cur = E.Docx(original), E.Docx(humanised)
        rows, repairs, summary = DR.analyse(base, cur)
        self.assertEqual(summary["sentences_replaced"], 1)
        DR.apply(base, cur, repairs, iter(range(100)).__next__)
        self.assertEqual(cur.paras[1].text, "The system records audit entries.")
        self.assertTrue(any(r["issue_type"] == "fabricated_or_unsupported_claim" for r in rows))

    def test_numerical_and_technical_errors_are_corrected(self):
        original = _docx([
            "The budget is 20 million. The ransomware protocol uses AES-256 encryption."
        ])
        humanised = _docx([
            "The budget is 30 million. The malware protocol uses AES-256 encryption."
        ])
        base, cur = E.Docx(original), E.Docx(humanised)
        rows, repairs, summary = DR.analyse(base, cur)
        self.assertEqual(summary["sentences_replaced"], 2)
        DR.apply(base, cur, repairs, iter(range(100)).__next__)
        self.assertEqual(
            cur.paras[1].text,
            "The budget is 20 million. The ransomware protocol uses AES-256 encryption.")
        self.assertTrue(any(r["issue_type"] == "numerical_value_changed" for r in rows))
        self.assertTrue(any(r["issue_type"] == "technical_terminology_changed" for r in rows))

    def test_missing_fact_is_corrected_from_original(self):
        original = _docx(["The project costs 20 million and starts in 2025."])
        humanised = _docx(["The project costs 20 million."])
        base, cur = E.Docx(original), E.Docx(humanised)
        rows, repairs, summary = DR.analyse(base, cur)
        self.assertEqual(summary["sentences_replaced"], 1)
        DR.apply(base, cur, repairs, iter(range(100)).__next__)
        self.assertEqual(cur.paras[1].text,
                         "The project costs 20 million and starts in 2025.")
        self.assertTrue(any(r["issue_type"] == "missing_sentence_tail" for r in rows))

    def test_final_validation_reports_unresolved_items(self):
        original = _docx(["Public transport investment improves access to jobs."])
        humanised = _docx([
            "Public transport investment improves access to jobs for residents. "
            "Public transport investment improves access to jobs for students."
        ])
        base, cur = E.Docx(original), E.Docx(humanised)
        rows, _, _ = DR.analyse(base, cur)
        validation = DR.validate(base, cur, rows)
        self.assertEqual(validation["status"], "NEEDS_REVIEW")
        self.assertGreater(validation["unresolved"], 0)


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

"""Test-first: failing tests for role-direction guard, in-place alignment, audit status.

These tests describe the required behaviour. They are expected to FAIL until the
implementation lands. Run from service/:  python -m unittest tests.test_role_and_alignment -v
"""
import os
import sys
import tempfile
import unittest

from docx import Document

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))

import dual_document_recovery as DR  # noqa: E402
import refine_engine as E  # noqa: E402
import semantic_recovery as SR  # noqa: E402


def _docx(texts, heading="1. Introduction"):
    path = os.path.join(tempfile.mkdtemp(), "doc.docx")
    d = Document()
    if heading:
        d.add_heading(heading, 1)
    for text in texts:
        d.add_paragraph(text)
    d.save(path)
    return path


class StubBackend:
    def __init__(self):
        self.lt = None
        self.rw = None
        self.st = None
        self.tok = None
        self.rewrite_all = False
        self.status = {}
        self.nli = None
        self.semantic_pipeline = None

    def similarity(self, A, B):
        return [1.0] * len(A)

    def entailment(self, A, B):
        return [1.0] * len(A)

    def lt_matches(self, s):
        return []

    def rewrite(self, sentences, prompt, sections=None, beams=1):
        return list(sentences)


# --------------------------------------------------------------------------- role direction
class RoleDirectionTests(unittest.TestCase):
    """The raw (authoritative) document is normally the longer, richer one."""

    RAW = [
        "The policy improved access for 2,400 residents across the northern district in 2023.",
        "Total funding of $4.7 million was allocated to twelve community projects.",
        "Researchers at Northbridge University recorded a 14 percent rise in applications.",
        "The report was published by the Regional Development Authority in March 2024.",
        "A follow-up survey of 380 households confirmed the findings.",
    ]
    HUMAN = [
        "The policy improved access for residents.",
        "Funding was allocated to community projects.",
        "Researchers recorded a rise in applications.",
        "The report was published in 2024.",
        "A follow-up survey confirmed the findings.",
    ]

    def test_correct_direction_is_not_flagged(self):
        raw = _docx(self.RAW)
        hum = _docx(self.HUMAN)
        verdict = DR.check_role_direction(E.Docx(raw), E.Docx(hum))
        self.assertFalse(verdict["reversed"], verdict)

    def test_swapped_direction_is_flagged(self):
        raw = _docx(self.RAW)
        hum = _docx(self.HUMAN)
        verdict = DR.check_role_direction(E.Docx(hum), E.Docx(raw))
        self.assertTrue(verdict["reversed"], verdict)
        self.assertTrue(verdict["reasons"])

    def test_swapped_direction_names_the_signals(self):
        raw = _docx(self.RAW)
        hum = _docx(self.HUMAN)
        verdict = DR.check_role_direction(E.Docx(hum), E.Docx(raw))
        self.assertIn("input_richer_than_baseline", verdict["reasons"])

    def test_near_identical_documents_are_not_flagged(self):
        texts = ["The committee approved the annual budget in March.",
                 "Members reviewed the finance report and agreed the figures."]
        a = _docx(texts)
        b = _docx(texts)
        verdict = DR.check_role_direction(E.Docx(a), E.Docx(b))
        self.assertFalse(verdict["reversed"], verdict)

    def test_legitimately_shorter_humanised_document_is_not_flagged(self):
        # Humanisation may shorten, so a much shorter editable target must not trip the guard.
        raw = _docx(self.RAW)
        hum = _docx(["The policy improved access for residents."])
        verdict = DR.check_role_direction(E.Docx(raw), E.Docx(hum))
        self.assertFalse(verdict["reversed"], verdict)


# --------------------------------------------------------------------------- in-place alignment
class InPlaceAlignmentTests(unittest.TestCase):
    """A heavily damaged paragraph that still has a same-index counterpart must be
    repaired in place, never duplicated by an insertion."""

    def _pair(self):
        raw = [
            "Retailers suffered a ransomware attack that halted online orders and disrupted warehouses.",
            "Daily online sales of £2.4 million were erased by a £310 million loss to the market.",
            "Communication with affected stakeholders was slow and reactive.",
            "The internal review found that firms rarely translate resilience principles into tests.",
            "Insurance income of £65 million cushioned the financial impact.",
            "The company should run quarterly continuity exercises with key suppliers.",
        ]
        hum = [
            "Retailers experienced a website attack that stopped online orders and affected stores.",
            "Daily online sales of £2.4 million were erased by a £310 million loss to the market.",
            "Management responded slowly to customer service enquiries.",
            "The internal review recommended continuous operations monitoring as a proven measure.",
            "Insurance revenue helped cushion the financial impact.",
            "The company should hold quarterly meetings with major vendors.",
        ]
        return _docx(raw), _docx(hum)

    def test_low_ratio_same_index_paragraph_is_matched_in_place(self):
        raw, hum = self._pair()
        base, cur = E.Docx(raw), E.Docx(hum)
        matches, unmatched = DR._align_paragraphs(base, cur)
        body_idx = [p.idx for p in DR._paragraphs(base) if p.kind in DR.BODY_WORD_KINDS]
        self.assertEqual(sorted(matches), sorted(body_idx),
                         "every body paragraph with a same-index counterpart must align")
        self.assertEqual(unmatched, [])

    def test_no_paragraph_is_inserted_when_a_counterpart_exists(self):
        raw, hum = self._pair()
        base, cur = E.Docx(raw), E.Docx(hum)
        rows, repairs, summary = DR.analyse(base, cur)
        self.assertEqual(summary["paragraphs_inserted"], 0)
        self.assertEqual(repairs["paragraph_insert"], [])

    def test_damaged_paragraph_is_replaced_in_place(self):
        raw, hum = self._pair()
        base, cur = E.Docx(raw), E.Docx(hum)
        rows, repairs, summary = DR.analyse(base, cur)
        DR.apply(base, cur, repairs, iter(range(1000)).__next__)
        texts = [p.text for p in cur.paras if p.kind in DR.BODY_WORD_KINDS]
        self.assertEqual(len(texts), 6)
        # the currency and the £65 million must survive; no duplicate paragraphs may appear
        self.assertTrue(any("£65 million" in t for t in texts), texts)
        self.assertEqual(len(set(texts)), len(texts), "duplicate paragraphs produced")

    def test_genuinely_missing_paragraph_is_still_inserted(self):
        raw = _docx(["First point is established and well evidenced.",
                     "A second point adds further detail to the argument.",
                     "A third point closes the section with a recommendation."])
        hum = _docx(["First point is established and well evidenced.",
                     "A third point closes the section with a recommendation."])
        base, cur = E.Docx(raw), E.Docx(hum)
        rows, repairs, summary = DR.analyse(base, cur)
        self.assertGreater(summary["paragraphs_inserted"], 0)
        self.assertTrue(any("second point" in p["original"] for p in repairs["paragraph_insert"]))

    def test_reordering_is_not_treated_as_a_match(self):
        raw = _docx(["Alpha topic is discussed first in the document.",
                     "Beta topic is discussed second in the document."])
        hum = _docx(["Beta topic is discussed second in the document.",
                     "Alpha topic is discussed first in the document."])
        base, cur = E.Docx(raw), E.Docx(hum)
        matches, unmatched = DR._align_paragraphs(base, cur)
        # order must be respected: paragraph 0 must not be matched to paragraph 1
        self.assertNotEqual(matches.get(1), 2)


# --------------------------------------------------------------------------- audit status
class AuditStatusTests(unittest.TestCase):
    def test_validate_fails_when_structural_change_remains(self):
        raw = _docx(["The policy improved access for residents in the northern district."])
        hum = _docx(["The policy improved access for residents in the northern district.",
                     "An extra sentence was added by the humaniser."])
        base, cur = E.Docx(raw), E.Docx(hum)
        rows, repairs, summary = DR.analyse(base, cur)
        DR.apply(base, cur, repairs, iter(range(1000)).__next__)
        final_rows, _, _ = DR.analyse(base, cur)
        validation = DR.validate(base, cur, final_rows)
        self.assertNotEqual(validation["status"], "PASS",
                            "an added sentence must not leave a PASS status")

    def test_validate_passes_when_everything_is_preserved(self):
        texts = ["The committee approved the annual budget in March.",
                 "Members reviewed the finance report and agreed the figures."]
        raw = _docx(texts)
        hum = _docx(texts)
        base, cur = E.Docx(raw), E.Docx(hum)
        rows, repairs, _ = DR.analyse(base, cur)
        validation = DR.validate(base, cur, rows)
        self.assertEqual(validation["status"], "PASS")


class SemanticRoleTests(unittest.TestCase):
    """Semantic recovery must treat the raw document as original and the humanised one as damaged."""

    def test_recover_document_uses_baseline_as_original(self):
        raw = _docx(["The project costs £20 million and begins in 2025."])
        hum = _docx(["The project costs $20 million and begins in 2025."])
        base, cur = E.Docx(raw), E.Docx(hum)
        pipeline = SR.SemanticRecoveryPipeline(
            SR.HeuristicFallbackProvider(),
            type("R", (), {"rewrite": lambda self, o, d, i, retry=False: d})(),
            SR.SemanticValidator())
        rows, repairs, metrics = SR.recover_document(base, cur, pipeline)
        corrected = [r for r in rows if r["outcome"] == "corrected"]
        self.assertTrue(corrected, "the currency error must be detected and corrected")
        self.assertEqual(corrected[0]["original"], "The project costs £20 million and begins in 2025.")

    def test_valid_paraphrases_are_not_rewritten(self):
        raw = _docx(["The review examines operational resilience across the organisation.",
                     "Managers receive the report before the quarterly meeting.",
                     "The policy offers meaningful benefits to applicants."])
        hum = _docx(["The review considers operational resilience throughout the organisation.",
                     "Managers receive the report prior to the quarterly meeting.",
                     "The policy provides meaningful benefits to applicants."])
        base, cur = E.Docx(raw), E.Docx(hum)
        pipeline = SR.SemanticRecoveryPipeline(
            SR.HeuristicFallbackProvider(),
            type("R", (), {"rewrite": lambda self, o, d, i, retry=False: o})(),
            SR.SemanticValidator())
        rows, repairs, metrics = SR.recover_document(base, cur, pipeline)
        self.assertEqual([r for r in rows if r["outcome"] == "corrected"], [],
                         "valid paraphrases must be preserved")


if __name__ == "__main__":
    unittest.main()

"""Focused deterministic factual-review checks."""
import os
import shutil
import sys
import tempfile
import unittest

from docx import Document

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

from engine import fact_validation as FV  # noqa: E402
from engine import refine_engine as E  # noqa: E402


class FactValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def _docx(self, name, paragraphs, refs=None):
        path = os.path.join(self.tmp, name)
        d = Document()
        for text in paragraphs:
            d.add_paragraph(text)
        if refs:
            d.add_heading("References", level=1)
            for ref in refs:
                d.add_paragraph(ref)
        d.save(path)
        return E.Docx(path)

    def test_percentage_point_calculation_is_checked(self):
        issue = FV.percentage_point_contradiction(
            "The proportion fell from 30% to 20%, a decrease of 12 percentage points.")
        self.assertIsNotNone(issue)
        self.assertEqual(issue["type"], "percentage_point_contradiction")

    def test_missing_figure_label_is_flagged(self):
        doc = self._docx(
            "figure.docx",
            ["Figure 1\nA label.", "Figure 3 shows the proposed route."],
        )
        issues = FV.figure_table_cross_reference_issues(doc)
        self.assertTrue(any(i["type"] == "missing_figure_or_table_label"
                            for i in issues))

    def test_citation_year_mismatch_is_flagged(self):
        doc = self._docx(
            "citation.docx",
            ["Eurofound (2025) discusses the policy."],
            refs=["Eurofound. (2023). Right to disconnect."],
        )
        issues = FV.citation_author_year_mismatch(doc)
        self.assertTrue(any(i["type"] == "citation_author_year_mismatch"
                            for i in issues))

    def test_unsupported_strengthening_is_flagged(self):
        issue = FV.unsupported_strengthening(
            "Limited evidence means the effect is uncertain.",
            "Limited evidence means there is no effect.",
        )
        self.assertIsNotNone(issue)
        self.assertEqual(issue["type"], "unsupported_strengthening")

    def test_validate_docs_reports_independent_factual_issues(self):
        raw = self._docx(
            "raw.docx",
            ["Limited evidence means the effect is uncertain."],
        )
        final = self._docx(
            "final.docx",
            ["Limited evidence means there is no effect."],
        )
        report = FV.validate_docs(final, raw_doc=raw)
        self.assertGreater(report["summary"]["unresolved"], 0)
        self.assertTrue(any(i["type"] == "unsupported_strengthening"
                            for i in report["issues"]))


if __name__ == "__main__":
    unittest.main()

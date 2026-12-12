"""Task 8: outcome categories, final statuses, retry flags and model-neutral wording in the Excel and JSON reports.
Positive and negative cases through the real pipeline. Run from service/."""
import os, sys, json, unittest, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))
import refine_engine as E  # noqa: E402
from openpyxl import load_workbook  # noqa: E402
from test_opener_writeback import run  # noqa: E402
from docx import Document  # noqa: E402

LT = "The team reviewed 500 samples, which was enough for the study, and reviwed later."


class Edit_(object):
    def __init__(self, kind, status, label="", reason="", before="a", after="b"):
        self.id, self.section, self.para, self.kind, self.label = "X", "S", 1, kind, label
        self.status, self.reason, self.sentence_before, self.sentence_after = status, reason, before, after


class Categories(unittest.TestCase):
    def test_outcomes_and_categories(self):
        rows = E.correction_outcomes([
            Edit_("Grammar / spelling (LanguageTool)", "Applied"),
            Edit_("Grammar / spelling (LanguageTool)", "Applied", label="x (retry 2)"),
            Edit_("Academic tone / clarity (model)", "Rolled back"),
            Edit_("Sentence opener (unresolved)", "Rejected"),
            Edit_("Short sentence (merged)", "Unchanged"),
        ])
        self.assertEqual([r["outcome"] for r in rows],
                         ["Applied", "Retry-recovered", "Rolled back", "Unresolved", "Unchanged"])
        self.assertEqual(rows[2]["category"], "Academic wording")
        self.assertEqual(rows[0]["category"], "Grammar and spelling")

    def test_summary_counts(self):
        rows = E.correction_outcomes([Edit_("Grammar / spelling (LanguageTool)", "Applied"),
                                      Edit_("Grammar / spelling (LanguageTool)", "Rolled back")])
        s = E.outcome_summary(rows)
        self.assertEqual(s["by_outcome"], {"Applied": 1, "Rolled back": 1})

    def test_no_model_names_in_categories(self):
        cats = {E.correction_outcomes([Edit_(k, "Applied")])[0]["category"]
                for k in ("Academic tone / clarity (model)", "Grammar / spelling (LanguageTool)",
                          "Sentence opener (context)", "Short sentence (merged)", "Humanization", "Other")}
        for c in cats:
            for bad in ("flan", "t5", "MiniLM", "deberta", "LanguageTool", "Gemini", "GPT", "LLM"):
                self.assertNotIn(bad.lower(), c.lower())


class ThroughPipeline(unittest.TestCase):
    def test_outcome_sheet_and_json_written(self):
        r, texts = run([("h", "1. Introduction"), ("p", "The effect was large (Smith, 2020).")])
        wb = load_workbook(r["report"])
        self.assertIn("Outcomes", wb.sheetnames)
        self.assertIn("Audit", wb.sheetnames)  # AI-use disclosure sheet kept
        with open(r["audit"], encoding="utf-8") as f:
            data = json.load(f)
        self.assertIn("outcome_summary", data)
        self.assertIn("outcomes", data)

    def test_ai_disclosure_kept_in_audit_sheet(self):
        r, _ = run([("h", "1. Introduction"), ("p", "The effect was large (Smith, 2020).")])
        wb = load_workbook(r["report"])
        values = " ".join(str(c.value) for row in wb["Audit"].iter_rows() for c in row if c.value)
        self.assertIn("AI", values)


if __name__ == "__main__":
    unittest.main()

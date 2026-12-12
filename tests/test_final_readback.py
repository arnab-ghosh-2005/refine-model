"""Task 7: final read-back of the saved DOCX, against each sentence's final text. Positive: a corrected sentence is found.
Negative: a corrected sentence absent from the file fails. Run from service/."""
import os, sys, unittest, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))
import refine_engine as E  # noqa: E402
from docx import Document  # noqa: E402
from test_opener_writeback import run  # noqa: E402


class _Edit:
    def __init__(self, status):
        self.status = status


class _Job:
    def __init__(self, final, status="Applied", deleted=False):
        self.final, self.deleted = final, deleted
        self.edits = [_Edit(status)]


class ReadBack(unittest.TestCase):
    def _docx(self, text):
        p = os.path.join(tempfile.mkdtemp(), "o.docx")
        d = Document()
        d.add_paragraph(text)
        d.save(p)
        return p

    def test_positive_corrected_sentence_found(self):
        p = self._docx("However, the design is sound.")
        res = E.final_readback_check(p, [_Job("However, the design is sound.")])
        self.assertTrue(res["passed"], res["detail"])
        self.assertIn("1 of 1", res["detail"])

    def test_negative_corrected_sentence_missing_fails(self):
        p = self._docx("The design is sound.")
        res = E.final_readback_check(p, [_Job("However, the design is sound.")])
        self.assertFalse(res["passed"])

    def test_rolled_back_not_required(self):
        p = self._docx("The design is sound.")
        res = E.final_readback_check(p, [_Job("However, the design is sound.", status="Rolled back")])
        self.assertTrue(res["passed"])

    def test_deleted_by_trim_not_required(self):
        p = self._docx("The design is sound.")
        res = E.final_readback_check(p, [_Job("However, the design is sound.", deleted=True)])
        self.assertTrue(res["passed"])

    def test_pipeline_applied_opener_is_read_back(self):
        r, texts = run([("h", "1. Introduction"), ("p", "Having said that, the design is sound.")])
        chk = [x for x in r["integrity"] if "read-back" in x["check"]][0]
        self.assertTrue(chk["passed"], chk["detail"])
        self.assertIn("1 of 1", chk["detail"])


if __name__ == "__main__":
    unittest.main()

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
    def __init__(self, status, after="", para=None, sent=None, before="", id=1,
                 label=""):
        self.status, self.after = status, after
        self.para, self.sent = para, sent
        self.before, self.id, self.label = before, id, label


class _Job:
    def __init__(self, final, status="Applied", deleted=False, pi=0, si=0):
        self.final, self.deleted = final, deleted
        self.pi, self.si = pi, si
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

    def test_later_recovery_edit_supersedes_stale_applied_sentence(self):
        p = self._docx("The combined use of these methods supports evidence-based decisions.")
        stale = _Job("These methods support evidence-based decisions.", pi=3, si=0)
        recovery = _Edit(
            "Applied",
            "The combined use of these methods supports evidence-based decisions.",
            para=3,
            sent=0,
        )
        res = E.final_readback_check(p, [stale], [recovery])
        self.assertTrue(res["passed"], res["detail"])
        self.assertIn("1 of 1", res["detail"])

    def test_latest_recovery_edit_supersedes_stale_recovery_edit(self):
        p = self._docx("The combined use of these methods supports evidence-based decisions.")
        stale = _Edit(
            "Applied",
            "Digital permits replace immigration papers such as Example Authority records "
            "(2026c) (Example Authority, 2026c).",
            para=26,
            sent=0,
        )
        latest = _Edit(
            "Applied",
            "The combined use of these methods supports evidence-based decisions.",
            para=26,
            sent=0,
        )
        res = E.final_readback_check(p, [], [stale, latest])
        self.assertTrue(res["passed"], res["detail"])
        self.assertIn("1 of 1", res["detail"])

    def test_final_applied_edits_keep_latest_present_sentence(self):
        p = self._docx("The combined use of these methods supports evidence-based decisions.")
        stale = _Edit(
            "Applied",
            "These methods support evidence-based decisions.",
            para=3,
            sent=0,
            id=1,
        )
        latest = _Edit(
            "Applied",
            "The combined use of these methods supports evidence-based decisions.",
            para=3,
            sent=0,
            id=2,
        )
        edits = E._final_applied_edits(p, [stale, latest])
        self.assertEqual(len(edits), 1)
        self.assertEqual(edits[0].id, 2)

    def test_removal_edit_is_retained_when_source_sentence_is_absent(self):
        p = self._docx("The policy improves access.")
        removal = _Edit(
            "Applied",
            "",
            para=1,
            sent=1,
            before="There are, however, limitations.",
            id=3,
            label="Semantic correction",
        )
        edits = E._final_applied_edits(p, [removal])
        self.assertEqual(edits, [removal])

    def test_removal_edit_is_read_back_as_absent(self):
        p = self._docx("The policy improves access.")
        removal = _Edit(
            "Applied",
            "",
            para=1,
            sent=1,
            before="There are, however, limitations.",
            id=3,
            label="Semantic correction",
        )
        res = E.final_readback_check(p, [], [removal])
        self.assertTrue(res["passed"], res["detail"])
        self.assertIn("1 of 1", res["detail"])


if __name__ == "__main__":
    unittest.main()

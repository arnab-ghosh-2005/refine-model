"""Task 4 (opener retries): the attempt ladder records every attempt; a third attempt applies when the first two fail
the gate; if all fail, the original is kept and the issue is marked unresolved. Run from service/."""
import os, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))
import opener_correction as O  # noqa: E402
import refine_engine as E  # noqa: E402


class LadderAttempts(unittest.TestCase):
    def test_participial_opener_has_ordered_attempts(self):
        ladder = O._attempt_ladder("Using the survey data, the authors found a clear trend.", [])
        self.assertEqual(ladder, [])  # no rule for this opener: nothing forced
        ladder = O._attempt_ladder("Looking at the sample, the sample design is sound.", [])
        self.assertEqual([a["attempt"] for a in ladder], [1])

    def test_conversational_opener_gets_attempt_one(self):
        ladder = O._attempt_ladder("Having said that, the design is sound.", [])
        self.assertEqual(ladder[0]["attempt"], 1)
        self.assertEqual(ladder[0]["candidate"], "However, the design is sound.")


class LadderAllFail(unittest.TestCase):
    """Strengthened: a forced ladder where every attempt fails the real gate, run through refine_file.
    Each attempt is recorded as rolled back, the original sentence stays in the DOCX, and an unresolved
    record is written."""

    S = "Having said that, the design used 500 samples from the ConnectTel archive."

    def test_all_attempts_fail_original_kept_and_unresolved(self):
        from unittest import mock
        from test_opener_writeback import run
        bad = [{"attempt": 1, "candidate": "However, the design used samples.", "reason": "a"},
               {"attempt": 2, "candidate": "The design used samples.", "reason": "b"}]
        with mock.patch.object(O, "_attempt_ladder", return_value=bad):
            r, texts = run([("h", "1. Introduction"), ("p", self.S)])
        self.assertIn(self.S, texts)
        kinds = [(e.kind, e.status) for e in r["edits"]]
        self.assertIn(("Sentence opener (retry 1)", "Rolled back"), kinds)
        self.assertIn(("Sentence opener (retry 2)", "Rolled back"), kinds)
        self.assertIn(("Sentence opener (unresolved)", "Rejected"), kinds)
        self.assertFalse([e for e in r["edits"] if e.status == "Applied" and e.kind.startswith("Sentence opener")])

    def test_third_attempt_applies_when_first_two_fail(self):
        from unittest import mock
        from test_opener_writeback import run
        ladder = [{"attempt": 1, "candidate": "However, the design used samples.", "reason": "a"},
                  {"attempt": 2, "candidate": "The design used samples.", "reason": "b"},
                  {"attempt": 3, "candidate": "However, the design used 500 samples from the ConnectTel archive.",
                   "reason": "c"}]
        with mock.patch.object(O, "_attempt_ladder", return_value=ladder):
            r, texts = run([("h", "1. Introduction"), ("p", self.S)])
        self.assertIn("However, the design used 500 samples from the ConnectTel archive.", texts)
        applied = [e for e in r["edits"] if e.status == "Applied" and e.kind == "Sentence opener (retry 3)"]
        self.assertEqual(len(applied), 1)


if __name__ == "__main__":
    unittest.main()

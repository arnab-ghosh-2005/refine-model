import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from engine import refine_engine as E  # noqa: E402


class TenseGuardTests(unittest.TestCase):
    def test_present_to_past_blocked(self):
        ok, reason = E.cheap_gate("FY2024 profit before tax falls by $2,500.",
                                  "FY2024 profit before tax fell by $2,500.")
        self.assertFalse(ok)
        self.assertEqual(reason, "tense or modality changed")

    def test_modal_change_blocked(self):
        ok, _ = E.cheap_gate("The change may affect results.", "The change will affect results.")
        self.assertFalse(ok)

    def test_same_tense_grammar_fix_allowed(self):
        # Subject-verb agreement fix keeps tense: "has" -> "have" changes number, not tense.
        ok, reason = E.cheap_gate("The results has improved.", "The results have improved.")
        self.assertTrue(ok, reason)

    def test_unrelated_wording_unaffected(self):
        ok, reason = E.cheap_gate("The team collected feedback from students.",
                                  "The team gathered feedback from students.")
        self.assertTrue(ok, reason)


class DocumentNoteTests(unittest.TestCase):
    def test_word_count_note_is_locked(self):
        self.assertIsNotNone(E.DOC_NOTE_RX.search(
            "Assumptions. The plant uplift is added. (Part A text: about 400 words, excluding tables)."))

    def test_ordinary_parenthetical_is_not_locked(self):
        self.assertIsNone(E.DOC_NOTE_RX.search("The fee was paid (including tax) in June."))


if __name__ == "__main__":
    unittest.main()

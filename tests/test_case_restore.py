"""Case-only term changes by the rewrite are restored; real content changes still fail the gate. Offline."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))

import refine_engine as E  # noqa: E402

ORIG = ("As such, applying the 4 Ps would indicate how bp should adapt its offer to the different needs of "
        "each customer.")


class CaseRestore(unittest.TestCase):
    def test_bp_to_BP_is_restored_and_passes_gate(self):
        cand = ORIG.replace("bp", "BP")
        fixed = E.restore_case_of_words(ORIG, cand)
        self.assertEqual(fixed, ORIG)
        self.assertTrue(E.cheap_gate(ORIG, fixed, ())[0])

    def test_real_number_change_still_fails_gate(self):
        cand = ORIG.replace("4 Ps", "5 Ps")
        fixed = E.restore_case_of_words(ORIG, cand)
        ok, why = E.cheap_gate(ORIG, fixed, ())
        self.assertFalse(ok)
        self.assertIn("protected item", why)

    def test_real_word_change_is_not_restored(self):
        cand = ORIG.replace("adapt", "change")
        self.assertEqual(E.restore_case_of_words(ORIG, cand), cand)


if __name__ == "__main__":
    unittest.main()

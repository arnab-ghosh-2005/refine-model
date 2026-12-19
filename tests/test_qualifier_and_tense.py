import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
import refine_engine as E
import tense_check as T


class QualifierAlsoTests(unittest.TestCase):
    def test_deleting_also_is_rejected(self):
        o = "The final dividend was also proposed in 2025 (Wesfarmers Limited, 2025, p. 151)."
        c = "Wesfarmers Limited proposed the final dividend in 2025 (Wesfarmers Limited, 2025, p. 151)."
        ok, why = E.cheap_gate(o, c, ())
        self.assertFalse(ok)
        self.assertIn("qualifier", why)

    def test_keeping_also_passes(self):
        o = "The final dividend was also proposed in 2025."
        c = "The final dividend was also proposed in 2025 by the board."
        self.assertTrue(E.cheap_gate(o, c, ())[0])

    def test_agreement_fix_still_passes(self):
        self.assertTrue(E.cheap_gate("The data was collected in 2020.", "The data were collected in 2020.", ())[0])


class TenseFlagTests(unittest.TestCase):
    def test_switch_is_flagged(self):
        self.assertEqual(T.tense_conflicts("The samples were collected in 2024 and we analyse them now."),
                         [("collected", "analyse")])

    def test_consistent_past_not_flagged(self):
        self.assertEqual(T.tense_conflicts("The samples were collected in 2024 and analysed in 2025."), [])

    def test_consistent_present_not_flagged(self):
        self.assertEqual(T.tense_conflicts("We collect the samples and we analyse them."), [])

    def test_single_clause_not_flagged(self):
        self.assertEqual(T.tense_conflicts("The samples were collected."), [])

    def test_flag_does_not_change_text(self):
        # tense_conflicts is a pure detector: it returns pairs and never returns replacement text.
        out = T.tense_conflicts("The samples were collected in 2024 and we analyse them now.")
        self.assertTrue(all(isinstance(x, tuple) and len(x) == 2 for x in out))


if __name__ == "__main__":
    unittest.main()

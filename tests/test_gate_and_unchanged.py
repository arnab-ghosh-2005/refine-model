import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
import refine_engine as E


class MidSentenceCapitals(unittest.TestCase):
    def test_inserted_mid_sentence_capital_rejected(self):
        o = ("Evidence provided does not quantify these risks for bp. "
             "Consequently, it is not possible to assign reasonable probabilities.")
        c = ("Evidence provided does not quantify these risks for bp and Consequently, "
             "it is not possible to assign reasonable probabilities.")
        ok, why = E.cheap_gate(o, c, ())
        self.assertFalse(ok)
        self.assertIn("capital", why)

    def test_ordinary_edit_still_passes(self):
        self.assertTrue(E.cheap_gate("It worked.", "It worked well.", ())[0])


if __name__ == "__main__":
    unittest.main()

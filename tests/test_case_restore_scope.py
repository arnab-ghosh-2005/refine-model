import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
import refine_engine as E


class CaseRestoreScope(unittest.TestCase):
    def test_sentence_start_capital_kept(self):
        self.assertEqual(E.restore_case_of_words("the team reviewed it.", "The team reviewed it."),
                         "The team reviewed it.")

    def test_original_spelling_restored_for_term(self):
        self.assertEqual(
            E.restore_case_of_words("applying the 4 Ps would show how bp should adapt.",
                                    "applying the 4 Ps would show how BP should adapt."),
            "applying the 4 Ps would show how bp should adapt.")

    def test_other_occurrence_not_confused(self):
        out = E.restore_case_of_words("The model was tested. the team reviewed it.",
                                      "The model was tested. The team reviewed it.")
        self.assertEqual(out, "The model was tested. The team reviewed it.")


if __name__ == "__main__":
    unittest.main()

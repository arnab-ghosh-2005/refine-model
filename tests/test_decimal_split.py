import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
import refine_engine as E


def parts(t):
    return [t[s:e] for s, e in E.split_sentences(t)]


class DecimalSplit(unittest.TestCase):
    def test_decimal_kept(self):
        self.assertEqual(parts("Gains were 2.5 percent. Next step."),
                         ["Gains were 2.5 percent.", "Next step."])

    def test_decimal_with_text_after(self):
        self.assertEqual(parts("The value was 3.14 and rose. Then it fell."),
                         ["The value was 3.14 and rose.", "Then it fell."])

    def test_percent_decimal(self):
        self.assertEqual(parts("Sales grew 12.4% in 2024. The trend held."),
                         ["Sales grew 12.4% in 2024.", "The trend held."])

    def test_spaced_decimal_kept_together(self):
        self.assertEqual(parts("Gains were 2. 5 percent."), ["Gains were 2. 5 percent."])

    def test_real_sentence_boundary_still_split(self):
        self.assertEqual(parts("Results were clear. The model held."),
                         ["Results were clear.", "The model held."])


if __name__ == "__main__":
    unittest.main()

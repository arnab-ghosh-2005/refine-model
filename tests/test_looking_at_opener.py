import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
import opener_correction as O


class LookingAt(unittest.TestCase):
    def test_redundant_object_opener_removed(self):
        out = O._mandatory_openers("Looking at the sample, the sample design is sound.")
        self.assertEqual(out[0]["candidate"], "The sample design is sound.")

    def test_non_redundant_opener_kept(self):
        self.assertEqual(O._mandatory_openers("Looking at the data, the trend is clear."), [])


if __name__ == "__main__":
    unittest.main()

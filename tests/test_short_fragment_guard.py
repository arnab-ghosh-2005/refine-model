import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
import short_sentence as S


class ReferenceListGuard(unittest.TestCase):
    def test_author_list_with_initials_not_a_continuation(self):
        self.assertFalse(S.is_continuation("and Madichie, N.O."))

    def test_real_lowercase_continuation_still_detected(self):
        self.assertTrue(S.is_continuation("and validated on a held-out set."))


if __name__ == "__main__":
    unittest.main()

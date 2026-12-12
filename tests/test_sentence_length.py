"""Task 4: sentence-length review. Long sentences are flagged for readability and never auto-split."""
import os, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))
import refine_engine as E  # noqa: E402
from test_opener_writeback import run  # noqa: E402

LONG = ("While a large body of work explores the concept of strategic alignment across many sectors and "
        "several decades, the studies included in this report focus on the alignment of organisational "
        "structure with stakeholder expectations in a small number of case settings and sample populations across several national contexts.")


class SentenceLength(unittest.TestCase):
    def test_split_detects_long_sentence(self):
        self.assertGreater(len(LONG.split()), 45)
        self.assertEqual(len(E.split_sentences(LONG)), 1)

    def test_long_sentence_not_auto_split_in_docx(self):
        _, texts = run([("h", "1. Introduction"), ("p", LONG)])
        self.assertIn(LONG, texts)


if __name__ == "__main__":
    unittest.main()

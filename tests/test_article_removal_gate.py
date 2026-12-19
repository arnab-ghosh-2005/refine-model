"""Article removal must be rejected by the gate (PCV885 regression: "a $4 million impairment" lost its "a").

Offline, synthetic sentences only. Run from service/:  python -m unittest tests.test_article_removal_gate -v"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))

import refine_engine as E  # noqa: E402

ORIG = ("Additions of $112 million were outweighed by $125 million of amortisation, a $4 million impairment "
        "and a $117 million reduction.")


class ArticleRemovalGate(unittest.TestCase):
    def test_removing_indefinite_article_before_noun_is_rejected(self):
        bad = ORIG.replace("a $4 million impairment", "$4 million impairment")
        ok, reason = E.cheap_gate(ORIG, bad)
        self.assertFalse(ok)
        self.assertIn("article removed", reason)

    def test_removing_definite_article_is_rejected(self):
        ok, reason = E.cheap_gate("The results were clear.", "Results were clear.")
        self.assertFalse(ok)
        self.assertIn("article removed", reason)

    def test_a_an_swap_is_not_an_article_removal(self):
        ok, _ = E.cheap_gate("It was a apple.", "It was an apple.")
        self.assertTrue(ok)

    def test_adding_an_article_is_allowed(self):
        ok, _ = E.cheap_gate("Results were clear.", "The results were clear.")
        self.assertTrue(ok)

    def test_unchanged_sentence_passes(self):
        ok, _ = E.cheap_gate(ORIG, ORIG)
        self.assertTrue(ok)


if __name__ == "__main__":
    unittest.main()

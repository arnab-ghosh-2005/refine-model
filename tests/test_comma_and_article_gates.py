"""Regression tests: unnecessary serial-comma edits are rejected; genuine comma and article corrections pass."""
import unittest

from engine import refine_engine as E


class SerialCommaGate(unittest.TestCase):
    ORIG = ("The group figure includes inventories of $6,038 million, property, plant and equipment of "
            "$5,580 million and right-of-use assets of $5,460 million.")

    def test_serial_comma_only_is_rejected(self):
        cand = self.ORIG.replace("$5,580 million and", "$5,580 million, and")
        ok, reason = E.cheap_gate(self.ORIG, cand)
        self.assertFalse(ok)
        self.assertIn("serial comma", reason)

    def test_real_comma_correction_is_not_blocked(self):
        orig = "The sample was small, however the effect was clear."
        cand = "The sample was small; however, the effect was clear."
        ok, reason = E.cheap_gate(orig, cand)
        self.assertNotIn("serial comma", reason)

    def test_however_comma_insertion_not_treated_as_serial(self):
        orig = "There are however several limitations."
        cand = "There are, however, several limitations."
        ok, reason = E.cheap_gate(orig, cand)
        self.assertNotIn("serial comma", reason)

    def test_helper_detects_only_serial_comma(self):
        self.assertTrue(E._only_serial_comma_added("a, b and c.", "a, b, and c."))
        self.assertFalse(E._only_serial_comma_added("a, b and c.", "a, b and c."))
        self.assertFalse(E._only_serial_comma_added("a b and c.", "a, b and c."))


class ArticleGateStillAllowsCorrections(unittest.TestCase):
    def test_a_an_swap_allowed(self):
        self.assertNotIn("article removed", E.cheap_gate("It is a error.", "It is an error.")[1])

    def test_article_addition_allowed(self):
        self.assertNotIn("article removed", E.cheap_gate("Results were clear.", "The results were clear.")[1])


if __name__ == "__main__":
    unittest.main()

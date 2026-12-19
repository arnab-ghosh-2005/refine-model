"""Capital-letter gate: a narrow exception for a proper name already in the original sentence; all other
mid-sentence capitals stay blocked."""
import unittest

from engine import refine_engine as E


class CapitalGateNarrowException(unittest.TestCase):
    ORIG = ("A $454 million special dividend and a $1,249 million capital return were also proposed "
            "(Wesfarmers Limited, 2025, p. 151).")

    def test_company_from_own_citation_may_start_sentence(self):
        cand = ("Wesfarmers Limited also proposed a $454 million special dividend and a $1,249 million capital return "
                "(Wesfarmers Limited, 2025, p. 151).")
        ok, reason = E.cheap_gate(self.ORIG, cand)
        self.assertTrue(ok, reason)

    def test_same_rewrite_that_drops_also_is_rejected(self):
        cand = ("Wesfarmers Limited proposed a $454 million special dividend and a $1,249 million capital return "
                "(Wesfarmers Limited, 2025, p. 151).")
        ok, reason = E.cheap_gate(self.ORIG, cand)
        self.assertFalse(ok)
        self.assertIn("qualifier", reason)

    def test_unseen_name_inserted_mid_sentence_still_rejected(self):
        ok, _ = E.cheap_gate("The board approved the plan.", "The board approved the Plan with Zenith.")
        self.assertFalse(ok)

    def test_plain_new_mid_sentence_capital_still_rejected(self):
        ok, _ = E.cheap_gate("The board approved the plan.", "The board approved the Plan.")
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()

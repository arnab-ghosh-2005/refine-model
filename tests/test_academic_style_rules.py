"""Regression tests for the deterministic academic-style rules (rule_academic_style)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "engine"))
import refine_engine as E  # noqa: E402

CFG = E.Config(intensity="medium")


def fix(s):
    """Apply the rule's matches right-to-left and return the rewritten sentence."""
    out = s
    for st, en, rep, _ in sorted(E.rule_academic_style(s, CFG, {}), key=lambda m: m[0], reverse=True):
        out = out[:st] + rep + out[en:]
    return out


class WordinessAndCompounds(unittest.TestCase):
    def test_outside_of_becomes_outside(self):
        self.assertEqual(fix("Factors outside of the team matter."), "Factors outside the team matter.")

    def test_sentence_initial_outside_of_is_capitalised(self):
        self.assertEqual(fix("Outside of the city, rates fell."), "Outside the city, rates fell.")

    def test_decision_making_is_hyphenated(self):
        self.assertEqual(fix("A decision making process was used."), "A decision-making process was used.")

    def test_already_hyphenated_is_untouched(self):
        self.assertEqual(fix("A decision-making process was used."), "A decision-making process was used.")


class LinkingAdverbComma(unittest.TestCase):
    def test_missing_comma_after_therefore_is_added(self):
        self.assertEqual(fix("Therefore the cost rose."), "Therefore, the cost rose.")

    def test_existing_comma_is_not_doubled(self):
        self.assertEqual(fix("Therefore, the cost rose."), "Therefore, the cost rose.")

    def test_thus_far_idiom_is_not_comma_split(self):
        self.assertEqual(fix("Thus far we see little."), "Thus far we see little.")

    def test_mid_sentence_adverb_is_not_touched(self):
        self.assertEqual(fix("The cost, however small, rose."), "The cost, however small, rose.")


class MeaningAndCitationsPreserved(unittest.TestCase):
    def test_citation_survives_fix(self):
        out = fix("Factors outside of the team matter (Smith, 2023).")
        self.assertIn("(Smith, 2023)", out)
        self.assertEqual(out, "Factors outside the team matter (Smith, 2023).")

    def test_number_is_untouched(self):
        self.assertEqual(fix("Rates rose 12% outside of the region."), "Rates rose 12% outside the region.")


if __name__ == "__main__":
    unittest.main()

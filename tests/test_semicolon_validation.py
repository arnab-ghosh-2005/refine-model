"""Clause-boundary validation: a semicolon or colon must not be weakened to a comma by a rewrite.

Positive and negative controls use general sentences, not the supplied examples.
"""
import unittest

from engine import refine_engine as E
from engine import grammar_rules as G


class WeakenedBreakTests(unittest.TestCase):
    # Negative: the rewrite turns a semicolon into a comma. Must be refused.
    def test_semicolon_to_comma_refused_unseen_wording(self):
        o = "The method is slow; however the results remain stable."
        c = "The method is slow, however the results remain stable."
        self.assertFalse(E.cheap_gate(o, c)[0])

    def test_colon_to_comma_refused(self):
        o = "The reason is simple: the sample was small."
        c = "The reason is simple, the sample was small."
        self.assertFalse(E.cheap_gate(o, c)[0])

    # Positive: semicolon kept, and the correct comma form after the adverb is accepted.
    def test_semicolon_kept_unchanged_accepted(self):
        o = "Prices rose; wages did not follow."
        self.assertTrue(E.cheap_gate(o, o)[0])

    def test_correct_contrast_comma_form_accepted(self):
        o = "The cost is high; however the benefit is larger."
        c = "The cost is high; however, the benefit is larger."
        self.assertTrue(E.cheap_gate(o, c)[0])

    def test_helper_only_fires_on_break_to_comma(self):
        self.assertTrue(E._weakened_clause_break("A is B; C is D.", "A is B, C is D."))
        self.assertFalse(E._weakened_clause_break("A is B; C is D.", "A is B; C is D."))
        self.assertFalse(E._weakened_clause_break("A is B, C is D.", "A is B, C is D."))


class HoweverRuleTests(unittest.TestCase):
    # The deterministic rule must not edit a sentence already joined by a semicolon, colon or comma.
    def test_no_edit_after_semicolon_unseen(self):
        self.assertEqual(G.however_punctuation("Demand fell; however the price held."), [])

    def test_no_edit_after_colon(self):
        self.assertEqual(G.however_punctuation("Two causes exist: however one dominates."), [])

    def test_no_edit_after_comma_already_correct(self):
        self.assertEqual(G.however_punctuation("Demand fell, however the price held."), [])

    def test_mid_sentence_missing_commas_still_repaired(self):
        m = G.however_punctuation("The trial was small however the effect was clear.")
        self.assertEqual(len(m), 1)


class CommaSpliceFlagTests(unittest.TestCase):
    # Comma splices are flagged, never rewritten. Negative controls must not be flagged.
    def test_comma_splice_flagged(self):
        self.assertTrue(G.comma_splice_flags("The sample was small, the effect was clear."))

    def test_semicolon_join_not_flagged(self):
        self.assertFalse(G.comma_splice_flags("The sample was small; the effect was clear."))

    def test_list_comma_not_flagged(self):
        self.assertFalse(G.comma_splice_flags("We measured cost, time, and quality."))

    def test_valid_sentence_boundary_not_flagged(self):
        self.assertFalse(G.comma_splice_flags("The sample was small. The effect was clear."))




class MultiWordClauseBreakTests(unittest.TestCase):
    """Clause-boundary refusal even when the candidate also changes words."""
    def test_words_changed_and_semicolon_weakened_refused(self):
        self.assertTrue(E._weakened_clause_break("The cost is high; however the benefit is larger.",
                                                 "Costs are high, however the benefit is larger."))

    def test_legitimate_comma_after_however_allowed(self):
        self.assertFalse(E._weakened_clause_break("The cost is high; however the benefit is larger.",
                                                  "The cost is high; however, the benefit is larger."))

    def test_colon_weakened_refused(self):
        self.assertTrue(E._weakened_clause_break("The reason is simple: the sample was small.",
                                                 "The reason is simple, the sample was small."))

    def test_unchanged_colon_accepted(self):
        self.assertFalse(E._weakened_clause_break("The reason is simple: the sample was small.",
                                                  "The reason is simple: the sample was small."))


if __name__ == "__main__":
    unittest.main()

"""Fragment-merge rule: the approved controlled merge happens; uncertain merges are refused.
All sentences are SYNTHETIC."""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from engine import grammar_rules as G  # noqa: E402


class FragmentMergeRule(unittest.TestCase):
    def test_approved_merge_happens(self):
        m, why = G.fragment_merge("This limits the scope of the study.", "Which makes generalisation difficult.")
        self.assertEqual(m, "This limits the scope of the study, which makes generalisation difficult.")
        self.assertIn("merged", why)

    def test_ambiguous_antecedent_refused(self):
        m, _ = G.fragment_merge("The trial used two cohorts.", "Which cohort the effect applies to is unclear.")
        self.assertIsNone(m)

    def test_question_refused(self):
        m, _ = G.fragment_merge("The sample was drawn from three sites.", "Which site contributed most data?")
        self.assertIsNone(m)

    def test_protected_content_refused(self):
        m, _ = G.fragment_merge("The effect was 0.5 in cohort A.", "Which was not significant (p = 0.20).")
        self.assertIsNone(m)

    def test_unrelated_preceding_sentence_refused(self):
        m, _ = G.fragment_merge("The budget was approved in May.", "Which makes the audit timetable tight.")
        self.assertIsNone(m)

    def test_non_relative_start_refused(self):
        m, _ = G.fragment_merge("The sample was small.", "The effect was clear.")
        self.assertIsNone(m)

    def test_previous_question_refused(self):
        m, _ = G.fragment_merge("Was the sample small?", "Which makes the result weak.")
        self.assertIsNone(m)


if __name__ == "__main__":
    unittest.main()

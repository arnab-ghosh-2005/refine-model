"""Regression tests for targeted grammar checks: distributive subject-verb agreement, and comma-splice handling."""
import unittest

from engine import grammar_rules as G
from engine import refine_engine as E


class DistributiveSubjectAgreement(unittest.TestCase):
    def _apply(self, s):
        edits = sorted(G.subject_verb_agreement(s), reverse=True)
        out = s
        for a, b, rep, _ in edits:
            out = out[:a] + rep + out[b:]
        return out

    def test_each_of_plural_noun_with_were_is_corrected(self):
        self.assertEqual(self._apply("Each of the samples were tested."), "Each of the samples was tested.")

    def test_neither_of_takes_singular_verb(self):
        self.assertEqual(self._apply("Neither of the models are adequate."), "Neither of the models is adequate.")

    def test_correct_singular_verb_left_alone(self):
        s = "Each of the samples was tested."
        self.assertEqual(G.subject_verb_agreement(s), [])

    def test_plural_subject_not_changed(self):
        s = "Some of the samples were tested."
        self.assertEqual(G.subject_verb_agreement(s), [])


class CommaSpliceHandling(unittest.TestCase):
    def test_comma_splice_is_flagged_not_rewritten(self):
        s = "The sample was small, the effect was clear."
        self.assertTrue(G.comma_splice_flags(s))
        self.assertEqual(G.splice_semicolon(s), [])

    def test_however_without_comma_gets_commas_not_semicolon(self):
        s = "The sample was small however the effect was clear."
        out = G.however_punctuation(s)
        self.assertEqual(len(out), 1)
        self.assertIn(", however,", out[0][2])

    def test_valid_semicolon_however_not_altered(self):
        s = "The sample was small; however, the effect was clear."
        self.assertEqual(G.however_punctuation(s), [])


if __name__ == "__main__":
    unittest.main()


class DistributiveSingularPreservedTests(unittest.TestCase):
    def test_every_one_of_singular_was_unchanged(self):
        from engine import grammar_rules as G
        self.assertEqual(G.subject_verb_agreement("Every one of the participants was asked."), [])

    def test_every_one_of_results_is_unchanged(self):
        from engine import grammar_rules as G
        self.assertEqual(G.subject_verb_agreement("Every one of the results is clear."), [])

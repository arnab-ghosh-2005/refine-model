"""Regression tests for compound-subject agreement, verb form and adverb rules, and the audit verification state.
ALL sentences are SYNTHETIC. None are copied from a client or evaluation document. Development-document
sentences are tested only through the read-only scan in _diag, never as fixtures."""
import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
import grammar_rules as G
import form_rules as F


def apply(s, spans):
    out = s
    for start, end, rep, _ in sorted(spans, reverse=True):
        out = out[:start] + rep + out[end:]
    return out


class CompoundPluralSubjectTests(unittest.TestCase):
    def test_plural_compound_singular_verb_corrected(self):
        s = "Skills gaps and resource constraints is examples of barriers."
        self.assertEqual(apply(s, G.compound_plural_subject(s)),
                         "Skills gaps and resource constraints are examples of barriers.")

    def test_correct_plural_verb_untouched(self):
        s = "Skills gaps and resource constraints are examples of barriers."
        self.assertEqual(G.compound_plural_subject(s), [])

    def test_singular_compound_with_plural_verb_untouched_here(self):
        # Handled by the existing singular-noun rule; this rule must not touch non-plural lists.
        self.assertEqual(G.compound_plural_subject("The pilot and the team is ready."), [])

    def test_regression_detects_reintroduced_mismatch(self):
        self.assertIn("subject_verb", G.grammar_regressions(
            "Skills gaps and resource constraints are examples.",
            "Skills gaps and resource constraints is examples."))

    def test_original_mismatch_not_counted_as_regression(self):
        self.assertNotIn("subject_verb", G.grammar_regressions(
            "Skills gaps and resource constraints is examples.",
            "Skills gaps and resource constraints are examples."))


class VerbFormTests(unittest.TestCase):
    def test_were_clearly_shows_is_not_corrected(self):
        # Rejected: "were clearly show" is ungrammatical, so no repair is proposed.
        s = "The results were clearly shows that the method works."
        self.assertEqual(F.verb_form_after_auxiliary(s), [])

    def test_correct_form_untouched(self):
        self.assertEqual(F.verb_form_after_auxiliary("The results were clearly shown."), [])
        self.assertEqual(F.verb_form_after_auxiliary("The results show clearly."), [])


class AdverbTests(unittest.TestCase):
    def test_work_good_to_well(self):
        s = "The method works good, and the team agrees."
        self.assertEqual(apply(s, F.adjective_for_adverb(s)),
                         "The method works well, and the team agrees.")

    def test_noun_phrase_untouched(self):
        self.assertEqual(F.adjective_for_adverb("A good work was done."), [])

    def test_hard_untouched(self):
        self.assertEqual(F.adjective_for_adverb("They work hard."), [])


class PrepositionalObjectGuardTests(unittest.TestCase):
    """Synthetic sentences. The noun after a preposition is not the subject: no change is proposed."""
    def test_noun_after_within_not_treated_as_subject(self):
        s = "Skills gaps and resource constraints within the organization are examples of barriers."
        self.assertEqual(G.subject_verb_agreement(s), [])

    def test_noun_after_of_not_treated_as_subject(self):
        s = "The potential benefits of the research are greater than the risk to participants."
        self.assertEqual(G.subject_verb_agreement(s), [])

    def test_true_subject_error_still_caught(self):
        self.assertEqual(apply("The results is clear.", G.subject_verb_agreement("The results is clear.")),
                         "The results are clear.")


if __name__ == "__main__":
    unittest.main()

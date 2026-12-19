"""SYNTHETIC fixtures only. Regression tests for the whole-sentence auxiliary check and the audit label.

The sentences below are invented for testing and are not drawn from any client or evaluation document.
"""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from engine import form_rules as F, grammar_rules as G, refine_engine as E


class AuxiliaryRuleTests(unittest.TestCase):
    def test_plural_auxiliary_bare_verb_not_proposed(self):
        # "were clearly show" is ungrammatical, so the rule must not produce it.
        self.assertEqual(F.verb_form_after_auxiliary("The results were clearly shows a trend."), [])

    def test_singular_auxiliary_left_alone(self):
        # 'was' is singular: the bare -s verb is not corrected by the plural-auxiliary rule.
        self.assertEqual(F.verb_form_after_auxiliary("The method was clearly shows a trend."), [])

    def test_correct_sentences_untouched(self):
        self.assertEqual(F.verb_form_after_auxiliary("The results were clearly shown."), [])
        self.assertEqual(F.verb_form_after_auxiliary("The results show clearly."), [])

    def test_both_bare_verb_forms_count_as_errors(self):
        # Neither "clearly shows" nor "clearly show" after "were" is grammatical; both must fail the check.
        self.assertEqual(G.residual_agreement_errors("The results were clearly shows a trend."), 1)
        self.assertEqual(G.residual_agreement_errors("The results were clearly show a trend."), 1)
        self.assertEqual(G.residual_agreement_errors("The results were clearly shown."), 0)


class VerificationLabelTests(unittest.TestCase):
    class _Edit:
        def __init__(self, sentence_after, kind="Grammar / spelling", status="Applied"):
            self.id, self.kind, self.status, self.label = 1, kind, status, ""
            self.section, self.para, self.reason, self.sim, self.nli = "", 1, "", None, None
            self.sentence_before = "x"
            self.sentence_after = sentence_after
            self.review = ""
            self.method = ""

    def _verify(self, sentence_after):
        rows = E.correction_outcomes([self._Edit(sentence_after)])
        return rows[0]["verification"]

    def test_label_is_automated_checks_passed_not_auto_validated(self):
        self.assertEqual(self._verify("The pilot has reduced waiting time."), "automated_checks_passed")

    def test_remaining_error_is_flagged(self):
        self.assertEqual(self._verify("The results were clearly show a trend."), "applied_errors_remain")

    def test_human_verified_never_set(self):
        rows = E.correction_outcomes([self._Edit("The pilot has reduced waiting time.")])
        self.assertEqual(rows[0]["human_verified"], "")


if __name__ == "__main__":
    unittest.main()

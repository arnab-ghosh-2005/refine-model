"""Grammar rules: subject-verb agreement, punctuation, decimal spacing, fragments and comma splices.
Positive and negative controls. Rules are general, not tied to the supplied examples."""
import unittest

from engine import grammar_rules as G


def apply(s, matches):
    out = s
    for start, end, rep, _ in sorted(matches, reverse=True):
        out = out[:start] + rep + out[end:]
    return out


class SubjectVerbAgreementTests(unittest.TestCase):
    def test_singular_noun_plural_verb_corrected(self):
        self.assertEqual(apply("The model have improved.", G.subject_verb_agreement("The model have improved.")),
                         "The model has improved.")

    def test_plural_noun_singular_verb_corrected(self):
        self.assertEqual(apply("The results is clear.", G.subject_verb_agreement("The results is clear.")),
                         "The results are clear.")

    def test_compound_singular_subject_takes_plural_verb(self):
        s = "The table and figure presents the trend."
        self.assertEqual(apply(s, G.subject_verb_agreement(s)), "The table and figure present the trend.")

    def test_correct_agreement_untouched(self):
        self.assertEqual(G.subject_verb_agreement("The model has improved."), [])
        self.assertEqual(G.subject_verb_agreement("The results are clear."), [])

    def test_unknown_noun_left_alone(self):
        # Not in the closed noun list: the rule does not guess the number.
        self.assertEqual(G.subject_verb_agreement("The zebra have stripes."), [])


class PunctuationTests(unittest.TestCase):
    def test_however_mid_sentence_gets_commas(self):
        s = "There are however several limitations."
        self.assertEqual(apply(s, G.however_punctuation(s)), "There are, however, several limitations.")

    def test_comma_form_untouched(self):
        self.assertEqual(G.however_punctuation("There are, however, several limitations."), [])

    def test_however_at_sentence_start_untouched(self):
        self.assertEqual(G.however_punctuation("However, the effect was small."), [])


class DecimalSpacingTests(unittest.TestCase):
    def test_split_decimal_joined(self):
        s = "The rate was 2. 5 percent."
        self.assertEqual(apply(s, G.decimal_join(s)), "The rate was 2.5 percent.")

    def test_sentence_end_after_number_untouched(self):
        self.assertEqual(G.decimal_join("The total was 2025. Results followed."), [])

    def test_normal_decimal_untouched(self):
        self.assertEqual(G.decimal_join("The rate was 2.5 percent."), [])


class FragmentTests(unittest.TestCase):
    def test_relative_opener_flagged(self):
        flagged, reason = G.relative_fragment("Which makes generalisation difficult.")
        self.assertTrue(flagged)
        self.assertIn("Which", reason)

    def test_ordinary_sentence_not_flagged(self):
        self.assertEqual(G.relative_fragment("The sample was small."), (False, ""))


if __name__ == "__main__":
    unittest.main()

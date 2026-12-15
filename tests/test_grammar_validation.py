"""Grammatical validation in the production gate, and the grammar-only clean-sentence check.
Positive, negative and unseen cases. Rules are general, not tied to the supplied examples."""
import unittest

from engine import grammar_rules as G
from engine import refine_engine as E


class ValidationNegativeTests(unittest.TestCase):
    def test_model_introduces_article_error_refused(self):
        self.assertFalse(E.cheap_gate("It was a dog.", "It was an dog.")[0])

    def test_model_introduces_subject_verb_error_refused(self):
        self.assertFalse(E.cheap_gate("The results show a trend.", "The results shows a trend.")[0])

    def test_repeated_word_introduced_refused(self):
        self.assertFalse(E.cheap_gate("The method is clear.", "The method method is clear.")[0])

    def test_space_before_comma_introduced_refused(self):
        self.assertFalse(E.cheap_gate("The method is clear, and simple.", "The method is clear , and simple.")[0])

    def test_unseen_article_error_introduced_refused(self):
        # Unseen wording: a valid "a" becomes an invalid "an" before a consonant-letter word.
        self.assertFalse(E.cheap_gate("We recorded a bronze sample.", "We recorded an bronze sample.")[0])


class ValidationPositiveTests(unittest.TestCase):
    def test_article_correction_accepted(self):
        self.assertEqual(G.is_genuine_fix("It was an dog.", "It was a dog."), "genuine")

    def test_article_fix_a_example_accepted(self):
        self.assertEqual(G.is_genuine_fix("It was a example.", "It was an example."), "genuine")

    def test_subject_verb_fix_accepted(self):
        self.assertTrue(E.cheap_gate("The results shows a trend.", "The results show a trend.")[0])

    def test_clean_sentence_unchanged_is_noop(self):
        s = "The model improved accuracy across all three sites."
        self.assertEqual(G.is_genuine_fix(s, s), "noop")

    def test_stylistic_change_is_optional_not_genuine(self):
        self.assertEqual(G.is_genuine_fix("The study is useful.", "The study is very useful."), "optional")


class CleanSentenceNegativeControlTests(unittest.TestCase):
    """Grammar-only mode: clean sentences must pass the validator unchanged (no grammatical regression)."""
    CLEAN = [
        "The sample was drawn from three hospitals.",
        "An hour later the results were recorded.",
        "A university study followed the cohort.",
        "The team reported a useful outcome.",
        "The table shows the trend across sites.",
        "The results show a clear pattern.",
        "Demand fell; however, the price held.",
        "Prices rose, and wages did not follow.",
    ]

    def test_clean_sentences_have_no_grammar_regression(self):
        for s in self.CLEAN:
            with self.subTest(s=s):
                self.assertEqual(G.grammar_regressions(s, s), [])
                self.assertTrue(E.cheap_gate(s, s)[0])


if __name__ == "__main__":
    unittest.main()


class ArticlePronunciationTests(unittest.TestCase):
    """Article choice follows the sound of the next word, not its spelling."""
    VALID = [
        "It was a university.", "It took an hour.", "It was a European country.",
        "He is an MBA student.", "It was an honest assessment.", "It was a useful method.",
        "It was an AI model.", "It was a one-time payment.", "It was an NHS hospital.",
        "Visit a URL.", "Write an SQL query.", "Write a SQL query.", "It was an FBI report.", "It was a PDF file.",
    ]
    INVALID = [
        "It was an university.", "It took a hour.", "It was an European country.",
        "He is a MBA student.", "It was a honest assessment.", "It was an useful method.",
        "Visit an URL.", "It was a NHS hospital.", "It was a x-ray.",
    ]

    def test_valid_article_usage_has_no_error(self):
        for s in self.VALID:
            with self.subTest(s=s):
                self.assertEqual(G._article_errors(s), (0, 0))

    def test_invalid_article_usage_is_detected(self):
        for s in self.INVALID:
            with self.subTest(s=s):
                self.assertNotEqual(G._article_errors(s), (0, 0))

    def test_ambiguous_pronunciation_gets_no_verdict(self):
        # Digits and u-/x- starts are not decided, so neither article is rejected.
        for s in ["It was a 2019 review.", "It was an 2019 review.", "It was an x-ray."]:
            with self.subTest(s=s):
                self.assertEqual(G._article_errors(s), (0, 0))

    def test_unknown_ordinary_words_follow_first_letter(self):
        self.assertEqual(G._article_errors("It was a dog."), (0, 0))
        self.assertNotEqual(G._article_errors("It was an dog."), (0, 0))

    def test_newly_introduced_article_error_detected_individually(self):
        # Removing one error while introducing another must not pass.
        orig = "It was a dog and an hour."
        cand = "It was an dog and a hour."
        self.assertIn("article_an_before_consonant", G.grammar_regressions(orig, cand))
        self.assertIn("article_a_before_vowel", G.grammar_regressions(orig, cand))
        self.assertFalse(E.cheap_gate(orig, cand)[0])

    def test_fixing_article_is_genuine(self):
        self.assertEqual(G.is_genuine_fix("It was an dog.", "It was a dog."), "genuine")
        self.assertEqual(G.is_genuine_fix("It took a hour.", "It took an hour."), "genuine")


class ErrorTypeCountTests(unittest.TestCase):
    def test_repeated_word_detected(self):
        self.assertGreater(G.grammar_error_types("The the cat sat.")["repeated_word"], 0)

    def test_space_before_punctuation_detected(self):
        self.assertGreater(G.grammar_error_types("It sat , then left.")["space_before_punctuation"], 0)

    def test_clean_sentence_has_no_error_types(self):
        self.assertEqual(sum(G.grammar_error_types("The cohort was followed for two years.").values()), 0)


class AcronymPronunciationTests(unittest.TestCase):
    """Acronyms pronounced as words are judged by the spoken word, not the first letter."""
    def test_word_read_acronyms(self):
        self.assertEqual(G._next_word_sound("NASA"), "consonant")   # "NAH-suh"
        self.assertEqual(G._next_word_sound("NATO"), "consonant")   # "NAY-toe"
        self.assertEqual(G._next_word_sound("LASER"), "consonant")  # "LAY-zer"
        self.assertEqual(G._next_word_sound("EU"), "consonant")     # "ee-you"

    def test_letter_spelled_acronyms(self):
        self.assertIsNone(G._next_word_sound("SQL"))                # ambiguous: "sequel" or "es-kew-el"
        self.assertEqual(G._next_word_sound("MBA"), "vowel")        # "em-bee-ay"
        self.assertEqual(G._next_word_sound("URL"), "consonant")    # "you-ar-el"

    def test_ambiguous_acronym_gets_no_verdict(self):
        self.assertIsNone(G._next_word_sound("UNESCO"))
        self.assertIsNone(G._next_word_sound("OECD"))

    def test_no_word_is_in_both_sound_sets(self):
        self.assertEqual(G._SOUND_VOWEL_WORDS & G._SOUND_CONS_WORDS, set())

    def test_valid_and_invalid_word_read_articles(self):
        self.assertEqual(G._article_errors("It was a NASA mission."), (0, 0))
        self.assertEqual(G._article_errors("It was a NATO report."), (0, 0))
        self.assertEqual(G._article_errors("It was an SQL query."), (0, 0))
        self.assertEqual(G._article_errors("It was a SQL query."), (0, 0))  # ambiguous: both accepted
        self.assertEqual(G._article_errors("It was an UNESCO report."), (0, 0))  # ambiguous: no verdict
        self.assertEqual(G._article_errors("It was an NATO report."), (0, 1))
        self.assertEqual(G._article_errors("It was an EU report."), (0, 1))


class OccurrenceLevelRegressionTests(unittest.TestCase):
    def test_fix_one_error_and_add_same_category_error_is_refused(self):
        orig = "It was an dog and an hour."     # article_an_before_consonant at "dog"
        cand = "It was a dog and a hour."       # fixes "dog"; "hour" is valid "an", so "a hour" adds a new error
        self.assertIn("article_a_before_vowel", G.grammar_regressions(orig, cand))
        self.assertFalse(E.cheap_gate(orig, cand)[0])

    def test_removing_error_without_new_one_is_accepted(self):
        orig = "It was an dog and a hour."
        cand = "It was a dog and an hour."
        self.assertEqual(G.grammar_regressions(orig, cand), [])
        self.assertEqual(G.is_genuine_fix(orig, cand), "genuine")

    def test_same_type_different_locator_is_distinct(self):
        self.assertNotEqual(G.error_occurrences("It was an dog."), G.error_occurrences("It was an cat."))

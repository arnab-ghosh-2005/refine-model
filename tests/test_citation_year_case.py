"""Citation year correction: author match is case-insensitive, year match exact, identity unambiguous."""
import unittest

from engine.citation_recovery import _rewrite_sentence as R


class CaseInsensitiveAuthorTests(unittest.TestCase):
    def test_lowercase_key_matches_capitalised_author(self):
        out = R("Costs rose sharply (Okafor and Lindqvist, 2019) this year.", [], [("2019", "okafor", "2021", "x")])
        self.assertEqual(out, "Costs rose sharply (Okafor and Lindqvist, 2021) this year.")

    def test_et_al_form_corrected(self):
        out = R("Costs rose sharply (Abel et al., 2018).", [], [("2018", "abel", "2016", "x")])
        self.assertEqual(out, "Costs rose sharply (Abel et al., 2016).")

    def test_only_targeted_author_year_changed(self):
        s = "Costs rose (Abel et al., 2018) and fell (Baker, 2018)."
        out = R(s, [], [("2018", "abel", "2016", "x")])
        self.assertEqual(out, "Costs rose (Abel et al., 2016) and fell (Baker, 2018).")

    def test_year_must_match_exactly(self):
        # 2019 must not be altered inside 2019x or 20190; a different year for the same author is not touched.
        with self.assertRaises(ValueError):
            R("Costs rose (Abel et al., 2018).", [], [("2019", "abel", "2016", "x")])

    def test_bare_number_not_replaced(self):
        # A year in running text with no author before it is never rewritten.
        with self.assertRaises(ValueError):
            R("The survey ran in 2018 across sites.", [], [("2018", "abel", "2016", "x")])

    def test_author_not_substring_of_other_word(self):
        # "Abel" must not match inside "Abelard" or similar words.
        with self.assertRaises(ValueError):
            R("Abelard wrote (Abelard, 2018) on this.", [], [("2018", "abel", "2016", "x")])


if __name__ == "__main__":
    unittest.main()

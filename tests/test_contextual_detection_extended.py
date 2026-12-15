"""Extended contextual detection: unseen positive and negative cases. The detector only FLAGS; it never
removes words, so these tests check detection, not rewriting. Run from service/."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
import grammar_rules as G  # noqa: E402


class ExtendedPositives(unittest.TestCase):
    def assertFlags(self, sentence, category):
        self.assertIn(category, G.contextual_issues(sentence), sentence)

    def test_awkward_expression_is_flagged(self):
        self.assertFlags("On the subject of the funding cycle, it is the case that the budget was tight.", "awkward")

    def test_redundant_pair_is_flagged(self):
        self.assertFlags("Two assessors read and understood the protocol before the session began.", "redundant")

    def test_complicated_wording_is_flagged(self):
        self.assertFlags("The team endeavoured to ascertain whether the schedule had changed.", "complicated")

    def test_filler_phrase_is_flagged(self):
        self.assertFlags("The effect, needless to say, was small across every regional site.", "filler")

    def test_informal_academic_expression_is_flagged(self):
        self.assertFlags("We need to look into why the response rates fell in the second wave.", "informal")

    def test_repeated_idea_marker_is_flagged(self):
        self.assertFlags("Access was limited, in other words the service was rarely available to residents.",
                         "repeated_idea")

    def test_unconnected_claims_are_flagged_as_coherence(self):
        self.assertFlags("The sample was large. Pumpkins grow well in sandy soil.", "coherence")


class ExtendedNegatives(unittest.TestCase):
    """Valid academic sentences must not be flagged by the new rules."""
    CLEAN = [
        "Positive and negative affect were measured with the PANAS scale.",
        "Reading and writing scores improved in both the control and treatment groups.",
        "Participants completed the survey and the follow-up interview within two weeks.",
        "The mean was 4.2 and the median was 4.0 across the two sample sites.",
        "The model was trained and tested on separate, non-overlapping samples.",
        "Mortality and morbidity rates were compared across the three hospital wards.",
        "The study examined depression and anxiety among older adults in rural areas.",
        "Results were reviewed by two independent assessors (Smith, 2021; Lee, 2022).",
        "The protocol was approved by the institutional review board in March 2024.",
        "Coherence was assessed using the Kendall coefficient across 40 raters.",
    ]

    def test_valid_academic_sentences_are_not_flagged_by_new_rules(self):
        new = {"awkward", "redundant", "complicated", "filler", "informal", "repeated_idea", "coherence"}
        for s in self.CLEAN:
            hits = set(G.contextual_issues(s)) & new
            self.assertEqual(hits, set(), (s, hits))

    def test_connective_clears_weak_coherence(self):
        self.assertNotIn("coherence", G.contextual_issues(
            "The sample was large. However, pumpkins grow well in sandy soil."))

    def test_shared_content_clears_weak_coherence(self):
        self.assertNotIn("coherence", G.contextual_issues(
            "The sample was large. The sample was drawn from three sites."))


if __name__ == "__main__":
    unittest.main()

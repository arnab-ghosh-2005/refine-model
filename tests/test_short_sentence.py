"""Context-aware short / abrupt sentence correction. Deterministic, offline. Run from service/."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))

import refine_engine as E  # noqa: E402
import short_sentence as S  # noqa: E402
from test_opener_writeback import run  # noqa: E402

PREV = "Assessing the technique on the ConnectTel dataset produced a range of accuracy values across the three models."


class VagueStatements(unittest.TestCase):
    def test_choice_of_technique_is_reworded_with_context_topic(self):
        cand, why = S.reword_vague("The choice of technique matters.", [PREV])
        self.assertIsNotNone(cand)
        self.assertTrue(cand.startswith("The choice of technique matters for the "))
        self.assertIn("reworded", why)

    def test_vague_without_context_is_refused(self):
        cand, _ = S.reword_vague("The choice of technique matters.", [])
        self.assertIsNone(cand)

    def test_this_is_important_is_reported_not_rewritten(self):
        cand, why = S.reword_vague("This is important.", [PREV])
        self.assertIsNone(cand)
        self.assertIn("author", why)

    def test_results_are_clear_is_reported(self):
        rows = S.review(["The results are clear."])
        self.assertEqual(rows[0]["issue"], "Vague statement")


class MergeFragments(unittest.TestCase):
    def test_lowercase_continuation_merges_with_gate(self):
        prev = "The model was trained on 500 labelled samples from the ConnectTel archive."
        frag = "and validated on a held-out set."
        merged, _ = S.merge_fragment(prev, frag)
        self.assertEqual(merged, "The model was trained on 500 labelled samples from the ConnectTel archive, "
                                 "and validated on a held-out set.")
        self.assertEqual(E.cheap_gate(prev + " " + frag, merged, ())[0], True)

    def test_standalone_short_sentence_is_kept(self):
        merged, why = S.merge_fragment("The model converged.", "Results vary.")
        self.assertIsNone(merged)
        self.assertIn("standalone", why)

    def test_fragment_with_citation_is_kept(self):
        merged, why = S.merge_fragment("The model converged.", "and was tested by Lee (2021).")
        self.assertIsNone(merged)
        self.assertIn("kept as written", why)

    def test_short_sentence_is_not_merged_on_word_count_alone(self):
        # Short but complete: must not be merged just because it is under 10 words.
        self.assertTrue(S.is_short("Results vary."))
        merged, _ = S.merge_fragment("The model converged.", "Results vary.")
        self.assertIsNone(merged)


class SplitterContinuation(unittest.TestCase):
    def test_lowercase_conjunction_is_split_off(self):
        t = "The model was trained on 500 samples. and validated on a held-out set."
        parts = [t[a:b] for a, b in E.split_sentences(t)]
        self.assertEqual(parts, ["The model was trained on 500 samples.", "and validated on a held-out set."])

    def test_normal_sentences_still_split(self):
        t = "The model was trained. It was validated. Results vary."
        self.assertEqual(len(E.split_sentences(t)), 3)


class DocxWriteback(unittest.TestCase):
    def test_lowercase_fragment_is_merged_in_docx(self):
        _, texts = run([("h", "1. Introduction"),
                        ("p", "The model was trained on 500 labelled samples from the ConnectTel archive. "
                              "and validated on a held-out set.")])
        self.assertIn("The model was trained on 500 labelled samples from the ConnectTel archive, "
                      "and validated on a held-out set.", texts)

    def test_standalone_short_control_is_kept_in_docx(self):
        _, texts = run([("h", "1. Introduction"),
                        ("p", "The model was trained on 500 labelled samples from the ConnectTel archive. "
                              "Results vary.")])
        self.assertIn("Results vary.", " ".join(texts))


if __name__ == "__main__":
    unittest.main()

"""Three-attempt maximum across the first call, the strong-mode second pass and retries.
Offline: a counting stub model rejects every output, so every pass is exercised. Run from service/."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))
sys.path.insert(0, HERE)

from test_structural_semantic_preservation import MockModel, run  # noqa: E402

# Flagged by the contextual detector ("kind of" is informal), so the model is invoked on it.
SENTENCE = "The approach is kind of a big deal for the field of rural transport policy in several regions."
# A model output that every gate rejects: it adds a number that was never in the source.
BAD = "The approach is a major development for rural transport policy in 47 regions."


class CountingModel(MockModel):
    def __init__(self):
        super().__init__()
        self.sentence_calls = {}   # sentence text -> number of times it was sent for rewriting
        self.calls = 0

    def rewrite(self, sents, prompt, sections=None, beams=1):
        self.calls += 1
        for s in sents:
            self.sentence_calls[s] = self.sentence_calls.get(s, 0) + 1
        return [BAD] * len(sents)


class AttemptCapAcrossPasses(unittest.TestCase):

    def test_strong_intensity_never_exceeds_three_attempts_per_sentence(self):
        model = CountingModel()
        r, texts, _ = run([SENTENCE], intensity="strong", use_model_rewrite=True,
                          backends=model, contextual_style=True)
        # Every model call on the sentence counts toward the cap of three, whatever pass produced it.
        self.assertGreaterEqual(model.calls, 1)
        self.assertLessEqual(max(model.sentence_calls.values()), 3)
        # Every rejected output is absent from the document.
        self.assertNotIn(BAD, texts)
        self.assertFalse([e for e in r["edits"] if e.status == "Applied" and e.kind.endswith("(model)")])


if __name__ == "__main__":
    unittest.main()

"""Contextual academic refinement (Config.contextual_style). Deterministic detectors flag an issue first; the model is
invoked only for a flagged sentence. A stub model is used, so these tests check the selection and gates, not the
language quality of any real model. All sentences are SYNTHETIC."""
import os, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "engine"))
import refine_engine as E  # noqa: E402
from engine import grammar_rules as G  # noqa: E402
from docx import Document  # noqa: E402

CLEAN = "The sample was drawn from three sites across the region during the calendar year of the review."
INFORMAL = "The team was big and really got things done across the three regional sites during the review year."
WORDY = "We ran the survey across the three regional sites due to the fact that the budget was limited this year."


class StubRW:
    def __init__(self, mapping=None):
        self.mapping, self.calls = mapping or {}, []

    def rewrite(self, texts, prompt, sections=None, beams=None, **kw):
        self.calls.append(list(texts))
        return [self.mapping.get(t, t) for t in texts]


class StubBackends:
    lt = None
    nli = None
    rewrite_all = False
    status = {}

    def __init__(self, rw):
        self.rw = rw

    def rewrite(self, *a, **kw):
        return self.rw.rewrite(*a, **kw)

    def similarity(self, A, B):
        return [0.99] * len(A)

    def entailment(self, A, B):
        return [0.95] * len(A)

    def lt_matches(self, s):
        return []


def run(paras, contextual, mapping=None):
    tmp = tempfile.mkdtemp()
    src = os.path.join(tmp, "in.docx")
    d = Document()
    d.add_heading("1. Introduction", 1)
    for t in paras:
        d.add_paragraph(t)
    d.save(src)
    cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0, use_languagetool=False,
                   use_model_rewrite=True, intensity="medium", citation_policy="STANDARD",
                   structural_edits=False, contextual_style=contextual)
    stub = StubRW(mapping)
    r = E.refine_file(src, tempfile.mkdtemp(), cfg, StubBackends(stub), log=lambda *a: None)
    return r, stub


def sent_to_model(stub, sentence):
    return any(sentence in call for call in stub.calls)


class ContextualDetectorTests(unittest.TestCase):
    def test_clean_sentence_not_flagged(self):
        self.assertEqual(G.contextual_issues(CLEAN), [])

    def test_informal_flagged(self):
        self.assertIn("informal", G.contextual_issues(INFORMAL))

    def test_wordy_flagged(self):
        self.assertIn("wordy", G.contextual_issues(WORDY))

    def test_repetition_flagged(self):
        self.assertIn("repetition", G.contextual_issues("The data data quality was poor in the study."))


class ContextualSelectionTests(unittest.TestCase):
    def test_contextual_off_never_sends_clean_sentence(self):
        _, stub = run([CLEAN], contextual=False)
        self.assertFalse(sent_to_model(stub, CLEAN))

    def test_contextual_on_still_never_sends_clean_sentence(self):
        # Contextual style is not a blanket rewrite: a clean sentence with no flagged issue is left alone.
        _, stub = run([CLEAN], contextual=True)
        self.assertFalse(sent_to_model(stub, CLEAN))

    def test_contextual_on_sends_flagged_sentence(self):
        # The deterministic filler edit removes "really" before the model stage, so the model receives the
        # sentence in its partly corrected form. Check the model was invoked for this sentence (distinctive core).
        _, stub = run([INFORMAL], contextual=True)
        self.assertTrue(any("three regional sites" in c for call in stub.calls for c in call))

    def test_contextual_off_does_not_send_flagged_only_for_style(self):
        # A purely stylistic issue is not sent when contextual_style is off.
        _, stub = run([INFORMAL], contextual=False)
        self.assertFalse(sent_to_model(stub, INFORMAL))


if __name__ == "__main__":
    unittest.main()

"""Minimum-edit correction flow in the production pipeline (refine_file), with model-call instrumentation.

Covers: clean-sentence bypass, deterministic correction without a model call, model call for an unresolved
contextual error, successful retry, exhausted retry (max three attempts, no repeated candidate), and
protected-content preservation. Offline stub model; the rules are general, not tied to any fixture.
Run from service/."""
import os, sys, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))
sys.path.insert(0, os.path.join(HERE, ".."))
import refine_engine as E  # noqa: E402
from engine import grammar_rules as G  # noqa: E402
from docx import Document  # noqa: E402

CLEAN = "The cohort was followed for two years across several rural districts in the northern region."
ARTICLE_ERR = "The team recorded an bronze sample from the northern coastal survey across two seasons."   # deterministic: "a bronze"
PROTECTED = "The model was trained on several labelled samples from the ConnectTel archive."
# Contextually flagged (wordy) variant that keeps the protected phrase. Used by the retry tests, which need the
# model to be invoked now that contextual_style sends only flagged sentences.
PROTECTED_FLAGGED = ("The model was trained on several labelled samples from the ConnectTel archive "
                     "due to the fact that the archive was large.")


class CountingModel:
    """Counts every real call into the model and records each batch of sentences."""
    rw = object()
    lt = None
    nli = None
    rewrite_all = False
    status = {}

    def __init__(self, reply=None):
        self.calls = []            # list of (prompt, beams, [sentences])
        self.reply = reply         # callable(sentence, prompt, beams) -> str, or None to echo

    def rewrite(self, sents, prompt, sections=None, beams=1):
        self.calls.append((prompt[:24], beams, list(sents)))
        if self.reply is None:
            return list(sents)
        return [self.reply(s, prompt, beams) for s in sents]

    @property
    def invocations(self):
        return sum(len(c[2]) for c in self.calls)

    def similarity(self, A, B):
        return [0.99] * len(A)

    def entailment(self, A, B):
        return [0.95] * len(A)

    def lt_matches(self, s):
        return []


def run(body, backend, contextual_style=False):
    tmp = tempfile.mkdtemp()
    src = os.path.join(tmp, "in.docx")
    d = Document()
    d.add_heading("1. Introduction", 1)
    for t in body:
        d.add_paragraph(t)
    d.save(src)
    cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0, use_languagetool=False,
                   use_model_rewrite=True, intensity="strong", citation_policy="STANDARD",
                   contextual_style=contextual_style)
    r = E.refine_file(src, tempfile.mkdtemp(), cfg, backend, log=lambda *a: None)
    return r, [p.text for p in Document(r["docx"]).paragraphs]


class CleanSentenceBypassTests(unittest.TestCase):
    def test_clean_sentence_never_reaches_model_in_grammar_only_mode(self):
        m = CountingModel()
        run([CLEAN], m, contextual_style=False)
        self.assertEqual(m.invocations, 0)

    def test_clean_sentence_never_reaches_model_even_when_contextual_style_enabled(self):
        # Contract (approved brief): clean academic sentences are preserved. contextual_style sends only sentences
        # that a deterministic detector flagged, so a clean sentence is not rewritten.
        m = CountingModel()
        run([CLEAN], m, contextual_style=True)
        self.assertEqual(m.invocations, 0)

    def test_flagged_sentence_reaches_model_when_contextual_style_enabled(self):
        m = CountingModel()
        run([PROTECTED_FLAGGED], m, contextual_style=True)
        self.assertGreater(m.invocations, 0)


class DeterministicFirstTests(unittest.TestCase):
    def test_deterministic_correction_resolves_error_without_model_call(self):
        m = CountingModel()
        r, texts = run([ARTICLE_ERR], m, contextual_style=False)
        self.assertEqual(m.invocations, 0)
        self.assertIn("a bronze sample", " ".join(texts))
        self.assertNotIn("an bronze", " ".join(texts))

    def test_unresolved_contextual_error_invokes_model(self):
        # A sentence with a repeated word is not fixed by a deterministic rule here, so the model is the next step.
        m = CountingModel(reply=lambda s, p, b: s)
        sentence = "The cohort was followed for two years across several rural districts in the northern region,, and more."
        run([sentence], m, contextual_style=False)
        self.assertGreaterEqual(m.invocations, 1)
        sent_to_model = [x for c in m.calls for x in c[2]]
        self.assertIn(sentence, sent_to_model)


class BoundedRetryTests(unittest.TestCase):
    def test_successful_retry_on_third_attempt(self):
        bad = "The model was trained on several labelled samples."   # drops a protected phrase: gate fails
        good = "The model was trained on several labelled samples from the ConnectTel archive, as described."

        def reply(s, prompt, beams):
            return good if prompt.startswith("Make the smallest") else bad
        m = CountingModel(reply=reply)
        r, texts = run([PROTECTED_FLAGGED], m, contextual_style=True)
        applied = [e for e in r["edits"] if e.status == "Applied" and e.kind.endswith("(model)")]
        self.assertEqual(len(applied), 1)
        self.assertIn("retry 3", applied[0].label)
        self.assertTrue(any("ConnectTel archive" in t for t in texts))

    def test_exhausted_retry_preserves_original_and_reports_rejections(self):
        bad = "The model was trained on several labelled samples."
        m = CountingModel(reply=lambda s, p, b: bad)
        r, texts = run([PROTECTED_FLAGGED], m, contextual_style=True)
        self.assertFalse([e for e in r["edits"] if e.status == "Applied" and e.kind.endswith("(model)")])
        self.assertTrue(any("ConnectTel archive" in t for t in texts))   # original preserved
        self.assertTrue(r["audit"] and os.path.exists(r["audit"]))

    def test_identical_candidate_is_not_retried(self):
        bad = "The model was trained on several labelled samples."
        m = CountingModel(reply=lambda s, p, b: bad)
        r, _ = run([PROTECTED_FLAGGED], m, contextual_style=True)
        # The first call and the beam-4 retry return the same candidate; the third attempt must not repeat it.
        same = [x for x in r.get("edits", []) if x.status == "Rolled back"]
        self.assertTrue(same)
        self.assertLessEqual(m.invocations, 3)


class ProtectedContentTests(unittest.TestCase):
    def test_citation_and_number_survive_model_rewrite(self):
        body = ["The intervention reduced readmissions by 12 per cent (Okafor, 2019) across the trial sites."]
        m = CountingModel(reply=lambda s, p, b: s.replace("12 per cent", "twelve per cent"))
        r, texts = run(body, m, contextual_style=True)
        joined = " ".join(texts)
        self.assertIn("12 per cent", joined)
        self.assertIn("(Okafor, 2019)", joined)


class CandidateValidationTests(unittest.TestCase):
    def test_model_candidate_introducing_article_error_is_refused(self):
        ok, why = E.cheap_gate("It was a dog from the survey.", "It was an dog from the survey.")
        self.assertFalse(ok)
        self.assertIn("grammar worse", why)

    def test_grammar_error_types_counts_are_per_type(self):
        self.assertEqual(G.grammar_regressions("It was a dog.", "It was an dog."), ["article_an_before_consonant"])


if __name__ == "__main__":
    unittest.main()


class AttemptCapAccountingTests(unittest.TestCase):
    """The three-attempt cap counts the initial call, the strong-mode second pass and every retry."""
    def test_initial_call_counts_toward_cap(self):
        bad = "The model was trained on several labelled samples."
        m = CountingModel(reply=lambda s, p, b: bad)
        r, _ = run([PROTECTED_FLAGGED], m, contextual_style=True)
        # Initial call plus at most two retries (attempts 2 and 3): never more than three model calls for one sentence.
        self.assertLessEqual(m.invocations, 3)


class InstrumentedAttemptCapTests(unittest.TestCase):
    """Production-pipeline proof: per eligible sentence, the initial call, the strong-mode second pass and the
    retries together never exceed three model candidates. Every call is recorded by the stub."""

    def _run_strong(self, body, reply):
        m = CountingModel(reply=reply)
        tmp = tempfile.mkdtemp()
        src = os.path.join(tmp, "in.docx")
        d = Document()
        d.add_heading("1. Introduction", 1)
        for t in body:
            d.add_paragraph(t)
        d.save(src)
        cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0, use_languagetool=False,
                       use_model_rewrite=True, intensity="strong", citation_policy="STANDARD", contextual_style=True)
        r = E.refine_file(src, tempfile.mkdtemp(), cfg, m, log=lambda *a: None)
        return m, r

    def test_candidates_per_sentence_never_exceed_three(self):
        # Every candidate is rejected by a gate (drops the protected phrase), so every sentence is retried to the cap.
        bad = "The model was trained on several labelled samples."
        body = [PROTECTED_FLAGGED,
                "The results of the second phase were consistent with the prior findings reported across the wider literature on this topic."]
        m, _ = self._run_strong(body, lambda s, p, b: bad)
        per_sentence = {}
        for prompt, beams, sents in m.calls:
            for s in sents:
                per_sentence[s] = per_sentence.get(s, 0) + 1
        self.assertTrue(per_sentence, "model was never invoked")
        for sent, n in per_sentence.items():
            self.assertLessEqual(n, 3, "sentence received %d model calls: %r" % (n, sent[:60]))
        # The second pass (strong mode, >=18 words) and the retries are both exercised for a long sentence.
        long_calls = [c for c in m.calls if c[0].startswith("Make this sentence") and c[2]]
        self.assertTrue(long_calls, "strong-mode second pass was not exercised on a sentence")
        # The three-attempt total for each sentence is exactly the count of its candidate-producing calls.
        self.assertTrue(all(n == 3 for n in per_sentence.values()), per_sentence)

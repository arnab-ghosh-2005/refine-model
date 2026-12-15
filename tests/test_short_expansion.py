"""Short-sentence expansion (opt-in, Config.short_expand). Sentences under 12 words in a short paragraph are
expanded to 12-30 words by the rewrite model, then validated. A stub model is used, so these tests check the
gates and the pipeline, not the language quality of any real model."""
import os, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "engine"))
import refine_engine as E  # noqa: E402
from docx import Document  # noqa: E402

INCOMPLETE = "Which makes the result weak."  # short incomplete fragment (eligible)
SHORT = "Results were significant."          # 3 words, short paragraph
NUMBERED = "The effect was 4.5 times larger in 2019."   # 8 words, carries a number
CITED = "Smith (2019) reported the effect."      # 5 words, carries a citation

LONG_OK = ("Results were significant in the final analysis of the trial data collected from the study sites.")  # no added quantity or qualifier word


class StubRW:
    """Returns a fixed expansion for each input; records calls for invocation counting."""
    def __init__(self, mapping):
        self.mapping, self.calls = mapping, []

    def rewrite(self, texts, prompt, sections=None, beams=None, **kw):
        self.calls.append(list(texts))
        return [self.mapping.get(t, t) for t in texts]


class StubBackends:
    """Minimal backend: the model is the stub; no language tool, NLI or similarity model."""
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


def run(paras, mapping, short_expand=True, words_limit=None):
    tmp = tempfile.mkdtemp()
    src = os.path.join(tmp, "in.docx")
    d = Document()
    d.add_heading("1. Introduction", 1)
    for t in paras:
        d.add_paragraph(t)
    d.save(src)
    cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0, use_languagetool=False,
                   use_model_rewrite=True, intensity="medium", citation_policy="STANDARD",
                   structural_edits=False, short_expand=short_expand)
    stub = StubRW(mapping)
    backends = StubBackends(stub)
    r = E.refine_file(src, tempfile.mkdtemp(), cfg, backends, log=lambda *a: None)
    out = Document(r["docx"])
    texts = [p.text for p in out.paragraphs if p.text.strip() and not p.text.startswith("1. ")]
    return r, texts, stub


class ExpansionGateTests(unittest.TestCase):
    def cfg(self):
        return E.Config(use_model_rewrite=False)

    def test_under_twelve_is_refused(self):
        ok, why = E.expansion_gate(SHORT, "Results were significant.", self.cfg())
        self.assertFalse(ok)
        self.assertIn("still under 12", why)

    def test_over_thirty_is_refused(self):
        long = " ".join(["word"] * 31) + "."
        ok, why = E.expansion_gate(SHORT, long, self.cfg())
        self.assertFalse(ok)
        self.assertIn("over 30", why)

    def test_twelve_to_thirty_is_accepted(self):
        ok, _ = E.expansion_gate(SHORT, LONG_OK, self.cfg())
        self.assertTrue(ok)

    def test_added_quantity_word_is_refused(self):
        # "all" / "three" are quantity words: the existing qualifier rule refuses an added quantity.
        cand = "Results were significant across all three sites in the final analysis of the trial data collected."
        ok, why = E.expansion_gate(SHORT, cand, self.cfg())
        self.assertFalse(ok)
        self.assertIn("qualifier", why)

    def test_dropped_number_is_refused(self):
        cand = "The effect was considerably larger than expected across the three study sites in the analysis."
        ok, why = E.expansion_gate(NUMBERED, cand, self.cfg())
        self.assertFalse(ok)

    def test_dropped_citation_is_refused(self):
        cand = "A previous study by a research group reported a strong effect in the same population of adults."
        ok, _ = E.expansion_gate(CITED, cand, self.cfg())
        self.assertFalse(ok)


class ShortExpansionPipelineTests(unittest.TestCase):
    def test_flag_off_by_default(self):
        self.assertFalse(E.Config().short_expand)

    def test_flag_off_never_calls_the_model_for_short_text(self):
        r, texts, stub = run([SHORT], {SHORT: LONG_OK}, short_expand=False)
        self.assertNotIn(LONG_OK, texts)
        self.assertIn(SHORT, texts)
        self.assertFalse(any(SHORT in call for call in stub.calls))

    def test_valid_expansion_is_written_back(self):
        # An incomplete short sentence (relative fragment) is the eligible case; the valid expansion is written back.
        r, texts, stub = run([INCOMPLETE], {INCOMPLETE: LONG_OK})
        self.assertIn(LONG_OK, texts)
        applied = [e for e in r["edits"] if e.label == "Short sentence expanded" and e.status == "Applied"]
        self.assertTrue(applied)

    def test_concise_complete_sentence_never_sent_to_model(self):
        # Length alone is not a reason to expand: a short, complete, correct sentence is left alone.
        r, texts, stub = run([SHORT], {SHORT: LONG_OK})
        self.assertIn(SHORT, texts)
        self.assertFalse(any(SHORT in call for call in stub.calls))

    def test_rejected_expansion_leaves_sentence_unchanged(self):
        too_long = " ".join(["word"] * 31) + "."
        r, texts, _ = run([SHORT], {SHORT: too_long})
        self.assertIn(SHORT, texts)
        self.assertFalse(any(t == too_long for t in texts))

    def test_long_sentence_is_not_touched(self):
        r, texts, stub = run([LONG_OK], {LONG_OK: "something else entirely here."})
        self.assertIn(LONG_OK, texts)
        self.assertFalse(any(LONG_OK in call for call in stub.calls))


if __name__ == "__main__":
    unittest.main()

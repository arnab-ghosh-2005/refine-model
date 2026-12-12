"""Task 6: bounded model retries. A failed first attempt is retried up to two more times with targeted prompts,
each attempt passing the same gates. Offline, stub rewriter. Run from service/."""
import os, sys, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))
sys.path.insert(0, os.path.join(HERE, ".."))
import refine_engine as E  # noqa: E402
from docx import Document  # noqa: E402

ORIG = "The model was trained on 500 labelled samples from the ConnectTel archive."
BAD = "The model was trained on 500 labelled samples."           # drops "from the ConnectTel archive" (gate fails)
GOOD = "The model was trained on 500 labelled samples from the ConnectTel archive, as described."  # keeps every protected item


class StubRewriter:
    """First call (beam 1, original prompt) and beam 4 attempt return BAD; the minimal-edit prompt returns GOOD."""
    rw = object()
    lt = None
    nli = None
    rewrite_all = False
    status = {}

    def __init__(self):
        self.prompts = []

    def rewrite(self, sents, prompt, sections=None, beams=1):
        self.prompts.append((prompt[:20], beams))
        if prompt.startswith("Make the smallest"):
            return [GOOD] * len(sents)
        return [BAD] * len(sents)

    def similarity(self, A, B):
        return [0.99] * len(A)

    def entailment(self, A, B):
        return [0.95] * len(A)

    def lt_matches(self, s):
        return []


def run_model(stub):
    tmp = tempfile.mkdtemp()
    src = os.path.join(tmp, "in.docx")
    d = Document()
    d.add_heading("1. Introduction", 1)
    d.add_paragraph(ORIG)
    d.save(src)
    cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0, use_languagetool=False,
                   use_model_rewrite=True, intensity="medium", citation_policy="STANDARD")
    r = E.refine_file(src, tempfile.mkdtemp(), cfg, stub, log=lambda *a: None)
    return r, [p.text for p in Document(r["docx"]).paragraphs]


class BoundedRetry(unittest.TestCase):
    def test_third_attempt_succeeds_and_reaches_docx(self):
        stub = StubRewriter()
        r, texts = run_model(stub)
        applied = [e for e in r["edits"] if e.status == "Applied"]
        self.assertEqual(len(applied), 1)
        self.assertTrue(applied[0].kind.endswith("(model)"))
        self.assertIn("retry 3", applied[0].label)
        self.assertIn(GOOD, texts)
        self.assertNotIn(BAD, texts)

    def test_attempts_are_bounded_to_three(self):
        stub = StubRewriter()
        stub.rewrite = lambda sents, prompt, sections=None, beams=1: (stub.prompts.append((prompt[:20], beams))
                                                                      or [BAD] * len(sents))
        r, texts = run_model(stub)
        self.assertLessEqual(len(stub.prompts), 3)
        self.assertIn(ORIG, texts)                     # all attempts failed: original preserved
        self.assertFalse([e for e in r["edits"] if e.status == "Applied" and e.kind.endswith("(model)")])


if __name__ == "__main__":
    unittest.main()

"""Targeted retry for LanguageTool rule edits. A later alternative is applied when the first fails the cheap gate.
Offline stub, DOCX-level. Run from service/."""
import os, sys, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))
sys.path.insert(0, os.path.join(HERE, ".."))
import refine_engine as E  # noqa: E402
from docx import Document  # noqa: E402

SENT = "The team reviewed 500 samples, which was enough for the study, and reviwed later."


class ScriptedLT:
    """Returns one LanguageTool-style match on the word 'reviwed' with a list of alternatives."""
    def __init__(self, repl):
        self.repl = repl
        self.status = {}

    def matches(self, s):
        i = s.find("reviwed")
        if i < 0:
            return []
        return [dict(offset=i, length=7, repl=self.repl, rule="MORFOLOGIK_RULE_EN_GB", cat="TYPOS",
                     type="misspelling", msg="Possible spelling mistake")]


class Stub:
    rw = None
    nli = None
    rewrite_all = False

    def __init__(self, repl):
        self.lt = object()
        self._lt = ScriptedLT(repl)
        self.status = {}

    def lt_matches(self, s):
        return self._lt.matches(s)

    def rewrite(self, s, p, sections=None, beams=1):
        return [None] * len(s)

    def similarity(self, A, B):
        return [1.0] * len(A)

    def entailment(self, A, B):
        return [1.0] * len(A)


def run_lt(repl):
    tmp = tempfile.mkdtemp()
    src = os.path.join(tmp, "in.docx")
    d = Document()
    d.add_heading("1. Introduction", 1)
    d.add_paragraph(SENT)
    d.save(src)
    cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0, use_model_rewrite=False,
                   intensity="medium", citation_policy="STANDARD")
    r = E.refine_file(src, tempfile.mkdtemp(), cfg, Stub(repl), log=lambda *a: None)
    return r, [p.text for p in Document(r["docx"]).paragraphs]


class RuleRetry(unittest.TestCase):
    def test_typo_fixed_on_first_alternative(self):
        r, texts = run_lt(["reviewed"])
        self.assertIn("The team reviewed 500 samples, which was enough for the study, and reviewed later.", texts)

    def test_first_alternative_rejected_later_alternative_applied(self):
        # First alternative is a multi-word phrase, which the typo guard refuses; the loop moves on to the
        # later, similar single-word alternative and applies it as a retry.
        r, texts = run_lt(["reviewed 1", "reviewed"])
        applied = [e for e in r["edits"] if e.status == "Applied" and e.kind.startswith("Grammar")]
        self.assertEqual(len(applied), 1)
        self.assertIn("retry 2", applied[0].label)
        self.assertIn("and reviewed later.", " ".join(texts))

    def test_all_alternatives_rejected_original_kept(self):
        r, texts = run_lt(["reviewed 1", "reviewed 2", "reviewed 3"])
        self.assertFalse([e for e in r["edits"] if e.status == "Applied" and e.kind.startswith("Grammar")])
        self.assertIn(SENT, texts)


if __name__ == "__main__":
    unittest.main()

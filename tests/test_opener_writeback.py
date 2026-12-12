"""End-to-end: the participial opener reaches the saved DOCX. Offline (stub backends). Run from service/."""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))
sys.path.insert(0, os.path.join(HERE, ".."))

import refine_engine as E  # noqa: E402
from docx import Document  # noqa: E402

MANDATORY = ("Used together, the three types of analytics support ConnectTel’s strategic decisions "
             "more effectively than any one alone.")
EXPECTED = ("The combined use of the three types of analytics supports ConnectTel’s strategic decisions "
            "more effectively than any one alone.")


class NoModel:
    rw = None
    lt = None
    nli = None
    rewrite_all = False
    status = {}

    def rewrite(self, s, p, sections=None, beams=1):
        return [None] * len(s)

    def similarity(self, A, B):
        return [1.0] * len(A)

    def entailment(self, A, B):
        return [1.0] * len(A)

    def lt_matches(self, s):
        return []


def run(paragraphs):
    tmp = tempfile.mkdtemp()
    src = os.path.join(tmp, "in.docx")
    d = Document()
    for kind, text in paragraphs:
        if kind == "h":
            d.add_heading(text, 1)
        else:
            d.add_paragraph(text)
    d.save(src)
    cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0,
                   use_languagetool=False, use_model_rewrite=False, intensity="medium", citation_policy="STANDARD")
    r = E.refine_file(src, tempfile.mkdtemp(), cfg, NoModel(), log=lambda *a: None)
    return r, [p.text for p in Document(r["docx"]).paragraphs]


class ParticipialWriteback(unittest.TestCase):
    def test_mandatory_example_reaches_docx(self):
        _, texts = run([("h", "1. Introduction"), ("p", MANDATORY)])
        self.assertIn(EXPECTED, texts)
        self.assertNotIn(MANDATORY, texts)

    def test_heading_is_not_changed(self):
        _, texts = run([("h", "Used together, the analytics"), ("p", MANDATORY)])
        self.assertEqual(texts[0], "Used together, the analytics")

    def test_retry_attempt_is_recorded_in_edits(self):
        r, _ = run([("h", "1. Introduction"), ("p", MANDATORY)])
        kinds = [e.kind for e in r["edits"] if e.status == "Applied"]
        self.assertTrue(any(k.startswith("Sentence opener (retry 1)") for k in kinds))


if __name__ == "__main__":
    unittest.main()

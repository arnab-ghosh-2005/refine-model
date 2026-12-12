"""Task 5 integration: citation placement is classified inside refine_file (Flags), reported only, and the DOCX keeps every
citation byte-identical. Positive (mid-sentence reported), negative (sentence-final not reported). Run from service/."""
import os, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))
import refine_engine as E  # noqa: E402
from test_opener_writeback import run  # noqa: E402
from docx import Document  # noqa: E402
import tempfile  # noqa: E402

MID = "The desk-based study (Kapoor, 2024) found a clear effect on local trust."
FINAL = "The effect on local trust was large (Smith, 2020)."


def flags_for(paragraphs):
    tmp = tempfile.mkdtemp()
    src = os.path.join(tmp, "in.docx")
    d = Document()
    for kind, text in paragraphs:
        (d.add_heading(text, 1) if kind == "h" else d.add_paragraph(text))
    d.save(src)
    cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0, use_languagetool=False,
                   use_model_rewrite=False, intensity="medium", citation_policy="STANDARD")
    captured = {}
    orig_write = E.write_report

    def spy(xlsx, in_path, out_docx, doc, jobs, edits, flags, integrity, cfg_, meta):
        captured["flags"] = flags
        return orig_write(xlsx, in_path, out_docx, doc, jobs, edits, flags, integrity, cfg_, meta)

    E.write_report = spy
    try:
        r = E.refine_file(src, tempfile.mkdtemp(), cfg, __import__("test_opener_writeback").NoModel(),
                          log=lambda *a: None)
    finally:
        E.write_report = orig_write
    texts = [p.text for p in Document(r["docx"]).paragraphs]
    return captured.get("flags", []), texts


class CitationPlacementPipeline(unittest.TestCase):
    def test_mid_sentence_citation_reported_and_not_moved(self):
        flags, texts = flags_for([("h", "1. Introduction"), ("p", MID)])
        kinds = [f.kind for f in flags]
        self.assertIn("Citation placement (report only)", kinds)
        self.assertIn(MID, texts)            # DOCX keeps the citation where it was

    def test_sentence_final_citation_not_reported(self):
        flags, texts = flags_for([("h", "1. Introduction"), ("p", FINAL)])
        self.assertNotIn("Citation placement (report only)", [f.kind for f in flags])
        self.assertIn(FINAL, texts)


if __name__ == "__main__":
    unittest.main()

"""Offline citation-correction tests. Run from service/:  python -m unittest discover -s tests -v
No network: Gemini is replaced by a deterministic stub and Crossref checks are disabled."""
import os
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))

from docx import Document  # noqa: E402
import refine_engine as E  # noqa: E402

REFS = [
    "Thakran, A. (2026). Battery workforce development. Journal X.",
    "Polekar, R. and Lodha, S. (2024). Co-authored study of barriers. Journal Y.",
    "Polekar, R. (2024). Solo paper on hiring. Journal Z.",
    "Lodha, S. (2024). Separate paper on training. Journal W.",
]


class StubBackend:
    """Deterministic stand-in for Gemini: never rewrites, scores everything as meaning-preserving."""
    def __init__(self):
        self.lt = None
        self.rw = None
        self.rewrite_all = False
        self.status = {}
        self.nli = None

    def similarity(self, A, B):
        return [1.0] * len(A)

    def entailment(self, A, B):
        return [1.0] * len(A)

    def lt_matches(self, s):
        return []


def fix(text, style="Harvard"):
    out, changes, unresolved = E.correct_citations(text, REFS, style)
    return out, changes, unresolved


class CorrectionRules(unittest.TestCase):
    # ---- positive: malformed citations -------------------------------------------------
    def test_nested_etal_thakran(self):
        self.assertEqual(fix("(Thakran (2026) et al., 2026)")[0], "(Thakran et al., 2026)")

    def test_nested_etal_inside_sentence(self):
        out, _, _ = fix("(Thakran (2026) et al., 2026) and the growing employment in the battery sector")
        self.assertEqual(out, "(Thakran et al., 2026) and the growing employment in the battery sector")

    def test_polekar_lodha_coauthors_merged(self):
        out, _, _ = fix("(Polekar (2024) and Lodha, 2024)")
        self.assertEqual(out, "(Polekar and Lodha, 2024)")

    def test_polekar_lodha_not_merged_without_coauthor_reference(self):
        refs = ["Polekar, R. (2024). Solo. J.", "Lodha, S. (2024). Other. J."]
        out, _, _ = E.correct_citations("(Polekar (2024) and Lodha, 2024)", refs, "Harvard")
        self.assertEqual(out, "(Polekar, 2024; Lodha, 2024)")

    def test_apa_uses_ampersand(self):
        out, _, _ = fix("(Polekar (2024) and Lodha, 2024)", style="APA 7th")
        self.assertEqual(out, "(Polekar & Lodha, 2024)")

    def test_duplicate_year_removed(self):
        self.assertEqual(fix("(Smith, 2020, 2020)")[0], "(Smith, 2020)")

    # ---- negative: must not change -------------------------------------------------------
    def test_correct_harvard_unchanged(self):
        t = "This is shown elsewhere (Polekar and Lodha, 2024)."
        self.assertEqual(fix(t)[0], t)

    def test_correct_apa_unchanged(self):
        t = "This is shown elsewhere (Polekar & Lodha, 2024)."
        self.assertEqual(fix(t, "APA 7th")[0], t)

    def test_narrative_citation_unchanged(self):
        t = "Raj and Vangala (2026) identify several barriers to digital transformation."
        self.assertEqual(fix(t)[0], t)

    def test_year_suffixes_preserved(self):
        t = "Growth was reported (Smith, 2024a; Smith, 2024b)."
        self.assertEqual(fix(t)[0], t)

    def test_mismatched_nested_year_not_changed_and_reported(self):
        t = "(Thakran (2026) et al., 2025)"
        out, changes, unresolved = fix(t)
        self.assertEqual(out, t)
        self.assertEqual(changes, [])
        self.assertEqual(len(unresolved), 1)

    def test_style_detection(self):
        self.assertEqual(E.detect_citation_style(["(Polekar & Lodha, 2024)", "(Smith & Jones, 2020)"]), "APA 7th")
        self.assertEqual(E.detect_citation_style(["(Polekar and Lodha, 2024)"]), "Harvard")

    def test_idempotent(self):
        once, _, _ = fix("(Thakran (2026) et al., 2026) and (Polekar (2024) and Lodha, 2024)")
        twice, changes, _ = fix(once)
        self.assertEqual(twice, once)
        self.assertEqual(changes, [])


class DocxWriteback(unittest.TestCase):
    def _make(self, paras, path):
        d = Document()
        d.add_heading("1. Introduction", 1)
        for t in paras:
            d.add_paragraph(t)
        d.add_heading("References", 1)
        for r in REFS:
            d.add_paragraph(r)
        d.save(path)

    def _refine(self, src):
        out_dir = tempfile.mkdtemp()
        cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0, use_languagetool=False)
        return E.refine_file(src, out_dir, cfg, StubBackend(), log=lambda *a: None)

    def test_corrections_written_into_final_docx(self):
        d = tempfile.mkdtemp()
        src = os.path.join(d, "in.docx")
        self._make([
            "Battery employment is growing rapidly across the region (Thakran (2026) et al., 2026) and the "
            "growing employment in the battery sector remains a key policy issue.",
            "Digital transformation is slowed by several barriers in many firms (Polekar (2024) and Lodha, 2024).",
        ], src)
        r = self._refine(src)
        texts = [p.text for p in Document(r["docx"]).paragraphs]
        joined = "\n".join(texts)
        self.assertIn("(Thakran et al., 2026)", joined)
        self.assertIn("(Polekar and Lodha, 2024)", joined)
        self.assertNotIn("(2026) et al.", joined)
        self.assertNotIn("(2024) and Lodha", joined)
        self.assertTrue(all(i["passed"] for i in r["integrity"]), r["integrity"])
        with zipfile.ZipFile(r["docx"]) as z:
            self.assertIn("word/document.xml", z.namelist())

    def test_idempotent_on_refined_document(self):
        d = tempfile.mkdtemp()
        src = os.path.join(d, "in.docx")
        self._make(["Growth was reported (Thakran (2026) et al., 2026) in the sector today."], src)
        first = self._refine(src)
        second = self._refine(first["docx"])
        corr = [e for e in second["edits"] if e.kind == "Citation correction"]
        self.assertEqual(corr, [])
        self.assertTrue(all(i["passed"] for i in second["integrity"]))


if __name__ == "__main__":
    unittest.main()


class ThreePlusAuthorsTests(unittest.TestCase):
    def test_parenthetical_three_authors_uses_et_al(self):
        txt = "ROAS can mislead (Gordon, Moakler and Zettelmeyer, 2023)."
        new, changes, _ = E.correct_citations(txt, REFS, "Harvard")
        self.assertEqual(new, "ROAS can mislead (Gordon et al., 2023).")
        self.assertEqual(len(changes), 1)

    def test_narrative_three_authors_uses_et_al(self):
        txt = "Gordon, Moakler and Zettelmeyer (2023) show large errors."
        new, _, _ = E.correct_citations(txt, REFS, "Harvard")
        self.assertEqual(new, "Gordon et al. (2023) show large errors.")

    def test_apa_ampersand_three_authors(self):
        txt = "Errors were large (Gordon, Moakler & Zettelmeyer, 2023)."
        new, _, _ = E.correct_citations(txt, REFS, "APA 7th")
        self.assertEqual(new, "Errors were large (Gordon et al., 2023).")

    def test_two_authors_unchanged(self):
        txt = "Shown earlier (Polekar and Lodha, 2024) and Lodha and Polekar (2024)."
        new, changes, _ = E.correct_citations(txt, REFS, "Harvard")
        self.assertEqual(new, txt)
        self.assertEqual(changes, [])

    def test_idempotent(self):
        txt = "(Gordon, Moakler and Zettelmeyer, 2023)"
        once, _, _ = E.correct_citations(txt, REFS, "Harvard")
        twice, changes, _ = E.correct_citations(once, REFS, "Harvard")
        self.assertEqual(twice, once)
        self.assertEqual(changes, [])


if __name__ == "__main__":
    unittest.main()


class DiscourseWordTests(unittest.TestCase):
    def test_discourse_word_not_treated_as_author(self):
        txt = "However, Sharif and Saleem (2024) argued that internal controls matter."
        new, changes, _ = E.correct_citations(txt, REFS, "Harvard")
        self.assertEqual(new, txt)
        self.assertEqual(changes, [])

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
    # Default: author names are preserved (house style is auto-detected, not explicitly required).
    def test_default_preserves_three_author_names_parenthetical(self):
        txt = "ROAS can mislead (Gordon, Moakler and Zettelmeyer, 2023)."
        new, changes, _ = E.correct_citations(txt, REFS, "Harvard")
        self.assertEqual(new, txt)
        self.assertEqual(changes, [])

    def test_default_preserves_three_author_names_narrative(self):
        txt = "Gordon, Moakler and Zettelmeyer (2023) show large errors."
        new, _, _ = E.correct_citations(txt, REFS, "Harvard")
        self.assertEqual(new, txt)

    # Explicit opt-in: abbreviation to "et al." when the style is explicitly required.
    def test_opt_in_parenthetical_three_authors_uses_et_al(self):
        txt = "ROAS can mislead (Gordon, Moakler and Zettelmeyer, 2023)."
        new, changes, _ = E.correct_citations(txt, REFS, "Harvard", shorten_three_authors=True)
        self.assertEqual(new, "ROAS can mislead (Gordon et al., 2023).")
        self.assertEqual(len(changes), 1)

    def test_opt_in_narrative_three_authors_uses_et_al(self):
        txt = "Gordon, Moakler and Zettelmeyer (2023) show large errors."
        new, _, _ = E.correct_citations(txt, REFS, "Harvard", shorten_three_authors=True)
        self.assertEqual(new, "Gordon et al. (2023) show large errors.")

    def test_opt_in_apa_ampersand_three_authors(self):
        txt = "Errors were large (Gordon, Moakler & Zettelmeyer, 2023)."
        new, _, _ = E.correct_citations(txt, REFS, "APA 7th", shorten_three_authors=True)
        self.assertEqual(new, "Errors were large (Gordon et al., 2023).")

    def test_two_authors_unchanged(self):
        txt = "Shown earlier (Polekar and Lodha, 2024) and Lodha and Polekar (2024)."
        new, changes, _ = E.correct_citations(txt, REFS, "Harvard")
        self.assertEqual(new, txt)
        self.assertEqual(changes, [])

    def test_idempotent(self):
        txt = "(Gordon, Moakler and Zettelmeyer, 2023)"
        once, _, _ = E.correct_citations(txt, REFS, "Harvard", shorten_three_authors=True)
        twice, changes, _ = E.correct_citations(once, REFS, "Harvard", shorten_three_authors=True)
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


class SuffixDocxWriteback(unittest.TestCase):
    def test_suffix_removed_in_body_and_reference_list_docx(self):
        d = tempfile.mkdtemp()
        src = os.path.join(d, "in.docx")
        doc = Document()
        doc.add_heading("1. Introduction", 1)
        doc.add_paragraph("Battery employment is growing across the region (Buckley et al., 2023a) and the "
                          "growing employment in the battery sector remains a key policy issue.")
        doc.add_heading("References", 1)
        doc.add_paragraph("Buckley, P. J., et al. (2023a). Battery supply chains. Journal A.")
        doc.add_paragraph("Thakran, A. (2026). Battery workforce development. Journal X.")
        doc.save(src)
        out_dir = tempfile.mkdtemp()
        cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0, use_languagetool=False)
        r = E.refine_file(src, out_dir, cfg, StubBackend(), log=lambda *a: None)
        joined = "\n".join(p.text for p in Document(r["docx"]).paragraphs)
        self.assertIn("(Buckley et al., 2023)", joined)
        self.assertNotIn("2023a", joined)
        self.assertIn("Buckley, P. J., et al. (2023). Battery supply chains.", joined)
        self.assertTrue(all(i["passed"] for i in r["integrity"]), r["integrity"])
        self.assertTrue([e for e in r["edits"] if e.label == E.SUFFIX_CATEGORY])


if __name__ == "__main__":
    unittest.main()


class YearSuffixTests(unittest.TestCase):
    """Citation Year Suffix Normalisation: deterministic plan + reference-list sync."""
    SUFFIX_REFS = [
        "Buckley, P. J., et al. (2023a). Battery supply chains. Journal A.",
        "Smith, J. (2024b). Second Smith paper. Journal B.",
        "Smith, J. (2024a). First Smith paper. Journal B.",
        "Jones, K. (2023b). Jones paper. Journal C.",
        "Ahmed, S., et al. (2026a). Ahmed study. Journal D.",
        "Johnson, L. (2025c). Johnson paper. Journal E.",
        "Vimal, R. (2026). Single Vimal paper. Journal F.",
        "Gordon, A., Moakler, R. and Zettelmeyer, F. (2023). ROAS paper. Journal G.",
        "Nadia, T. (2020a). Duplicate A. Journal H.",
        "Nadia, T. (2020b). Duplicate B. Journal H.",
    ]

    def _run(self, body):
        """Run plan + apply + sync exactly as Phase 0 does, on plain strings."""
        ref_items = list(enumerate(self.SUFFIX_REFS))
        plan = E.build_suffix_plan(body, ref_items)
        out, changes, unresolved = [], [], []
        for t in body:
            out.append(E._apply_suffix_plan(t, plan, changes, unresolved))
        synced = {d["ref_idx"]: E.strip_ref_year_suffix(self.SUFFIX_REFS[d["ref_idx"]], d["sfx"])
                  for d in plan.values() if d["remove"]}
        return out, changes, unresolved, synced

    # 1-3. unnecessary suffixes a, b, c
    def test_unnecessary_suffix_a(self):
        out, ch, _, synced = self._run(["Growth is reported (Buckley et al., 2023a)."])
        self.assertEqual(out, ["Growth is reported (Buckley et al., 2023)."])
        self.assertEqual(len(ch), 1)
        self.assertEqual(synced[0], "Buckley, P. J., et al. (2023). Battery supply chains. Journal A.")

    def test_unnecessary_suffix_b_with_single_publication(self):
        out, _, _, _ = self._run(["The lab (Vimal, 2026) and also Jones (2023b) differ."])
        self.assertEqual(out, ["The lab (Vimal, 2026) and also Jones (2023) differ."])

    def test_unnecessary_suffix_c_narrative(self):
        out, _, _, _ = self._run(["Johnson (2025c) argues the point."])
        self.assertEqual(out, ["Johnson (2025) argues the point."])

    # 4. other alphabetical suffixes
    def test_other_alphabetical_suffixes(self):
        out, _, _, _ = self._run(["Reported widely (Ahmed et al., 2026a)."])
        self.assertEqual(out, ["Reported widely (Ahmed et al., 2026)."])

    # 5. multiple citations in one bracket
    def test_multiple_citations_in_one_bracket(self):
        out, _, _, _ = self._run(["Growth was reported (Jones, 2023b; Vimal, 2026)."])
        self.assertEqual(out, ["Growth was reported (Jones, 2023; Vimal, 2026)."])

    # 6. narrative citations
    def test_narrative_citation_suffix(self):
        out, _, _, _ = self._run(["Buckley et al. (2023a) show large effects."])
        self.assertEqual(out, ["Buckley et al. (2023) show large effects."])

    # 7. corporate author: no reference entry matches, so suffix is kept and reported
    def test_corporate_author_suffix_kept(self):
        out, _, unresolved, _ = self._run(["Figures from the agency (Eurostat, 2024a) are used."])
        self.assertEqual(out, ["Figures from the agency (Eurostat, 2024a) are used."])
        self.assertEqual(len(unresolved), 1)

    # 9. legitimate same-author, same-year publications keep their suffixes
    def test_same_author_same_year_kept(self):
        out, _, unresolved, synced = self._run(["Both appear (Smith, 2024a; Smith, 2024b)."])
        self.assertEqual(out, ["Both appear (Smith, 2024a; Smith, 2024b)."])
        self.assertEqual(synced, {})
        self.assertEqual(len(unresolved), 2)

    # 11. ambiguous references are never merged
    def test_ambiguous_entries_not_merged(self):
        refs = [(0, "Nadia, T. (2020a). First. J."), (1, "Nadia, T. (2020b). Second. J.")]
        plan = E.build_suffix_plan(["(Nadia, 2020a) and (Nadia, 2020b)"], refs)
        self.assertTrue(all(not d["remove"] for d in plan.values()))

    # 12. correct citations unchanged
    def test_correct_citation_unchanged(self):
        t = "This is shown elsewhere (Vimal, 2026)."
        out, ch, _, _ = self._run([t])
        self.assertEqual(out, [t])
        self.assertEqual(ch, [])

    # 13. technical identifiers unchanged
    def test_identifiers_unchanged(self):
        t = "Version 2023a of the tool, DOI 10.1000/xyz2023a and v2.0a are noted."
        out, ch, _, _ = self._run([t])
        self.assertEqual(out, [t])
        self.assertEqual(ch, [])

    # 8/16. sync and repeat stability
    def test_repeated_plan_is_stable(self):
        once, _, _, _ = self._run(["Growth (Buckley et al., 2023a) and Johnson (2025c)."])
        twice, ch, _, _ = self._run(once)
        self.assertEqual(twice, once)
        self.assertEqual(ch, [])

    # Three-authour / corporate forms are covered by the rules above; this checks the 10. university restriction
    # path: a suffix is removed only when the reference entry allows it, never by guessing.
    def test_reference_without_suffix_keeps_text_suffix(self):
        refs = [(0, "Vimal, R. (2026). Only paper. J.")]
        plan = E.build_suffix_plan(["(Vimal, 2026a)"], refs)
        self.assertFalse(plan[("Vimal", "2026")]["remove"])


class MalformedAndDuplicateCitationTests(unittest.TestCase):
    def test_unbracketed_multi_citation_is_bracketed_without_duplication(self):
        text = "Reflective Questions of Experience, Interpretation and Action are connected to this paper by Rolfe et al., 2025; UWA, 2026 (Rolfe et al., 2025) (UWA, 2026)."
        out, changes, unresolved = E.correct_citations(text, [], "Harvard")
        self.assertEqual(out, "Reflective Questions of Experience, Interpretation and Action are connected to this paper by Rolfe et al. (2025) and UWA (2026).")
        self.assertTrue(changes)
        self.assertEqual(unresolved, [])

    def test_saved_docx_has_no_malformed_or_duplicate_citation_tail(self):
        d = tempfile.mkdtemp()
        src = os.path.join(d, "in.docx")
        self.assertTrue(os.path.isdir(d))
        doc = Document()
        doc.add_heading("1. Introduction", 1)
        doc.add_paragraph("Reflective Questions are connected by Rolfe et al., 2025; UWA, 2026 (Rolfe et al., 2025) (UWA, 2026).")
        doc.save(src)
        cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0, use_languagetool=False,
                       use_model_rewrite=False)
        result = E.refine_file(src, tempfile.mkdtemp(), cfg, StubBackend(), log=lambda *a: None)
        saved = Document(result["docx"])
        body = " ".join(p.text for p in saved.paragraphs)
        self.assertNotIn("2025; UWA", body)
        self.assertNotIn("(Rolfe et al., 2025) (UWA, 2026)", body)
        structure = [i for i in result["integrity"] if i["check"] == "Saved DOCX citation structure"]
        self.assertEqual(len(structure), 1)
        self.assertTrue(structure[0]["passed"], structure[0])

    def test_same_identity_repeated_for_different_sentences_is_preserved(self):
        text = "Rolfe et al. (2025) describe reflection. Rolfe et al. (2025) define the action cycle."
        out, changes, _ = E.correct_citations(text, [], "Harvard")
        self.assertEqual(out, text)
        self.assertEqual(changes, [])

    def test_ambiguous_duplicate_context_is_not_merged_across_claims(self):
        text = "The first claim (Smith, 2020) is narrow, while the second claim (Smith, 2020) is separate."
        out, _, _ = E.correct_citations(text, [], "Harvard")
        self.assertEqual(out, text)


class NarrativeAuthorIdentityTests(unittest.TestCase):
    def test_complete_ordered_two_author_groups_are_restored(self):
        refs = [
            "Armstrong, C. and Taylor, D. (2023). Employee voice. Journal A.",
            "Alvesson, M. and Sveningsson, S. (2025). Cultural change. Journal B.",
        ]
        text = ("Armstrong and Taylor emphasize employee voice while Alvesson & Sveningsson focus on "
                "challenges of maintaining cultural change (Armstrong, 2023) (Alvesson, 2025).")
        out, changes, unresolved = E.correct_citations(text, refs, "Harvard")
        self.assertEqual(out, "Armstrong and Taylor (2023) emphasize employee voice while Alvesson and Sveningsson (2025) focus on challenges of maintaining cultural change.")
        self.assertEqual(len(changes), 2)
        self.assertEqual(unresolved, [])

    def test_missing_coauthor_is_not_invented(self):
        refs = ["Armstrong, C. (2023). Employee voice. Journal A."]
        text = "Armstrong and Taylor emphasize employee voice (Armstrong, 2023)."
        out, changes, unresolved = E.correct_citations(text, refs, "Harvard")
        self.assertEqual(out, text)
        self.assertEqual(changes, [])
        self.assertEqual(len(unresolved), 1)

    def test_same_year_duplicate_reference_is_ambiguous(self):
        refs = [
            "Armstrong, C. and Taylor, D. (2023). First. Journal A.",
            "Armstrong, C. and Taylor, D. (2023). Second. Journal B.",
        ]
        text = "Armstrong and Taylor emphasize employee voice (Armstrong, 2023)."
        out, changes, unresolved = E.correct_citations(text, refs, "Harvard")
        self.assertEqual(out, text)
        self.assertEqual(changes, [])
        self.assertEqual(len(unresolved), 1)

    def test_single_author_and_etal_are_preserved(self):
        refs = ["Smith, J. (2020). Single study. Journal A.", "Jones, K. et al. (2021). Group study. Journal B."]
        text = "Smith (2020) reports this. Jones et al. (2021) report that."
        out, changes, unresolved = E.correct_citations(text, refs, "Harvard")
        self.assertEqual(out, text)
        self.assertEqual(changes, [])
        self.assertEqual(unresolved, [])

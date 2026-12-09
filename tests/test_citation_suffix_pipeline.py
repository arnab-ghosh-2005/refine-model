"""Production-path regression tests for citation year-suffix normalisation.
Every test runs refine_file() on a real .docx and checks the saved DOCX, the Excel audit sheet and the JSON audit.
Run from service/:  python -m unittest discover -s tests -v   (offline; no Gemini, no Crossref, no LanguageTool)."""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))

from docx import Document  # noqa: E402
from openpyxl import load_workbook  # noqa: E402
import refine_engine as E  # noqa: E402


class Stub:
    """No-op backend: never rewrites, scores everything as meaning-preserving."""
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


class RestoringStub(Stub):
    """Simulates a model rewrite that puts removed suffixes back: every rewrite re-adds 'a' to 2023 citations."""
    def __init__(self):
        super().__init__()
        self.rw = object()

    def rewrite(self, sents, prompt, sections=None):
        out = []
        for s in sents:
            out.append(s.replace("(Buckley et al., 2023)", "(Buckley et al., 2023a)"))
        return out


REFS_BASE = [
    "Buckley, P. J., et al. (2023a). Battery supply chains. Journal A.",
    "Thakran, A. (2026). Battery workforce development. Journal X.",
]


def make_doc(path, body, refs):
    d = Document()
    d.add_heading("1. Introduction", 1)
    for t in body:
        d.add_paragraph(t)
    d.add_heading("References", 1)
    for r in refs:
        d.add_paragraph(r)
    d.save(path)


def run(body, refs=REFS_BASE, policy="AUTO", backends=None, intensity="medium"):
    tmp = tempfile.mkdtemp()
    src = os.path.join(tmp, "in.docx")
    make_doc(src, body, refs)
    cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0,
                   use_languagetool=False, citation_policy=policy, intensity=intensity)
    out = tempfile.mkdtemp()
    r = E.refine_file(src, out, cfg, backends or Stub(), log=lambda *a: None)
    doc = Document(r["docx"])
    body_txt = "\n".join(p.text for p in doc.paragraphs)
    return r, body_txt, doc


def ref_paras(doc):
    seen = False
    out = []
    for p in doc.paragraphs:
        if p.text.strip() == "References":
            seen = True
            continue
        if seen and p.text.strip():
            out.append(p.text)
    return out


class SuffixPipelineTests(unittest.TestCase):

    # 1. unique publication: suffix removed in text, reference synced, DOCX verified
    def test_01_unique_suffix_removed_and_reference_synced(self):
        r, txt, doc = run(["Battery growth is reported widely across the region (Buckley et al., 2023a) today."])
        self.assertIn("(Buckley et al., 2023)", txt)
        self.assertNotIn("2023a", txt)
        self.assertIn("Buckley, P. J., et al. (2023). Battery supply chains.", "\n".join(ref_paras(doc)))
        self.assertTrue(all(i["passed"] for i in r["integrity"]), r["integrity"])

    # 2. narrative citation form
    def test_02_narrative_suffix_removed(self):
        r, txt, _ = run(["Buckley et al. (2023a) show that large battery programmes change local labour markets."])
        self.assertIn("Buckley et al. (2023) show", txt)
        self.assertNotIn("2023a", txt)

    # 3. multiple citations in one bracket, one of them suffixed
    def test_03_multi_citation_bracket(self):
        r, txt, _ = run(["Growth was reported in several studies (Buckley et al., 2023a; Thakran, 2026) overall."])
        self.assertIn("(Buckley et al., 2023; Thakran, 2026)", txt)

    # 4. corporate author with no reference entry: suffix kept and reported Unresolved
    def test_04_corporate_author_kept_and_reported(self):
        r, txt, _ = run(["Official figures from the agency (Eurostat, 2024a) support the claim in this section."])
        self.assertIn("(Eurostat, 2024a)", txt)
        rows = [a for a in r["suffix_audit"] if a["original"] == "(Eurostat, 2024a)" or "Eurostat" in a["original"]]
        self.assertTrue(rows)
        self.assertTrue(all(a["classification"].startswith("Unresolved") for a in rows))

    # 5. distinct same-author same-year publications: both suffixes kept, classified as disambiguation
    def test_05_distinct_same_year_kept_as_disambiguation(self):
        refs = ["Smith, J. (2024a). First Smith paper. Journal B.",
                "Smith, J. (2024b). Second Smith paper. Journal B."]
        r, txt, _ = run(["Both studies agree on the point (Smith, 2024a; Smith, 2024b) in this context."], refs=refs)
        self.assertIn("(Smith, 2024a; Smith, 2024b)", txt)
        cls = {a["classification"] for a in r["suffix_audit"]}
        self.assertTrue(cls & {"Preserved — legitimate disambiguation", "Unresolved — reference identity uncertain"}
                        or r["suffix_counts"]["Preserved — legitimate disambiguation"] >= 1)

    # 6. identical duplicate reference entries are never merged; suffix kept and reported
    def test_06_identical_duplicates_not_merged(self):
        refs = ["Nadia, T. (2020a). Same paper. Journal H.", "Nadia, T. (2020a). Same paper. Journal H."]
        r, txt, doc = run(["The method is established (Nadia, 2020a) in this sector overall."], refs=refs)
        self.assertIn("(Nadia, 2020a)", txt)
        self.assertEqual(len(ref_paras(doc)), 2)

    # 7. no year suffix in reference list but suffix in text: kept, not invented
    def test_07_reference_without_suffix_kept(self):
        refs = ["Thakran, A. (2026). Battery workforce development. Journal X."]
        r, txt, doc = run(["Workforce programmes expand quickly (Thakran, 2026a) in several regions today."], refs=refs)
        self.assertIn("(Thakran, 2026a)", txt)
        self.assertEqual(ref_paras(doc), refs)

    # 8. suffix restored by a model rewrite is removed by the final pass, and reference stays in sync
    def test_08_final_pass_removes_suffix_restored_by_rewrite(self):
        body = ["Battery employment is growing rapidly across the region (Buckley et al., 2023a) and the "
                "growing employment in the battery sector remains a key policy issue."]
        r, txt, doc = run(body, backends=RestoringStub(), intensity="strong")
        # The protected-citation gate rejects the restoring rewrite, so the saved DOCX must not carry the suffix.
        self.assertNotIn("2023a", txt)
        self.assertIn("(Buckley et al., 2023)", txt)
        self.assertIn("Buckley, P. J., et al. (2023). Battery supply chains.", "\n".join(ref_paras(doc)))
        self.assertTrue(all(i["passed"] for i in r["integrity"]), r["integrity"])

    # 9. protected items (references, citations count) pass integrity after the suffix change
    def test_09_integrity_passes_after_suffix_change(self):
        r, _, _ = run(["Growth is reported widely in the sector (Buckley et al., 2023a) and elsewhere."])
        self.assertTrue(all(i["passed"] for i in r["integrity"]), r["integrity"])

    # 10. re-running on the refined DOCX makes no further suffix changes (idempotent)
    def test_10_second_run_is_stable(self):
        r1, _, _ = run(["Growth is reported widely in the sector (Buckley et al., 2023a) and elsewhere."])
        tmp = tempfile.mkdtemp()
        cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0, use_languagetool=False)
        r2 = E.refine_file(r1["docx"], tmp, cfg, Stub(), log=lambda *a: None)
        self.assertEqual([e for e in r2["edits"] if e.label == E.SUFFIX_CATEGORY], [])

    # 11. NO_SUFFIX policy classifies a disambiguation case as a university policy conflict
    def test_11_no_suffix_policy_labels_conflict(self):
        refs = ["Smith, J. (2024a). First Smith paper. Journal B.",
                "Smith, J. (2024b). Second Smith paper. Journal B."]
        r, _, _ = run(["Both studies agree on the point (Smith, 2024a; Smith, 2024b) in this context."],
                      refs=refs, policy="NO_SUFFIX")
        self.assertGreaterEqual(r["suffix_counts"]["Preserved — university policy conflict"], 1)

    # 12. Excel "Citation Suffix Audit" sheet matches the JSON audit row for row
    def test_12_excel_and_json_audit_consistent(self):
        r, _, _ = run(["Growth is reported widely in the sector (Buckley et al., 2023a) and elsewhere."])
        wb = load_workbook(r["report"])
        self.assertIn("Citation Suffix Audit", wb.sheetnames)
        ws = wb["Citation Suffix Audit"]
        excel_rows = [[c.value for c in row] for row in ws.iter_rows(min_row=2)]
        with open(r["audit"], encoding="utf-8") as f:
            js = json.load(f)
        self.assertEqual(len(excel_rows), len(js["citation_suffix_audit"]))
        self.assertEqual(excel_rows[0][1], js["citation_suffix_audit"][0]["original"])
        self.assertEqual(js["citation_policy"], "STANDARD")
        self.assertEqual(js["citation_compliance"]["requested"], "AUTO")

    # 13. verification status: each removal is confirmed present in the reopened saved DOCX
    def test_13_removals_verified_in_saved_docx(self):
        r, _, _ = run(["Growth is reported widely in the sector (Buckley et al., 2023a) and elsewhere."])
        removed = [a for a in r["suffix_audit"] if a["classification"] == "Removed — unnecessary"]
        self.assertTrue(removed)
        self.assertTrue(all(a["verification"] == "Verified in saved DOCX" for a in removed), removed)

    # 14. a source citation lost from a saved paragraph is restored and logged for review
    def test_14_missing_intext_citation_restored_from_source(self):
        source = "Battery growth is reported across the region (Buckley et al., 2023a) today."
        missing = "Battery growth is reported across the region today."
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "saved.docx")
        make_doc(path, [missing], REFS_BASE)
        saved = E.Docx(path)
        expected = {1: E.citation_inventory(source)}
        edits, ids = [], [0]
        def new_id():
            ids[0] += 1
            return ids[0]
        restored = E.restore_missing_intext_citations(
            saved, expected, {1: ("1. Introduction",)}, E.Config(), edits, new_id, log=lambda *a: None)
        self.assertEqual(len(restored), 1)
        self.assertIn("(Buckley et al., 2023a)", saved.paras[1].text)
        self.assertEqual(restored[0]["restored"], ["(Buckley et al., 2023a)"])
        self.assertTrue(edits[0].review == "Yes")

    # 15. normalising 2023a to 2023 is not considered a lost citation
    def test_15_suffix_normalisation_is_not_restored(self):
        source = "Battery growth is reported across the region (Buckley et al., 2023a) today."
        normalized = "Battery growth is reported across the region (Buckley et al., 2023) today."
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "saved.docx")
        make_doc(path, [normalized], REFS_BASE)
        saved = E.Docx(path)
        edits = []
        restored = E.restore_missing_intext_citations(
            saved, {1: E.citation_inventory(source)}, {1: ("1. Introduction",)}, E.Config(), edits,
            lambda: 1, log=lambda *a: None)
        self.assertEqual(restored, [])
        self.assertEqual(edits, [])


if __name__ == "__main__":
    unittest.main()

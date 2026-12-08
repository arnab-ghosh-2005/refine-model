"""Integration tests for citation policy (AUTO / STANDARD / NO_SUFFIX) and the final citation pass.
Every test runs refine_file() on a real .docx and checks the saved DOCX, the Excel workbook and the JSON audit.
Offline: no Gemini, no Crossref, no LanguageTool. Run from service/: python -m unittest discover -s tests -v"""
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

CLS_REMOVED = E.CLS_REMOVED
CLS_DISAMB = E.CLS_DISAMB
CLS_CONFLICT = E.CLS_CONFLICT
CLS_UNRESOLVED = E.CLS_UNRESOLVED


class Stub:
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


BASE_REFS = [
    "Buckley, P. J., et al. (2023a). Battery supply chains. Journal A.",
    "Thakran, A. (2026). Battery workforce development. Journal X.",
]
SMITH_REFS = [
    "Smith, J. (2024a). First Smith paper. Journal B.",
    "Smith, J. (2024b). Second Smith paper. Journal B.",
]
PARA_BUCKLEY = "Growth is reported widely across the region (Buckley et al., 2023a) and remains a key issue."


def make_doc(path, body, refs):
    d = Document()
    d.add_heading("1. Introduction", 1)
    for t in body:
        d.add_paragraph(t)
    d.add_heading("References", 1)
    for r in refs:
        d.add_paragraph(r)
    d.save(path)


def run(body, refs=BASE_REFS, policy="AUTO"):
    tmp = tempfile.mkdtemp()
    src = os.path.join(tmp, "in.docx")
    make_doc(src, body, refs)
    cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0,
                   use_languagetool=False, citation_policy=policy)
    r = E.refine_file(src, tempfile.mkdtemp(), cfg, Stub(), log=lambda *a: None)
    doc = Document(r["docx"])
    return r, "\n".join(p.text for p in doc.paragraphs), doc


def ref_lines(doc):
    out, seen = [], False
    for p in doc.paragraphs:
        if p.text.strip() == "References":
            seen = True
            continue
        if seen and p.text.strip():
            out.append(p.text)
    return out


def excel_rows(path):
    ws = load_workbook(path)["Citation Suffix Audit"]
    return [[c.value for c in row] for row in ws.iter_rows(min_row=2)]


def json_audit(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class PolicyResolution(unittest.TestCase):
    def test_01_auto_detects_explicit_prohibition(self):
        pol, why = E.resolve_citation_policy("AUTO", ["Cite without year suffixes such as 2023a or 2023b."])
        self.assertEqual(pol, "NO_SUFFIX")
        self.assertIn("suffix restriction", why)

    def test_02_auto_without_rule_uses_standard(self):
        pol, why = E.resolve_citation_policy("AUTO", ["Write 2000 words on stakeholder analysis."])
        self.assertEqual(pol, "STANDARD")
        self.assertIn("no suffix restriction", why)

    def test_03_explicit_setting_is_honoured(self):
        pol, _ = E.resolve_citation_policy("STANDARD", ["Do not use a, b, c suffixes."])
        self.assertEqual(pol, "STANDARD")

    def test_04_prose_mentioning_suffix_does_not_activate_no_suffix(self):
        pol, _ = E.resolve_citation_policy("AUTO", ["The plain text has no suffix words in it at all."])
        self.assertEqual(pol, "STANDARD")


class PipelineIntegration(unittest.TestCase):
    # 5. automatic NO_SUFFIX selection from the document's own instructions, end to end
    def test_05_auto_selects_no_suffix_from_document_and_records_reason(self):
        body = ["Write clearly. Do not use a, b, c suffixes in citations, as the university forbids them.",
                PARA_BUCKLEY]
        r, txt, _ = run(body)
        self.assertEqual(r["compliance_status"]["policy"], "NO_SUFFIX")
        self.assertIn("suffix restriction", r["compliance_status"]["reason"])
        self.assertNotIn("2023a", txt.split("References")[0])

    # 6. STANDARD keeps behaviour: unique suffix removed, same as AUTO without a rule
    def test_06_standard_policy_removes_unique_suffix(self):
        r, txt, doc = run([PARA_BUCKLEY], policy="STANDARD")
        self.assertIn("(Buckley et al., 2023)", txt)
        self.assertIn("Buckley, P. J., et al. (2023). Battery supply chains.", "\n".join(ref_lines(doc)))
        self.assertEqual(r["compliance_status"]["status"], "NOT APPLICABLE (suffixes permitted under STANDARD policy)")

    # 7. final citation pass: an unnecessary suffix present at writeback is removed and the reference synced
    def test_07_final_pass_removes_unnecessary_suffix_and_saves_corrected_docx(self):
        r, txt, doc = run([PARA_BUCKLEY], policy="STANDARD")
        self.assertNotIn("2023a", txt)
        self.assertIn("Buckley, P. J., et al. (2023). Battery supply chains.", "\n".join(ref_lines(doc)))
        self.assertTrue(all(i["passed"] for i in r["integrity"]), r["integrity"])
        removed = [a for a in r["suffix_audit"] if a["classification"] == CLS_REMOVED]
        self.assertTrue(removed and all(a["verification"] == "Verified in saved DOCX" for a in removed))

    # 8. ambiguous distinct publications are preserved, never merged or made identical
    def test_08_distinct_same_year_preserved_not_merged(self):
        r, txt, doc = run(["Both studies agree on this point (Smith, 2024a; Smith, 2024b) in the sector."],
                          refs=SMITH_REFS + BASE_REFS, policy="STANDARD")
        self.assertIn("(Smith, 2024a; Smith, 2024b)", txt)
        self.assertEqual(sum(1 for l in ref_lines(doc) if l.startswith("Smith, J.")), 2)
        self.assertEqual(r["suffix_counts"][CLS_DISAMB], 2)

    # 9. NO_SUFFIX with a distinct-publication conflict: preserved, reported as conflict, status not compliant
    def test_09_no_suffix_conflict_reported_not_compliant(self):
        r, txt, _ = run(["Both studies agree on this point (Smith, 2024a; Smith, 2024b) in the sector."],
                        refs=SMITH_REFS + BASE_REFS, policy="NO_SUFFIX")
        cs = r["compliance_status"]
        self.assertEqual(cs["policy"], "NO_SUFFIX")
        self.assertGreaterEqual(cs["unresolved_conflicts"], 2)
        self.assertEqual(cs["status"], "NOT FULLY COMPLIANT")
        self.assertIn("(Smith, 2024a; Smith, 2024b)", txt)

    # 10. NO_SUFFIX with only unique publications: fully compliant, prohibited remaining = 0
    def test_10_no_suffix_fully_compliant_when_all_removable(self):
        r, txt, _ = run([PARA_BUCKLEY], policy="NO_SUFFIX")
        cs = r["compliance_status"]
        self.assertEqual(cs["prohibited_remaining"], 0)
        self.assertEqual(cs["status"], "FULLY COMPLIANT")
        self.assertNotIn("2023a", txt)

    # 11. Excel, JSON and DOCX agree row for row
    def test_11_docx_excel_json_consistent(self):
        r, txt, _ = run([PARA_BUCKLEY, "Official figures (Eurostat, 2024a) support it."], policy="STANDARD")
        xl = excel_rows(r["report"])
        js = json_audit(r["audit"])
        self.assertEqual(len(xl), len(js["citation_suffix_audit"]))
        self.assertEqual({row[1] for row in xl}, {a["original"] for a in js["citation_suffix_audit"]})
        self.assertEqual(js["citation_compliance"]["status"], r["compliance_status"]["status"])

    # 12. accurate unresolved reporting: unmatched corporate author is reported, not silently dropped
    def test_12_unresolved_reported_accurately(self):
        r, txt, _ = run(["Official figures from the agency (Eurostat, 2024a) support the claim here."], policy="NO_SUFFIX")
        unres = [a for a in r["suffix_audit"] if a["classification"] == CLS_UNRESOLVED]
        self.assertEqual(len(unres), 1)
        self.assertEqual(r["compliance_status"]["unresolved_conflicts"], 1)
        self.assertEqual(r["compliance_status"]["status"], "NOT FULLY COMPLIANT")

    # 13. idempotency: a second run on the saved DOCX makes no further suffix edits and keeps the status
    def test_13_idempotent_second_run(self):
        r1, _, _ = run([PARA_BUCKLEY], policy="NO_SUFFIX")
        cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0,
                       use_languagetool=False, citation_policy="NO_SUFFIX")
        r2 = E.refine_file(r1["docx"], tempfile.mkdtemp(), cfg, Stub(), log=lambda *a: None)
        self.assertEqual([e for e in r2["edits"] if e.label == E.SUFFIX_CATEGORY], [])
        self.assertEqual(r2["compliance_status"]["status"], r1["compliance_status"]["status"])

    # 14. formatting and word count are preserved (integrity checks pass; body word count unchanged apart from
    #     the removed suffix tokens)
    def test_14_formatting_and_word_count_preserved(self):
        src_body = [PARA_BUCKLEY]
        r, txt, doc = run(src_body, policy="STANDARD")
        self.assertTrue(all(i["passed"] for i in r["integrity"]), r["integrity"])
        before = len(PARA_BUCKLEY.split())
        after = len(doc.paragraphs[1].text.split())
        self.assertEqual(before, after)

    # 15. an unrelated paragraph with no suffix is byte-identical after the run
    def test_15_untouched_paragraph_unchanged(self):
        plain = "Digital transformation is slowed by several barriers in many firms across the sector."
        r, txt, _ = run([plain, PARA_BUCKLEY], policy="STANDARD")
        self.assertIn(plain, txt)


if __name__ == "__main__":
    unittest.main()

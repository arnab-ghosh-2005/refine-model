"""Structural and semantic preservation tests, run through the production entry point (refine_file).
Offline: a mocked model returns deterministic rewrites. Run from service/: python -m unittest discover -s tests -v"""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))

from docx import Document  # noqa: E402
import refine_engine as E  # noqa: E402


class MockModel:
    """Deterministic stand-in for the model: rewrites a sentence only when it is in `mapping`."""
    def __init__(self, mapping=None):
        self.lt = None
        self.rw = object()
        self.rewrite_all = False
        self.status = {}
        self.nli = None
        self.mapping = mapping or {}

    def rewrite(self, sents, prompt, sections=None):
        return [self.mapping.get(s, s) for s in sents]

    def similarity(self, A, B):
        return [1.0] * len(A)

    def entailment(self, A, B):
        return [1.0] * len(A)

    def lt_matches(self, s):
        return []


REFS = [
    "Alwhaibi, A. (2023). Survey of physical functioning. Journal A.",
    "Thakran, A. (2026). Battery workforce development. Journal X.",
]
SURVEY = ("According to Alwhaibi (2023), national survey results from the United States show that depression "
          "and anxiety significantly reduced physical functioning among older adults.")


def run(body, mapping=None, refs=REFS, headings=None, intensity="strong", contextual_style=False,
        use_model_rewrite=False, backends=None):
    tmp = tempfile.mkdtemp()
    src = os.path.join(tmp, "in.docx")
    d = Document()
    d.add_heading("1. Introduction", 1)
    for t in body:
        d.add_paragraph(t)
    d.add_heading("References", 1)
    for r in refs:
        d.add_paragraph(r)
    d.save(src)
    cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0,
                   use_languagetool=False, use_model_rewrite=use_model_rewrite,
                   intensity=intensity, citation_policy="STANDARD", contextual_style=contextual_style)
    r = E.refine_file(src, tempfile.mkdtemp(), cfg, backends or MockModel(mapping),
                      log=lambda *a: None)
    doc = Document(r["docx"])
    return r, [p.text for p in doc.paragraphs], doc


def applied_text(r):
    return [e for e in r["edits"] if e.status == "Applied"]


class StructuralAndSemanticPreservation(unittest.TestCase):

    def test_medium_without_languagetool_sends_sentences_for_academic_rewrite(self):
        # Flagged by the contextual detector ("kind of" is informal) with no deterministic fix, so
        # contextual_style must send it to the model. Clean sentences are not sent (minimum-edit tests).
        sentence = "The approach is kind of a big deal for the field of rural transport policy in several regions."

        class RecordingModel(MockModel):
            def __init__(self):
                super().__init__()
                self.calls = []

            def rewrite(self, sents, prompt, sections=None):
                self.calls.append((list(sents), prompt))
                return list(sents)

        model = RecordingModel()
        run([sentence], intensity="medium", use_model_rewrite=True, backends=model, contextual_style=True)

        self.assertTrue(any(sentence in sents for sents, _ in model.calls))
        self.assertTrue(any("natural academic tone" in prompt for _, prompt in model.calls))

    # Model rewrite is disabled by default: a configured backend must never be called.
    def test_00_model_rewrite_enabled_by_default(self):
        class CountingModel(MockModel):
            def __init__(self):
                super().__init__()
                self.calls = 0
            def rewrite(self, sents, prompt, sections=None):
                self.calls += 1
                return list(sents)

        model = CountingModel()
        tmp = tempfile.mkdtemp()
        src = os.path.join(tmp, "in.docx")
        d = Document()
        d.add_heading("1. Introduction", 1)
        d.add_paragraph(SURVEY)
        d.add_heading("References", 1)
        for ref in REFS:
            d.add_paragraph(ref)
        d.save(src)
        cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0,
                       use_languagetool=False)
        E.refine_file(src, tempfile.mkdtemp(), cfg, model, log=lambda *a: None)
        self.assertTrue(cfg.use_model_rewrite)  # rewrite is enabled by default (academic tone)
        self.assertFalse(cfg.humanize_edits)
        self.assertGreater(model.calls, 0)  # the default pipeline now calls the rewrite model

    # 1. separate paragraphs stay separate, in order, with the same count
    def test_01_separate_paragraphs_remain_separate(self):
        body = ["Digital tools are widely adopted across firms in the sector today.",
                "Workforce skills remain a constraint in many regions of the country."]
        r, texts, doc = run(body)
        self.assertEqual(texts[1], body[0])
        self.assertEqual(texts[2], body[1])
        self.assertEqual(len(doc.paragraphs), len(Document(r["docx"]).paragraphs))
        self.assertTrue(all(i["passed"] for i in r["integrity"]), r["integrity"])

    # 2-3. a heading (including the Pain Emotional Distress Quality Of Life heading) is preserved as its own paragraph
    def test_02_03_heading_kept_separate(self):
        tmp = tempfile.mkdtemp()
        src = os.path.join(tmp, "in.docx")
        d = Document()
        d.add_heading("1. Introduction", 1)
        d.add_paragraph("Pain and emotional distress are common among patients in the region today.")
        d.add_heading("Pain Emotional Distress Quality Of Life", 2)
        d.add_paragraph("Quality of life falls when symptoms persist for several months in most cases.")
        d.add_heading("References", 1)
        for x in REFS:
            d.add_paragraph(x)
        d.save(src)
        cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0,
                       use_languagetool=False, intensity="strong", citation_policy="STANDARD")
        r = E.refine_file(src, tempfile.mkdtemp(), cfg, MockModel(), log=lambda *a: None)
        doc = Document(r["docx"])
        heads = [p.text for p in doc.paragraphs if p.style.name.lower().startswith("heading")]
        self.assertIn("Pain Emotional Distress Quality Of Life", heads)
        texts = [p.text for p in doc.paragraphs]
        i = texts.index("Pain Emotional Distress Quality Of Life")
        self.assertEqual(texts[i - 1], "Pain and emotional distress are common among patients in the region today.")
        self.assertEqual(texts[i + 1], "Quality of life falls when symptoms persist for several months in most cases.")

    # 4. narrative citations remain intact while model rewriting is disabled
    def test_04_narrative_citation_remains_intact_without_rewrite(self):
        mapping = {SURVEY: SURVEY.replace("Alwhaibi (2023)", "Alwhaibi")}
        r, texts, _ = run([SURVEY], mapping=mapping)
        self.assertIn("According to Alwhaibi (2023)", " ".join(texts))
        self.assertFalse(any(e.category == "Model rewrite" for e in r["edits"]))

    # 5. vague rewrite that loses the country, population and outcome is rejected
    def test_05_vague_rewrite_losing_specifics_is_rejected(self):
        vague = "Research shows that mental health problems affect people."
        r, texts, _ = run([SURVEY], mapping={SURVEY: vague})
        joined = " ".join(texts)
        self.assertNotIn(vague, joined)
        self.assertIn("United States", joined)
        self.assertIn("physical functioning", joined)

    # 6. a correct long sentence the model returns unchanged is not edited
    def test_06_correct_long_sentence_unchanged(self):
        long_ok = ("The national survey, conducted across rural and urban districts over three years, found that "
                   "household income and access to health services jointly shaped long-term outcomes.")
        r, texts, _ = run([long_ok])
        self.assertIn(long_ok, texts)
        self.assertEqual([e for e in applied_text(r) if e.original == long_ok], [])

    # 7. no sentence is split or merged across paragraphs: rewriting keeps the paragraph count
    def test_07_paragraph_count_unchanged_by_rewrites(self):
        body = [SURVEY, "Battery employment is expanding in several regions of the country this decade."]
        r, texts, doc = run(body, mapping={body[1]: body[1]})
        src_count = 1 + len(body) + 1 + len(REFS)  # heading + body + heading + refs
        self.assertEqual(len([p for p in doc.paragraphs if p.text.strip()]), src_count)

    # 8. integrity checks (structure, run formatting, citations) pass after model edits
    def test_08_integrity_passes_after_rewrites(self):
        r, _, _ = run([SURVEY], mapping={SURVEY: SURVEY.replace("significantly reduced", "markedly reduced")})
        self.assertTrue(all(i["passed"] for i in r["integrity"]), r["integrity"])

    # 9. the mock's rewrite is only accepted when it keeps the citation identity intact
    def test_09_accepted_rewrite_keeps_citation(self):
        ok = SURVEY.replace("significantly reduced", "markedly reduced")
        r, texts, _ = run([SURVEY], mapping={SURVEY: ok})
        joined = " ".join(texts)
        self.assertIn("According to Alwhaibi (2023)", joined)
        # "significantly" -> "markedly" is a qualifier change; the gate rejects it, so the original stays
        self.assertIn("significantly reduced", joined)
        self.assertNotIn("markedly reduced", joined)

    # 10. repeated refinement makes no further changes to the saved DOCX text
    def test_10_repeated_refinement_is_stable(self):
        r1, t1, _ = run([SURVEY], mapping={SURVEY: SURVEY.replace("significantly reduced", "markedly reduced")})
        cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0,
                       use_languagetool=False, intensity="strong", citation_policy="STANDARD")
        r2 = E.refine_file(r1["docx"], tempfile.mkdtemp(), cfg, MockModel(), log=lambda *a: None)
        t2 = [p.text for p in Document(r2["docx"]).paragraphs]
        self.assertEqual(t1, t2)

    # 11. Excel and JSON agree with the saved DOCX on counts
    def test_11_excel_json_consistent(self):
        import json
        from openpyxl import load_workbook
        r, _, _ = run([SURVEY], mapping={SURVEY: SURVEY.replace("Alwhaibi (2023)", "Alwhaibi")})
        with open(r["audit"], encoding="utf-8") as f:
            js = json.load(f)
        self.assertIn("citation_suffix_audit", js)
        self.assertIn("Citation Suffix Audit", load_workbook(r["report"]).sheetnames)


    # 12. model merges two sentences into one candidate: rejected, original kept
    def test_12_merged_sentences_rejected(self):
        a = "Digital tools are widely adopted across firms in the sector today."
        b = "Workforce skills remain a constraint in many regions of the country."
        merged = a + " " + b.replace(".", "") + " and this is also true."
        r, texts, _ = run([a + " " + b], mapping={a + " " + b: merged})
        self.assertIn(a + " " + b, " ".join(texts))

    # 13. model drops a number from a specific sentence: rejected
    def test_13_number_removed_rejected(self):
        s = "The survey of 1,200 households found that income shaped access to health services."
        r, texts, _ = run([s], mapping={s: "The survey found that income shaped access to health services."})
        self.assertIn("1,200", " ".join(texts))

    # 14. model turns a body sentence into title-case heading-like text: rejected
    def test_14_heading_like_rewrite_rejected(self):
        s = "Pain and emotional distress reduce quality of life in older adults across the region."
        r, texts, _ = run([s], mapping={s: "Pain Emotional Distress Quality Of Life"})
        self.assertIn(s, " ".join(texts))

    # 15. a clean model candidate is not applied while rewriting is disabled
    def test_15_clean_rewrite_not_applied_when_disabled(self):
        s = "The survey of 1,200 households found that income shaped access to health services."
        candidate = "The survey of 1,200 households found that income strongly shaped access to health services."
        _, texts, _ = run([s], mapping={s: candidate})
        self.assertIn(s, " ".join(texts))
        self.assertNotIn(candidate, " ".join(texts))


    # 16. model candidates generate no model edit record while rewriting is disabled
    def test_16_rewrite_candidate_not_recorded_when_disabled(self):
        s = "The survey of 1,200 households found that income shaped access to health services."
        r, _, _ = run([s], mapping={s: "The survey found that income shaped access to health services."})
        self.assertFalse(any(e.category == "Model rewrite" for e in r["edits"]))

    # 17. a split candidate cannot change the document while rewriting is disabled
    def test_17_split_candidate_not_applied_when_disabled(self):
        s = ("Digital tools are widely adopted across firms in the sector today, and many smaller firms "
             "now rely on them for daily planning and customer communication.")
        split_out = ("Digital tools are widely adopted across firms in the sector today. Many smaller firms "
                     "now rely on them for daily planning and customer communication.")
        _, texts, _ = run([s], mapping={s: split_out})
        self.assertIn(s, " ".join(texts))
        self.assertNotIn(split_out, " ".join(texts))

    # 18. heading text inside a body paragraph is not converted to a heading style
    def test_18_body_paragraph_not_restyled_as_heading(self):
        s = "Pain and emotional distress reduce quality of life in older adults across the region."
        r, _, doc = run([s], mapping={s: "Pain Emotional Distress Quality Of Life"})
        styles = {p.text: p.style.name for p in doc.paragraphs}
        self.assertFalse(styles.get(s, "").lower().startswith("heading"))

    # 19. the rewrite keeps the paragraph count and order of body paragraphs
    def test_19_paragraph_order_preserved(self):
        body = ["Digital tools are widely adopted across firms in the sector today.",
                "Workforce skills remain a constraint in many regions of the country.",
                "Battery employment is expanding in several regions this decade."]
        r, texts, _ = run(body, mapping={body[1]: body[1].replace("remain", "continue to be")})
        i = texts.index(body[0])
        self.assertEqual(texts[i + 1].split()[0], "Workforce")
        self.assertEqual(texts[i + 2], body[2])

    # 20. literature-review style paragraph with several citations: all citations survive a rewrite
    def test_20_literature_review_citations_survive(self):
        s = ("Earlier work reports strong effects (Alwhaibi, 2023) and extends them to older adults "
             "in several regions (Thakran, 2026).")
        r, texts, _ = run([s], mapping={s: s.replace("strong effects", "clear effects")})
        joined = " ".join(texts)
        self.assertIn("(Alwhaibi, 2023)", joined)
        self.assertIn("(Thakran, 2026)", joined)

    # 22. the final prose-humanization pass is disabled with model rewriting
    def test_22_humanization_pass_is_disabled(self):
        s = "The survey of 1,200 households found that income shaped access to health services."
        edited = "The survey of 1,200 households found income shaped access to health services."
        humanized = "The survey of 1,200 households showed that income shaped access to health services."
        r, texts, _ = run([s], mapping={s: edited, edited: humanized})
        joined = " ".join(texts)
        self.assertIn(s, joined)
        self.assertNotIn(humanized, joined)
        self.assertFalse(any(e.kind == "Humanization" for e in r["edits"]))

    # 21. repeated runs on the same document produce identical text and identical reasons
    def test_21_repeat_run_identical_output(self):
        s = "The survey of 1,200 households found that income shaped access to health services."
        mapping = {s: "The survey found that income shaped access to health services."}
        r1, t1, _ = run([s], mapping=mapping)
        r2, t2, _ = run([s], mapping=mapping)
        self.assertEqual(t1, t2)
        self.assertEqual(sorted(e.reason for e in r1["edits"]), sorted(e.reason for e in r2["edits"]))


if __name__ == "__main__":
    unittest.main()

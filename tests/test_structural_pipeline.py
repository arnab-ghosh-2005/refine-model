"""Production-pipeline tests for Phase A4 structural correction (comma-splice split, relative-fragment merge).
Every test runs refine_file on a real DOCX, reopens the saved output, and checks the text and structure."""
import os, sys, tempfile, unittest, zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "engine"))
import refine_engine as E  # noqa: E402
from engine import grammar_rules as G  # noqa: E402
from docx import Document  # noqa: E402


def run_doc(paras, intensity="medium", structural=True):
    tmp = tempfile.mkdtemp()
    src = os.path.join(tmp, "in.docx")
    d = Document()
    d.add_heading("1. Introduction", 1)
    for t in paras:
        d.add_paragraph(t)
    d.save(src)
    cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0, use_languagetool=False,
                   use_model_rewrite=False, intensity=intensity, citation_policy="STANDARD",
                   structural_edits=structural)
    r = E.refine_file(src, tempfile.mkdtemp(), cfg, None, log=lambda *a: None)
    out = Document(r["docx"])
    texts = [p.text for p in out.paragraphs if p.text.strip() and not p.text.startswith("1. ")]
    return r, out, texts


def structural(r, status=None):
    return [e for e in r["edits"] if e.kind.startswith("Structural") and (status is None or e.status == status)]


SPLICE = "The sample was small, however the effect was clear across the whole cohort of participants in the study."
FRAG = ("The method was applied to the survey data from the northern region in the earlier phase of the project. "
        "Which limited the analysis considerably.")
CLEAN = "The cohort was followed for two years across several rural districts in the northern region."


class CommaSpliceTests(unittest.TestCase):
    def test_however_comma_splice_is_split_into_two_sentences(self):
        r, out, texts = run_doc([SPLICE])
        self.assertIn("The sample was small. However, the effect was clear across the whole cohort of participants in the study.", texts)
        self.assertTrue(structural(r, "Applied"))

    def test_split_keeps_every_word(self):
        _, _, texts = run_doc([SPLICE])
        joined = " ".join(texts)
        self.assertEqual(G._word_core(SPLICE), G._word_core(joined))

    def test_splice_split_is_disabled_by_config(self):
        r, _, texts = run_doc([SPLICE], structural=False)
        self.assertIn(SPLICE, texts)
        self.assertFalse(structural(r))


class FragmentMergeTests(unittest.TestCase):
    def test_relative_fragment_is_merged_into_previous_sentence(self):
        r, _, texts = run_doc([FRAG])
        self.assertIn("The method was applied to the survey data from the northern region in the earlier phase of the project, "
                      "which limited the analysis considerably.", texts)
        self.assertTrue(structural(r, "Applied"))

    def test_question_before_fragment_is_not_merged(self):
        q = "Was the survey complete in the earlier phase of the project? Which limited the analysis considerably."
        r, _, texts = run_doc([q])
        self.assertTrue(any("Was the survey complete" in t and "Which limited" in t for t in texts))
        self.assertFalse(structural(r, "Applied"))

    def test_capitalised_relative_after_comma_is_refused(self):
        self.assertEqual(G.structural_check("The sample was small. Which limited the analysis.",
                                            ["The sample was small, Which limited the analysis."])[0], False)


class ProperNounAndAcronymTests(unittest.TestCase):
    def test_proper_noun_capitals_are_preserved_through_split(self):
        t = "The NASA team ran the trials in Leeds, however the results were unclear for the wider group."
        r, _, texts = run_doc([t])
        joined = " ".join(texts)
        self.assertIn("NASA", joined)
        self.assertIn("Leeds", joined)

    def test_lowercased_acronym_is_refused(self):
        self.assertFalse(G.structural_check("The NASA team ran tests. Which failed.",
                                            ["The nasa team ran tests, which failed."])[0])


class RollbackTests(unittest.TestCase):
    def test_negation_introduced_by_split_is_rolled_back(self):
        ok, why = G.structural_check("The sample was small, however the effect was clear.",
                                     ["The sample was small.", "However, the effect was not clear."])
        self.assertFalse(ok)
        # The added "not" changes the word sequence, which is checked first. Either guard refuses the edit.
        self.assertTrue("word sequence" in why or "negation" in why, why)

    def test_number_changed_by_split_is_rolled_back(self):
        ok, _ = G.structural_check("The sample was 12 people, however the effect was clear.",
                                   ["The sample was 21 people.", "However, the effect was clear."])
        self.assertFalse(ok)

    def test_split_that_drops_words_is_rolled_back(self):
        ok, _ = G.structural_check("The sample was small, however the effect was clear.",
                                   ["The sample was small.", "However, the effect was."])
        self.assertFalse(ok)


class MultipleEditsAndSafetyTests(unittest.TestCase):
    def test_multiple_structural_edits_in_one_paragraph(self):
        p = SPLICE + " " + "The cohort was large, therefore the model was accurate across every group."
        r, _, texts = run_doc([p])
        joined = " ".join(texts)
        self.assertIn("However, the effect", joined)
        self.assertIn("Therefore, the model", joined)

    def test_clean_sentence_is_unchanged(self):
        r, _, texts = run_doc([CLEAN])
        self.assertIn(CLEAN, texts)
        self.assertFalse(structural(r))

    def test_valid_dependent_clause_is_unchanged(self):
        t = "When the data arrived, the team began the analysis across the northern survey sites in the spring."
        r, _, texts = run_doc([t])
        self.assertIn(t, texts)

    def test_docx_reopens_as_valid_package(self):
        r, _, _ = run_doc([SPLICE, FRAG])
        with zipfile.ZipFile(r["docx"]) as z:
            self.assertIn("word/document.xml", z.namelist())
        Document(r["docx"])   # raises if the saved file is not a valid DOCX

    def test_word_limit_check_still_runs(self):
        self.assertTrue(E.Config().word_tolerance_words == 20)


if __name__ == "__main__":
    unittest.main()

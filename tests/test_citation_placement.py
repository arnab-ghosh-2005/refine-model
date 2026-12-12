"""Citation placement and narrative conversion: positive, negative and DOCX-level tests. Run from service/."""
import os, sys, tempfile, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))
sys.path.insert(0, os.path.join(HERE, ".."))
import citation_placement as CP  # noqa: E402
import refine_engine as E  # noqa: E402
from docx import Document  # noqa: E402

SRC = ["Smith, 2020", "Lee, 2021"]


class Classify(unittest.TestCase):
    def test_sentence_final_is_ok(self):
        self.assertEqual(CP.classify_placement("The effect was large (Smith, 2020).")[0], "ok")

    def test_clause_level_after_noun_phrase_is_kept(self):
        # Valid attribution directly after a noun phrase: must be kept, not reported as an error to move.
        self.assertEqual(CP.classify_placement("The desk-based study (Kapoor, 2024) found the effect.")[0],
                         "clause-level")

    def test_two_citations_not_moved(self):
        self.assertEqual(CP.classify_placement("Trust (Smith, 2020) and brand (Lee, 2021) matter.")[0], "ambiguous")

    def test_no_citation(self):
        self.assertEqual(CP.classify_placement("The effect was large.")[0], "none")


class NarrativeConvert(unittest.TestCase):
    def test_positive_single_author_sentence_final(self):
        new, why = CP.convert_sentence_final("The effect was large (Smith, 2020).", SRC)
        self.assertEqual(new, "Smith (2020) reported that the effect was large.")
        self.assertIn("narrative", why)

    def test_negative_author_not_in_document(self):
        new, why = CP.convert_sentence_final("The effect was large (Jones, 2019).", SRC)
        self.assertIsNone(new)
        self.assertIn("not found", why)

    def test_negative_citation_not_sentence_final(self):
        new, why = CP.convert_sentence_final("The effect (Smith, 2020) was large.", SRC)
        self.assertIsNone(new)

    def test_negative_multiple_citations(self):
        new, why = CP.convert_sentence_final("Trust (Smith, 2020) and brand (Lee, 2021).", SRC)
        self.assertIsNone(new)

    def test_negative_et_al_not_converted(self):
        new, _ = CP.convert_sentence_final("The effect was large (Smith et al., 2020).", SRC)
        self.assertIsNone(new)


class DocxLevel(unittest.TestCase):
    """Synthetic DOCX: the citation gate must still block a rewrite that moves a citation mid-sentence."""

    def test_gate_blocks_new_mid_sentence_citation(self):
        orig = "The effect was large (Smith, 2020)."
        cand = "The effect (Smith, 2020) was large."
        ok, why = E.cheap_gate(orig, cand, set())
        self.assertFalse(ok)
        self.assertIn("citation", why)

    def test_gate_keeps_already_clause_level_citation(self):
        # The original already has the clause-level attribution; a rewrite that keeps it must not be blocked
        # by the position check (the check compares against the original).
        orig = "The desk-based study (Kapoor, 2024) found the effect."
        cand = "The desk-based study (Kapoor, 2024) reported the effect."
        ok, why = E.cheap_gate(orig, cand, set())
        self.assertTrue(ok, why)

    def test_docx_input_with_citations_is_reported_not_moved(self):
        tmp = tempfile.mkdtemp()
        p = os.path.join(tmp, "in.docx")
        d = Document()
        d.add_heading("1. Introduction", 1)
        d.add_paragraph("The effect was large (Smith, 2020).")
        d.add_paragraph("The desk-based study (Kapoor, 2024) found the effect.")
        d.save(p)
        out = [CP.classify_placement(t)[0] for t in [pp.text for pp in Document(p).paragraphs[1:]]]
        self.assertEqual(out, ["ok", "clause-level"])


if __name__ == "__main__":
    unittest.main()

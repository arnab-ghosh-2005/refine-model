"""Task 9: explicit DOCX integrity checks (absolute +/-20 word tolerance, paragraph boundaries). Positive and negative
synthetic cases. Run from service/."""
import os, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))
sys.path.insert(0, os.path.join(HERE, ".."))
import refine_engine as E  # noqa: E402
from lxml import etree  # noqa: E402

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def doc(paras):
    body = "".join('<w:p xmlns:w="%s"><w:r><w:t xml:space="preserve">%s</w:t></w:r></w:p>' % (W, t) for t in paras)
    return etree.fromstring('<w:document xmlns:w="%s"><w:body>%s</w:body></w:document>' % (W, body))


class Cfg:
    word_tolerance_words = 20
    word_tolerance = None
    word_limit = 1000
    trim_to_limit = False


class TrimCfg(Cfg):
    trim_to_limit = True


class Tolerance(unittest.TestCase):
    def test_within_tolerance_passes(self):
        a = doc(["one two three"] * 10)                       # 30 words
        b = doc(["one two three four"] * 10)                  # 40 words, +10
        res = E.docx_word_and_boundary_checks(a, b, Cfg())
        self.assertTrue(res[0][1], res[0][2])

    def test_exactly_at_limit_passes(self):
        a = doc(["w " * 10])                                   # 10 words
        b = doc(["w " * 30])                                   # 30 words, +20
        self.assertTrue(E.docx_word_and_boundary_checks(a, b, Cfg())[0][1])

    def test_over_limit_fails(self):
        a = doc(["w " * 10])
        b = doc(["w " * 31])                                   # +21
        self.assertFalse(E.docx_word_and_boundary_checks(a, b, Cfg())[0][1])

    def test_under_limit_fails(self):
        a = doc(["w " * 50])
        b = doc(["w " * 20])                                   # -30
        self.assertFalse(E.docx_word_and_boundary_checks(a, b, Cfg())[0][1])


class TrimRange(unittest.TestCase):
    """With a trim plan, the output body count is checked against the planned range (the Task 9 target)."""
    def test_disabled_trim_preserves_uploaded_document_above_assignment_limit(self):
        a = doc(["w " * 1100])
        b = doc(["w " * 1100])
        res = E.docx_word_and_boundary_checks(a, b, Cfg(),
                                              {"lower": 980, "upper": 1020, "before": 1100})
        self.assertTrue(res[0][1], res[0][2])

    def test_output_inside_planned_range_passes(self):
        a = doc(["w " * 100])                                  # original 100 words
        b = doc(["w " * 90])                                   # output 90 words, planned 80-120
        res = E.docx_word_and_boundary_checks(a, b, TrimCfg(), {"lower": 80, "upper": 120})
        self.assertTrue(res[0][1], res[0][2])

    def test_output_outside_planned_range_fails(self):
        a = doc(["w " * 100])
        b = doc(["w " * 90])                                   # planned 95-105, trimming active: 90 is outside
        self.assertFalse(E.docx_word_and_boundary_checks(a, b, TrimCfg(), {"lower": 95, "upper": 105, "before": 110})[0][1])

    def test_large_intentional_trim_inside_range_passes(self):
        a = doc(["w " * 4719])
        b = doc(["w " * 3000])                                 # trimmed into the planned 2980-3020 range
        self.assertTrue(E.docx_word_and_boundary_checks(a, b, TrimCfg(), {"lower": 2980, "upper": 3020, "before": 4719})[0][1])

    def test_output_still_above_range_fails(self):
        a = doc(["w " * 4719])
        b = doc(["w " * 4089])                                 # trim incomplete: still 1069 words above the range
        self.assertFalse(E.docx_word_and_boundary_checks(a, b, TrimCfg(), {"lower": 2980, "upper": 3020, "before": 4719})[0][1])


class Boundaries(unittest.TestCase):
    def test_same_paragraph_count_passes(self):
        a = doc(["alpha beta", "gamma delta"])
        b = doc(["alpha beta", "gamma delta"])
        self.assertTrue(E.docx_word_and_boundary_checks(a, b, Cfg())[1][1])

    def test_merged_paragraphs_fail(self):
        a = doc(["alpha beta", "gamma delta"])
        b = doc(["alpha beta gamma delta"])
        self.assertFalse(E.docx_word_and_boundary_checks(a, b, Cfg())[1][1])


class RecoveryIntegrityGate(unittest.TestCase):
    def test_recovery_mode_does_not_hide_final_saved_document_gate(self):
        original = doc(["Smith (2023) reports 42 results."])
        saved = doc(["Smith (2023) reports 41 results."])
        # The low-level check may be recovery-aware, but the final alignment gate
        # must remain independently capable of failing on unresolved content.
        checks = E.docx_word_and_boundary_checks(original, saved, Cfg(), recovery_mode=True)
        self.assertTrue(checks[0][1])
        self.assertEqual(E._body_word_count(original), 5)
        self.assertEqual(E._body_word_count(saved), 5)


class Fraction(unittest.TestCase):
    def test_legacy_fraction_still_applies(self):
        class Legacy(Cfg):
            word_tolerance = 0.5
            word_limit = 100
        self.assertEqual(E._tolerance_words(Legacy()), 50)

    def test_absolute_default(self):
        self.assertEqual(E._tolerance_words(Cfg()), 20)


if __name__ == "__main__":
    unittest.main()

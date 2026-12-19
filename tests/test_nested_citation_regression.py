"""Regression tests for malformed nested citations. SYNTHETIC fixtures only: not taken from any client or
evaluation document. The defect: a grouped citation written inside an existing bracket became
"(Provost and (Fawcett, 2013; McAfee et al., 2012))".
"""
import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
import refine_engine as E


class NestedCitationRegression(unittest.TestCase):
    def test_no_nested_parentheses_after_correction(self):
        t = "Decision making is the practice of making decisions (Alpha and Beta, 2013; Gamma et al., 2012)."
        out, _, _ = E.correct_citations(t)
        self.assertTrue(E.bracket_structure_ok(out), out)
        self.assertNotIn("((", out)

    def test_grouped_citation_inside_bracket_is_left_alone(self):
        t = "The practice is widely used (Alpha and Beta, 2013; Gamma et al., 2012)."
        out, _, _ = E.correct_citations(t)
        self.assertEqual(out, t)

    def test_bracket_structure_checker(self):
        self.assertTrue(E.bracket_structure_ok("(Alpha, 2020; Beta, 2021)."))
        self.assertFalse(E.bracket_structure_ok("(Alpha and (Beta, 2020; Gamma, 2021))."))
        self.assertFalse(E.bracket_structure_ok("(Alpha, 2020."))


if __name__ == "__main__":
    unittest.main()

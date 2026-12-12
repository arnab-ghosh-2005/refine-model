"""Regression tests for context-aware sentence-opener correction.
Offline and deterministic (no model). Run from service/:  python -m unittest discover -s tests -v"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))

import opener_correction as oc  # noqa: E402


def cand(sentence, prior=()):
    s = oc.suggest(sentence, list(prior))
    return oc.apply_suggestion(s) if s else None


class IncorrectOpenings(unittest.TestCase):
    def test_informal_and_is_dropped(self):
        self.assertEqual(cand("And the second model confirmed this.", ["The first model failed."]),
                         "The second model confirmed this.")

    def test_repeated_also_is_dropped(self):
        self.assertEqual(cand("Also, costs were lower.", ["Also, revenue grew."]), "Costs were lower.")

    def test_informal_but_with_contrast_becomes_however(self):
        self.assertEqual(cand("But the results were not significant.", ["Sales rose sharply."]),
                         "However, the results were not significant.")

    def test_so_with_causal_link_becomes_consequently(self):
        self.assertEqual(cand("So the cost increased.", ["Supply fell sharply because of the storm."]),
                         "Consequently, the cost increased.")

    def test_repeated_however_uses_a_contrast_alternative(self):
        out = cand("However, the trend persisted.", ["However, prices fell."])
        self.assertEqual(out, "Nevertheless, the trend persisted.")

    def test_repeated_moreover_stays_additive(self):
        out = cand("Moreover, the data was clean.", ["Moreover, prices fell."])
        self.assertEqual(out, "In addition, the data was clean.")

    def test_repeated_in_contrast_uses_contrast_alternative(self):
        self.assertEqual(cand("In contrast, costs were lower.", ["In contrast, revenue grew."]),
                         "However, costs were lower.")

    def test_repeated_as_a_result_uses_causal_alternative(self):
        self.assertEqual(cand("As a result, costs fell.", ["As a result, prices rose."]),
                         "Consequently, costs fell.")

    def test_no_replacement_word_is_contrastive_for_causal_opener(self):
        out = cand("So the cost increased.", ["Supply fell sharply because of the storm."])
        self.assertNotIn("However", out)


class ValidOpenings(unittest.TestCase):
    def test_single_also_is_kept(self):
        self.assertIsNone(oc.suggest("Also, costs were lower.", ["Revenue grew."]))

    def test_first_however_is_kept(self):
        self.assertIsNone(oc.suggest("However, the trend persisted.", ["Prices rose in 2021."]))

    def test_first_furthermore_is_kept(self):
        self.assertIsNone(oc.suggest("Furthermore, the data shows growth.", ["Sales rose."]))

    def test_as_such_is_not_touched(self):
        self.assertIsNone(oc.suggest("As such, the model fails.", []))

    def test_ordinary_sentence_is_kept(self):
        self.assertIsNone(oc.suggest("The sample comprised 40 firms.", []))

    def test_sentence_with_no_opener_word_is_kept(self):
        self.assertIsNone(oc.suggest("", []))


class ContextualTransitions(unittest.TestCase):
    def test_but_without_contrast_is_rejected_not_rewritten(self):
        s = oc.suggest("But the results were mixed.", ["Sales rose in 2023 (Smith, 2023)."])
        self.assertEqual(s["action"], "reject")

    def test_so_without_causal_link_is_rejected(self):
        s = oc.suggest("So the policy changed.", ["The committee met on Monday."])
        self.assertEqual(s["action"], "reject")

    def test_being_is_rejected_because_the_subject_is_unknown(self):
        s = oc.suggest("Being a large firm, it hired staff.", [])
        self.assertEqual(s["action"], "reject")

    def test_temporal_since_is_kept(self):
        s = oc.suggest("Since 2019, the market has grown.", [])
        self.assertEqual(s["action"], "reject")
        self.assertIn("temporal", s["reason"])

    def test_causal_since_is_not_rejected_as_temporal(self):
        s = oc.suggest("Since the regulation changed, firms adapted.", [])
        self.assertTrue(s is None or "temporal" not in s.get("reason", ""))


class CitationPreservation(unittest.TestCase):
    def test_citation_in_body_is_untouched_by_opener_change(self):
        out = cand("And the effect was large (Smith, 2023).", ["The first effect was small."])
        self.assertIn("(Smith, 2023)", out)
        self.assertEqual(out, "The effect was large (Smith, 2023).")

    def test_citation_year_unchanged_after_however_replacement(self):
        out = cand("But the effect was not weaker (Lee et al., 2019).", ["The first effect was strong."])
        self.assertIsNotNone(out)
        self.assertIn("(Lee et al., 2019)", out)

    def test_only_the_opener_changes(self):
        sentence = "But the sample of 120 firms (Khan, 2021) was not representative."
        out = cand(sentence, ["Sales rose sharply in 2020."])
        self.assertIsNotNone(out)
        self.assertTrue(out.endswith("the sample of 120 firms (Khan, 2021) was not representative."))


class MeaningPreservation(unittest.TestCase):
    def test_negation_is_preserved(self):
        out = cand("But the effect was not large.", ["Prices rose."])
        self.assertIn("not", out)

    def test_number_is_preserved(self):
        out = cand("And 40 firms responded.", ["Sixty firms were invited."])
        self.assertIn("40", out)

    def test_candidate_is_never_empty_or_a_fragment(self):
        for sent, prior in [("And the model failed.", ["It ran."]), ("So costs rose.", ["Oil rose because of supply."])]:
            out = cand(sent, prior)
            self.assertTrue(out and out[0].isupper())


class EndToEnd(unittest.TestCase):
    """Runs the production entry point (refine_file) offline and checks the saved DOCX and the edit records."""

    def _run(self, body):
        import tempfile
        from docx import Document
        import refine_engine as E

        class NoModel:
            lt = None
            rw = None
            rewrite_all = False
            status = {}
            nli = None

            def rewrite(self, sents, prompt, sections=None):
                return [None] * len(sents)

            def similarity(self, A, B):
                return [1.0] * len(A)

            def entailment(self, A, B):
                return [1.0] * len(A)

            def lt_matches(self, s):
                return []

        tmp = tempfile.mkdtemp()
        src = os.path.join(tmp, "in.docx")
        d = Document()
        d.add_heading("1. Introduction", 1)
        for t in body:
            d.add_paragraph(t)
        d.add_heading("References", 1)
        d.add_paragraph("Smith, J. (2023). Example study. Journal A.")
        d.save(src)
        cfg = E.Config(check_references=False, min_citations=0, min_verified_sources=0,
                       use_languagetool=False, use_model_rewrite=False, intensity="strong",
                       citation_policy="STANDARD")
        r = E.refine_file(src, tempfile.mkdtemp(), cfg, NoModel(), log=lambda *a: None)
        paras = [p.text for p in Document(r["docx"]).paragraphs]
        return r, paras

    def test_opener_fix_is_written_to_docx_and_recorded(self):
        r, paras = self._run([
            "Sales rose sharply in 2020 across the whole northern region of the country.",
            "But the effect of the policy on overall household spending was not large (Smith, 2023).",
        ])
        self.assertIn("However, the effect of the policy on overall household spending was not large (Smith, 2023).", paras)
        ed = [e for e in r["edits"] if e.kind == "Sentence opener (context)" and e.status == "Applied"]
        self.assertEqual(len(ed), 1)
        self.assertEqual(ed[0].before, "But")
        self.assertEqual(ed[0].after, "However,")

    def test_rejected_suggestion_is_recorded_and_text_unchanged(self):
        r, paras = self._run([
            "The committee met on Monday to review the full draft of the proposed plan.",
            "So the policy changed in 2021 once the full public consultation had ended.",
        ])
        self.assertIn("So the policy changed in 2021 once the full public consultation had ended.", paras)
        rej = [e for e in r["edits"] if e.kind == "Sentence opener (context)" and e.status == "Rejected"]
        self.assertEqual(len(rej), 1)
        self.assertIn("no causal link", rej[0].reason)

    def test_citation_and_year_survive_opener_fix(self):
        r, paras = self._run([
            "The first finding in the survey data was modest in its overall size.",
            "And the second finding in the same survey was clearly stronger (Smith, 2023).",
        ])
        joined = " ".join(paras)
        self.assertIn("(Smith, 2023)", joined)
        self.assertIn("second finding in the same survey was clearly stronger (Smith, 2023).", joined)
        self.assertNotIn("And the second finding", joined)



class CompletenessAndSubordinateOpeners(unittest.TestCase):
    """Academic openers that must be checked: fragments and concessive/subordinate openers."""

    def test_such_as_fragment_without_verb_is_rejected(self):
        s = oc.suggest("Such as the Gini index, measures matter.", [])
        self.assertEqual(s["action"], "reject")
        self.assertIn("fragment", s["reason"])

    def test_such_as_with_main_verb_is_kept(self):
        self.assertIsNone(oc.suggest("Such as the Gini index measures were used.", []))

    def test_for_example_fragment_is_rejected(self):
        s = oc.suggest("For example, the cost of inputs.", [])
        self.assertEqual(s["action"], "reject")

    def test_although_with_main_clause_is_kept(self):
        self.assertIsNone(oc.suggest("Although the trend was clear, the effect was small.", []))

    def test_although_without_comma_is_rejected(self):
        s = oc.suggest("Although the trend was clear.", [])
        self.assertEqual(s["action"], "reject")

    def test_despite_with_main_clause_is_kept(self):
        self.assertIsNone(oc.suggest("Despite the cost, the programme continued.", []))

    def test_whereas_with_main_clause_is_kept(self):
        self.assertIsNone(oc.suggest("Whereas the first group improved, the second group declined.", []))

    def test_while_with_main_clause_is_kept(self):
        self.assertIsNone(oc.suggest("While the sample was small, the results were consistent.", []))

    def test_even_though_with_main_clause_is_kept(self):
        self.assertIsNone(oc.suggest("Even though the sample was small, the results were consistent.", []))

    def test_as_such_is_never_rewritten(self):
        self.assertIsNone(oc.suggest("As such, the model is limited.", ["The data were sparse."]))

    def test_therefore_repeat_is_still_handled(self):
        out = cand("Therefore, the trend persisted.", ["Therefore, prices fell."])
        self.assertEqual(out, "Consequently, the trend persisted.")


class ReviewReport(unittest.TestCase):
    """The review is report-only: it returns findings and never changes text."""

    def test_repeated_however_is_reported(self):
        r = oc.review_paragraph(["However, a is clear.", "However, b fell."])
        self.assertTrue(any(x["issue"] == "Repeated opener" and x["sentence_index"] == 1 for x in r))

    def test_fragment_is_reported_for_author(self):
        r = oc.review_paragraph(["Inequality rose in 2021.", "Such as the Gini index, measures matter."])
        self.assertTrue(any(x["issue"] == "Opener needs author review" for x in r))

    def test_clean_paragraph_has_no_findings(self):
        self.assertEqual(oc.review_paragraph(["Costs rose in 2021.", "The effect was small."]), [])


class ParticipialOpeners(unittest.TestCase):
    """Mandatory example and similar participial/conversational openers (attempt ladder)."""

    MANDATORY = ("Used together, the three types of analytics support ConnectTel’s strategic decisions "
                 "more effectively than any one alone.")

    def test_mandatory_example_attempt_one(self):
        atts = oc._attempt_ladder(self.MANDATORY, [])
        self.assertEqual(atts[0]["attempt"], 1)
        self.assertEqual(atts[0]["candidate"],
                         "The combined use of the three types of analytics supports ConnectTel’s strategic "
                         "decisions more effectively than any one alone.")

    def test_mandatory_example_has_second_attempt(self):
        atts = oc._attempt_ladder(self.MANDATORY, [])
        self.assertIn(2, [a["attempt"] for a in atts])

    def test_having_said_that_becomes_however(self):
        atts = oc._attempt_ladder("Having said that, the effect was small.", [])
        self.assertEqual(atts[0]["candidate"], "However, the effect was small.")

    def test_as_can_be_seen_is_made_direct(self):
        atts = oc._attempt_ladder("As can be seen, the trend was clear.", [])
        self.assertEqual(atts[0]["candidate"], "As shown, the trend was clear.")

    def test_valid_academic_opening_has_no_ladder(self):
        self.assertEqual(oc._attempt_ladder("Using this method, we measured the effect.", []), [])

    def test_as_such_still_untouched(self):
        self.assertIsNone(oc.suggest("As such, the model is limited.", []))
        self.assertEqual(oc._attempt_ladder("As such, the model is limited.", []), [])


if __name__ == "__main__":
    unittest.main()

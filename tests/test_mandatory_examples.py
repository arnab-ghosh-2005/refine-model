"""Mandatory regression examples, checked through the real DOCX write-back path. Offline. Run from service/."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))

import refine_engine as E  # noqa: E402
import opener_correction as O  # noqa: E402
from test_opener_writeback import run  # noqa: E402

BODY = "1. Introduction"


def written(sentence, extra=()):
    """Run the sentence as a body paragraph through refine_file and return the saved paragraph texts."""
    paras = [("h", BODY), ("p", sentence)] + [("p", x) for x in extra]
    return run(paras)[1]


class MandatoryOpeners(unittest.TestCase):
    def test_together_these_methods_writeback(self):
        out = written("Together these methods move ConnectTel from intuition to evidence.")
        self.assertIn("These methods move ConnectTel from intuition to evidence.", out)

    def test_used_together_writeback(self):
        out = written("Used together, the three types of analytics support ConnectTel’s strategic decisions "
                      "more effectively than any one alone.")
        self.assertIn("The combined use of the three types of analytics supports ConnectTel’s strategic "
                      "decisions more effectively than any one alone.", out)

    def test_there_are_however_comma_form_kept(self):
        # Correct writing: "There are, however, limitations." is not reordered (contextual validation).
        out = written("There are, however, limitations.")
        self.assertIn("There are, however, limitations.", out)
        self.assertNotIn("However, there are limitations.", out)

    def test_there_are_however_missing_comma_repaired(self):
        out = written("There are however several limitations.")
        self.assertIn("There are, however, several limitations.", out)

    def test_choice_of_technique_not_invented_without_context(self):
        # Only a neighbour's topic may anchor the reword. With no neighbour, the sentence must stay as written.
        out = written("The choice of technique matters.")
        self.assertIn("The choice of technique matters.", out)


class ValidOpeningsUnchanged(unittest.TestCase):
    def test_as_such_untouched(self):
        out = written("As such, the findings guide the next stage of the study.")
        self.assertIn("As such, the findings guide the next stage of the study.", out)

    def test_method_opening_untouched(self):
        out = written("Using this method, we measured the latency across three regions.")
        self.assertIn("Using this method, we measured the latency across three regions.", out)

    def test_suggest_is_none_for_valid_opening(self):
        self.assertIsNone(O.suggest("Using this method, we measured the latency across three regions.", []))


class ShortSentenceControls(unittest.TestCase):
    def test_meaningful_short_sentence_kept(self):
        out = written("The model converged after 12 epochs on the ConnectTel data.", extra=["Results vary."])
        self.assertIn("Results vary.", out)


class CitationBearing(unittest.TestCase):
    def test_citation_sentence_not_merged_with_previous(self):
        prev = "The model was trained on 500 samples from the archive."
        frag = "and tested by Lee (2021)."
        out = written(prev + " " + frag)
        joined = " ".join(out)
        self.assertIn("Lee (2021)", joined)
        self.assertNotIn("archive, and tested by Lee", joined)


if __name__ == "__main__":
    unittest.main()

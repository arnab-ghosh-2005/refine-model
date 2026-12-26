"""Independent benchmark fixture checks; the answer key is not produced by the pipeline."""
import json
import os
import unittest

from docx import Document

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data", "benchmark_25")


class IndependentBenchmarkFixtureTests(unittest.TestCase):
    def test_answer_key_counts_and_documents_are_independent(self):
        with open(os.path.join(DATA, "answer_key.json"), encoding="utf-8") as f:
            key = json.load(f)
        self.assertEqual(key["raw_error_count"], 25)
        self.assertEqual(key["humanized_remaining_error_count"], 9)
        self.assertEqual(key["baseline_refined_remaining_error_count"], 21)
        self.assertEqual(key["baseline_errors_reintroduced"], 12)
        self.assertEqual(key["baseline_existing_planted_errors_corrected"], 0)
        self.assertEqual(len(key["errors"]), 25)
        for name in ("raw.docx", "humanized.docx", "refined_baseline.docx"):
            self.assertTrue(os.path.isfile(os.path.join(DATA, name)), name)
            Document(os.path.join(DATA, name))

    def test_answer_key_flags_match_the_independent_counts(self):
        with open(os.path.join(DATA, "answer_key.json"), encoding="utf-8") as f:
            key = json.load(f)
        self.assertEqual(
            sum(e["humanized_remaining"] for e in key["errors"]), 9)
        self.assertEqual(
            sum(e["baseline_refined_remaining"] for e in key["errors"]), 21)
        self.assertEqual(
            sum(e["baseline_refined_remaining"]
                and not e["humanized_remaining"] for e in key["errors"]), 12)


if __name__ == "__main__":
    unittest.main()

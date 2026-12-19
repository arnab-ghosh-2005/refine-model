"""Tests for source-grounded dataset extension and Colab training input."""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PREP = os.path.join(HERE, "..", "..", "_diag", "training_prep")
sys.path.insert(0, PREP)

import extend_source_grounded_dataset as E  # noqa: E402
import colab_train_flan_t5_lora as T  # noqa: E402
import build_nonidentical_source_grounded as N  # noqa: E402


class SourceGroundedDataset(unittest.TestCase):
    def test_extension_preserves_rows_and_creates_verified_fields(self):
        rows = [
            {"id": "1", "split": "train", "category": "grammar_article",
             "input": "A policy is needed.", "target": "The policy is needed.", "verified": True},
            {"id": "2", "split": "train", "category": "clean_preservation",
             "input": "The policy is needed.", "target": "The policy is needed.", "verified": True},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "train.jsonl")
            output = os.path.join(tmp, "source_grounded_train.jsonl")
            with open(source, "w", encoding="utf-8") as f:
                for row in rows:
                    f.write(json.dumps(row) + "\n")
            count, skipped = E.extend_split(source, output)
            self.assertEqual(count, 2)
            self.assertEqual(skipped, 0)
            with open(output, encoding="utf-8") as f:
                extended = [json.loads(line) for line in f]
            self.assertEqual([r["original"] for r in extended],
                             ["The policy is needed.", "The policy is needed."])
            self.assertEqual([r["damaged"] for r in extended],
                             ["A policy is needed.", "The policy is needed."])
            self.assertTrue(all(r["source_grounded"] and r["verified"] for r in extended))

    def test_training_input_uses_source_and_damaged_sentence(self):
        row = {
            "source_grounded": True,
            "original": "The budget is USD 20 million.",
            "damaged": "The budget is USD 30 million.",
            "corrected": "The budget is USD 20 million.",
        }
        text = T.build_training_input(row)
        self.assertIn("Original source:", text)
        self.assertIn(row["original"], text)
        self.assertIn(row["damaged"], text)
        self.assertEqual(T.build_training_target(row), row["corrected"])

    def test_validation_overlap_is_pruned_against_train(self):
        rows = [
            {"id": "1", "split": "train", "category": "grammar_article",
             "input": "A policy is needed.", "target": "The policy is needed.", "verified": True},
            {"id": "2", "split": "train", "category": "clean_preservation",
             "input": "The policy is needed.", "target": "The policy is needed.", "verified": True},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "train.jsonl")
            output = os.path.join(tmp, "source_grounded_train.jsonl")
            with open(source, "w", encoding="utf-8") as f:
                for row in rows:
                    f.write(json.dumps(row) + "\n")
            count, skipped = E.extend_split(source, output)
            self.assertEqual((count, skipped), (2, 0))
            with open(output, encoding="utf-8") as f:
                train_rows = [json.loads(line) for line in f]
            prune = {
                "original": {r["original"] for r in train_rows},
                "damaged": {r["damaged"] for r in train_rows},
            }
            valid = os.path.join(tmp, "valid.jsonl")
            valid_output = os.path.join(tmp, "source_grounded_valid.jsonl")
            with open(valid, "w", encoding="utf-8") as f:
                f.write(json.dumps(rows[0]) + "\n")
            count, skipped = E.extend_split(valid, valid_output, prune_against=prune)
            self.assertEqual((count, skipped), (0, 1))

    def test_clean_preservation_can_be_included(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "train.jsonl")
            with open(path, "w", encoding="utf-8") as f:
                f.write(json.dumps({"category": "clean_preservation", "input": "Clean.",
                                    "target": "Clean."}) + "\n")
            self.assertEqual(T.load_jsonl(path, keep_clean=False), [])
            self.assertEqual(len(T.load_jsonl(path, keep_clean=True)), 1)

    def test_non_identical_evidence_preserves_protected_facts(self):
        target = "The budget is USD 20 million and Smith approved it in 2025."
        evidence = N.make_evidence(target, "row-1")
        self.assertNotEqual(evidence, target)
        self.assertEqual(N.protected_tokens(evidence), N.protected_tokens(target))

    def test_feedback_benchmark_has_27_separate_cases(self):
        path = os.path.join(PREP, "feedback_regression_cases.jsonl")
        with open(path, encoding="utf-8") as f:
            rows = [json.loads(line) for line in f if line.strip()]
        self.assertEqual(len(rows), 27)
        self.assertTrue(all(r["benchmark_only"] for r in rows))
        self.assertTrue(all(r["original"] != r["corrected"] for r in rows))
        self.assertTrue(all(r["damaged"] != r["corrected"] for r in rows))


if __name__ == "__main__":
    unittest.main()

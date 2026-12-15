"""Context-aware citation placement: positive, negative and ambiguous cases.

A fake sentence model returns fixed vectors so the similarity values are exact and the tests
do not depend on the real embedding model.
"""
import os
import sys
import tempfile
import unittest

import numpy as np
from docx import Document

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

from engine import citation_recovery as CR  # noqa: E402
from engine import refine_engine as E  # noqa: E402


class FakeModel:
    """Maps each sentence text to a preset vector; unknown text gets an orthogonal vector."""

    def __init__(self, table, dim=8):
        self.table = table
        self.dim = dim

    def encode(self, texts, convert_to_numpy=True, normalize_embeddings=True, batch_size=64):
        out = []
        for t in texts:
            v = np.zeros(self.dim)
            key = self.table.get(t)
            if key is None:
                v[-1] = 1.0
            else:
                v[:] = key
            n = np.linalg.norm(v)
            out.append(v / n if n else v)
        return np.asarray(out)


def _docx(paragraph_texts):
    path = os.path.join(tempfile.mkdtemp(), "doc.docx")
    d = Document()
    d.add_heading("1. Introduction", 1)
    for t in paragraph_texts:
        d.add_paragraph(t)
    d.save(path)
    return path


def _vec(*pairs, dim=8):
    v = np.zeros(dim)
    for i, w in pairs:
        v[i] = w
    return v


class CitationPlacement(unittest.TestCase):
    def _run(self, base_text, cur_text, table):
        # The claim text (citation removed) is embedded too, so give it the same vector as its sentence.
        table = dict(table)
        for sent in list(table):
            table.setdefault(CR._claim_text(sent), table[sent])
        base = E.Docx(_docx([base_text]))
        cur = E.Docx(_docx([cur_text]))
        results, repairs, _ = CR.analyse(base, cur, FakeModel(table), log=lambda *a, **k: None)
        return results, repairs

    def test_positive_clear_target_restores_citation_to_matched_sentence(self):
        base = "Public transport investment improves access to jobs (Smith, 2020)."
        cur = "Public transport investment improves access to jobs. Schools remain underfunded."
        sent_a = "Public transport investment improves access to jobs."
        table = {
            "Public transport investment improves access to jobs (Smith, 2020).": _vec((0, 1.0)),
            sent_a: _vec((0, 1.0)),
            "Schools remain underfunded.": _vec((4, 1.0)),
        }
        results, repairs = self._run(base, cur, table)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["outcome"], "restored")
        self.assertIn("restore", next(iter(repairs.values())))

    def test_negative_unrelated_citation_is_not_restored(self):
        base = "Public transport investment improves access to jobs (Smith, 2020)."
        cur = "Quantum chromodynamics describes gluon interactions."
        table = {
            "Public transport investment improves access to jobs (Smith, 2020).": _vec((0, 1.0)),
            cur: _vec((5, 1.0)),
        }
        results, repairs = self._run(base, cur, table)
        self.assertEqual(results[0]["outcome"], "unresolved")
        self.assertEqual(repairs, {})

    def test_ambiguous_target_is_reported_not_restored(self):
        base = "Public transport investment improves access to jobs (Smith, 2020)."
        cur = ("Public transport investment improves access to jobs for residents. "
               "Public transport investment improves access to jobs for students.")
        a = "Public transport investment improves access to jobs for residents."
        b = "Public transport investment improves access to jobs for students."
        table = {
            "Public transport investment improves access to jobs (Smith, 2020).": _vec((0, 1.0)),
            a: _vec((0, 0.9), (1, 0.1)),
            b: _vec((0, 0.9), (2, 0.1)),
        }
        results, repairs = self._run(base, cur, table)
        self.assertEqual(results[0]["outcome"], "unresolved")
        self.assertIn("ambiguous placement", results[0]["reason"])
        self.assertEqual(repairs, {})


if __name__ == "__main__":
    unittest.main()

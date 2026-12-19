"""End-to-end through the FastAPI app with generated DOCX inputs (SYNTHETIC fixtures, not client documents).
Uploads a DOCX, polls the job to completion, downloads the refined DOCX, Excel report and JSON audit, then
reopens each and checks the saved content. Model rewrite is disabled here; the model path is covered by the
offline unit tests. Run from service/."""
import io
import json
import shutil
import tempfile
import time
import unittest

from docx import Document
from openpyxl import load_workbook

from fastapi.testclient import TestClient
from app import main

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
CLEAN = "The survey was administered to 120 participants across three urban districts (Smith, 2021)."
INFORMAL = "The approach is kind of a big deal for rural transport policy in several regions."
NUMBER = "Mean wait times fell from 14 to 9 minutes after the change (p < 0.01)."
REF = "Smith, J. (2021). Urban survey methods. Journal of Transport, 4(2), 10-20."


def _docx(body_lines):
    d = Document()
    d.add_heading("1. Introduction", 1)
    for t in body_lines:
        d.add_paragraph(t)
    d.add_heading("References", 1)
    d.add_paragraph(REF)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


class ApiEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Isolate the test job store from a live server sharing service/data: on startup the worker
        # re-queues "running" jobs from the store, which would otherwise block behind live work.
        import dataclasses
        cls._tmp = tempfile.mkdtemp(prefix="refine_test_data_")
        cls._orig_settings = main.settings
        main.settings = dataclasses.replace(main.settings, data_dir=cls._tmp)
        # The context manager runs the app's startup hook (job store, worker). Without it, job creation fails.
        cls._ctx = TestClient(main.app, raise_server_exceptions=False)
        cls.client = cls._ctx.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls._ctx.__exit__(None, None, None)
        main.settings = cls._orig_settings
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def _run(self, opts, body):
        r = self.client.post("/api/jobs",
                             files={"file": ("synthetic_in.docx", _docx(body), DOCX_MIME)},
                             data={"options": json.dumps(opts)})
        self.assertEqual(r.status_code, 202, r.text)
        jid = r.json()["jid"]
        status = "queued"
        for _ in range(240):
            status = self.client.get("/api/jobs/%s" % jid).json()["status"]
            if status in ("done", "failed", "error"):
                break
            time.sleep(0.5)
        self.assertEqual(status, "done", self.client.get("/api/jobs/%s" % jid).text)
        return jid

    def test_clean_and_numeric_sentences_survive_api_round_trip(self):
        for intensity in ("light", "medium", "strong"):
            for ctx in (False, True):
                jid = self._run({"intensity": intensity, "contextual_style": ctx}, [CLEAN, NUMBER])
                docx = self.client.get("/api/jobs/%s/refined-doc" % jid)
                self.assertEqual(docx.status_code, 200)
                texts = [p.text for p in Document(io.BytesIO(docx.content)).paragraphs]
                self.assertIn(CLEAN, texts, (intensity, ctx))
                self.assertIn(NUMBER, texts, (intensity, ctx))
                self.assertTrue(any("Urban survey methods" in t for t in texts), (intensity, ctx))

    def test_outputs_reopen_as_xlsx_and_json(self):
        jid = self._run({"intensity": "medium", "contextual_style": True},
                        [CLEAN, INFORMAL])
        rep = self.client.get("/api/jobs/%s/report" % jid)
        self.assertEqual(rep.status_code, 200)
        wb = load_workbook(io.BytesIO(rep.content))
        self.assertTrue(wb.sheetnames)
        aud = self.client.get("/api/jobs/%s/audit" % jid)
        self.assertEqual(aud.status_code, 200)
        data = json.loads(aud.content.decode("utf-8"))
        self.assertIsInstance(data, (dict, list))

    def test_word_count_stays_within_body_tolerance(self):
        body = [CLEAN, INFORMAL, NUMBER]
        jid = self._run({"intensity": "strong", "contextual_style": True}, body)
        out = [p.text for p in Document(io.BytesIO(self.client.get("/api/jobs/%s/refined-doc" % jid).content)).paragraphs]
        # Body paragraphs only: headings and the reference list are excluded from the tolerance.
        body_out = [t for t in out if t and t not in ("1. Introduction", "References") and t != REF]
        before = sum(len(t.split()) for t in body)
        after = sum(len(t.split()) for t in body_out)
        self.assertLessEqual(abs(after - before), 20, (before, after))


if __name__ == "__main__":
    unittest.main()

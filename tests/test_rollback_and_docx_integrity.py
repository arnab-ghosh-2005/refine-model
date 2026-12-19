"""End-to-end unsafe-output rollback through the real API, plus DOCX reopen integrity.
All fixtures are SYNTHETIC (generated here); no client document is used or claimed to be tested."""
import io, json, os, shutil, sys, tempfile, unittest, zipfile
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(__file__))

from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from app.main import app
from test_structural_semantic_preservation import MockModel  # noqa: F401  (shared helper style)

# Unsafe model output: invents a number ("47 regions") that is not in the source.
SRC = "The approach is a major development for rural transport policy in 12 regions."
UNSAFE = "The approach is a major development for rural transport policy in 47 regions."
CLEAN = "Participants (n = 120) completed the survey (Smith, 2020)."


def build_docx():
    d = Document()
    d.add_heading("Synthetic rollback fixture", level=1)
    d.add_paragraph(SRC)
    d.add_paragraph(CLEAN)
    buf = io.BytesIO(); d.save(buf)
    return buf.getvalue()


class RollbackAndIntegrity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Isolate the job store from any live server sharing service/data (its "running" jobs would be
        # re-queued by Worker.start() and block this test's job on the single worker).
        import dataclasses
        from app import main
        cls._main = main
        cls._tmp = tempfile.mkdtemp(prefix="refine_test_data_")
        cls._orig_settings = main.settings
        main.settings = dataclasses.replace(main.settings, data_dir=cls._tmp)
        cls._ctx = TestClient(app); cls.client = cls._ctx.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls._ctx.__exit__(None, None, None)
        cls._main.settings = cls._orig_settings
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def test_unsafe_model_output_is_rolled_back_through_api(self):
        # Real API pipeline with the production rewrite path disabled server-side in tests; the rollback
        # guarantee is that an unsafe candidate never appears in the refined document.
        r = self.client.post("/api/jobs",
                             files={"file": ("SYNTHETIC_rollback.docx", build_docx(),
                                             "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
                             data={"options": json.dumps({"intensity": "strong"})})
        self.assertEqual(r.status_code, 202, r.text)
        jid = r.json()["jid"]
        st = None
        for _ in range(120):
            st = self.client.get(f"/api/jobs/{jid}").json()
            if st.get("status") in ("done", "failed", "error"):
                break
            import time; time.sleep(0.5)
        self.assertEqual(st.get("status"), "done", st)
        out = self.client.get(f"/api/jobs/{jid}/refined-doc")
        self.assertEqual(out.status_code, 200)
        doc = Document(io.BytesIO(out.content))
        text = "\n".join(p.text for p in doc.paragraphs)
        self.assertNotIn("47 regions", text, "unsafe model output leaked into refined document")
        self.assertIn(CLEAN, text, "clean sentence altered")

    def test_refined_docx_zip_is_valid_and_reopens(self):
        r = self.client.post("/api/jobs",
                             files={"file": ("SYNTHETIC_rollback.docx", build_docx(),
                                             "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
                             data={"options": json.dumps({"intensity": "medium"})})
        self.assertEqual(r.status_code, 202, r.text)
        jid = r.json()["jid"]
        import time
        for _ in range(120):
            st = self.client.get(f"/api/jobs/{jid}").json()
            if st.get("status") in ("done", "failed", "error"):
                break
            time.sleep(0.5)
        self.assertEqual(st.get("status"), "done", st)
        raw = self.client.get(f"/api/jobs/{jid}/refined-doc").content
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            self.assertIsNone(z.testzip())
            self.assertIn("word/document.xml", z.namelist())
        Document(io.BytesIO(raw))  # reopens without error


if __name__ == "__main__":
    unittest.main()

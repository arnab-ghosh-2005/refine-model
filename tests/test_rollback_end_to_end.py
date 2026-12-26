"""END-TO-END ROLLBACK through the real FastAPI pipeline with a CONTROLLED MOCK model.
The mock deliberately returns an unsafe correction (an invented number). Checks:
  1. the model was actually invoked,
  2. the safety gate rejected its output (no unsafe text in the refined DOCX),
  3. the original sentence is preserved verbatim,
  4. a rejection record appears in the audit JSON.
All fixtures are SYNTHETIC. No client document is used or claimed to be tested."""
import io, json, os, shutil, sys, tempfile, time, unittest
from unittest import mock
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from docx import Document
from fastapi.testclient import TestClient
import engine.refine_engine as E
from app.main import app

SRC = "The approach is kind of a big deal for the field of rural transport policy in 12 regions."
UNSAFE = "The approach is a major development for rural transport policy in 47 regions."
CLEAN = "Participants (n = 120) completed the survey (Smith, 2020)."
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def build_docx():
    d = Document()
    d.add_heading("Synthetic rollback fixture", level=1)
    d.add_paragraph(SRC)
    d.add_paragraph(CLEAN)
    buf = io.BytesIO(); d.save(buf)
    return buf.getvalue()


class ControlledUnsafeModel:
    """Replaces Backends.rewrite. Returns UNSAFE for every candidate that contains the source sentence."""
    def __init__(self):
        self.calls = 0
        self.inputs = []

    def rewrite(self, sentences, prompt, sections=None, beams=1):
        self.calls += 1
        self.inputs.extend(sentences)
        return [UNSAFE if SRC in s else s for s in sentences]


class RollbackEndToEnd(unittest.TestCase):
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
        # service/.env may set USE_MODEL_REWRITE=false for production. This test
        # exercises the rewrite-and-rollback gate, so force the rewrite path on
        # for the duration of the class only; .env loading itself is unchanged.
        cls._env_patch = mock.patch.dict(os.environ, {"USE_MODEL_REWRITE": "true"})
        cls._env_patch.start()
        cls._ctx = TestClient(app); cls.client = cls._ctx.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls._ctx.__exit__(None, None, None)
        cls._env_patch.stop()
        cls._main.settings = cls._orig_settings
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def _run_job(self, intensity):
        model = ControlledUnsafeModel()
        with mock.patch.object(E.Backends, "rewrite", model.rewrite):
            r = self.client.post("/api/jobs",
                                 files={"file": ("SYNTHETIC_rollback.docx", build_docx(), DOCX_MIME)},
                                 data={"options": json.dumps({"intensity": intensity, "contextual_style": True})})
            self.assertEqual(r.status_code, 202, r.text)
            jid = r.json()["jid"]
            st = {}
            for _ in range(240):
                st = self.client.get(f"/api/jobs/{jid}").json()
                if st.get("status") in ("done", "failed", "error"):
                    break
                time.sleep(0.5)
        self.assertEqual(st.get("status"), "done", st)
        return jid, model

    def test_unsafe_mock_output_is_rejected_and_original_kept(self):
        jid, model = self._run_job("strong")
        # 1. the model was actually invoked on the source sentence
        self.assertGreater(model.calls, 0, "mock model was never invoked")
        self.assertIn(SRC, model.inputs, "source sentence was never sent to the model")
        # 2 + 3. unsafe output absent, original sentence preserved
        out = self.client.get(f"/api/jobs/{jid}/refined-doc")
        self.assertEqual(out.status_code, 200)
        text = "\n".join(p.text for p in Document(io.BytesIO(out.content)).paragraphs)
        self.assertNotIn("47 regions", text, "unsafe mock output reached the refined document")
        self.assertIn(SRC, text, "original sentence not preserved after rollback")
        self.assertIn(CLEAN, text, "clean sentence altered")
        # 4. rejection recorded in the audit JSON
        audit = self.client.get(f"/api/jobs/{jid}/audit")
        self.assertEqual(audit.status_code, 200)
        blob = audit.content.decode("utf-8")
        data = json.loads(blob)  # must parse
        self.assertIn("47 regions", blob, "rejected candidate not recorded in audit")
        self.assertIn("Rolled back", blob, "no rollback outcome recorded in audit")
        self.assertIn("protected item (citation/number/term) changed", blob,
                      "gate rejection reason not recorded in audit")

    def test_rollback_holds_at_medium_intensity(self):
        jid, model = self._run_job("medium")
        out = self.client.get(f"/api/jobs/{jid}/refined-doc")
        text = "\n".join(p.text for p in Document(io.BytesIO(out.content)).paragraphs)
        self.assertNotIn("47 regions", text)


if __name__ == "__main__":
    unittest.main()

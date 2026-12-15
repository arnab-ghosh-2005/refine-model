"""Fail-closed release: a run with an unresolved critical integrity failure must not be served
as a successfully refined document, while its diagnostics stay available."""
import os
import shutil
import tempfile
import unittest
from unittest import mock

from docx import Document

from app import jobs as J
from engine.refine_engine import Config, Backends, refine_file


def _sample_docx(path):
    d = Document()
    d.add_paragraph("Institutional evidence found that public transport investment improves access.")
    d.add_paragraph("The policy reduces costs for households in the region.")
    d.save(path)


class FailClosedReleaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = J.JobStore(self.tmp)
        self.jid = "0" * 31 + "1"
        os.makedirs(self.store.dir(self.jid), exist_ok=True)
        _sample_docx(os.path.join(self.store.dir(self.jid), "input.docx"))
        self.job = J.new_job(self.jid, {"use_model_rewrite": False, "use_languagetool": False,
                                        "use_nli": False}, "input.docx")
        self.store.save(self.job)
        self.cfg = Config(use_languagetool=False, use_model_rewrite=False, use_nli=False)
        self.backends = Backends(self.cfg, log=lambda *a: None).load()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run_worker(self, integrity):
        """Run the real worker on the stored job; only the integrity result is injected."""
        real = refine_file

        def fake(in_path, out_dir, cfg, backends, log, baseline_path=None):
            res = real(in_path, out_dir, cfg, backends, log, baseline_path=baseline_path)
            res["integrity"] = integrity(res["integrity"])
            return res

        worker = J.Worker(self.store, self.backends, concurrency=1)
        with mock.patch.object(J, "refine_file", side_effect=fake):
            worker._process(self.jid)
        return self.store.get(self.jid)

    def _client(self):
        from fastapi.testclient import TestClient
        from app import main
        main.state.update(store=self.store)
        return TestClient(main.app, raise_server_exceptions=False), main

    def test_passing_run_is_released(self):
        job = self._run_worker(lambda ints: ints)
        self.assertEqual(job["status"], "done")
        client, _ = self._client()
        self.assertEqual(client.get("/api/jobs/%s/download" % self.jid).status_code, 200)

    def test_critical_failure_blocks_download_and_keeps_diagnostics(self):
        def fail_one(ints):
            return ints + [dict(check="Synthetic critical check", passed=False, detail="forced for test")]
        job = self._run_worker(fail_one)
        self.assertEqual(job["status"], "failed")
        self.assertIn("release blocked", job["error"])
        self.assertIn("Synthetic critical check", job["error"])
        # diagnostics preserved for investigation
        self.assertTrue(any(i["check"] == "Synthetic critical check" and not i["passed"]
                            for i in job["integrity"]))
        client, _ = self._client()
        for path in ("download", "refined-doc", "report", "audit", "files/refined.docx"):
            r = client.get("/api/jobs/%s/%s" % (self.jid, path))
            self.assertEqual(r.status_code, 409, path)
            self.assertNotEqual(r.headers.get("content-type", ""), J and
                                "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        status = client.get("/api/jobs/%s" % self.jid).json()
        self.assertEqual(status["status"], "failed")
        self.assertFalse(status["integrity"][-1]["passed"])

    def test_failed_run_output_files_remain_on_disk_for_investigation(self):
        self._run_worker(lambda ints: ints + [dict(check="x", passed=False, detail="")])
        out = os.path.join(self.store.dir(self.jid), "output")
        self.assertTrue(os.path.isdir(out))
        self.assertTrue(any(f.endswith(".docx") for f in os.listdir(out)))


if __name__ == "__main__":
    unittest.main()

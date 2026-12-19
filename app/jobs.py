"""File-backed job store and a single background worker.

The NLP models are not thread-safe and are heavy, so exactly one worker thread runs refinements in order.
Job state is written to <data_dir>/jobs/<id>/job.json so it survives restarts.
"""
import json
import os
import queue
import shutil
import threading
import time
import traceback
import uuid
from datetime import datetime, timezone

from engine.refine_engine import Config, refine_file

_lock = threading.Lock()


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class JobStore:
    def __init__(self, data_dir):
        self.root = os.path.join(data_dir, "jobs")
        os.makedirs(self.root, exist_ok=True)

    def dir(self, job_id):
        return os.path.join(self.root, job_id)

    def save(self, job):
        d = self.dir(job["id"])
        os.makedirs(d, exist_ok=True)
        tmp = os.path.join(d, "job.json.tmp")
        dest = os.path.join(d, "job.json")
        # Keep the replace inside the same lock that get() reads under: on Windows os.replace
        # raises PermissionError while another handle (e.g. an API poll) has job.json open.
        with _lock:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(job, f, indent=1, default=str)
            for attempt in range(20):
                try:
                    os.replace(tmp, dest)
                    break
                except PermissionError:
                    if attempt == 19:
                        raise
                    time.sleep(0.01)

    def get(self, job_id):
        if not job_id or not all(c in "0123456789abcdef-" for c in job_id):
            return None
        p = os.path.join(self.dir(job_id), "job.json")
        if not os.path.exists(p):
            return None
        # Read under the same lock that save() holds while writing, so a poll never sees a half-written file.
        with _lock, open(p, encoding="utf-8") as f:
            return json.load(f)

    def new_job_id(self):
        return uuid.uuid4().hex

    def prune(self, keep):
        """Delete the oldest finished jobs beyond `keep`."""
        ids = sorted(os.listdir(self.root), key=lambda i: os.path.getmtime(self.dir(i)))
        for jid in ids[:-keep] if keep and len(ids) > keep else []:
            job = self.get(jid)
            if job and job["status"] in ("done", "failed"):
                shutil.rmtree(self.dir(jid), ignore_errors=True)


class Worker:
    def __init__(self, store, backends, concurrency=1):
        self.store = store
        self.backends = backends
        self.q = queue.Queue()
        self.threads = [threading.Thread(target=self._run, daemon=True, name="refine-worker-%d" % i)
                        for i in range(max(1, concurrency))]

    def start(self):
        for t in self.threads:
            t.start()
        # re-queue jobs that were pending when the server last stopped
        for jid in os.listdir(self.store.root):
            job = self.store.get(jid)
            if job and job["status"] in ("queued", "running"):
                job["status"] = "queued"
                self.store.save(job)
                self.q.put(jid)

    def submit(self, job_id):
        self.q.put(job_id)

    def queue_position(self):
        return self.q.qsize()

    def _run(self):
        while True:
            jid = self.q.get()
            try:
                self._process(jid)
            except Exception:
                job = self.store.get(jid) or {"id": jid}
                job.update(status="failed", error="internal error", finished_at=_now())
                self.store.save(job)
                traceback.print_exc()
            finally:
                self.q.task_done()

    def _process(self, jid):
        job = self.store.get(jid)
        if job is None:
            return
        job.update(status="running", started_at=_now())
        self.store.save(job)
        try:
            overrides = job.get("options") or {}
            cfg = Config(**overrides)
            # Rewriting and prose humanization are controlled server-side.
            # Prose humanization remains disabled; rewriting uses the configured backend.
            cfg.use_model_rewrite = os.getenv("USE_MODEL_REWRITE", "true").strip().lower() in (
                "1", "true", "yes", "on"
            )
            cfg.use_languagetool = os.getenv("USE_LANGUAGETOOL", "false").strip().lower() in (
                "1", "true", "yes", "on"
            )
            cfg.rewrite_model = os.getenv("REWRITE_MODEL", "google/flan-t5-base").strip()
            cfg.rewrite_tone = "academic"
            cfg.model_batch_size = int(os.getenv("MODEL_BATCH_SIZE", "4"))
            cfg.humanize_edits = False
            in_path = os.path.join(self.store.dir(jid), "input.docx")
            out_dir = os.path.join(self.store.dir(jid), "output")
            logs = []

            def log(*a):
                logs.append(" ".join(str(x) for x in a))
                job["log"] = logs[-200:]

            baseline_path = None
            if job.get("baseline"):
                baseline_path = os.path.join(self.store.dir(jid), "baseline.docx")
            res = refine_file(in_path, out_dir, cfg, self.backends, log, baseline_path=baseline_path)
            job["stats"] = dict(res["stats"])
            dual_rec = res.get("dual_document_recovery")
            if dual_rec and dual_rec.get("semantic_recovery"):
                job["semantic_recovery"] = dual_rec["semantic_recovery"]
                job["stats"]["semantic_recovery"] = dual_rec["semantic_recovery"].get("metrics", {})
            audit_rec = res.get("citation_recovery")
            if audit_rec:
                job["stats"]["citation_recovery"] = audit_rec.get("summary")
                job["stats"]["citation_recovery_words_added"] = audit_rec.get("words_added")
            job["integrity"] = res["integrity"]
            job["files"] = {
                "docx": os.path.relpath(res["docx"], self.store.dir(jid)),
                "report": os.path.relpath(res["report"], self.store.dir(jid)),
                "audit": os.path.relpath(res["audit"], self.store.dir(jid)),
            }
            # Fail closed: a run with any failed integrity check is not released as refined.
            # Its files and diagnostics are kept for investigation, but the job is not "done",
            # so the download endpoints refuse to serve the document.
            failed_checks = [i["check"] for i in res["integrity"] if not i.get("passed")]
            if failed_checks:
                job.update(status="failed", finished_at=_now(),
                           error="release blocked: %d integrity check(s) failed: %s"
                                 % (len(failed_checks), "; ".join(failed_checks))[:500])
            else:
                job.update(status="done", finished_at=_now())
        except Exception as e:
            job.update(status="failed", error=str(e)[:500], finished_at=_now())
        self.store.save(job)


def new_job(job_id, options, filename):
    return {
        "id": job_id,
        "status": "queued",
        "filename": filename,
        "options": options,
        "created_at": _now(),
        "started_at": None,
        "finished_at": None,
        "error": None,
        "stats": None,
        "semantic_recovery": None,
        "integrity": None,
        "files": None,
        "log": [],
    }

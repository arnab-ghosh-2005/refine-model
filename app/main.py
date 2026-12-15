"""HTTP API for the academic writing refinement engine.

Primary flow:
  1. GET  /api/health                      check the service is up
  2. POST /api/jobs                        upload a .docx, get a job id (jid)
  3. GET  /api/jobs/{jid}                  poll until status is "done" or "failed"
  4. GET  /api/jobs/{jid}/refined-doc      download the refined .docx
  5. GET  /api/jobs/{jid}/report           refinement report (.xlsx)
  6. GET  /api/jobs/{jid}/audit            audit log (.json)

"""
import json
import os
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from engine.refine_engine import Backends, Config
from app import jobs as J
from app.config import Settings
from app.env import load_env

load_env()   # reads service/.env if present; real environment variables take priority
settings = Settings.from_env()
state = {}

# Options a client may set. Model names and runtime switches stay server-side.
ALLOWED_OPTIONS = {
    "english", "intensity", "rewrite_tone", "use_languagetool", "use_nli", "contextual_style", "short_expand",
    "sim_threshold_model", "sim_threshold_rule", "nli_threshold", "max_word_change_ratio",
    "max_length_change", "substantial_ratio", "min_body_words", "edit_tables", "glossary",
    "long_sentence_words", "word_limit", "word_tolerance", "word_tolerance_words", "trim_to_limit", "word_count_offset",
    "platform_word_count", "min_citations", "min_verified_sources", "max_ref_age_years",
    "check_references", "crossref_email",
}
DOCX_MAGIC = b"PK\x03\x04"
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
MEDIA = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "report": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "audit": "application/json",
}
# Which output /download returns. Set DOWNLOAD_FILE=docx|report|audit.
DOWNLOAD_FILE = os.getenv("DOWNLOAD_FILE", "docx")
# Named files accepted by /files/{name}.
FILE_NAMES = {"refined.docx": "docx", "report.xlsx": "report", "audit.json": "audit"}


def _env_flag(name, default):
    v = os.getenv(name)
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Server-side switches for the heavy components (env vars, default on).
    # Turn LanguageTool off on hosts without Java (e.g. Render's Python runtime).
    # The rewrite backend uses a local Hugging Face Transformers model.
    cfg = Config(
        use_languagetool=_env_flag("USE_LANGUAGETOOL", True),
        use_model_rewrite=_env_flag("USE_MODEL_REWRITE", True),
        humanize_edits=False,
        use_nli=_env_flag("USE_NLI", True),
        rewrite_model=os.getenv("REWRITE_MODEL", "google/flan-t5-base").strip(),
        rewrite_tone="academic",
        model_batch_size=int(os.getenv("MODEL_BATCH_SIZE", "4")),
    )
    log = lambda *a: print(*a, flush=True)
    engine = os.getenv("ENGINE", "transformers").strip().lower()
    if engine != "transformers":
        raise RuntimeError("Unsupported ENGINE=%r; use ENGINE=transformers" % engine)
    backends = Backends(cfg, log=log).load()
    if cfg.intensity != "light" and (cfg.use_languagetool or cfg.use_model_rewrite) and not (
        backends.status.get("LanguageTool grammar", "").startswith("OK")
        or backends.status.get("grammar / clarity model", "").startswith("OK")
    ):
        log("WARNING: local model unavailable; service will run with deterministic fallbacks:",
            backends.status)
    store = J.JobStore(settings.data_dir)
    # Jobs run in parallel threads that share the loaded models (one copy in RAM).
    # Raise MAX_CONCURRENT_JOBS only if memory allows; each running job adds working memory.
    worker = J.Worker(store, backends, concurrency=int(os.getenv("MAX_CONCURRENT_JOBS", "2")))
    worker.start()
    state.update(store=store, worker=worker, backends=backends)
    yield


app = FastAPI(
    title="Academic Writing Refinement API",
    version="1.0.0",
    description="Edits the text of .docx assignments (layout preserved), checks citations, word limit and references.",
    lifespan=lifespan,
)
if settings.cors_origins:
    app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins),
                       allow_methods=["GET", "POST"], allow_headers=["Content-Type"])


def _job_or_404(jid):
    job = state["store"].get(jid)
    if job is None:
        raise HTTPException(404, "job not found")
    return job


def _done_file(jid, kind):
    """Path of a generated output; only available once the job is done."""
    job = _job_or_404(jid)
    if job["status"] != "done":
        raise HTTPException(409, "job is %s; results are available when status is done" % job["status"])
    return os.path.join(state["store"].dir(jid), job["files"][kind])


# ----------------------------------------------------------------------------- health
@app.get("/", include_in_schema=False)
def home():
    """The upload page."""
    path = os.path.join(STATIC_DIR, "index.html")
    with open(path, encoding="utf-8") as f:
        html = f.read()
    return HTMLResponse(html)


@app.get("/api/health")
def health():
    b = state.get("backends")
    return {"status": "ok", "models": b.status if b else {}}


# ----------------------------------------------------------------------------- jobs
@app.post("/api/jobs", status_code=202)
async def create_job(
    file: UploadFile = File(..., description="Assignment .docx to refine (after humanisation)"),
    baseline: UploadFile | None = File(None, description="Optional original .docx before humanisation; enables citation recovery"),
    options: str = Form("{}", description='Optional JSON object, e.g. {"english": "UK", "intensity": "medium"}'),
):
    if not (file.filename or "").lower().endswith(".docx"):
        raise HTTPException(400, "only .docx files are accepted")
    if baseline is not None and baseline.filename and not baseline.filename.lower().endswith(".docx"):
        raise HTTPException(400, "the original document must be a .docx file")
    try:
        opts = json.loads(options or "{}")
    except json.JSONDecodeError:
        raise HTTPException(400, "options must be a JSON object")
    if not isinstance(opts, dict):
        raise HTTPException(400, "options must be a JSON object")
    unknown = set(opts) - ALLOWED_OPTIONS
    if unknown:
        raise HTTPException(400, "unknown option(s): %s" % ", ".join(sorted(unknown)))
    if opts.get("rewrite_tone", "academic") != "academic":
        raise HTTPException(400, "rewrite_tone is fixed to academic")
    try:
        Config(**opts)
    except TypeError as e:
        raise HTTPException(400, "invalid options: %s" % e)

    limit = settings.max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, "file larger than %d MB" % settings.max_upload_mb)
    if not data.startswith(DOCX_MAGIC):
        raise HTTPException(400, "file is not a valid .docx (zip) container")

    store, worker = state["store"], state["worker"]
    jid = uuid.uuid4().hex
    os.makedirs(store.dir(jid), exist_ok=True)
    with open(os.path.join(store.dir(jid), "input.docx"), "wb") as f:
        f.write(data)
    has_baseline = False
    if baseline is not None and baseline.filename:
        bdata = await baseline.read(limit + 1)
        if len(bdata) > limit:
            raise HTTPException(413, "original document larger than %d MB" % settings.max_upload_mb)
        if not bdata.startswith(DOCX_MAGIC):
            raise HTTPException(400, "original document is not a valid .docx (zip) container")
        with open(os.path.join(store.dir(jid), "baseline.docx"), "wb") as f:
            f.write(bdata)
        has_baseline = True
    job = J.new_job(jid, opts, file.filename)
    job["baseline"] = has_baseline
    store.save(job)
    store.prune(settings.max_jobs_kept)
    worker.submit(jid)
    return {"jid": jid, "status": job["status"], "filename": job["filename"],
            "queue_position": worker.queue_position()}


@app.get("/api/jobs/{jid}")
def get_job(jid: str):
    """Status and progress. `progress.latest` is the most recent engine log line."""
    job = _job_or_404(jid)
    log = job.get("log") or []
    return {
        "jid": job["id"],
        "status": job["status"],
        "filename": job["filename"],
        "created_at": job["created_at"],
        "started_at": job["started_at"],
        "finished_at": job["finished_at"],
        "error": job["error"],
        "progress": {"latest": log[-1] if log else None, "recent": log[-10:]},
        "stats": job["stats"],
        "integrity": job["integrity"],
    }


@app.get("/api/jobs/{jid}/refined-doc")
def get_refined_doc(jid: str):
    return FileResponse(_done_file(jid, "docx"), media_type=MEDIA["docx"], filename="refined.docx")


@app.get("/api/jobs/{jid}/report")
def get_report(jid: str):
    return FileResponse(_done_file(jid, "report"), media_type=MEDIA["report"], filename="report.xlsx")


@app.get("/api/jobs/{jid}/audit")
def get_audit(jid: str):
    return FileResponse(_done_file(jid, "audit"), media_type=MEDIA["audit"], filename="audit.json")


@app.get("/api/jobs/{jid}/download")
def get_download(jid: str):
    """The output chosen by the server's DOWNLOAD_FILE setting (default: refined document)."""
    kind = DOWNLOAD_FILE if DOWNLOAD_FILE in MEDIA else "docx"
    name = {v: k for k, v in FILE_NAMES.items()}[kind]
    return FileResponse(_done_file(jid, kind), media_type=MEDIA[kind], filename=name)


@app.get("/api/jobs/{jid}/source")
def get_source(jid: str):
    """The original uploaded assignment."""
    _job_or_404(jid)
    path = os.path.join(state["store"].dir(jid), "input.docx")
    return FileResponse(path, media_type=MEDIA["docx"], filename="source.docx")


@app.get("/api/jobs/{jid}/files/{name}")
def get_named_file(jid: str, name: str):
    if name not in FILE_NAMES:
        raise HTTPException(404, "unknown file; available: %s" % ", ".join(sorted(FILE_NAMES)))
    kind = FILE_NAMES[name]
    return FileResponse(_done_file(jid, kind), media_type=MEDIA[kind], filename=name)


# ----------------------------------------------------------------------------- approvals
class Decision(BaseModel):
    edit_id: int = Field(..., description="Edit id from the report's Changes sheet")
    decision: str = Field(..., pattern="^(Accept|Reject)$")
    reviewer: str = ""
    note: str = ""


class Approvals(BaseModel):
    decisions: list[Decision]


@app.get("/api/jobs/{jid}/approvals")
def get_approvals(jid: str):
    job = _job_or_404(jid)
    return {"jid": jid, "approvals": job.get("approvals", [])}


@app.post("/api/jobs/{jid}/approvals")
def post_approvals(jid: str, body: Approvals):
    job = _job_or_404(jid)
    if job["status"] != "done":
        raise HTTPException(409, "job is %s; approvals can be submitted when status is done" % job["status"])
    recorded = [dict(d.model_dump(), submitted_at=J._now()) for d in body.decisions]
    job["approvals"] = job.get("approvals", []) + recorded
    state["store"].save(job)
    return {"jid": jid, "recorded": len(recorded), "approvals": job["approvals"]}


# ----------------------------------------------------------------------------- review
@app.post("/api/review")
def post_review():
    """Placeholder for the document review API. Not implemented: its request format and
    target system have not been specified yet."""
    return JSONResponse(status_code=501,
                        content={"detail": "document review API is not configured on this server yet"})

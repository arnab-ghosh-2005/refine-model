---
title: Academic Writing Refinement
emoji: ✍️
colorFrom: blue
colorTo: gray
sdk: docker
app_port: 7860
pinned: false
---

# Academic Writing Refinement API

HTTP service wrapping the notebook's engine (`engine/`, extracted unchanged from `Academic_Writing_Refinement_v3.ipynb`).

## Run

Requirements: Python 3.11 or newer, Java 17 (needed by LanguageTool), and internet access on the first start. The local open source Hugging Face model `google/flan-t5-base` is downloaded once, cached locally, and then used to rewrite eligible sentences in the generated refined DOCX in an academic tone.

```powershell
# Windows PowerShell, from the service folder
cd C:\Users\Arnab\Desktop\refine\service
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

$env:API_KEYS = "change-me-to-a-long-random-string"
$env:DATA_DIR = "C:\Users\Arnab\Desktop\refine\service\data"
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

```bash
# Linux / macOS
cd service
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export API_KEYS="change-me-to-a-long-random-string"
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Generate a key: `python -c "import secrets; print(secrets.token_urlsafe(32))"`

Interactive docs: http://localhost:8000/docs

Keep it running in production with a process manager (NSSM or Task Scheduler on Windows, systemd on Linux) and put it behind an HTTPS reverse proxy (IIS, Caddy or nginx).

## Endpoints

Every endpoint except `/api/health` needs the header `X-API-Key: <key>`.

| Method | Endpoint | Description |
|---|---|---|
| GET | `/api/health` | Checks the server is running and lists model status. No key needed. |
| POST | `/api/jobs` | Uploads an assignment (`.docx`) and creates a refinement job. Returns `jid`. **Primary integration endpoint.** |
| GET | `/api/jobs/{jid}` | Job status and progress (`queued`, `running`, `done`, `failed`). |
| GET | `/api/jobs/{jid}/refined-doc` | Downloads the refined assignment (DOCX). |
| GET | `/api/jobs/{jid}/report` | Refinement report (XLSX): corrections and quality information. |
| GET | `/api/jobs/{jid}/audit` | Audit log (JSON) for tracking and review. |
| GET | `/api/jobs/{jid}/download` | Downloads the output chosen by the server's `DOWNLOAD_FILE` setting. |
| GET | `/api/jobs/{jid}/source` | Downloads the original uploaded assignment. |
| GET | `/api/jobs/{jid}/files/{name}` | Downloads a named file: `refined.docx`, `report.xlsx` or `audit.json`. |
| GET | `/api/jobs/{jid}/approvals` | Existing approval decisions for the job. |
| POST | `/api/jobs/{jid}/approvals` | Submits Accept/Reject decisions for the job's edits. |
| POST | `/api/review` | Document review API. **Not implemented yet** (returns 501). |

## Primary workflow

1. Check the server: `GET /api/health`
2. Upload: `POST /api/jobs` with the `file` field, and optional `options`. Keep the returned `jid`.
3. Poll: `GET /api/jobs/{jid}` until `status` is `done` or `failed`.
4. Download: `GET /api/jobs/{jid}/refined-doc`
5. If needed: `/report`, `/audit`, and `/approvals`.

A job can only produce downloads and accept approvals once it is `done`. Until then those endpoints return 409.

## Examples

```bash
KEY="your-key"; BASE="http://localhost:8000"

# 1. upload
curl -H "X-API-Key: $KEY" -F "file=@essay.docx" \
     -F 'options={"english":"UK","intensity":"medium","word_limit":3000}' \
     $BASE/api/jobs
# -> {"jid":"3f2a...","status":"queued","filename":"essay.docx","queue_position":0}

# 2. poll
curl -H "X-API-Key: $KEY" $BASE/api/jobs/3f2a...

# 3. download
curl -H "X-API-Key: $KEY" -o refined.docx $BASE/api/jobs/3f2a.../refined-doc
curl -H "X-API-Key: $KEY" -o report.xlsx  $BASE/api/jobs/3f2a.../report
curl -H "X-API-Key: $KEY" -o audit.json   $BASE/api/jobs/3f2a.../audit

# 4. approvals (after reviewing the report's Changes sheet)
curl -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
     -d '{"decisions":[{"edit_id":12,"decision":"Accept","reviewer":"AB"}]}' \
     $BASE/api/jobs/3f2a.../approvals
```

Python client:

```python
import time, requests
BASE, H = "http://localhost:8000", {"X-API-Key": "your-key"}

with open("essay.docx", "rb") as f:
    jid = requests.post(f"{BASE}/api/jobs", headers=H, files={"file": f},
                        data={"options": '{"english": "UK", "intensity": "medium"}'}).json()["jid"]

while (job := requests.get(f"{BASE}/api/jobs/{jid}", headers=H).json())["status"] in ("queued", "running"):
    time.sleep(3)

if job["status"] == "done":
    open("refined.docx", "wb").write(requests.get(f"{BASE}/api/jobs/{jid}/refined-doc", headers=H).content)
    print(job["stats"])
else:
    print("failed:", job["error"])
```

## Options

Sent as a JSON string in the `options` form field. Any subset of: `english` (`UK`/`US`/`auto`), `intensity` (`light`/`medium`/`strong`), `use_languagetool`, `use_model_rewrite`, `use_nli`, `word_limit`, `word_tolerance_words` (absolute ±words, default 20), `word_tolerance` (legacy fraction, only used when given as 0 < x < 1), `trim_to_limit`, `min_citations`, `min_verified_sources`, `max_ref_age_years`, `check_references`, `crossref_email`, `glossary` (list of protected terms), and the threshold settings. Unknown keys are rejected with 400. Model names are fixed on the server.

The allowed option names are listed in `ALLOWED_OPTIONS` in `app/main.py`. Their default values are set in the `Config` class in `engine/refine_engine.py`.

## Configuration (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `API_KEYS` | required | comma-separated accepted keys. The server refuses to start without it |
| `DATA_DIR` | `./data` | uploads, outputs and job state |
| `MAX_UPLOAD_MB` | `25` | upload size limit |
| `MAX_JOBS_KEPT` | `500` | older finished jobs are deleted beyond this |
| `CORS_ORIGINS` | empty | comma-separated browser origins allowed to call the API |
| `DOWNLOAD_FILE` | `docx` | what `/download` returns: `docx`, `report` or `audit` |
| `ENGINE` | `transformers` | only supported local rewrite backend |
| `REWRITE_MODEL` | `google/flan-t5-base` | open-source Hugging Face instruction rewrite model |
| `MODEL_BATCH_SIZE` | `4` | sentences generated per local model batch; keep low on 4 GB RAM |
| `USE_MODEL_REWRITE` | `true` | enables the local rewrite and meaning-check paths |
| `USE_LANGUAGETOOL` | `false` | leave grammar-tool checks off; with model rewriting enabled, eligible sentences receive academic-tone rewriting |

## Operational notes

- **Local rewrite model for a 4 GB Linux host.** Set `ENGINE=transformers`, `REWRITE_MODEL=google/flan-t5-base`, `MODEL_BATCH_SIZE=4`, and `MAX_CONCURRENT_JOBS=1`. The model downloads once from Hugging Face and then runs locally.
- **ngrok setup.** Expose only the FastAPI service: `ngrok http 8000`. Set `API_KEYS` in the service environment and send `X-API-Key` with requests.
- **One job at a time.** Models are heavy and not thread-safe, so jobs run in a queue on a single worker. Clients should submit and poll rather than wait. To handle more load, run a second copy on another port or machine, each with its own `DATA_DIR`, behind a load balancer.
- **Jobs survive restarts.** Pending jobs are re-queued at startup.
- **Crossref lookups need outbound internet.** If blocked, set `check_references: false` per job.
- **Progress** is the latest engine log line (`progress.latest`), not a percentage.
- **GPU:** install a CUDA build of torch (see pytorch.org). The service uses the GPU automatically when available.

## Caveats

- The engine was copied from the notebook without modification. Re-run the notebook's self-test (cell 11) against the service before relying on it.
- The real grammar and meaning models have not been exercised in this environment. Automated tests used stub models.
- Pinned versions in `requirements.txt` are not verified against each other. Run the install once and fix any conflicts.
- Access control is a shared API key. Put the service behind HTTPS before exposing it outside a private network.

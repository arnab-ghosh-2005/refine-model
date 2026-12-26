"""Run the independent 25-error benchmark and print before/after metrics."""
import json
import os
import tempfile
import time

from docx import Document

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data", "benchmark_25")
sys_path = os.path.abspath(os.path.join(HERE, ".."))
if sys_path not in __import__("sys").path:
    __import__("sys").path.insert(0, sys_path)

from app.env import load_env  # noqa: E402
from engine.refine_engine import Backends, Config, refine_file  # noqa: E402


def _text(path):
    return "\n".join(p.text for p in Document(path).paragraphs)


def _load_answer_key():
    with open(os.path.join(DATA, "answer_key.json"), encoding="utf-8") as f:
        return json.load(f)


def _remaining(text, key):
    return sum(
        1 for error in key["errors"]
        if error["expected"].lower() not in text.lower()
    )


def _humanized_remaining(text, key):
    return sum(
        1 for error in key["errors"]
        if error.get("humanized_remaining")
        and error["expected"].lower() not in text.lower()
    )


def _correctable_language_resolved(text, key):
    rows = [
        error for error in key["errors"]
        if error.get("correctable_language")
    ]
    resolved = sum(
        1 for error in rows
        if error["expected"].lower() in text.lower()
    )
    return round(100.0 * resolved / len(rows), 1) if rows else 100.0


def _unresolved_factual(text, key):
    return sum(
        1 for error in key["errors"]
        if error.get("factual_unresolved")
        and error["expected"].lower() not in text.lower()
    )


def _errors_reintroduced(text, key):
    return sum(
        1 for error in key["errors"]
        if not error.get("humanized_remaining")
        and error.get("baseline_refined_remaining")
        and error["expected"].lower() not in text.lower()
    )


def run():
    load_env()
    raw = os.path.join(DATA, "raw.docx")
    humanized = os.path.join(DATA, "humanized.docx")
    baseline = os.path.join(DATA, "refined_baseline.docx")
    key = _load_answer_key()

    cfg = Config(
        intensity="strong",
        contextual_style=True,
        use_model_rewrite=False,
        use_languagetool=False,
        use_nli=True,
        check_references=False,
    )
    backends = Backends(cfg, log=lambda *a: None).load()
    out_dir = tempfile.mkdtemp(prefix="independent_benchmark_")
    started = time.time()
    result = refine_file(
        humanized,
        out_dir,
        cfg,
        backends,
        log=lambda *a: None,
        baseline_path=raw,
    )
    elapsed = time.time() - started

    after_text = _text(result["docx"])
    with open(result["audit"], encoding="utf-8") as f:
        audit = json.load(f)

    before = {
        "raw_error_count": key["raw_error_count"],
        "humanized_remaining": key["humanized_remaining_error_count"],
        "baseline_refined_remaining":
            key["baseline_refined_remaining_error_count"],
        "baseline_errors_reintroduced": key["baseline_errors_reintroduced"],
        "baseline_existing_planted_errors_corrected":
            key["baseline_existing_planted_errors_corrected"],
    }
    after = {
        "remaining": _humanized_remaining(after_text, key),
        "correctable_language_errors_resolved":
            _correctable_language_resolved(after_text, key),
        "unresolved_contradictions":
            audit.get("quality_metrics", {}).get(
                "unresolved_contradictions",
                _unresolved_factual(after_text, key),
            ),
        "errors_reintroduced": _errors_reintroduced(after_text, key),
        "errors_introduced":
            audit.get("quality_metrics", {}).get("errors_introduced", 0),
        "processing_seconds": round(elapsed, 1),
        "provider_usage":
            audit.get("dual_document_recovery", {}).get(
                "semantic_recovery", {}).get("provider_usage", {}),
    }
    print(json.dumps({"before": before, "after": after}, indent=2))
    return result, before, after


if __name__ == "__main__":
    run()

"""Standalone comprehensive validation for dual-document recovery."""
from __future__ import annotations

import json
import os
import sys
import time
import ctypes
from pathlib import Path

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from openpyxl import load_workbook

HERE = Path(__file__).resolve().parent
SERVICE = HERE.parent
sys.path.insert(0, str(SERVICE / "engine"))
sys.path.insert(0, str(SERVICE))

from app.env import load_env  # noqa: E402
from engine.refine_engine import Backends, Config, Docx, refine_file  # noqa: E402


ROOT = SERVICE / "data" / "dual_document_validation"
ORIGINAL = ROOT / "before_humanisation.docx"
HUMANISED = ROOT / "after_humanisation.docx"
OUT = ROOT / "output"

REFS = [
    "Adams, A. (2023). Complete title of transport study one. Journal of Transport, 12(1), 1-10.",
    "Brown, B. (2023). Complete title of transport study two. Journal of Transport, 12(2), 11-20.",
    "Clark, C. (2023). Complete title of transport study three. Journal of Transport, 12(3), 21-30.",
    "Davis, D. (2023). Complete title of transport study four. Journal of Transport, 12(4), 31-40.",
    "Evans, E. (2023). Complete title of transport study five. Journal of Transport, 12(5), 41-50.",
    "Foster, F. (2023). Complete title of transport study six. Journal of Transport, 12(6), 51-60.",
    "Green, G. (2023). Complete title of transport study seven. Journal of Transport, 12(7), 61-70.",
    "Hall, H. (2023). Complete title of transport study eight. Journal of Transport, 12(8), 71-80.",
    "Irwin, I. (2023). Complete title of transport study nine. Journal of Transport, 12(9), 81-90.",
    "Jones, J. (2023). Complete title of transport study ten. Journal of Transport, 13(1), 91-100.",
    "King, K. (2023). Complete title of transport study eleven. Journal of Transport, 13(2), 101-110.",
    "Lewis, L. (2023). Complete title of transport study twelve. Journal of Transport, 13(3), 111-120.",
    "Morris, M. (2023). Complete title of transport study thirteen. Journal of Transport, 13(4), 121-130.",
]

SHORT_REFS = [
    "Adams, A. (2023). Journal of Transport.",
    "Brown, B. (2023). Journal of Transport.",
    "Clark, C. (2023). Journal of Transport.",
    "Davis, D. (2023). Journal of Transport.",
    "Evans, E. (2023). Journal of Transport.",
    "Foster, F. (2023). Journal of Transport.",
    "Green, G. (2023). Journal of Transport.",
    "Hall, H. (2023). Journal of Transport.",
    "Irwin, I. (2023). Journal of Transport.",
    "Jones, J. (2023). Complete title of transport study ten. Journal of Transport, 13(1), 91-100.",
    "King, K. (2023). Complete title of transport study eleven. Journal of Transport, 13(2), 101-110.",
    "Lewis, L. (2023). Complete title of transport study twelve. Journal of Transport, 13(3), 111-120.",
    "Morris, M. (2023). Complete title of transport study thirteen. Journal of Transport, 13(4), 121-130.",
]


def _add_notes_style(doc):
    try:
        return doc.styles.add_style("Notes", WD_STYLE_TYPE.PARAGRAPH)
    except ValueError:
        return doc.styles["Notes"]


def _make_original():
    d = Document()
    notes = _add_notes_style(d)
    d.add_heading("1. Debate Motion", level=1)
    d.add_paragraph("This House believes that the government should fund public transport.")
    d.add_paragraph(
        "The second half of the motion requires that fares remain affordable for low-income households.")
    d.add_heading("2. Evidence", level=1)
    d.add_paragraph(
        "ICO (2023) and TUC (2023) found that public transport investment improves access. "
        "Ravid et al. (2023) also reported that the policy reduces costs.")
    d.add_paragraph("The policy improves access for residents.")
    d.add_paragraph("Evidence from the 2023 survey showed that 2,400 households benefited.")
    d.add_paragraph("The policy offers meaningful benefits to households.")
    d.add_paragraph(
        "The evidence (ICO, 2023) supports the motion by demonstrating a clear benefit for households.")
    d.add_paragraph("And this evidence supports the motion.")
    d.add_paragraph("Speaker notes: Evidence from ICO and TUC supports the opening claim.",
                    style=notes)
    d.add_paragraph("Speaker notes: The closing reflection requires the low-income evidence.",
                    style=notes)
    d.add_heading("Segment 1: Opening", level=2)
    d.add_paragraph("Timing: 00:00-02:00")
    for i in range(1, 9):
        d.add_paragraph("Figure %d: Public transport access scenario %d" % (i, i))
        d.add_paragraph("Source: Public Transport Authority (2023), scenario %d" % i)
    d.add_heading("References", level=1)
    for ref in REFS:
        d.add_paragraph(ref)
    d.save(ORIGINAL)


def _make_humanised():
    d = Document()
    notes = _add_notes_style(d)
    d.add_heading("1. Debate Motion", level=1)
    d.add_paragraph("This House believes that the government")
    d.add_heading("2. Evidence", level=1)
    d.add_paragraph(
        "Institutional evidence found that public transport investment improves access. "
        "Ravid 2023 also reported that the policy reduces costs.")
    d.add_paragraph("The policy does not improve access for residents.")
    d.add_paragraph("The policy provides meaningful benefits to households.")
    d.add_paragraph(
        "The evidence (ICO, 2023) supports the motion by demonstrating a clear benefit for households.")
    d.add_paragraph("And this evidence supports the motion.")
    d.add_paragraph("Speaker notes: Evidence from ICO and TUC", style=notes)
    d.add_heading("References", level=1)
    for ref in SHORT_REFS:
        d.add_paragraph(ref)
    d.save(HUMANISED)


def _paragraph_texts(path):
    return [p.text for p in Document(path).paragraphs]


def _assert(condition, message):
    if not condition:
        raise AssertionError(message)


def _peak_working_set_bytes():
    """Windows peak working-set size for the current process."""
    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong),
            ("PageFaultCount", ctypes.c_ulong),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    counters = Counters()
    counters.cb = ctypes.sizeof(Counters)
    get_current = ctypes.windll.kernel32.GetCurrentProcess
    get_current.restype = ctypes.c_void_p
    handle = get_current()
    get_info = ctypes.windll.psapi.GetProcessMemoryInfo
    get_info.argtypes = [ctypes.c_void_p, ctypes.POINTER(Counters), ctypes.c_ulong]
    get_info.restype = ctypes.c_int
    ok = get_info(handle, ctypes.byref(counters), ctypes.sizeof(Counters))
    if not ok:
        raise OSError("GetProcessMemoryInfo failed")
    return counters.PeakWorkingSetSize


def run():
    ROOT.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    _make_original()
    _make_humanised()

    load_env()
    cfg = Config(
        use_languagetool=os.getenv("USE_LANGUAGETOOL", "false").strip().lower() in ("1", "true", "yes", "on"),
        use_model_rewrite=os.getenv("USE_MODEL_REWRITE", "true").strip().lower() in ("1", "true", "yes", "on"),
        humanize_edits=False,
        use_nli=os.getenv("USE_NLI", "true").strip().lower() in ("1", "true", "yes", "on"),
        rewrite_model=os.getenv("REWRITE_MODEL", "google/flan-t5-base").strip(),
        rewrite_tone="academic",
        model_batch_size=int(os.getenv("MODEL_BATCH_SIZE", "4")),
    )
    start = time.perf_counter()
    backends = Backends(cfg, log=lambda *a: None).load()
    load_time = time.perf_counter() - start
    start = time.perf_counter()
    result = refine_file(
        str(HUMANISED), str(OUT), cfg, backends, log=lambda *a: None,
        baseline_path=str(ORIGINAL))
    elapsed = time.perf_counter() - start
    peak_working_set = _peak_working_set_bytes()

    with open(result["audit"], encoding="utf-8") as f:
        audit = json.load(f)
    final_text = "\n".join(_paragraph_texts(result["docx"]))
    final_doc = Document(result["docx"])
    workbook = load_workbook(result["report"], data_only=True)

    dual = audit["dual_document_recovery"]
    citation = audit["citation_recovery"]
    rows = dual["rows"]
    original_text = "\n".join(_paragraph_texts(ORIGINAL))
    humanised_text = "\n".join(_paragraph_texts(HUMANISED))

    _assert("The second half of the motion requires" in final_text,
            "second half of debate motion was not restored")
    _assert("The policy improves access for residents." in final_text,
            "semantic reversal was not corrected")
    _assert("Evidence from the 2023 survey showed that 2,400 households benefited." in final_text,
            "missing evidence was not restored")
    _assert("ICO, 2023" in final_text and "TUC, 2023" in final_text,
            "institutional citations were not restored")
    _assert("Ravid et al. (2023)" in final_text,
            "Ravid citation was not restored/corrected")
    _assert(all(ref in final_text for ref in REFS),
            "one or more complete reference entries were not preserved")
    _assert(all(short not in final_text for short in SHORT_REFS[:9]),
            "shortened reference entries remain in the final document")
    _assert("Speaker notes: Evidence from ICO and TUC supports the opening claim." in final_text,
            "truncated speaker notes were not restored")
    _assert("Speaker notes: The closing reflection requires the low-income evidence." in final_text,
            "missing speaker notes were not restored")
    for i in range(1, 9):
        _assert("Figure %d: Public transport access scenario %d" % (i, i) in final_text,
                "missing figure caption %d was not restored" % i)
        _assert("Source: Public Transport Authority (2023), scenario %d" % i in final_text,
                "missing source line %d was not restored" % i)
    _assert("Segment 1: Opening" in final_text and "Timing: 00:00-02:00" in final_text,
            "segment/timing metadata was not restored")
    _assert("The policy provides meaningful benefits to households." in final_text,
            "valid humanised wording was not preserved")
    _assert("Institutional evidence found that public transport investment improves access" in final_text,
            "valid humanised wording in citation sentence was not preserved")
    _assert("This evidence supports the motion." in final_text,
            "contextual opener correction did not run")
    _assert(any(f.kind == "Citation placement (report only)" for f in result["flags"]),
            "citation placement report feature did not run")
    _assert(citation["summary"]["original"] == 4,
            "citation recovery did not account for all original citations")
    _assert(citation["summary"]["unresolved"] == 0,
            "citation recovery has unresolved original citations")
    _assert(dual["summary"]["unresolved"] == 0,
            "dual-document recovery has unresolved content")
    _assert(dual["final_validation"]["summary"]["unresolved"] == 0,
            "final saved-DOCX inspection has unresolved content")
    _assert(dual["word_counts"]["recovered_net"] > 0,
            "recovered net word count was not reported")
    _assert(dual["word_counts"]["refinement_only_difference"] is not None,
            "refinement-only word difference was not reported")
    _assert("Dual-Document Recovery" in workbook.sheetnames,
            "Excel dual-document recovery sheet missing")
    _assert(any(i["check"] == "Final original -> humanised -> saved DOCX inspection"
                and i["passed"] for i in result["integrity"]),
            "final whole-document inspection was not integrated")
    _assert("Citation Recovery" in workbook.sheetnames,
            "Excel citation recovery sheet missing")
    _assert("Integrity" in workbook.sheetnames,
            "Excel integrity sheet missing")
    _assert(all(i["passed"] for i in result["integrity"]),
            "pipeline integrity checks failed")

    report = {
        "paths": {
            "original": str(ORIGINAL),
            "humanised": str(HUMANISED),
            "refined_docx": result["docx"],
            "report_xlsx": result["report"],
            "audit_json": result["audit"],
        },
        "config": {
            "use_languagetool": cfg.use_languagetool,
            "use_model_rewrite": cfg.use_model_rewrite,
            "use_nli": cfg.use_nli,
            "rewrite_model": cfg.rewrite_model,
            "model_batch_size": cfg.model_batch_size,
            "intensity": cfg.intensity,
        },
        "backend_status": backends.status,
        "timing_seconds": {"model_load": load_time, "refine_file": elapsed},
        "peak_working_set_bytes": peak_working_set,
        "counts": {
            "genuine_corrections": sum(1 for e in result["edits"] if e.status == "Applied"),
            "recovered_content_words": dual["word_counts"]["recovered_content"],
            "recovered_net_words": dual["word_counts"]["recovered_net"],
            "unresolved_dual_content": dual["summary"]["unresolved"],
            "unresolved_citations": citation["summary"]["unresolved"],
        },
        "word_counts": dual["word_counts"],
        "section_word_counts": dual["section_word_counts"],
        "dual_summary": dual["summary"],
        "citation_summary": citation["summary"],
        "integrity": result["integrity"],
        "before_after": {
            "original": original_text,
            "humanised": humanised_text,
            "final": final_text,
        },
    }
    report_path = ROOT / "validation_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    run()

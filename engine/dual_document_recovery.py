"""Conservative recovery for a humanised document compared with its original."""
from __future__ import annotations

import copy
import difflib
import re
from collections import Counter
from dataclasses import dataclass

try:
    from .refine_engine import (CIT_NARR, CIT_PAREN, Edit, NEGATION, STRENGTH_WORDS,
                                split_sentences, write_paragraph_text)
except ImportError:
    from refine_engine import (CIT_NARR, CIT_PAREN, Edit, NEGATION, STRENGTH_WORDS,
                               split_sentences, write_paragraph_text)


PROTECTED_KINDS = {
    "reference", "speaker_notes", "caption", "timing", "meta", "heading",
    "toc", "table", "markdown", "complex",
}
RECOVERABLE_KINDS = {"body", "short", "caption", "reference", "speaker_notes",
                     "timing", "meta", "heading"}
BODY_WORD_KINDS = {"body", "short", "heading", "caption"}
OUTCOMES = ("preserved", "restored", "corrected", "unresolved")
# Minimum gap between the best and second-best candidate sentence. Smaller gaps are ambiguous.
MATCH_MARGIN = 0.05


def _norm(text):
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _words(text):
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def _ratio(a, b):
    if not a or not b:
        return 0.0
    if _norm(a) == _norm(b):
        return 1.0
    return difflib.SequenceMatcher(None, _words(a), _words(b), autojunk=False).ratio()


def _reference_key(text):
    m = re.match(r"^\s*([A-Z][\w'’\-]+).*?\(((?:19|20)\d{2}[a-z]?)\)", text)
    return (m.group(1).lower(), m.group(2).lower()) if m else None


def _paragraphs(doc):
    return [p for p in doc.paras if p.text.strip()]


def _sentence_tuples(p):
    return [p.text[s:e] for s, e in split_sentences(p.text)]


def _is_missing(original, current):
    """Return True only when the original has no reliable current counterpart."""
    if not current:
        return True
    return _ratio(original, current) < 0.28


def _semantic_issue(original, current):
    """Detect high-confidence polarity, qualifier, number and causal changes."""
    if _ratio(original, current) < 0.55:
        return None
    o_neg = Counter(m.group(0).lower() for m in NEGATION.finditer(original))
    c_neg = Counter(m.group(0).lower() for m in NEGATION.finditer(current))
    if o_neg != c_neg:
        return "negation changed"
    o_words = Counter(w.lower() for w in _words(original) if w.lower() in STRENGTH_WORDS)
    c_words = Counter(w.lower() for w in _words(current) if w.lower() in STRENGTH_WORDS)
    if o_words != c_words:
        return "qualifier or modality changed"
    o_nums = Counter(re.findall(r"\d+(?:[.,]\d+)?", CIT_NARR.sub("", CIT_PAREN.sub("", original))))
    c_nums = Counter(re.findall(r"\d+(?:[.,]\d+)?", CIT_NARR.sub("", CIT_PAREN.sub("", current))))
    if o_nums != c_nums:
        return "numerical value changed"
    causal = ("because", "therefore", "thus", "causes", "caused", "results in",
              "due to", "leads to", "implies")
    o_causal = {w for w in causal if re.search(r"\b%s\b" % re.escape(w), original, re.I)}
    c_causal = {w for w in causal if re.search(r"\b%s\b" % re.escape(w), current, re.I)}
    if o_causal != c_causal:
        return "cause-and-effect relationship changed"
    return None


def _missing_original_suffix(original, current):
    """Return the original suffix when current is a verified word-prefix of original."""
    o_words = _words(original)
    c_words = _words(current)
    if len(c_words) == 0 or len(o_words) <= len(c_words):
        return None
    if o_words[:len(c_words)] != c_words:
        return None
    positions = list(re.finditer(r"[A-Za-z0-9]+", original))
    if len(positions) <= len(c_words):
        return None
    return original[positions[len(c_words) - 1].end():].strip()


def _best_match(text, candidates, section=None):
    best = None
    best_ratio = 0.0
    for p in candidates:
        if section is not None and p.section != section:
            continue
        r = _ratio(text, p.text)
        if r > best_ratio:
            best, best_ratio = p, r
    return best, best_ratio


def _align_paragraphs(base, cur):
    """Greedy paragraph alignment; it never moves content into an unrelated section."""
    base_paras = _paragraphs(base)
    cur_paras = _paragraphs(cur)
    matches = {}
    unmatched = []
    used = set()
    for bp in base_paras:
        if bp.kind == "reference":
            key = _reference_key(bp.text)
            cp = (next((p for p in cur_paras
                        if p.kind == "reference" and p.idx not in used
                        and _reference_key(p.text) == key), None)
                  if key is not None else None)
            if cp is not None:
                matches[bp.idx] = cp.idx
                used.add(cp.idx)
                continue
        cp, r = _best_match(bp.text, cur_paras, section=bp.section)
        if cp is None or r < 0.55:
            # A missing heading can change the section label. Exact prose still gives a safe cross-section match.
            cp, r = _best_match(bp.text, cur_paras)
            if r < 0.80:
                cp, r = None, 0.0
        if cp is not None and r >= 0.55 and cp.idx not in used:
            matches[bp.idx] = cp.idx
            used.add(cp.idx)
        else:
            unmatched.append(bp)
    return matches, unmatched


def _sentence_matches(base_text, cur_text, st=None):
    """Align sentences, including combined/split variants, without deleting humanised wording."""
    bs = _sentence_tuples(type("P", (), {"text": base_text})())
    cs = _sentence_tuples(type("P", (), {"text": cur_text})())
    matches = {}
    unmatched = []
    used = set()
    semantic = None
    if st is not None:
        try:
            import numpy as np
            be = np.asarray(st.encode(bs, convert_to_numpy=True, normalize_embeddings=True))
            ce = np.asarray(st.encode(cs, convert_to_numpy=True, normalize_embeddings=True))
            semantic = be @ ce.T
        except Exception:
            semantic = None
    ambiguous = []
    for bi, b in enumerate(bs):
        scores = []
        for ci, c in enumerate(cs):
            r = _ratio(b, c)
            if semantic is not None:
                r = max(r, float(semantic[bi, ci]))
            scores.append((r, ci))
        scores.sort(reverse=True)
        br, best_i = scores[0] if scores else (0.0, None)
        second = scores[1][0] if len(scores) > 1 else 0.0
        if best_i is None or br < 0.55 or best_i in used:
            unmatched.append((bi, b))
            continue
        # Ambiguity guard: a clear winner is required. When the runner-up is nearly as close,
        # the baseline sentence cannot be tied to one humanised sentence, so it is neither
        # matched nor treated as missing. analyse() reports it as unresolved.
        if br - second < MATCH_MARGIN:
            ambiguous.append((bi, b))
            continue
        matches[bi] = best_i
        used.add(best_i)
    return bs, cs, matches, unmatched, ambiguous


def analyse(base, cur, st=None, log=print):
    """Analyse original -> humanised content. Returns rows, repairs and summary."""
    rows = []
    repairs = {
        "paragraph_replace": {},
        "paragraph_insert": [],
        "sentence_insert": {},
        "sentence_replace": {},
    }
    cur_by_idx = {p.idx: p for p in _paragraphs(cur)}
    matches, unmatched = _align_paragraphs(base, cur)
    cur_paras = _paragraphs(cur)

    for bp in _paragraphs(base):
        if bp.idx not in matches:
            if bp.kind not in RECOVERABLE_KINDS:
                rows.append(dict(section=bp.section, kind=bp.kind, original=bp.text, outcome="unresolved",
                                 reason="paragraph type is not safely recoverable"))
                continue
            # An insertion is reliable only when one adjacent original paragraph is aligned.
            prev = next((p for p in reversed(_paragraphs(base)) if p.idx < bp.idx and p.idx in matches), None)
            nxt = next((p for p in _paragraphs(base) if p.idx > bp.idx and p.idx in matches), None)
            anchor = (matches[prev.idx] if prev else None, matches[nxt.idx] if nxt else None)
            if anchor == (None, None):
                rows.append(dict(section=bp.section, kind=bp.kind, original=bp.text, outcome="unresolved",
                                 reason="no reliable insertion location"))
            else:
                repairs["paragraph_insert"].append(dict(
                    original=bp.text, kind=bp.kind, section=bp.section,
                    style=bp.style, anchor_before=anchor[1], anchor_after=anchor[0],
                    source_el=copy.deepcopy(bp.el)))
                rows.append(dict(section=bp.section, kind=bp.kind, original=bp.text, outcome="restored",
                                 reason="missing paragraph aligned to adjacent verified anchors"))
            continue

        cp = cur_by_idx[matches[bp.idx]]
        if bp.kind == "reference":
            if _ratio(bp.text, cp.text) < 0.96:
                repairs["paragraph_replace"][cp.idx] = dict(
                    original=bp.text, current=cp.text, kind=bp.kind, section=bp.section,
                    source_el=copy.deepcopy(bp.el))
                rows.append(dict(section=bp.section, kind=bp.kind, original=bp.text, outcome="corrected",
                                 reason="reference entry differs from original"))
            else:
                rows.append(dict(section=bp.section, kind=bp.kind, original=bp.text, outcome="preserved",
                                 reason="reference entry preserved"))
            continue

        bs, cs, sent_matches, missing, ambiguous = _sentence_matches(bp.text, cp.text, st)
        for bi, b in ambiguous:
            # Ambiguous: never restore, replace or mark as preserved. Report it for review.
            rows.append(dict(section=bp.section, kind=bp.kind, original=b, outcome="unresolved",
                             reason="ambiguous sentence alignment; no content restored"))
        for bi, b in missing:
            # A sentence can be absent, but a combined current sentence may contain it.
            if any(_ratio(b, c) >= 0.70 for c in cs):
                rows.append(dict(section=bp.section, kind=bp.kind, original=b, outcome="preserved",
                                 reason="sentence is represented by a combined/split current sentence"))
                continue
            repairs["sentence_insert"].setdefault(cp.idx, []).append(
                dict(original=b, kind=bp.kind, position=bi, before=bs[bi - 1] if bi else "",
                     after=bs[bi + 1] if bi + 1 < len(bs) else ""))
            rows.append(dict(section=bp.section, kind=bp.kind, original=b, outcome="restored",
                             reason="missing sentence aligned to the same paragraph"))

        for bi, ci in sent_matches.items():
            issue = _semantic_issue(bs[bi], cs[ci])
            missing_suffix = _missing_original_suffix(bs[bi], cs[ci])
            if missing_suffix:
                merged = cs[ci].rstrip() + " " + missing_suffix
                repairs["sentence_replace"].setdefault(cp.idx, []).append(
                    dict(original=merged, current=cs[ci], kind=bp.kind, position=ci,
                         reason="missing original sentence tail restored"))
                rows.append(dict(section=bp.section, kind=bp.kind, original=bs[bi], current=cs[ci],
                                 outcome="corrected", reason="missing original sentence tail restored"))
                continue
            if issue:
                repairs["sentence_replace"].setdefault(cp.idx, []).append(
                    dict(original=bs[bi], current=cs[ci], kind=bp.kind,
                         position=ci, reason=issue))
                rows.append(dict(section=bp.section, kind=bp.kind, original=bs[bi], current=cs[ci],
                                 outcome="corrected", reason=issue))
            else:
                rows.append(dict(section=bp.section, kind=bp.kind, original=bs[bi], current=cs[ci],
                                 outcome="preserved", reason="content and meaning preserved"))

    counts = Counter(r["outcome"] for r in rows)
    summary = {k: counts.get(k, 0) for k in OUTCOMES}
    summary["items"] = len(rows)
    summary["paragraphs_inserted"] = len(repairs["paragraph_insert"])
    summary["paragraphs_replaced"] = len(repairs["paragraph_replace"])
    summary["sentences_inserted"] = sum(len(v) for v in repairs["sentence_insert"].values())
    summary["sentences_replaced"] = sum(len(v) for v in repairs["sentence_replace"].values())
    content_words = 0
    net_words = 0
    body_net_words = 0
    for plan in repairs["paragraph_insert"]:
        content_words += len(_words(plan["original"]))
        net_words += len(_words(plan["original"]))
        if plan["kind"] in BODY_WORD_KINDS:
            body_net_words += len(_words(plan["original"]))
    for plans in repairs["sentence_insert"].values():
        for plan in plans:
            content_words += len(_words(plan["original"]))
            net_words += len(_words(plan["original"]))
            if plan["kind"] in BODY_WORD_KINDS:
                body_net_words += len(_words(plan["original"]))
    for plans in repairs["sentence_replace"].values():
        for plan in plans:
            content_words += len(_words(plan["original"]))
            delta = max(0, len(_words(plan["original"])) - len(_words(plan["current"])))
            net_words += delta
            if plan["kind"] in BODY_WORD_KINDS:
                body_net_words += delta
    for plan in repairs["paragraph_replace"].values():
        content_words += len(_words(plan["original"]))
        net_words += max(0, len(_words(plan["original"])) - len(_words(plan.get("current", ""))))
    summary["recovered_content_words"] = content_words
    summary["recovered_net_words"] = net_words
    summary["recovered_words"] = net_words
    summary["recovered_body_net_words"] = body_net_words
    return rows, repairs, summary


def _insert_paragraph(cur, source_el, anchor_before=None, anchor_after=None):
    """Insert a copied paragraph at a verified location and update the in-memory list."""
    el = copy.deepcopy(source_el)
    if anchor_before is not None:
        anchor = next((p.el for p in cur.paras if p.idx == anchor_before), None)
        if anchor is not None:
            anchor.addprevious(el)
            return
    if anchor_after is not None:
        anchor = next((p.el for p in cur.paras if p.idx == anchor_after), None)
        if anchor is not None:
            anchor.addnext(el)
            return
    raise ValueError("recovery anchor unavailable")


def apply(base, cur, repairs, new_id, log=print):
    """Apply verified repairs to ``cur``. Existing humanised text is retained."""
    edits = []
    changed = 0
    for pi, plan in repairs["paragraph_replace"].items():
        p = next((x for x in cur.paras if x.idx == pi), None)
        if p is None:
            continue
        old = p.text
        source_el = plan.get("source_el")
        if source_el is not None and p.el.getparent() is not None:
            parent = p.el.getparent()
            parent.replace(p.el, source_el)
            p.el = source_el
            p.text = plan["original"]
            replaced = True
        else:
            replaced = write_paragraph_text(p.el, plan["original"])
            p.text = plan["original"]
        if replaced:
            changed += 1
            edits.append(Edit(new_id(), p.section, p.idx, 0, "Dual-document recovery",
                              "Reference entry restored", old, plan["original"],
                              old, plan["original"], "Applied",
                              "complete original reference entry restored"))

    for pi, plans in repairs["sentence_replace"].items():
        p = next((x for x in cur.paras if x.idx == pi), None)
        if p is None:
            continue
        text = p.text
        for plan in sorted(plans, key=lambda x: x["position"], reverse=True):
            cur_sents = _sentence_tuples(type("P", (), {"text": text})())
            if plan["position"] >= len(cur_sents):
                continue
            s, e = split_sentences(text)[plan["position"]]
            text = text[:s] + plan["original"] + text[e:]
            edits.append(Edit(new_id(), p.section, p.idx, plan["position"],
                              "Dual-document recovery", "Semantic correction",
                              plan["current"], plan["original"], plan["current"], plan["original"],
                              "Applied", plan["reason"]))
        if text != p.text and write_paragraph_text(p.el, text):
            p.text = text
            changed += 1

    for pi, plans in repairs["sentence_insert"].items():
        p = next((x for x in cur.paras if x.idx == pi), None)
        if p is None:
            continue
        text = p.text
        for plan in sorted(plans, key=lambda x: x["position"]):
            pos = plan["position"]
            spans = split_sentences(text)
            if pos == 0:
                text = plan["original"] + (" " if text else "") + text
            elif pos >= len(spans):
                text = text.rstrip() + " " + plan["original"]
            else:
                s, _ = spans[pos]
                text = text[:s] + plan["original"] + " " + text[s:]
            edits.append(Edit(new_id(), p.section, p.idx, pos,
                              "Dual-document recovery", "Missing sentence restored",
                              "", plan["original"], "", plan["original"], "Applied",
                              "missing sentence restored at a verified location"))
        if text != p.text and write_paragraph_text(p.el, text):
            p.text = text
            changed += 1

    for plan in repairs["paragraph_insert"]:
        try:
            _insert_paragraph(cur, plan["source_el"], plan["anchor_before"], plan["anchor_after"])
            changed += 1
            edits.append(Edit(new_id(), plan["section"], 0, 0,
                              "Dual-document recovery", "Missing paragraph restored",
                              "", plan["original"], "", plan["original"], "Applied",
                              "missing paragraph restored at a verified location"))
        except ValueError as exc:
            log("  dual-document recovery skipped paragraph: %s" % exc)

    if changed:
        log("  dual-document recovery: %d content region(s) updated" % changed)
    return edits, changed


def summarise(rows):
    counts = Counter(r["outcome"] for r in rows)
    return {k: counts.get(k, 0) for k in OUTCOMES}

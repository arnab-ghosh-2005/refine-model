"""Dual-document citation recovery.

Compares a baseline DOCX (the original, before humanisation) with the humanised DOCX,
sentence by sentence, and accounts for every citation found in the baseline. Each one is
classified as preserved, misplaced, corrected, restored or unresolved.

A citation is restored only when:
  * the humanised sentence that carries the same claim is matched with similarity >= SIM_RESTORE
    (sentence embeddings, all-MiniLM-L6-v2 by default), and
  * the citation is absent from that sentence, and absent from the whole humanised document.

Nothing is invented: a restored citation is the baseline's own citation text. Uncertain matches
(SIM_MATCH <= similarity < SIM_RESTORE) are reported as unresolved, never restored.
If the sentence model is unavailable, no restoration happens at all.
"""
import re
from collections import Counter

from .refine_engine import (CIT_NARR, CIT_PAREN, MAL_BARE_CIT, Edit, citation_restore_text,
                            meaning_signature, parse_text_citations, split_sentences,
                            write_paragraph_text)

SIM_MATCH = 0.55    # below this no humanised sentence is taken to carry the baseline claim
SIM_RESTORE = 0.80  # at or above this the matched claim is treated as consistent
SIM_MARGIN = 0.03   # best minus second-best sentence similarity; smaller gaps are ambiguous placements
OUTCOMES = ("preserved", "misplaced", "corrected", "restored", "unresolved")


def _count_all(sents):
    """Total occurrences of each (author, year) across a list of sentence tuples."""
    c = Counter()
    for item in sents:
        t = item[-1]
        c.update((a, y) for a, y, _ in parse_text_citations(t))
    return c


def _body_paras(doc):
    # Figure/source captions are recovered separately as protected content, not as in-text citations.
    return [p for p in doc.paras if p.kind in ("body", "short") and not p.in_table]


def _claim_text(text):
    """Remove citation tokens, leaving the claim used for semantic alignment."""
    text = CIT_NARR.sub("", text)
    text = CIT_PAREN.sub("", text)
    text = re.sub(r"^\s*(?:and|&)\s+", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _sentences(doc):
    """(para_idx, sent_idx, start, end, text) for every sentence in editable prose."""
    out = []
    for p in _body_paras(doc):
        for si, (s, e) in enumerate(split_sentences(p.text)):
            out.append((p.idx, si, s, e, p.text[s:e]))
    return out


def analyse(base, cur, st, log=print):
    """Classify every baseline citation against the current document.

    Returns a list of dicts, one per baseline citation, with ``outcome`` in OUTCOMES, plus the
    planned repairs keyed by (paragraph, sentence). Does not modify ``cur``.
    """
    base_sents = [(pi, si, t) for pi, si, _, _, t in _sentences(base) if parse_text_citations(t)]
    base_sents_full = _sentences(base)
    cur_sents = _sentences(cur)
    cur_para_text = {p.idx: p.text for p in _body_paras(cur)}
    results = []
    repairs = {}          # (para, sent) -> {"restore": [(a, y, raw)], "correct": [(wrong_y, a, y, raw)]}

    if not base_sents:
        return results, repairs, 0
    if st is None or not cur_sents:
        for pi, si, t in base_sents:
            for a, y, raw in parse_text_citations(t):
                results.append(dict(para=pi, sent=si, author=a, year=y, raw=raw, outcome="unresolved",
                                    similarity=None, reason="sentence model unavailable; nothing restored"))
        return results, repairs, len(base_sents)

    import numpy as np
    enc_b = st.encode([t for *_, t in base_sents], convert_to_numpy=True, normalize_embeddings=True, batch_size=64)
    enc_c = st.encode([c[4] for c in cur_sents], convert_to_numpy=True, normalize_embeddings=True, batch_size=64)
    sims = np.asarray(enc_b) @ np.asarray(enc_c).T
    claim_b = st.encode([_claim_text(t) for *_, t in base_sents],
                        convert_to_numpy=True, normalize_embeddings=True, batch_size=64)
    claim_c = st.encode([_claim_text(c[4]) for c in cur_sents],
                        convert_to_numpy=True, normalize_embeddings=True, batch_size=64)
    claim_sims = np.asarray(claim_b) @ np.asarray(claim_c).T
    claimed = set()       # (para, sent, author, year) already planned for restoration
    cur_total = _count_all(cur_sents)
    base_total = _count_all(base_sents_full)

    for bi, (pi, si, t) in enumerate(base_sents):
        j = int(np.argmax(sims[bi]))
        sim = float(sims[bi, j])
        claim_sim = float(claim_sims[bi, j])
        cpi, csi, _, _, ctext = cur_sents[j]
        # Runner-up check: if another humanised sentence is nearly as close, the target is ambiguous.
        order = np.argsort(sims[bi])[::-1]
        second_sim = float(sims[bi, order[1]]) if len(order) > 1 else -1.0
        ambiguous_target = (sim - second_sim) < SIM_MARGIN
        here = Counter((a, y) for a, y, _ in parse_text_citations(ctext))
        for a, y, raw in parse_text_citations(t):
            row = dict(para=pi, sent=si, author=a, year=y, raw=raw, sim=round(sim, 3),
                       claim_sim=round(claim_sim, 3),
                       matched_para=cpi, matched_sent=csi)
            if here[(a, y)] > 0:
                here[(a, y)] -= 1
                row.update(outcome="preserved", reason="present in the matched humanised sentence")
            elif sim < SIM_MATCH:
                row.update(outcome="unresolved", reason="no humanised sentence carries this claim")
            elif ambiguous_target:
                row.update(outcome="unresolved",
                           reason="ambiguous placement: best and second-best sentences are too close; not restored")
            elif claim_sim < SIM_RESTORE:
                row.update(outcome="unresolved", reason="uncertain claim match; not restored")
            elif meaning_signature(_claim_text(t)) != meaning_signature(_claim_text(ctext)):
                row.update(outcome="unresolved", reason="claim polarity/qualifier differs; not restored")
            elif cur_total[(a, y)] >= base_total[(a, y)]:
                # the document still has as many copies as the baseline, so this one moved rather than vanished
                row.update(outcome="misplaced", reason="citation sits in a different humanised sentence; not moved")
            else:
                wrong = [yy for aa, yy in here if aa == a and yy != y and here[(aa, yy)] > 0]
                key = (cpi, csi)
                if len(wrong) == 1 and (cpi, csi, a, y) not in claimed:
                    claimed.add((cpi, csi, a, y))
                    repairs.setdefault(key, {"restore": [], "correct": []})["correct"].append((wrong[0], a, y, raw))
                    here[(a, wrong[0])] -= 1
                    row.update(outcome="corrected", reason="year differs from baseline; replaced with baseline citation",
                               wrong_year=wrong[0])
                elif len(wrong) > 1:
                    row.update(outcome="unresolved", reason="several conflicting years for this author")
                elif (cpi, csi, a, y) in claimed:
                    row.update(outcome="unresolved", reason="two baseline sentences matched the same humanised sentence")
                else:
                    claimed.add((cpi, csi, a, y))
                    repairs.setdefault(key, {"restore": [], "correct": []})["restore"].append((a, y, raw))
                    row.update(outcome="restored", reason="claim matched (similarity %.2f, claim %.2f); citation absent"
                               % (sim, claim_sim))
            results.append(row)
    return results, repairs, len(base_sents)


def _rewrite_sentence(text, restore, correct):
    for wrong_y, a, y, raw in correct:
        # Replace only the wrong year inside the citation for this author, never a bare number. The author key
        # is matched case-insensitively (keys are stored lowercase); the year must match exactly.
        pat = re.compile(r"(\b%s\b[^()\[\]]{0,40}?)\b%s([a-z]?)\b" % (re.escape(a), re.escape(wrong_y)), re.I)
        text, n = pat.subn(lambda m: m.group(1) + y + m.group(2), text, count=1)
        if n == 0:
            raise ValueError("could not locate %s %s in sentence" % (a, wrong_y))
    if restore:
        pending = []
        for a, y, raw in restore:
            narrative = raw.strip()
            if CIT_NARR.fullmatch(narrative):
                replaced = _replace_bare_narrative(text, narrative, a, y)
                if replaced is not None:
                    text = replaced
                    continue
            pending.append(_parenthetical_inner(citation_restore_text(raw, a, y), a, y))
        if pending:
            base = text.rstrip()
            ending = base[-1:] if base[-1:] in ".!?" else ""
            prefix = base[:-1].rstrip() if ending else base
            # Minimum edit: the humanised wording is kept verbatim. Recovered citations are
            # rendered parenthetically and grouped into one bracket before the final
            # punctuation, so a narrative form ("ICO (2023)") never dangles after a predicate.
            text = "%s (%s)%s" % (prefix, "; ".join(pending), ending)
    return text


def _replace_bare_narrative(text, narrative, author, year):
    """Replace a bare author-year form (e.g. 'Ravid 2023') with its full narrative citation.

    Only applied when the restored baseline citation is already narrative and the sentence
    carries the matching unparenthesised author-year token; otherwise None is returned and
    the caller appends the citation parenthetically.
    """
    m = CIT_NARR.fullmatch(narrative)
    if not m:
        return None
    for bare in MAL_BARE_CIT.finditer(text):
        b_author = bare.group("author").strip().lower()
        b_year = bare.group("year").strip().lower()
        if b_year != str(year).lower():
            continue
        a = str(author).strip().lower()
        if not (b_author == a or a.startswith(b_author) or b_author.startswith(a)):
            continue
        return text[:bare.start()] + narrative + text[bare.end():]
    return None


def _parenthetical_inner(form, author, year):
    """'ICO (2023)' / '(ICO, 2023)' -> 'ICO, 2023' (author text and year kept exactly)."""
    form = form.strip()
    m = re.fullmatch(r"\((.+)\)", form)
    if m:
        return m.group(1).strip()
    m = re.fullmatch(r"(.+?)\s*\(((?:19|20)\d{2}[a-z]?)\)", form)
    if m:
        return "%s, %s" % (m.group(1).strip(), m.group(2))
    return "%s, %s" % (author.title(), year)


def apply(base, cur, repairs, new_id, log=print):
    """Write the planned repairs into ``cur`` (paragraphs keep their runs and formatting)."""
    edits, restored_words, changed = [], 0, 0
    by_para = {}
    for (pi, si), plan in repairs.items():
        by_para.setdefault(pi, []).append((si, plan))
    spans = {(pi, si): (s, e, t) for pi, si, s, e, t in _sentences(cur)}
    section_of = {p.idx: p.section for p in cur.paras}
    for pi, items in by_para.items():
        p = next((x for x in cur.paras if x.idx == pi), None)
        if p is None:
            continue
        text = p.text
        for si, plan in sorted(items, key=lambda x: -spans[(pi, x[0])][0]):
            s, e, sent = spans[(pi, si)]
            new_sent = _rewrite_sentence(sent, plan["restore"], plan["correct"])
            if new_sent == sent:
                continue
            restored_words += max(0, len(new_sent.split()) - len(sent.split()))
            text = text[:s] + new_sent + text[e:]
            edits.append(Edit(new_id(), section_of.get(pi, ""), pi, si, "Citation recovery",
                              "Baseline citation restored/corrected", sent, new_sent, sent, new_sent,
                              "Applied", "recovered from the original document; claim matched on meaning",
                              None, None, "Yes"))
        if text != p.text and write_paragraph_text(p.el, text):
            p.text = text
            changed += 1
    if changed:
        log("  citation recovery: %d paragraph(s) updated from the original document" % changed)
    return edits, restored_words, changed


def summarise(results, total_base):
    c = Counter(r["outcome"] for r in results)
    counts = {k: c.get(k, 0) for k in OUTCOMES}
    counts["original"] = len(results)
    counts["missing"] = counts["misplaced"] + counts["corrected"] + counts["restored"] + counts["unresolved"]
    counts["sentences_with_citations"] = total_base
    return counts

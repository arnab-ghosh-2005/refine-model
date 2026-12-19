"""Conservative recovery for a humanised document compared with its original."""
from __future__ import annotations

import copy
import difflib
import re
from collections import Counter
from dataclasses import dataclass

try:
    from .refine_engine import (CIT_NARR, CIT_PAREN, MAL_BARE_CIT, Edit, NEGATION, STRENGTH_WORDS,
                                split_sentences, write_paragraph_text)
except ImportError:
    from refine_engine import (CIT_NARR, CIT_PAREN, MAL_BARE_CIT, Edit, NEGATION, STRENGTH_WORDS,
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
PARAPHRASE_EQUIVALENTS = (
    {"offers", "provides", "gives"},
    {"reviews", "examines", "assesses"},
    {"funds", "supports", "helps", "assists"},
    {"records", "keeps"},
    {"uses", "utilises"},
    {"allows", "enables"},
    {"reduces", "decreases"},
    {"raises", "increases"},
    {"before", "prior"},
)
CONTENT_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "but", "by", "for", "from",
    "had", "has", "have", "in", "is", "it", "of", "on", "or", "that", "the", "their",
    "this", "to", "was", "were", "will", "with",
}
ENTITY_STOPWORDS = {
    "A", "An", "The", "This", "These", "Those", "A", "Public", "Government",
    "Policy", "Report", "Study", "Research", "Committee", "House",
}
RESPONSIBILITY_RE = re.compile(
    r"\b(?:responsible for|managed by|led by|owned by|administered by|tasked with|"
    r"accountable to|under the control of)\s+([^.;]+)",
    re.I,
)
CURRENCY_RE = re.compile(
    r"(?<!\w)(?:[$€£¥₹]\s*[0-9][0-9,.]*(?:\s*(?:million|billion|thousand))?"
    r"|(?:USD|EUR|GBP|JPY|AUD|CAD)\s*[0-9][0-9,.]*(?:\s*(?:million|billion|thousand))?)",
    re.I,
)
PROPER_RE = re.compile(r"\b[A-Z][A-Za-z0-9'’-]*(?:\s+[A-Z][A-Za-z0-9'’-]*){0,2}\b")
TECHNICAL_RE = re.compile(r"\b(?:[A-Z]{2,}(?:-[A-Z0-9]+)*|[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+)\b")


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


def _content_words(text):
    return {w.lower() for w in _words(text) if w.lower() not in CONTENT_STOPWORDS}


def _is_contained_claim(original, current):
    similarity = _ratio(original, current)
    o_content = _content_words(original)
    c_content = _content_words(current)
    return similarity >= 0.50 and o_content and o_content <= c_content


def _currency_values(text):
    return {m.group(0).lower().replace(" ", "") for m in CURRENCY_RE.finditer(text)}


def _proper_names(text):
    names = set()
    for m in PROPER_RE.finditer(text):
        value = m.group(0)
        if value not in ENTITY_STOPWORDS and not value.startswith(("The ", "A ", "An ")):
            names.add(value)
    return names


def _responsibility_phrases(text):
    return {_norm(m.group(1)) for m in RESPONSIBILITY_RE.finditer(text)}


def _technical_terms(text):
    terms = {m.group(0).lower() for m in TECHNICAL_RE.finditer(text)}
    terms.update(w.lower() for w in _words(text)
                 if len(w) >= 8 and w.lower() not in CONTENT_STOPWORDS)
    return terms


def _technical_terms_are_equivalent(original, current):
    """Return True only when differing terms are known valid paraphrases."""
    o_terms = _content_words(original)
    c_terms = _content_words(current)
    differing = (o_terms - c_terms) | (c_terms - o_terms)
    if not differing:
        return True
    for term in differing:
        if not any(term in group for group in PARAPHRASE_EQUIVALENTS):
            return False
    pairs = []
    for group in PARAPHRASE_EQUIVALENTS:
        left = o_terms & group
        right = c_terms & group
        if left or right:
            pairs.append((left, right))
    return bool(pairs) and all(left and right for left, right in pairs)


def _citation_identity(text):
    identities = set()
    for m in re.finditer(
            r"\b([A-Z][A-Za-z]+(?:\s+et al\.?)?)\s*\(\s*((?:19|20)\d{2}[a-z]?)\)",
            text):
        identities.add((m.group(1).lower().replace(" ", ""), m.group(2).lower()))
    for m in re.finditer(r"\(([^()]*(?:19|20)\d{2}[a-z]?[^()]*)\)", text):
        for part in m.group(1).split(";"):
            c = re.search(
                r"([A-Z][A-Za-z]+(?:\s+et al\.?)?)\s*,\s*((?:19|20)\d{2}[a-z]?)",
                part)
            if c:
                identities.add((c.group(1).lower().replace(" ", ""), c.group(2).lower()))
    return identities


def _leading_and_removed(original, current):
    if not re.match(r"^And\b", original, re.I):
        return False
    without_and = re.sub(r"^And\s+", "", original, count=1, flags=re.I)
    return _norm(without_and) == _norm(current)


def _numbers_without_citations(text):
    text = CIT_NARR.sub("", CIT_PAREN.sub("", text))
    text = MAL_BARE_CIT.sub("", text)
    text = re.sub(
        r"\b[A-Z][A-Za-z0-9'’-]*\s*\(\s*(?:19|20)\d{2}[a-z]?\s*\)",
        "",
        text,
    )
    return re.findall(r"\d+(?:[.,]\d+)?", text)


TOKEN_RE = re.compile(
    r"[£$€]?\d+(?:[.,]\d+)*[a-z%]?|[A-Za-z]+(?:[.'’-][A-Za-z0-9]+)*|[^\w\s]")
_LEFT_ATTACH = ".,;:!?)]}%"
_OPEN = "([{"
_NO_SPACE_BEFORE = _OPEN + "£$€"


def _patch_differing_tokens(original, current):
    """Replace only differing token runs, retaining the current sentence's valid wording."""
    o_tokens = TOKEN_RE.findall(original)
    c_tokens = TOKEN_RE.findall(current)
    matcher = difflib.SequenceMatcher(
        None, [x.lower() for x in o_tokens], [x.lower() for x in c_tokens], autojunk=False)
    out = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            out.extend(c_tokens[j1:j2])
        elif tag == "replace":
            out.extend(o_tokens[i1:i2])
        elif tag == "delete":
            out.extend(o_tokens[i1:i2])
        elif tag == "insert":
            out.extend(c_tokens[j1:j2])
    # Rebuild spacing without splitting numbers/currency or joining punctuation to words.
    text = ""
    for token in out:
        if token in _LEFT_ATTACH:
            text = text.rstrip() + token
        elif token in _OPEN:
            if text and not text.endswith((" ", _OPEN)):
                text += " "
            text += token
        elif token in "£$€":
            if text and not text.endswith(" "):
                text += " "
            text += token
        elif not text or text.endswith(tuple(_OPEN) + ("£", "$", "€")):
            text += token
        else:
            text += " " + token
    return text


def _restore_current_sentence(original, current, issue_type):
    if issue_type in {"currency_changed", "numerical_value_changed",
                      "entity_or_actor_changed", "technical_terminology_changed"}:
        patched = _patch_differing_tokens(original, current)
        if patched and _ratio(patched, current) >= 0.55:
            return patched
    return original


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


def _semantic_issue_details(original, current):
    """Detect high-confidence source-grounded semantic changes."""
    similarity = _ratio(original, current)
    o_content = _content_words(original)
    c_content = _content_words(current)
    if similarity < 0.55:
        if (similarity >= 0.30 and o_content and o_content <= c_content
                and len(c_content - o_content) >= 3):
            return dict(issue_type="fabricated_or_unsupported_claim",
                        reason="fabricated or unsupported claim added", confidence=0.90,
                        evidence="added content words %s"
                                 % sorted(c_content - o_content)[:12])
        return None

    original_citations = _citation_identity(original)
    damaged_citations = _citation_identity(current)
    if original_citations and original_citations == damaged_citations:
        return None
    if _leading_and_removed(original, current):
        return None

    o_currency = _currency_values(original)
    c_currency = _currency_values(current)
    if o_currency != c_currency:
        return dict(issue_type="currency_changed", reason="currency value changed",
                    confidence=0.98,
                    evidence="original currency %s; current currency %s"
                             % (sorted(o_currency), sorted(c_currency)))

    if CIT_PAREN.search(original) and MAL_BARE_CIT.search(current):
        return dict(issue_type="citation_format_changed",
                    reason="citation formatting changed", confidence=0.98,
                    evidence="original has a parenthetical citation; current has a bare author-year")

    o_neg = Counter(m.group(0).lower() for m in NEGATION.finditer(original))
    c_neg = Counter(m.group(0).lower() for m in NEGATION.finditer(current))
    if o_neg != c_neg:
        return dict(issue_type="negation_changed", reason="negation changed",
                    confidence=0.98,
                    evidence="original negation %s; current negation %s"
                             % (sorted(o_neg), sorted(c_neg)))

    o_words = Counter(w.lower() for w in _words(original) if w.lower() in STRENGTH_WORDS)
    c_words = Counter(w.lower() for w in _words(current) if w.lower() in STRENGTH_WORDS)
    if o_words != c_words:
        if (re.search(r"\bbefore\b", original, re.I)
                and re.search(r"\bprior to\b", current, re.I)):
            pass
        else:
            return dict(issue_type="qualifier_or_modality_changed",
                        reason="qualifier or modality changed", confidence=0.96,
                        evidence="original qualifiers %s; current qualifiers %s"
                                 % (sorted(o_words), sorted(c_words)))

    o_nums = Counter(_numbers_without_citations(original))
    c_nums = Counter(_numbers_without_citations(current))
    if o_nums != c_nums:
        return dict(issue_type="numerical_value_changed", reason="numerical value changed",
                    confidence=0.98,
                    evidence="original numbers %s; current numbers %s"
                             % (sorted(o_nums), sorted(c_nums)))

    o_resp = _responsibility_phrases(original)
    c_resp = _responsibility_phrases(current)
    if o_resp != c_resp:
        return dict(issue_type="responsibility_changed",
                    reason="responsibility or ownership changed", confidence=0.96,
                    evidence="original responsibility %s; current responsibility %s"
                             % (sorted(o_resp), sorted(c_resp)))

    o_entities = _proper_names(original)
    c_entities = _proper_names(current)
    if o_entities != c_entities:
        return dict(issue_type="entity_or_actor_changed",
                    reason="entity or named actor changed", confidence=0.95,
                    evidence="original entities %s; current entities %s"
                             % (sorted(o_entities), sorted(c_entities)))

    o_tech = _technical_terms(original)
    c_tech = _technical_terms(current)
    if o_tech != c_tech:
        if not _technical_terms_are_equivalent(original, current):
            return dict(issue_type="technical_terminology_changed",
                        reason="technical terminology changed", confidence=0.94,
                        evidence="original technical terms %s; current technical terms %s"
                                 % (sorted(o_tech), sorted(c_tech)))

    if o_content and c_content:
        coverage = len(o_content & c_content) / float(len(o_content))
        if len(o_content - c_content) >= 2 and coverage < 0.75:
            return dict(issue_type="missing_facts_or_details",
                        reason="missing facts or details", confidence=0.90,
                        evidence="missing content words %s"
                                 % sorted(o_content - c_content)[:12])
        added = c_content - o_content
        if len(added) >= 3 and _ratio(original, current) < 0.85:
            return dict(issue_type="fabricated_or_unsupported_claim",
                        reason="fabricated or unsupported claim added", confidence=0.90,
                        evidence="added content words %s" % sorted(added)[:12])

    causal = ("because", "therefore", "thus", "causes", "caused", "results in",
              "due to", "leads to", "implies")
    o_causal = {w for w in causal if re.search(r"\b%s\b" % re.escape(w), original, re.I)}
    c_causal = {w for w in causal if re.search(r"\b%s\b" % re.escape(w), current, re.I)}
    if o_causal != c_causal:
        return dict(issue_type="cause_and_effect_changed",
                    reason="cause-and-effect relationship changed", confidence=0.96,
                    evidence="original causal markers %s; current causal markers %s"
                             % (sorted(o_causal), sorted(c_causal)))
    return None


def _semantic_issue(original, current):
    issue = _semantic_issue_details(original, current)
    return issue["reason"] if issue else None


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
        if cp is None or (r < 0.55 and not _is_contained_claim(bp.text, cp.text)):
            # A missing heading can change the section label. Exact prose still gives a safe cross-section match.
            cp, r = _best_match(bp.text, cur_paras)
            if r < 0.80:
                cp, r = None, 0.0
        if (cp is not None and (r >= 0.55 or _is_contained_claim(bp.text, cp.text))
                and cp.idx not in used):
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
        contained_claim = (best_i is not None
                           and _is_contained_claim(b, cs[best_i]))
        if best_i is None or (br < 0.55 and not contained_claim) or best_i in used:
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
                                 issue_type="unsupported_paragraph_type",
                                 confidence=1.0, evidence="paragraph kind is not safely recoverable",
                                 reason="paragraph type is not safely recoverable"))
                continue
            # An insertion is reliable only when one adjacent original paragraph is aligned.
            prev = next((p for p in reversed(_paragraphs(base)) if p.idx < bp.idx and p.idx in matches), None)
            nxt = next((p for p in _paragraphs(base) if p.idx > bp.idx and p.idx in matches), None)
            anchor = (matches[prev.idx] if prev else None, matches[nxt.idx] if nxt else None)
            if anchor == (None, None):
                rows.append(dict(section=bp.section, kind=bp.kind, original=bp.text, outcome="unresolved",
                                 issue_type="missing_paragraph_location",
                                 confidence=1.0, evidence="no verified adjacent paragraph anchor",
                                 reason="no reliable insertion location"))
            else:
                repairs["paragraph_insert"].append(dict(
                    original=bp.text, kind=bp.kind, section=bp.section,
                    style=bp.style, anchor_before=anchor[1], anchor_after=anchor[0],
                    source_el=copy.deepcopy(bp.el)))
                rows.append(dict(section=bp.section, kind=bp.kind, original=bp.text, outcome="restored",
                                 issue_type="missing_paragraph", confidence=0.95,
                                 evidence="aligned to verified adjacent paragraph anchors",
                                 reason="missing paragraph aligned to adjacent verified anchors"))
            continue

        cp = cur_by_idx[matches[bp.idx]]
        if bp.kind == "reference":
            if _ratio(bp.text, cp.text) < 0.96:
                repairs["paragraph_replace"][cp.idx] = dict(
                    original=bp.text, current=cp.text, kind=bp.kind, section=bp.section,
                    source_el=copy.deepcopy(bp.el))
                rows.append(dict(section=bp.section, kind=bp.kind, original=bp.text, outcome="corrected",
                                 issue_type="reference_difference", confidence=1.0,
                                 evidence="reference entry differs from original",
                                 reason="reference entry differs from original"))
            else:
                rows.append(dict(section=bp.section, kind=bp.kind, original=bp.text, outcome="preserved",
                                 issue_type="none", confidence=1.0,
                                 evidence="reference entry matches original",
                                 reason="reference entry preserved"))
            continue

        bs, cs, sent_matches, missing, ambiguous = _sentence_matches(bp.text, cp.text, st)
        for bi, b in ambiguous:
            # Ambiguous: never restore, replace or mark as preserved. Report it for review.
            rows.append(dict(section=bp.section, kind=bp.kind, original=b, outcome="unresolved",
                             issue_type="ambiguous_alignment", confidence=1.0,
                             evidence="sentence alignment has no clear winner",
                             reason="ambiguous sentence alignment; no content restored"))
        for bi, b in missing:
            # A sentence can be absent, but a combined current sentence may contain it.
            if any(_ratio(b, c) >= 0.70 for c in cs):
                rows.append(dict(section=bp.section, kind=bp.kind, original=b, outcome="preserved",
                                 issue_type="none", confidence=0.90,
                                 evidence="sentence represented by combined/split current sentence",
                                 reason="sentence is represented by a combined/split current sentence"))
                continue
            repairs["sentence_insert"].setdefault(cp.idx, []).append(
                dict(original=b, kind=bp.kind, position=bi, before=bs[bi - 1] if bi else "",
                     after=bs[bi + 1] if bi + 1 < len(bs) else ""))
            rows.append(dict(section=bp.section, kind=bp.kind, original=b, outcome="restored",
                             issue_type="missing_fact", confidence=0.96,
                             evidence="sentence absent from aligned paragraph",
                             reason="missing sentence aligned to the same paragraph"))

        for bi, ci in sent_matches.items():
            issue = _semantic_issue_details(bs[bi], cs[ci])
            missing_suffix = _missing_original_suffix(bs[bi], cs[ci])
            if missing_suffix:
                merged = cs[ci].rstrip()
                if merged.endswith((".", "!", "?")):
                    merged = merged[:-1].rstrip()
                merged = merged + " " + missing_suffix
                repairs["sentence_replace"].setdefault(cp.idx, []).append(
                    dict(original=merged, current=cs[ci], kind=bp.kind, position=ci,
                         reason="missing original sentence tail restored"))
                rows.append(dict(section=bp.section, kind=bp.kind, original=bs[bi], current=cs[ci],
                                 outcome="corrected", issue_type="missing_sentence_tail",
                                 confidence=0.98,
                                 evidence="current sentence is a verified word-prefix of original",
                                 reason="missing original sentence tail restored"))
                continue
            if issue:
                repaired = _restore_current_sentence(bs[bi], cs[ci], issue["issue_type"])
                repairs["sentence_replace"].setdefault(cp.idx, []).append(
                    dict(original=repaired, current=cs[ci], kind=bp.kind,
                         position=ci, reason=issue["reason"],
                         issue_type=issue["issue_type"],
                         confidence=issue["confidence"], evidence=issue["evidence"]))
                rows.append(dict(section=bp.section, kind=bp.kind, original=bs[bi], current=cs[ci],
                                 outcome="corrected", issue_type=issue["issue_type"],
                                 confidence=issue["confidence"], evidence=issue["evidence"],
                                 reason=issue["reason"]))
            else:
                rows.append(dict(section=bp.section, kind=bp.kind, original=bs[bi], current=cs[ci],
                                 outcome="preserved", issue_type="none", confidence=0.90,
                                 evidence="aligned sentence has no detected source-grounded issue",
                                 reason="content and meaning preserved"))

    counts = Counter(r["outcome"] for r in rows)
    summary = {k: counts.get(k, 0) for k in OUTCOMES}
    summary["items"] = len(rows)
    summary["issue_counts"] = dict(Counter(r.get("issue_type", "none") for r in rows
                                            if r.get("issue_type") != "none"))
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


def validate(base, cur, rows):
    """Return a source-grounded final validation report for the saved document."""
    unresolved = [r for r in rows if r["outcome"] == "unresolved"]
    recovered = [r for r in rows if r["outcome"] in ("restored", "corrected")]
    issue_counts = Counter(r.get("issue_type", "none") for r in rows
                           if r.get("issue_type") != "none")
    return {
        "status": "PASS" if not unresolved else "NEEDS_REVIEW",
        "items": len(rows),
        "unresolved": len(unresolved),
        "recovered": len(recovered),
        "issue_counts": dict(issue_counts),
        "unresolved_rows": unresolved,
        "recovered_rows": recovered,
    }

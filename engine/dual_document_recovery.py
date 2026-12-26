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
BODY_WORD_KINDS = {"body", "short", "caption"}
OUTCOMES = ("preserved", "restored", "corrected", "unresolved")
# Minimum gap between the best and second-best candidate sentence. Smaller gaps are ambiguous.
MATCH_MARGIN = 0.05
# Minimum paraphrase-alignment score (lexical ratio blended with symmetric content-word coverage).
PARAPHRASE_MATCH_THRESHOLD = 0.22
PARAPHRASE_EQUIVALENTS = (
    {"offers", "provides", "gives"},
    {"reviews", "examines", "assesses", "considers"},
    {"across", "throughout"},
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


def _canon(word):
    """Map a word to a canonical representative of its paraphrase group (identity otherwise)."""
    for group in PARAPHRASE_EQUIVALENTS:
        if word in group:
            return min(group)
    return word


def _is_contained_claim(original, current):
    similarity = _ratio(original, current)
    o_content = _content_words(original)
    c_content = _content_words(current)
    return similarity >= 0.50 and o_content and o_content <= c_content


CURRENCY_WORD_RE = re.compile(r"\b(pounds?|sterling|dollars?|euros?)\b", re.I)
_CURRENCY_CODE = {"pound": "gbp", "pounds": "gbp", "sterling": "gbp",
                  "dollar": "usd", "dollars": "usd", "euro": "eur", "euros": "eur"}


def _currency_values(text):
    """Currency amounts plus currency codes; word forms ("pounds", "dollars") map to codes."""
    values = {m.group(0).lower().replace(" ", "") for m in CURRENCY_RE.finditer(text)}
    values.update(_CURRENCY_CODE[m.group(1).lower()] for m in CURRENCY_WORD_RE.finditer(text))
    return values


def _strip_citations(text):
    """Remove citation text so author names and years inside citations are not read as content."""
    text = CIT_NARR.sub(" ", CIT_PAREN.sub(" ", text))
    text = MAL_BARE_CIT.sub(" ", text)
    return re.sub(r"\(\s*(?:19|20)\d{2}[a-z]?\s*\)", " ", text)


def _sentence_initial(text, pos):
    prefix = text[:pos].rstrip()
    return prefix == "" or prefix[-1] in ".!?:;\"'\u201c\u201d("


def _proper_names(text):
    """Named entities. Leading articles are stripped so "The Norwich transport authority"
    still yields a name, while sentence-initial single words remain ordinary capitalisation."""
    clean = _strip_citations(text)
    names = set()
    for m in PROPER_RE.finditer(clean):
        value = m.group(0)
        stripped = re.sub(r"^(?:The|A|An)\s+", "", value)
        if not stripped or stripped in ENTITY_STOPWORDS:
            continue
        if " " not in stripped and value == stripped and _sentence_initial(clean, m.start()):
            continue
        names.add(stripped)
    return names


RESP_ACTOR_RE = re.compile(
    r"(?:^|(?<=[.!?;]))\s*(?:(?:The|A|An)\s+)?"
    r"([A-Za-z][A-Za-z'’\-]*(?:\s+[A-Za-z][A-Za-z'’\-]*){0,5}?)\s+"
    r"(?:is|are|was|were|has been|have been)\s+"
    r"(?:responsible for|tasked with|accountable for|in charge of)\b",
    re.I)


def _responsibility_phrases(text):
    phrases = {_norm(m.group(1)) for m in RESPONSIBILITY_RE.finditer(text)}
    phrases.update(_norm(m.group(1)) for m in RESP_ACTOR_RE.finditer(text))
    return phrases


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


_CIT_AUTHOR_CORE = (r"[A-Z][A-Za-z'’\-]+(?:\s+(?:and|&|[A-Z][A-Za-z'’\-]+)){0,4}"
                    r"(?:\s+et\s+al\.?)?")
_CIT_YEAR = r"(?:19|20)\d{2}[a-z]?"
_CIT_NARR_RE = re.compile(r"\b(" + _CIT_AUTHOR_CORE + r")\s*\(\s*(" + _CIT_YEAR + r")\s*\)")
_CIT_PART_RE = re.compile(r"(" + _CIT_AUTHOR_CORE + r")\s*,\s*(" + _CIT_YEAR + r")")
_AUTHOR_LEAD_RE = re.compile(r"^(?:The|A|An|In|By|From|Per|As|According)\s+(?=[A-Z])")


def _citation_authors(phrase):
    """Split an author phrase ("Smith and Jones", "Home Office") into individual author names."""
    phrase = _AUTHOR_LEAD_RE.sub("", phrase.strip())
    phrase = re.sub(r"\s+et\s+al\.?$", "", phrase)
    return [name.strip() for name in re.split(r"\s+(?:and|&)\s+", phrase) if name.strip()]


def _citation_entries(text):
    """(author, base year) pairs for narrative and parenthetical author-year citations.

    Multi-word organisational authors are kept whole, and year suffixes are ignored, so
    ``(Home Office, 2026c)`` and ``Home Office (2026)`` describe the same source.
    """
    entries = []
    for m in _CIT_NARR_RE.finditer(text):
        entries.extend((a, m.group(2)[:4]) for a in _citation_authors(m.group(1)))
    for m in re.finditer(r"\(([^()]*(?:19|20)\d{2}[a-z]?[^()]*)\)", text):
        for part in m.group(1).split(";"):
            c = _CIT_PART_RE.search(part)
            if c:
                entries.extend((a, c.group(2)[:4]) for a in _citation_authors(c.group(1)))
    return entries


def _citation_identity(text):
    return {(a.lower().replace(" ", ""), y) for a, y in _citation_entries(text)}


def _lost_citation_attributions(original, current):
    """Source authors whose year is still present in ``current`` but no longer attached to it.

    Example: "(Home Office, 2026c)" becomes "according to Home Office records (2026c)"; the
    author moves into narrative and the bare year no longer identifies the source.
    """
    current_ids = _citation_identity(current)
    current_years = set(re.findall(r"(?:19|20)\d{2}", current))
    outside = re.sub(r"\([^()]*\)", " ", current)
    lost = []
    for author, year in _citation_entries(original):
        key = (author.lower().replace(" ", ""), year)
        if key in current_ids or year not in current_years:
            continue
        if any(y == year and (a.endswith(key[0]) or key[0].endswith(a))
               for a, y in current_ids):
            continue
        if re.search(r"\b%s\b" % re.escape(author), outside, re.I):
            lost.append(key)
    return lost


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
    # Year-only parenthetical citations such as "(2026c)" are not numerical content.
    text = re.sub(r"\(\s*(?:19|20)\d{2}[a-z]?\s*\)", "", text)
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
    lost_attributions = _lost_citation_attributions(original, current)
    if lost_attributions:
        return dict(issue_type="citation_attribution_changed",
                    reason="citation attribution changed", confidence=0.96,
                    evidence="source citation %s no longer attached to its year in current text"
                             % sorted(lost_attributions))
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

    # Compare qualifiers by paraphrase group, so "reduces"/"decreases" is not a modality change.
    o_words = Counter(_canon(w.lower()) for w in _words(original) if w.lower() in STRENGTH_WORDS)
    c_words = Counter(_canon(w.lower()) for w in _words(current) if w.lower() in STRENGTH_WORDS)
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
        # Known paraphrase pairs ("examines"/"considers", "across"/"throughout") count as the same fact.
        o_canon = {_canon(w) for w in o_content}
        c_canon = {_canon(w) for w in c_content}
        coverage = len(o_canon & c_canon) / float(len(o_canon))
        if len(o_canon - c_canon) >= 2 and coverage < 0.75:
            return dict(issue_type="missing_facts_or_details",
                        reason="missing facts or details", confidence=0.90,
                        evidence="missing content words %s"
                                 % sorted(o_canon - c_canon)[:12])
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


def _semantic_paragraph_matrix(base_paras, cur_paras, st):
    if st is None:
        return None
    try:
        import numpy as np
        base_vectors = np.asarray(st.encode(
            [p.text for p in base_paras],
            convert_to_numpy=True,
            normalize_embeddings=True,
        ))
        cur_vectors = np.asarray(st.encode(
            [p.text for p in cur_paras],
            convert_to_numpy=True,
            normalize_embeddings=True,
        ))
        return base_vectors @ cur_vectors.T
    except Exception:
        return None


def _semantic_best_match(base_index, cur_paras, matrix, section=None):
    candidates = [
        (i, p) for i, p in enumerate(cur_paras)
        if section is None or p.section == section
    ]
    scores = sorted(
        [(float(matrix[base_index, i]), i, p) for i, p in candidates],
        reverse=True,
    )
    if not scores:
        return None, 0.0
    best_score, _, best = scores[0]
    second_score = scores[1][0] if len(scores) > 1 else 0.0
    if best_score < 0.72 or best_score - second_score < 0.05:
        return None, 0.0
    return best, best_score


def _align_paragraphs_detailed(base, cur, st=None):
    """Paragraph alignment in three passes. Returns (matches, unmatched, reordered).

    1. Content match: reference keys, then best same-section similarity (cross-section only for near-exact text).
    2. Order check: a pair that crosses another pair (base order and current order disagree) is
       dropped from both. Such paragraphs are reported as reordered, never matched or inserted.
    3. Gap pairing: unmatched baseline paragraphs that sit between two anchors are paired, in order,
       with the unused current paragraphs in the same gap and section, but only when the counts agree.
       This restores a damaged paragraph in place even when its wording has drifted far.
    """
    base_paras = _paragraphs(base)
    cur_paras = _paragraphs(cur)
    semantic_matrix = _semantic_paragraph_matrix(base_paras, cur_paras, st)
    cur_pos = {p.idx: i for i, p in enumerate(cur_paras)}
    matches = {}
    used = set()
    for base_index, bp in enumerate(base_paras):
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
        if semantic_matrix is not None:
            semantic_cp, semantic_r = _semantic_best_match(
                base_index, cur_paras, semantic_matrix, section=bp.section)
            if semantic_cp is not None and semantic_r > r:
                cp, r = semantic_cp, semantic_r
        if cp is None or (r < 0.55 and not _is_contained_claim(bp.text, cp.text)):
            # A missing heading can change the section label. Exact prose still gives a safe cross-section match.
            cp, r = _best_match(bp.text, cur_paras)
            if r < 0.80:
                cp, r = None, 0.0
        if (cp is not None and (r >= 0.55 or _is_contained_claim(bp.text, cp.text))
                and cp.idx not in used):
            matches[bp.idx] = cp.idx
            used.add(cp.idx)

    # Order check: drop every pair that crosses another pair.
    base_order = {p.idx: i for i, p in enumerate(base_paras)}
    reordered = set()
    items = sorted(matches.items(), key=lambda kv: base_order[kv[0]])
    for i, (b1, c1) in enumerate(items):
        for b2, c2 in items[i + 1:]:
            if cur_pos[c1] > cur_pos[c2]:
                reordered.update((b1, b2))
    for b in reordered:
        matches.pop(b, None)
    used = set(matches.values())

    # Gap pairing between verified anchors, in order and within the same section.
    base_by_idx = {p.idx: p for p in base_paras}
    run = []
    prev_pos = -1
    gaps = []
    for bp in base_paras + [None]:
        if bp is not None and bp.idx not in matches and bp.idx not in reordered:
            run.append(bp)
            continue
        if run:
            next_pos = cur_pos[matches[bp.idx]] if bp is not None and bp.idx in matches else len(cur_paras)
            gaps.append((run, prev_pos, next_pos))
            run = []
        if bp is not None and bp.idx in matches:
            prev_pos = cur_pos[matches[bp.idx]]
    for run_items, lo, hi in gaps:
        candidates = [p for p in cur_paras
                      if lo < cur_pos[p.idx] < hi and p.idx not in used
                      and p.kind != "heading"]
        for section in {bp.section for bp in run_items}:
            bs = [bp for bp in run_items if bp.section == section
                  and bp.kind not in ("reference", "heading")]
            cs = [cp for cp in candidates if cp.section == section and cp.kind != "reference"]
            if bs and len(bs) == len(cs):
                for bp, cp in zip(bs, cs):
                    matches[bp.idx] = cp.idx
                    used.add(cp.idx)

    matched = set(matches)
    unmatched = [bp for bp in base_paras if bp.idx not in matched and bp.idx not in reordered]
    return matches, unmatched, [base_by_idx[b] for b in sorted(reordered)]


def _align_paragraphs(base, cur, st=None):
    """Return (matches, unmatched) for content paragraphs.

    Headings are protected; their alignment is kept internally for anchoring only.
    """
    full, _, _ = _align_paragraphs_detailed(base, cur, st)
    base_by_idx = {p.idx: p for p in _paragraphs(base)}
    matches = {b: c for b, c in full.items() if base_by_idx[b].kind != "heading"}
    matched_cur = set(matches.values())
    unmatched = [p for p in _paragraphs(base)
                 if p.idx not in matches and p.kind != "heading"
                 and p.idx not in {b for b in full if base_by_idx[b].kind == "heading"}]
    return matches, unmatched


def check_role_direction(base, cur, st=None):
    """Detect a swapped raw/humanised assignment.

    The baseline (raw) document is the authoritative original and is normally the richer one.
    Per aligned paragraph pair, a signal is counted when one side carries more numeric
    specifics, currency values or at least two more content words. The input is flagged only
    when it is richer in several pairs and the baseline is richer in none. Word count alone
    never decides; a legitimately shorter humanised document has no richer-input signals.
    """
    b_paras = _paragraphs(base)
    c_paras = _paragraphs(cur)
    if len(b_paras) == len(c_paras):
        pairs = list(zip(b_paras, c_paras))
    else:
        matches, _ = _align_paragraphs(base, cur, st)
        by_idx = {p.idx: p for p in c_paras}
        pairs = [(bp, by_idx[matches[bp.idx]]) for bp in b_paras if bp.idx in matches]
    base_more = 0
    input_more = 0
    for bp, cp in pairs:
        bn = len(_numbers_without_citations(bp.text))
        cn = len(_numbers_without_citations(cp.text))
        bc = _content_words(bp.text)
        cc = _content_words(cp.text)
        bcur = _currency_values(bp.text)
        ccur = _currency_values(cp.text)
        b_signal = bn > cn or len(bc - cc) >= 2 or bool(bcur - ccur)
        c_signal = cn > bn or len(cc - bc) >= 2 or bool(ccur - bcur)
        if b_signal and not c_signal:
            base_more += 1
        elif c_signal and not b_signal:
            input_more += 1
    reversed_roles = input_more >= 3 and base_more == 0
    reasons = ["input_richer_than_baseline"] if reversed_roles else []
    return {
        "reversed": reversed_roles,
        "reasons": reasons,
        "pairs": len(pairs),
        "baseline_richer_pairs": base_more,
        "input_richer_pairs": input_more,
    }


def _content_stems(text):
    """Stemmed content words, so paraphrase wording that shares a root still aligns."""
    stems = []
    for word in _words(text):
        if word in CONTENT_STOPWORDS:
            continue
        for suffix in ("ing", "ies", "ied", "ed", "es", "ly", "s"):
            if len(word) > len(suffix) + 2 and word.endswith(suffix):
                word = word[:-len(suffix)]
                break
        stems.append(word)
    return stems


def _stem_similarity(a, b):
    if a == b:
        return 1.0
    if len(a) >= 3 and len(b) >= 3 and (a in b or b in a):
        return 0.85
    return difflib.SequenceMatcher(None, a, b).ratio()


def _stem_coverage(source, target):
    if not source:
        return 0.0
    hits = sum(1 for word in source
               if max((_stem_similarity(word, other) for other in target), default=0.0) >= 0.75)
    return hits / float(len(source))


def _paraphrase_alignment_score(original, current):
    """Lexical similarity strengthened by shared content-word coverage.

    A humanised paraphrase ("The other opened the spreadsheet..." vs "Another reopens the
    spreadsheet...") keeps the source content words but changes word order and inflections, so
    plain sequence ratio stays under the old threshold. Coverage is symmetric (both sentences
    must be represented), so an unrelated sentence or a sentence that only borrows a few
    generic words still scores low.
    """
    ratio = _ratio(original, current)
    o_stems = _content_stems(original)
    c_stems = _content_stems(current)
    if not o_stems or not c_stems:
        return ratio
    coverage = min(_stem_coverage(o_stems, c_stems), _stem_coverage(c_stems, o_stems))
    return max(ratio, 0.5 * ratio + 0.5 * coverage)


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
            r = _paraphrase_alignment_score(b, c)
            if semantic is not None:
                r = max(r, float(semantic[bi, ci]))
            scores.append((r, ci))
        scores.sort(reverse=True)
        br, best_i = scores[0] if scores else (0.0, None)
        second = scores[1][0] if len(scores) > 1 else 0.0
        contained_claim = (best_i is not None
                           and _is_contained_claim(b, cs[best_i]))
        if best_i is None or (br < PARAPHRASE_MATCH_THRESHOLD and not contained_claim) or best_i in used:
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


def analyse(base, cur, st=None, log=print, protected_locations=None,
           protected_texts=None):
    """Analyse original -> humanised content. Returns rows, repairs and summary."""
    rows = []
    repairs = {
        "paragraph_replace": {},
        "paragraph_insert": [],
        "sentence_insert": {},
        "sentence_replace": {},
    }
    cur_by_idx = {p.idx: p for p in _paragraphs(cur)}
    protected_locations = set(protected_locations or [])
    protected_texts = set(protected_texts or [])
    matches, unmatched = _align_paragraphs(base, cur, st)
    full_matches, _, _ = _align_paragraphs_detailed(base, cur, st)
    cur_paras = _paragraphs(cur)
    cur_headings = [p for p in cur_paras if p.kind == "heading"]
    used_headings = {full_matches[p.idx] for p in _paragraphs(base)
                     if p.kind == "heading" and p.idx in full_matches}

    for bp in _paragraphs(base):
        if bp.idx not in matches:
            # Headings are protected. A heading is preserved when it aligns to a current heading,
            # or when an equivalent heading exists (its section label may have shifted).
            if bp.kind == "heading":
                if bp.idx in full_matches:
                    rows.append(dict(section=bp.section, kind=bp.kind, original=bp.text,
                                     outcome="preserved", issue_type="none", confidence=0.95,
                                     evidence="heading matches original heading",
                                     reason="heading preserved"))
                    continue
                equivalent = next((hp for hp in cur_headings
                                   if hp.idx not in used_headings
                                   and _ratio(bp.text, hp.text) >= 0.85), None)
                if equivalent is not None:
                    used_headings.add(equivalent.idx)
                    rows.append(dict(section=bp.section, kind=bp.kind, original=bp.text,
                                     outcome="preserved", issue_type="none", confidence=0.90,
                                     evidence="equivalent heading present in humanised document",
                                     reason="heading preserved"))
                    continue
            if bp.kind not in RECOVERABLE_KINDS:
                rows.append(dict(section=bp.section, kind=bp.kind, original=bp.text, outcome="unresolved",
                                 issue_type="unsupported_paragraph_type",
                                 confidence=1.0, evidence="paragraph kind is not safely recoverable",
                                 reason="paragraph type is not safely recoverable"))
                continue
            # An insertion is reliable only when one adjacent original paragraph is aligned.
            # Headings that align are valid anchors too, so restored content stays in its section.
            anchor_map = dict(full_matches)
            anchor_map.update(matches)
            prev = next((p for p in reversed(_paragraphs(base))
                         if p.idx < bp.idx and p.idx in anchor_map), None)
            nxt = next((p for p in _paragraphs(base)
                        if p.idx > bp.idx and p.idx in anchor_map), None)
            anchor = (anchor_map[prev.idx] if prev else None, anchor_map[nxt.idx] if nxt else None)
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
            if ((cp.idx, ci) in protected_locations
                    or (cp.idx, cs[ci]) in protected_texts):
                rows.append(dict(section=bp.section, kind=bp.kind,
                                 original=bs[bi], current=cs[ci],
                                 outcome="preserved", issue_type="none",
                                 confidence=1.0,
                                 evidence="Claude-verified correction preserved",
                                 reason="verified semantic correction retained"))
                continue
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

        # Humanised sentences with no counterpart in the original are reported, not silently passed.
        represented = set(sent_matches.values())
        for ci, c in enumerate(cs):
            if ci in represented:
                continue
            if not c.strip():
                continue
            if ((cp.idx, ci) in protected_locations
                    or (cp.idx, c) in protected_texts):
                rows.append(dict(section=bp.section, kind=bp.kind,
                                 original="", current=c,
                                 outcome="preserved", issue_type="none",
                                 confidence=1.0,
                                 evidence="verified humanised sentence preserved",
                                 reason="humanised wording retained"))
                continue
            if any(_ratio(b, c) >= 0.70 or _is_contained_claim(c, b) for b in bs):
                continue
            rows.append(dict(section=bp.section, kind=bp.kind, original="", current=c,
                             outcome="unresolved", issue_type="extra_humanised_sentence",
                             confidence=0.90,
                             evidence="humanised sentence has no counterpart in the original",
                             reason="humanised sentence is not grounded in the original"))

    # Humanised paragraphs with no counterpart in the original are reported, not silently passed.
    used_cur = set(full_matches.values()) | used_headings
    base_paras_list = _paragraphs(base)
    base_texts = {_norm(p.text) for p in base_paras_list}
    for cp in cur_paras:
        if cp.idx in used_cur or cp.kind == "heading" or not cp.text.strip():
            continue
        if _norm(cp.text) in base_texts:
            continue
        if any(_ratio(cp.text, bp.text) >= 0.85 for bp in base_paras_list):
            continue
        rows.append(dict(section=cp.section, kind=cp.kind, original="", current=cp.text,
                         outcome="unresolved", issue_type="extra_humanised_sentence",
                         confidence=0.90,
                         evidence="humanised paragraph has no counterpart in the original",
                         reason="humanised paragraph is not grounded in the original"))

    counts = Counter(r["outcome"] for r in rows)
    summary = {k: counts.get(k, 0) for k in OUTCOMES}
    summary["items"] = len(rows)
    summary["issue_counts"] = dict(Counter(r.get("issue_type", "none") for r in rows
                                            if r.get("issue_type") != "none"))
    summary["paragraphs_inserted"] = len(repairs["paragraph_insert"])
    summary["paragraphs_replaced"] = len(repairs["paragraph_replace"])
    summary["sentences_inserted"] = sum(len(v) for v in repairs["sentence_insert"].values())
    summary["sentences_replaced"] = sum(len(v) for v in repairs["sentence_replace"].values())
    summary["extra_humanised_sentences"] = sum(
        1 for r in rows if r.get("issue_type") == "extra_humanised_sentence")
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


def _replace_sentence(text, position, replacement):
    spans = split_sentences(text)
    if position >= len(spans):
        return text
    start, end = spans[position]
    if replacement == "":
        prefix = text[:start].rstrip()
        suffix = text[end:].lstrip()
        if prefix and suffix:
            return prefix + " " + suffix
        return prefix or suffix
    return text[:start] + replacement + text[end:]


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
            cur_sents = split_sentences(text)
            if plan["position"] >= len(cur_sents):
                continue
            replacement = plan["original"]
            if replacement:
                current_sents = [
                    _norm(text[s:e]) for s, e in split_sentences(text)
                ]
                target = _norm(replacement)
                if target in current_sents:
                    target_position = current_sents.index(target)
                    if target_position != plan["position"]:
                        continue
            text = _replace_sentence(text, plan["position"], replacement)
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
    source_unresolved = unresolved
    recovered = [r for r in rows if r["outcome"] in ("restored", "corrected")]
    issue_counts = Counter(r.get("issue_type", "none") for r in rows
                           if r.get("issue_type") != "none")
    return {
        "status": "PASS" if not source_unresolved else "NEEDS_REVIEW",
        "items": len(rows),
        "unresolved": len(unresolved),
        "source_unresolved": len(source_unresolved),
        "recovered": len(recovered),
        "issue_counts": dict(issue_counts),
        "unresolved_rows": unresolved,
        "recovered_rows": recovered,
    }

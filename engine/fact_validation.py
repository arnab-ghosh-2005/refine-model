"""Deterministic factual-review checks used after semantic recovery."""
from __future__ import annotations

import re


_PERCENT_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*%")
_POINT_RE = re.compile(
    r"\b(\d+(?:\.\d+)?)\s+percentage\s+points?\b",
    re.I,
)
_FIGURE_TABLE_REF_RE = re.compile(
    r"\b(Table|Figure)\s+(\d+)\b",
    re.I,
)
_CITATION_PAREN_RE = re.compile(
    r"\(([^()]*(?:19|20)\d{2}[a-z]?[^()]*)\)",
)
_CITATION_NARR_RE = re.compile(
    r"\b([A-Z][A-Za-z'’-]+(?:\s+et al\.?)?)\s*\(((?:19|20)\d{2}[a-z]?)\)",
)
_REFERENCE_RE = re.compile(
    r"^\s*([A-Z][A-Za-z'’-]+)"
    r"(?:,\s*[^()]*)?\s*\.?\s*\(((?:19|20)\d{2}[a-z]?)\)",
)
_WEAK_EVIDENCE_RE = re.compile(
    r"\blimited evidence\b|\bdoes not establish\b|\buncertain\b|"
    r"\bnot enough evidence\b|\bmay\b|\bmight\b|\bsuggests?\b",
    re.I,
)
_UNSUPPORTED_STRENGTH_RE = re.compile(
    r"\bdefinitely\b|\bproves?\b|\bfor every\b|\balways\b|\bnever\b|"
    r"\bno effect\b|\bno evidence\b",
    re.I,
)
_UNSUPPORTED_GENERALIZATION_RE = re.compile(
    r"\bobviously\b|\bfor every\b|\bevery employee\b|\ball employees\b|"
    r"\balways\b|\bnever\b|\bregardless of the employee\b",
    re.I,
)


def percentage_point_contradiction(text):
    """Flag an explicit percentage-point calculation that disagrees with the percentages."""
    before = _PERCENT_RE.search(text)
    after = _PERCENT_RE.findall(text)
    point = _POINT_RE.search(text)
    if not before or not point or len(after) < 2:
        return None
    values = [float(v) for v in after]
    reported = float(point.group(1))
    calculated = abs(values[0] - values[1])
    if abs(calculated - reported) > 0.01:
        return {
            "type": "percentage_point_contradiction",
            "severity": "High",
            "evidence": "percentages %s -> %s, reported %s percentage points"
                        % (values[0], values[1], reported),
            "suggestion": "Verify the percentage-point calculation against the source.",
        }
    return None


def _xml_text(element):
    return "".join(
        node.text or "" for node in element.iter()
        if node.tag.endswith("}t")
    )


def figure_table_cross_reference_issues(doc):
    """Flag references to Figure/Table numbers that have no corresponding label."""
    labels = {"Table": set(), "Figure": set()}
    for p in doc.paras:
        text = p.text or ""
        if p.kind == "heading" or re.match(
                r"^\s*(Table|Figure)\s+\d+\b(?:\s*(?:[.:]|$)|\s*\n)",
                text,
                re.I,
        ):
            for kind, number in _FIGURE_TABLE_REF_RE.findall(text):
                labels[kind.title()].add(int(number))

    issues = []
    for p in doc.paras:
        if p.kind not in ("body", "short", "caption", "meta") or p.in_table:
            continue
        text = p.text or ""
        if re.match(
                r"^\s*(Table|Figure)\s+\d+\b(?:\s*(?:[.:]|$)|\s*\n)",
                text,
                re.I,
        ):
            continue
        for kind, number in _FIGURE_TABLE_REF_RE.findall(text):
            number = int(number)
            if number not in labels[kind.title()]:
                issues.append({
                    "type": "missing_figure_or_table_label",
                    "severity": "High",
                    "paragraph": p.idx,
                    "evidence": "%s %d is referenced but no matching label is present"
                                 % (kind.title(), number),
                    "suggestion": "Verify the cross-reference or restore the missing label.",
                })
    return issues


def _reference_author_years(doc):
    out = {}
    for p in doc.paras:
        if p.kind != "reference":
            continue
        match = _REFERENCE_RE.match(p.text or "")
        if not match:
            continue
        author = re.sub(r"\s+", " ", match.group(1)).strip().lower()
        out.setdefault(author, set()).add(match.group(2))
    return out


def _citation_author_years(text):
    rows = []
    for match in _CITATION_PAREN_RE.finditer(text):
        inner = match.group(1)
        for part in inner.split(";"):
            m = re.match(
                r"\s*([A-Z][A-Za-z'’-]+(?:\s+et al\.?)?)"
                r"\s*,\s*((?:19|20)\d{2}[a-z]?)",
                part,
            )
            if m:
                rows.append((m.group(1).lower(), m.group(2)))
    for match in _CITATION_NARR_RE.finditer(text):
        rows.append((match.group(1).lower(), match.group(2)))
    return rows


def citation_author_year_mismatch(doc):
    """Flag an in-text author/year pair that conflicts with the reference list.

    A citation repeated in the same paragraph is one issue, not one per occurrence.
    """
    references = _reference_author_years(doc)
    issues = []
    seen = set()
    for p in doc.paras:
        if p.kind not in ("body", "short", "caption") or p.in_table:
            continue
        for author, year in _citation_author_years(p.text or ""):
            key = (p.idx, author, year)
            if key in seen:
                continue
            matching = [
                years for ref_author, years in references.items()
                if author == ref_author or author.startswith(ref_author)
                or ref_author.startswith(author)
            ]
            if matching and year not in set().union(*matching):
                seen.add(key)
                issues.append({
                    "type": "citation_author_year_mismatch",
                    "severity": "High",
                    "paragraph": p.idx,
                    "evidence": "citation %s (%s) conflicts with reference-list year"
                                 % (author, year),
                    "suggestion": "Verify the citation author/year against the reference list.",
                })
    return issues


def unsupported_strengthening(original, candidate):
    """Flag a candidate that strengthens uncertain source language without evidence."""
    if not candidate:
        return None
    if _UNSUPPORTED_GENERALIZATION_RE.search(candidate):
        return {
            "type": "unsupported_strengthening",
            "severity": "High",
            "evidence": "candidate adds an unsupported generalization",
            "suggestion": "Qualify the claim or flag it for human review.",
        }
    if not original:
        return None
    if _WEAK_EVIDENCE_RE.search(original) and _UNSUPPORTED_STRENGTH_RE.search(candidate):
        return {
            "type": "unsupported_strengthening",
            "severity": "High",
            "evidence": "candidate strengthens uncertain source language",
            "suggestion": "Preserve the source's uncertainty or flag for human review.",
        }
    return None


def _table_numbers(doc):
    numbers = set()
    for table in doc.root.iter():
        if table.tag.endswith("}tbl"):
            text = _xml_text(table)
            numbers.update(
                re.findall(r"\b\d+(?:\.\d+)?\b", text)
            )
    return numbers


def numerical_contradictions(doc):
    """Flag prose numbers that contradict a referenced table's numeric values."""
    table_numbers = _table_numbers(doc)
    issues = []
    for p in doc.paras:
        if p.kind not in ("body", "short") or p.in_table:
            continue
        text = p.text or ""
        if not re.search(r"\bTable\s+\d+\b", text, re.I):
            continue
        for number in re.findall(r"\b\d+(?:\.\d+)?\b", text):
            if number not in table_numbers:
                issues.append({
                    "type": "table_prose_numeric_contradiction",
                    "severity": "High",
                    "paragraph": p.idx,
                    "evidence": "number %s is not present in the referenced table"
                                 % number,
                    "suggestion": "Verify the table/prose number or flag for human review.",
                })
    return issues


def validate_docs(final_doc, raw_doc=None, humanised_doc=None):
    """Return independent factual-review issues for the final saved document."""
    issues = []
    for p in final_doc.paras:
        if p.kind not in ("body", "short", "caption") or p.in_table:
            continue
        point = percentage_point_contradiction(p.text or "")
        if point:
            point["paragraph"] = p.idx
            issues.append(point)

    issues.extend(figure_table_cross_reference_issues(final_doc))
    issues.extend(citation_author_year_mismatch(final_doc))
    issues.extend(numerical_contradictions(final_doc))

    if raw_doc is not None:
        raw_sentences = [
            p.text for p in raw_doc.paras
            if p.kind in ("body", "short") and not p.in_table
        ]
        final_sentences = [
            p.text for p in final_doc.paras
            if p.kind in ("body", "short") and not p.in_table
        ]
        for raw in raw_sentences:
            for final in final_sentences:
                if len(raw.split()) < 5 or len(final.split()) < 5:
                    continue
                common = set(re.findall(r"[A-Za-z]{4,}", raw.lower()))
                final_words = set(re.findall(r"[A-Za-z]{4,}", final.lower()))
                overlap = len(common & final_words) / max(1, len(common))
                if overlap < 0.55:
                    continue
                strength = unsupported_strengthening(raw, final)
                if strength:
                    strength["paragraph"] = next(
                        (p.idx for p in final_doc.paras if p.text == final),
                        None,
                    )
                    issues.append(strength)
                    break

    return {
        "issues": issues,
        "summary": {
            "issues": len(issues),
            "unresolved": len(issues),
            "introduced": 0,
        },
    }

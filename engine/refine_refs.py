"""
refine_refs.py - reference verification against Crossref (real lookups only).

Nothing here invents a reference. For every bibliography entry it asks Crossref whether the work exists and
reports Verified / Probable / Not found. For entries that are not verified it lists REAL recent works found
on Crossref as replacement candidates - the author must confirm that a candidate really supports the claim.
"""
from __future__ import annotations

import datetime
import difflib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.crossref.org/works"
FIELDS = "DOI,title,author,issued,container-title,published-print,published-online,created"
DOI_RX = re.compile(r"10\.\d{4,9}/[^\s\"<>]+", re.I)
_fetcher = None


def set_fetcher(fn):
    """Test hook: replace the HTTP call with a function(url) -> dict."""
    global _fetcher
    _fetcher = fn


def _get(url, email):
    if _fetcher is not None:
        return _fetcher(url)
    ua = "AssignmentRefinement/1.0 (mailto:%s)" % (email or "anonymous@example.com")
    req = urllib.request.Request(url, headers={"User-Agent": ua})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode("utf-8"))


def norm(s):
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", (s or "").lower()).split())


def parse_ref(text):
    t = " ".join(text.split())
    doi = None
    m = DOI_RX.search(t)
    if m:
        doi = m.group(0).rstrip(".,;)")
    ym = re.search(r"\(((?:19|20)\d{2})[a-z]?\)", t) or re.search(r"\b((?:19|20)\d{2})[a-z]?\b", t)
    year = int(ym.group(1)) if ym else None
    title = None
    if ym:
        after = re.sub(r"^[\s.,)]+", "", t[ym.end():])
        mt = re.match(r"(.{12,}?)(?:\.\s|\?\s|\?\.|$)", after)
        title = (mt.group(1) if mt else after[:160]).strip(" .")
    sm = re.match(r"\s*([A-Za-z'’\-]+)", t)
    return dict(text=t, doi=doi, year=year, title=title or t[:160], surname=(sm.group(1).lower() if sm else ""))


def _title(it):
    ti = it.get("title") or [""]
    return ti[0] if ti else ""


def _year(it):
    for k in ("issued", "published-print", "published-online", "created"):
        dp = ((it.get(k) or {}).get("date-parts") or [[None]])
        if dp and dp[0] and dp[0][0]:
            return int(dp[0][0])
    return None


def _authors(it):
    return [a.get("family", "") for a in (it.get("author") or []) if a.get("family")]


def score_item(ref, it):
    ct = norm(_title(it))
    ts = difflib.SequenceMatcher(None, norm(ref["title"]), ct).ratio() if ct else 0.0
    toks = ct.split()
    if len(toks) >= 4:
        cov = sum(1 for w in toks if w in norm(ref["text"]).split()) / len(toks)
        ts = max(ts, cov * 0.98)
    iy = _year(it)
    year_ok = ref["year"] is None or (iy is not None and abs(iy - ref["year"]) <= 1)
    fam = [a.lower() for a in _authors(it)]
    author_ok = ref["surname"] in fam or any(a in norm(ref["text"]) for a in fam[:3] if len(a) > 2)
    return ts, year_ok, author_ok


def _query(url_params, email):
    return (_get("%s?%s" % (API, url_params), email).get("message") or {}).get("items") or []


def source_type(text):
    """Classify a bibliography entry from its own text (no lookup). Used so that absence from Crossref is read
    according to the kind of source: Crossref indexes journal articles well, but not most annual reports,
    accounting standards, government publications or web pages."""
    t = " ".join((text or "").split())
    low = t.lower()
    if re.search(r"\b(?:AASB|IFRS|IAS|ASC|AASB\s*\d+|IFRS\s*\d+|Accounting Standard)\b", t):
        return "accounting standard"
    if re.search(r"\b(?:annual report|annual financial report|sustainability report|investor presentation|"
                 r"half[- ]year report|interim report|prospectus|corporate report)\b", low):
        return "corporate report"
    if re.search(r"\b(?:department|ministry|bureau|commission|government|parliament|office of|statistics|"
                 r"australian bureau|gov\.au|gov\.uk)\b", low):
        return "government"
    if re.search(r"(?:https?://|www\.)(?!(?:dx\.)?doi\.org/)|\baccessed\b|\bretrieved\b", low) and not DOI_RX.search(t):
        return "website"
    if re.search(r"\b(?:journal|vol\.|volume|doi|proceedings|conference)\b", low) or re.search(r"\d+\s*\(\d+\)", t):
        return "journal"
    if re.search(r"\b(?:edition|ed\.|publisher|press|isbn)\b", low):
        return "book"
    return "other"


# Statuses for a source whose type Crossref is not expected to index. Absence here is not evidence against it.
_NOT_EXPECTED_ON_CROSSREF = {"accounting standard", "corporate report", "government", "website", "book"}


def check_references(ref_texts, email="", max_age=None, log=print):
    """Return (rows, note). rows[i] = dict(text,status,matched_title,doi,score,year,old,suggestions,source_type).
    max_age=None means no age requirement was supplied: the age flag is not set."""
    now = datetime.date.today().year
    min_year = (now - max_age) if max_age is not None else None
    rows, fails = [], 0
    for i, text in enumerate(ref_texts, 1):
        ref = parse_ref(text)
        stype = source_type(ref["text"])
        row = dict(n=i, text=ref["text"], status="Not found", matched_title="", doi="", score=0.0, year=ref["year"],
                   old=bool(ref["year"] and min_year is not None and ref["year"] < min_year), suggestions=[],
                   source_type=stype)
        try:
            best, best_s = None, (0.0, False, False)
            if ref["doi"]:
                try:
                    it = (_get("%s/%s" % (API, urllib.parse.quote(ref["doi"], safe="")), email).get("message") or {})
                    if it:
                        s = score_item(ref, it)
                        best, best_s = it, s
                        row["status"] = "Verified (DOI)" if s[0] >= 0.6 else "DOI exists but title differs"
                except urllib.error.HTTPError as he:
                    if he.code == 404:
                        row["status"] = "DOI not found"
                    else:  # server or rate-limit trouble: the lookup did not happen
                        raise
            if row["status"] in ("Not found", "DOI not found"):
                items = _query("query.bibliographic=%s&rows=5&select=%s" % (urllib.parse.quote(ref["text"][:300]), FIELDS), email)
                for it in items:
                    s = score_item(ref, it)
                    if s[0] > best_s[0] or best is None:
                        best, best_s = it, s
                ts, yok, aok = best_s
                if best is not None and ts >= 0.88 and yok and (aok or ts >= 0.97):
                    row["status"] = "Verified (Crossref)"
                elif best is not None and ts >= 0.75 and yok:
                    row["status"] = "Probable - check manually"
            if best is not None and row["status"] != "Not found" and row["status"] != "DOI not found":
                row.update(matched_title=_title(best), doi=(best.get("DOI") or "").lower(), score=round(best_s[0], 2))
            # A source type Crossref is not expected to index: absence is "not indexed", not "not found".
            if row["status"] in ("Not found", "DOI not found") and stype in _NOT_EXPECTED_ON_CROSSREF:
                row["status"] = "Not indexed on Crossref (%s): verify manually" % stype
            elif row["status"] == "Not found" and stype == "journal":
                row["status"] = "Not found on Crossref: verify manually"
            elif row["status"] == "DOI not found" and stype == "journal":
                row["status"] = "DOI not found: verify manually"
            # Title-only replacement suggestions are not offered: a title search returns unrelated works
            # (for example gas-market or programming guides for an annual report). The author must find a source.
            row["suggestions"] = []
            fails = 0
        except Exception as e:  # network or HTTP trouble: a lookup that did not happen, not evidence of anything
            row["status"] = "Lookup unavailable (%s)" % str(e)[:50]
            fails += 1
            if fails >= 3 and i <= 3:
                return rows + [row], "Crossref could not be reached (%s). Reference check skipped." % str(e)[:80]
        rows.append(row)
        if i % 10 == 0:
            log("  references checked: %d / %d" % (i, len(ref_texts)))
        if _fetcher is None:
            time.sleep(0.08)
    return rows, ""
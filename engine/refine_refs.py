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


def _candidates(ref, cfg_email, min_year, exclude_doi):
    q = urllib.parse.quote(ref["title"][:200])
    items = _query("query.bibliographic=%s&rows=8&filter=from-pub-date:%d&select=%s" % (q, min_year, FIELDS), cfg_email)
    out = []
    for it in items:
        d = (it.get("DOI") or "").lower()
        if not d or d == (exclude_doi or "").lower() or not _title(it):
            continue
        out.append(dict(title=_title(it), authors=", ".join(_authors(it)[:3]), year=_year(it), doi=d))
        if len(out) == 3:
            break
    return out


def check_references(ref_texts, email="", max_age=10, log=print, suggest=True):
    """Return (rows, note). rows[i] = dict(text,status,matched_title,doi,score,year,old,suggestions)."""
    now = datetime.date.today().year
    min_year = now - max_age
    rows, fails = [], 0
    for i, text in enumerate(ref_texts, 1):
        ref = parse_ref(text)
        row = dict(n=i, text=ref["text"], status="Not found", matched_title="", doi="", score=0.0, year=ref["year"],
                   old=bool(ref["year"] and ref["year"] < min_year), suggestions=[])
        try:
            best, best_s = None, (0.0, False, False)
            if ref["doi"]:
                try:
                    it = (_get("%s/%s" % (API, urllib.parse.quote(ref["doi"], safe="")), email).get("message") or {})
                    if it:
                        s = score_item(ref, it)
                        best, best_s = it, s
                        row["status"] = "Verified (DOI)" if s[0] >= 0.6 else "DOI exists but title differs"
                except Exception:
                    row["status"] = "DOI not found"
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
            verified = row["status"].startswith("Verified")
            if suggest and not verified:
                row["suggestions"] = _candidates(ref, email, min_year, row["doi"])
            fails = 0
        except Exception as e:  # network trouble
            row["status"] = "Lookup failed (%s)" % str(e)[:50]
            fails += 1
            if fails >= 3 and i <= 3:
                return rows + [row], "Crossref could not be reached (%s). Reference check skipped." % str(e)[:80]
        rows.append(row)
        if i % 10 == 0:
            log("  references checked: %d / %d" % (i, len(ref_texts)))
        if _fetcher is None:
            time.sleep(0.08)
    return rows, ""
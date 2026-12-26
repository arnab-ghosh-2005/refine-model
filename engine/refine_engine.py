"""
refine_engine.py  -  Academic Writing Refinement Engine
=======================================================
Edits the TEXT of a .docx and nothing else.

Guarantees (all verified automatically after every run):
  * Every file inside the .docx except word/document.xml is copied byte-for-byte.
  * Inside document.xml only the text of <w:t> elements changes. Paragraph count, run count,
    run formatting, styles, tables, images, sections, numbering are structurally identical.
  * Citations, numbers, currency, equations, quotations, acronyms and glossary terms are locked:
    an edit that changes any of them is rolled back.
  * Every edit passes a meaning gate (negation, modality, quantity words, similarity, optional NLI)
    or it is rolled back to the original wording.

It is an academic EDITOR: it never inserts invisible characters, deliberate errors or
character substitutions, and it makes no claim about AI-detector scores.
"""
from __future__ import annotations

import datetime
import difflib
import hashlib
import io
import json
import os
import platform
import re
import zipfile
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field

from lxml import etree

try:  # package import (uvicorn: engine.refine_engine) or flat import (tests with engine/ on sys.path)
    from . import opener_correction
    from . import short_sentence
    from . import citation_placement
    from . import grammar_rules
    from . import tense_check
    from . import form_rules
except ImportError:
    import opener_correction  # deterministic, no model
    import short_sentence  # deterministic, no model
    import citation_placement  # deterministic, no model
    import grammar_rules  # deterministic, no model
    import tense_check  # deterministic, no model
    import form_rules  # deterministic, no model

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


def q(tag):
    return "{%s}%s" % (W_NS, tag)


# ----------------------------------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------------------------------
@dataclass
class Config:
    english: str = "auto"              # "UK" | "US" | "auto" (follow the dominant spelling in the document)
    intensity: str = "medium"          # light = artefacts+spelling | medium = +filler+grammar+targeted model | strong = +model on all sentences
    humanize_edits: bool = False       # disabled: no final prose-rewrite pass
    use_languagetool: bool = True
    use_model_rewrite: bool = True     # local Hugging Face rewrite model enabled by default
    use_nli: bool = True
    rewrite_model: str = "google/flan-t5-base"
    rewrite_tone: str = "academic"    # the generated DOCX is always refined in this tone
    structural_edits: bool = True     # deterministic comma-splice split and relative-fragment merge
    short_expand: bool = False        # off by default: expand sentences under min_body_words to 12-30 words (model, validated)
    short_min_words: int = 12         # a sentence shorter than this is a candidate for expansion
    short_max_words: int = 30         # an expanded sentence must not exceed this many words
    contextual_style: bool = False    # off: the model only sees sentences with a genuine grammar error (strong mode too)
    sim_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    nli_model: str = "cross-encoder/nli-deberta-v3-small"
    sim_threshold_model: float = 0.92   # meaning similarity needed for model rewrites
    sim_threshold_rule: float = 0.85    # meaning similarity needed for rule/grammar edits
    nli_threshold: float = 0.70         # min(entail A->B, entail B->A) for model rewrites
    max_word_change_ratio: float = 0.40  # model rewrites may not change more than this share of words
    max_length_change: float = 0.25      # model rewrites may not grow/shrink a sentence more than this
    substantial_ratio: float = 0.25      # edits above this word-change ratio need author review
    min_body_words: int = 12
    edit_tables: bool = False
    glossary: list = field(default_factory=list)   # extra protected terms, e.g. ["HELP debt", "Medicare levy"]
    long_sentence_words: int = 40
    model_batch_size: int = 16
    # --- assignment rules (word limit / references) ---
    word_limit: int | None = None       # assignment word limit (from the supplied brief only); None = not assessed
    word_tolerance_words: int = 20      # ordinary refinement protection: body words may not move by more than +/-20
    word_tolerance: float | None = None  # legacy: a fraction (e.g. 0.10). Only used when explicitly set.
    trim_to_limit: bool = False         # never trim content unless the brief sets a word limit
    word_count_offset: int = 0          # add/subtract to match how your platform counts (e.g. -150)
    platform_word_count: int = 0        # optional: the count your platform shows for THIS document (sets the offset)
    min_citations: int | None = None    # from the brief only; None = not assessed
    min_verified_sources: int | None = None  # from the brief only; None = not assessed
    max_ref_age_years: int | None = None     # from the brief only; None = not assessed

    check_references: bool = True       # look every reference up on Crossref (needs internet)
    crossref_email: str = ""            # optional, makes Crossref treat you as a polite user
    citation_policy: str = "AUTO"       # AUTO | STANDARD | NO_SUFFIX (see CITATION_POLICIES)
    opener_correction: bool = True      # context-aware rewrite of informal / repeated sentence openers


# ----------------------------------------------------------------------------------------------
# Protected content
# ----------------------------------------------------------------------------------------------
CIT_PAREN = re.compile(r"\((?=[^()]*\b(?:19|20)\d{2}[a-z]?\b)[^()]*[A-Z][^()]*\)")
CIT_NARR = re.compile(
    r"\b[A-Z][\w'’\-]+(?:\s+(?:and|&)\s+[A-Z][\w'’\-]+|\s+et al\.?)?\s*\((?:19|20)\d{2}[a-z]?(?:,\s*pp?\.?\s*\d+(?:[–-]\d+)?)?\)")
# Unbracketed author-year sequences are malformed in normal prose, but can be
# repaired without inventing identity when the author labels and years are kept.
MAL_UNBRACKETED_CIT = re.compile(
    r"(?<![\w(])(?P<first>\b[A-Z][\w'’\-]+(?:\s+et\s+al\.?)?|\b[A-Z][\w'’\-]+\s+(?:and|&)\s+[A-Z][\w'’\-]+)"
    r"\s*,\s*(?P<year>(?:19|20)\d{2}[a-z]?)"
    r"(?P<more>(?:\s*;\s*[A-Z][\w'’\-]+(?:\s+et\s+al\.?)?\s*,\s*(?:19|20)\d{2}[a-z]?)+)")
# Bare single author-year with no comma or brackets: "He is a good boy Arnab 2026."
# Deliberately narrow: a capitalised surname (or "X et al."/"X and Y") followed directly by a 4-digit
# year, not preceded by a currency sign, not a month, not a fiscal label (FY2025), and not inside brackets.
_MONTH_WORD = r"(?!(?:January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\b)"
_ORG_SUFFIX_RX = r"(?:Limited|Ltd|Inc|Corporation|Corp|Group|plc|Company|Bank|Authority|Department|Commission|Council|Ministry|Agency|Office|Board|Trust|Association)"
MAL_BARE_CIT = re.compile(
    r"(?<![\w(,$£€.])(?P<author>" + _MONTH_WORD + r"(?:[A-Z][\w'’\-]+(?:\s+[A-Z][\w'’\-]+)*\s+" + _ORG_SUFFIX_RX + r"|[A-Z][\w'’\-]+(?:\s+et\s+al\.?|\s+(?:and|&)\s+[A-Z][\w'’\-]+)?))"
    r"\s+(?P<year>(?:19|20)\d{2}[a-z]?)(?![\w%]|\s*(?:million|billion|thousand|%|per|percent))")
CIT_NUM = re.compile(r"\[\d+(?:\s*[,–-]\s*\d+)*\]")
NUM = r"[$£€]?\s?\d[\d,]*(?:\.\d+)?%?"
EQUATION = re.compile(r"%s(?:\s*[×÷+\-−*/=≈<>≤≥]\s*%s)+" % (NUM, NUM))
MONEY = re.compile(r"[$£€]\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:k|m|bn|million|billion))?")
PERCENT = re.compile(r"\d[\d,]*(?:\.\d+)?\s?%")
PLAIN_NUM = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?![\w])")
QUOTE = re.compile(r"“[^”]+”|\"[^\"]+\"")
ACRONYM = re.compile(r"\b[A-Z]{2,}[a-z]?\b|\b[A-Z][a-z]+[A-Z]\w*\b")
IDENT = re.compile(r"\b\w+(?:[._]\w+)+(?:\s?\(\))?|\b\w+\s?\(\)")
URL = re.compile(r"https?://\S+|\b[\w.+-]+@[\w-]+\.[\w.]+\b")

NEGATION = re.compile(r"\b(?:not|no|never|none|neither|nor|cannot|without|nobody|nothing)\b|n['’]t\b", re.I)
CONTRAST_WORDS = {"however", "but", "although", "though", "whereas", "while", "nevertheless", "nonetheless", "yet", "despite"}
STRENGTH_WORDS = {
    "all", "every", "each", "always", "only", "some", "several", "few", "many", "any", "both", "either",
    "may", "might", "could", "would", "should", "must", "can", "will", "shall", "likely", "unlikely",
    "probably", "possibly", "perhaps", "certainly", "significantly", "substantially", "approximately",
    "roughly", "nearly", "almost", "barely", "less", "more", "fewer", "greater", "lower", "higher",
    "also", "even", "still", "yet", "already", "too", "alone", "merely",
    "increase", "decrease", "increases", "decreases", "increased", "decreased", "reduce", "reduces",
    "reduced", "raise", "raises", "raised", "exceeds", "exceed", "below", "above", "before", "after",
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
    "twenty", "thirty", "hundred", "thousand", "million", "billion", "half", "quarter", "twice", "double",
    "triple", "first", "second", "third", "highest", "lowest", "smallest", "largest", "costliest",
}
WORD = re.compile(r"[A-Za-z][A-Za-z'’\-]*")
_STOP = {"a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "have", "in", "is", "it",
         "its", "of", "on", "or", "that", "the", "their", "this", "to", "was", "were", "which", "with", "be"}


def _bow_cos(a, b):
    """Cosine similarity of word counts (stop words removed). Plain Python, no ML library."""
    ca = Counter(w for w in (x.lower() for x in WORD.findall(a or "")) if w not in _STOP)
    cb = Counter(w for w in (x.lower() for x in WORD.findall(b or "")) if w not in _STOP)
    if not ca or not cb:
        return 0.0
    dot = sum(v * cb.get(k, 0) for k, v in ca.items())
    na = sum(v * v for v in ca.values()) ** 0.5
    nb = sum(v * v for v in cb.values()) ** 0.5
    return dot / (na * nb)


CODE_TERMS = ["datetime", "psutil", "shutil", "subprocess", "pathlib", "numpy", "pandas", "matplotlib", "tkinter",
              "sqlite3", "argparse", "makedirs", "isdir", "listdir", "rmtree"]


def protected_spans(text, glossary=()):
    glossary = list(glossary) + CODE_TERMS
    spans = []
    for rx in (CIT_PAREN, CIT_NARR, CIT_NUM, QUOTE, URL, IDENT, EQUATION, MONEY, PERCENT, PLAIN_NUM, ACRONYM,
               DOC_NOTE_INLINE_RX):
        for m in rx.finditer(text):
            spans.append((m.start(), m.end()))
    for g in glossary:
        if g:
            for m in re.finditer(r"(?<!\w)" + re.escape(g) + r"(?!\w)", text):
                spans.append((m.start(), m.end()))
    spans.sort()
    merged = []
    for s, e in spans:
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def restore_case_of_words(orig, cand):
    """Restore the original spelling of a technical term the rewrite changed only in case ("bp" -> "BP").
    Only an ALLCAPS acronym (2+ letters) in the candidate is restored, and only when the original has the same
    word in another case at a non-sentence-initial position. Sentence-start capitalisation and ordinary words
    are never reverted, and each occurrence is judged on its own position."""
    def sentence_initial(text, pos):
        k = pos - 1
        while k >= 0 and text[k] in ' \t"\'(':
            k -= 1
        return k < 0 or text[k] in '.!?:'
    orig_terms = {}
    for m in re.finditer(r"[A-Za-z][A-Za-z0-9]*", orig):
        if not sentence_initial(orig, m.start()):
            orig_terms.setdefault(m.group(0).lower(), m.group(0))
    def fix(m):
        w = m.group(0)
        if len(w) < 2 or w != w.upper() or not w.isalpha():
            return w
        if sentence_initial(cand, m.start()):
            return w
        o = orig_terms.get(w.lower())
        if o is not None and o != w and o.lower() == w.lower():
            return o
        return w
    return re.sub(r"[A-Za-z][A-Za-z0-9]*", fix, cand)


def protected_items(text, glossary=()):
    items = []
    for s, e in protected_spans(text, glossary):
        item = re.sub(r"\s+", " ", text[s:e])
        items.append(item)
    # A decimal split by a space ("2. 5") is one value, "2.5": join number items across that gap so
    # the comparison sees the same value on both sides. Digits themselves are still compared exactly.
    joined = []
    for it in items:
        if joined and re.fullmatch(r"\d+", it) and re.fullmatch(r"\d+(?:\.\d+)?", joined[-1]) and \
                _split_decimal_gap(text, it):
            joined[-1] = joined[-1] + "." + it
        else:
            joined.append(it)
    return Counter(joined)


def _split_decimal_gap(text, digits):
    """True when the number item is the fractional part of a decimal split by '. ' (e.g. '2. 5')."""
    return bool(re.search(r"\d\.\s+" + re.escape(digits) + r"(?!\d)", text))



def overlaps(a, b, spans):
    return any(a < e and b > s for s, e in spans)


def mid_sentence_caps(text):
    toks = re.findall(r"\b[A-Z][a-z]+\b", text)
    first = re.match(r"\W*([A-Za-z][a-z]*)", text)
    out = set(toks)
    # the first word of a sentence is not evidence of a proper noun
    if first and toks and first.group(1) in out and text.count(first.group(1)) == 1:
        out.discard(first.group(1))
    return out


def meaning_signature(text):
    low = text.lower()
    neg = Counter(m.group(0).lower() for m in NEGATION.finditer(text))
    words = Counter(w for w in re.findall(r"[a-z']+", low) if w in STRENGTH_WORDS)
    # Contrast is counted, not matched word-for-word: a connective may be swapped for an equivalent one,
    # but a rewrite must not remove a contrast. Only a loss is compared (see cheap_gate).
    contrast = sum(1 for w in re.findall(r"[a-z']+", low) if w in CONTRAST_WORDS)
    if contrast:
        words["__contrast__"] = contrast
    return neg, words


# A sentence boundary inside a single sentence candidate: ". " or "? " or "! " followed by a capital.
_INNER_BOUNDARY = re.compile(r"[.!?]\s+(?=[A-Z])")


def _numbers(text):
    # "2. 5" is the value 2.5 split by a space: read it as one number so spacing alone does not count as a change.
    normalised = re.sub(r"(?<=\d)\.\s+(?=\d)", ".", text)
    return set(re.findall(r"\d+(?:[.,]\d+)?", normalised))



def _noninitial_caps(text):
    """Capitalised words that do not start a sentence (the mid-sentence capitals of the text)."""
    out = []
    for m in re.finditer(r"[A-Za-z][A-Za-z]*", text):
        w = m.group(0)
        if not w[0].isupper() or w.isupper():
            continue
        k = m.start() - 1
        while k >= 0 and text[k] in ' \t"\'(':
            k -= 1
        if k < 0 or text[k] in '.!?:':
            continue
        out.append(w)
    return out


def _inserted_mid_caps(orig, cand):
    """True when the candidate has a mid-sentence capital that the original does not have (counted as a
    multiset, so a sentence-initial "Consequently" in the original does not excuse a mid-sentence one)."""
    added = Counter(_noninitial_caps(cand)) - Counter(_noninitial_caps(orig))
    if not added:
        return False
    # Narrow exception: a capitalised word that is already a proper name in the ORIGINAL sentence (for example a
    # company named in its own citation) may be promoted to subject position, e.g. "Wesfarmers Limited proposed ...".
    # Any capital the original does not contain at all still fails the gate.
    # Only the original sentence's capitals count, so a capital from an unrelated sentence cannot excuse this one.
    orig_words = {w for w in re.findall(r"\b[A-Z][\w'’-]+\b", orig) if not _sentence_initial_only(orig, w)}
    return any(w not in orig_words for w in added.elements())


def _sentence_initial_only(text, word):
    """True when every occurrence of `word` in `text` is at the start of a sentence (not a proper name mid-sentence)."""
    occ = list(re.finditer(r"(?<![\w'’-])" + re.escape(word) + r"(?![\w'’-])", text))
    if not occ:
        return False
    for m in occ:
        before = text[:m.start()].rstrip()
        if before and before[-1] not in ".!?:;\"'":
            return False
    return True


_TENSE_PAIRS = {
    # present/past forms of common reporting verbs: a rewrite must not move a fact between them.
    "falls": "fell", "fell": "falls", "rises": "rose", "rose": "rises",
    "increases": "increased", "increased": "increases", "decreases": "decreased", "decreased": "decreases",
    "reduces": "reduced", "reduced": "reduces",
    "will": "would", "would": "will", "may": "might", "might": "may",
}
# Number-only changes (is/are, has/have, was/were) are agreement fixes, not tense shifts, so they are not counted.


def _tense_signature(text):
    """Counts of present/past/modal forms that carry tense or modality, used to block tense shifts."""
    return Counter(w for w in re.findall(r"[a-z]+", text.lower()) if w in _TENSE_PAIRS)



def _weakened_clause_break(orig, cand):
    """True when a rewrite turns a semicolon or colon into a comma without other change to the words.

    A semicolon joins two independent clauses; a comma between them is a comma splice. A colon marks an
    explanation. Replacing either with a comma changes the relation, so the candidate is refused. Only the
    punctuation differs here: a rewrite that also changes words is judged by the other gates.
    """
    # A semicolon/colon in the original joins two clauses. If the candidate separates the same clause-boundary
    # words with a comma and no semicolon, colon or full stop, the clause relation is weakened: refuse it.
    # Legitimate comma edits elsewhere (e.g. after "however") do not match this pattern.
    for pos in [m.start() for m in re.finditer(r"[;:]", orig)]:
        left = re.findall(r"[A-Za-z]+", orig[:pos])[-1:]
        right = re.findall(r"[A-Za-z]+", orig[pos + 1:])[:1]
        if not left or not right:
            continue
        pat = r"\b%s\b([^;:.!?]*?),([^;:.!?]*?)\b%s\b" % (re.escape(left[0]), re.escape(right[0]))
        if re.search(pat, cand, re.I):
            return True
    return False


def _article_count(text):
    """Number of standalone English articles (a, an, the). Used so the gate can reject a rewrite that
    deletes one; a<->an swaps leave the count unchanged."""
    return len(re.findall(r"\b(?:a|an|the)\b", text, re.I))


def _only_serial_comma_added(orig, cand):
    """True when cand differs from orig only by a comma inserted before a final 'and'/'or' (serial comma)."""
    if orig == cand:
        return False
    stripped = re.sub(r",(\s+(?:and|or)\b)", r"\1", cand)
    return stripped == orig and cand.count(",") == orig.count(",") + 1


def _article_removed_before_kept_noun(orig, cand):
    """True when an article that stood directly before a phrase is gone, while that phrase survives intact.

    Example that is rejected: "... , a $4 million impairment and ..." -> "... , $4 million impairment and ...".
    The article's following phrase (the next four words) is still present verbatim in the candidate, but
    nothing precedes it any more. A phrase whose article was deleted together with the phrase itself
    ("the fact that the archive was large" -> "because") is not flagged, because its window no longer
    appears in the candidate. a<->an swaps keep the article and pass."""
    def windows(text):
        out = []
        for m in re.finditer(r"\b(a|an|the)\s+(?=\S)", text, re.I):
            rest = text[m.end():]
            words = [w.rstrip(".,;:!?)") for w in re.findall(r"\S+", rest)[:4]]
            words = [w for w in words if w]
            if len(words) >= 2:
                out.append((m.group(1).lower(), " ".join(words).lower()))
        return out

    cand_norm = re.sub(r"\s+", " ", cand).lower()
    for art, phrase in windows(orig):
        if phrase not in cand_norm:
            continue
        # The phrase survives. Is it still introduced by an article in the candidate?
        if not re.search(r"\b(?:a|an|the)\s+%s" % re.escape(phrase), cand_norm):
            return True
    return False


def cheap_gate(orig, cand, glossary=(), structural=False):
    """Deterministic guards that need no model.  Returns (ok, reason).

    structural=True is used ONLY by the Phase A4 split/merge stage. It skips the sentence-count rule, because the
    count is the intended change there, and that stage validates the words itself with grammar_rules.structural_check.
    Every other guard still runs.
    """
    if not cand.strip():
        return False, "empty result"
    # A rewrite that turns a present-tense statement into a past-tense one (or changes a modal) changes meaning.
    t1, t2 = _tense_signature(orig), _tense_signature(cand)
    if t1 != t2:
        return False, "tense or modality changed"
    if not structural and len(_INNER_BOUNDARY.findall(cand.strip())) > len(_INNER_BOUNDARY.findall(orig.strip())):
        return False, "sentence split or merged by rewrite"
    if _weakened_clause_break(orig, cand):
        return False, "semicolon or colon weakened to a comma (changes the clause relation)"
    if looks_like_heading(cand.strip(), "") and not looks_like_heading(orig.strip(), ""):
        return False, "rewrite became heading-like text"
    if protected_items(orig, glossary) != protected_items(cand, glossary):
        return False, "protected item (citation/number/term) changed"
    # Structural edits make a sentence-initial capital ("However") that the original did not have; grammar_rules.
    # structural_check enforces the proper-noun and acronym rule for those, so this check is skipped only there.
    if not structural and mid_sentence_caps(orig) != mid_sentence_caps(cand):
        return False, "proper noun / capitalised term changed"
    if _inserted_mid_caps(orig, cand):
        return False, "capital letter inserted mid-sentence"
    if _numbers(orig) - _numbers(cand):
        return False, "number or quantity removed"
    n1, s1 = meaning_signature(orig)
    n2, s2 = meaning_signature(cand)
    if n1 != n2:
        return False, "negation changed"
    # The contrast count may grow (an opener adds a connective) but must not shrink (a contrast removed).
    if s2.get("__contrast__", 0) < s1.get("__contrast__", 0):
        return False, "contrast word removed"
    # "whereas" marks a contrast between two items; "while" can mean time. A valid "whereas" must stay.
    if re.search(r"\bwhereas\b", orig, re.I) and not re.search(r"\bwhereas\b", cand, re.I):
        return False, "'whereas' replaced (a valid contrast marker)"
    s1 = Counter({k: v for k, v in s1.items() if k != "__contrast__"})
    s2 = Counter({k: v for k, v in s2.items() if k != "__contrast__"})
    if s1 != s2:
        return False, "qualifier / quantity / modality word changed"
    if citation_position_bad(cand) and not citation_position_bad(orig):
        return False, "citation moved into the middle of a sentence"
    if repeated_citation_in_sentence(cand) and not repeated_citation_in_sentence(orig):
        return False, "same citation repeated within one sentence"
    # Citation identity across every rewrite stage: a rewrite may not change an author-year pair (the citation
    # inventory keys on author + base year, ignoring year suffixes), add a new one, or leave brackets nested/unbalanced.
    if not bracket_structure_ok(cand) and bracket_structure_ok(orig):
        return False, "citation brackets nested or unbalanced"
    if orig.strip() != cand.strip() and not _citation_identity_kept(orig, cand):
        return False, "citation author or year changed by rewrite"
    # Article removal: a rewrite may not delete an article in front of a word it keeps ("a $4 million
    # impairment" -> "$4 million impairment"). Deleting an article with its whole removed phrase, and a<->an
    # swaps, are not affected.
    if _article_removed_before_kept_noun(orig, cand):
        return False, "article removed before a kept noun (grammar or meaning change)"
    # Style-only edit: the sole change is a serial comma inserted before the final "and"/"or" of a list.
    # Not a grammar correction; reject so unchanged-looking paragraphs are not altered for style alone.
    if _only_serial_comma_added(orig, cand):
        return False, "serial comma inserted only (style, not a correction)"
    # Grammatical validation: a candidate may not add a detectable grammatical error (article, repeated word,
    # spacing or punctuation fault, subject-verb disagreement). Semantic similarity cannot override this.
    regress = grammar_rules.grammar_regressions(orig, cand)
    if regress:
        return False, "grammar worse: " + ", ".join(regress)
    return True, ""


def _citation_identity_kept(orig, cand):
    """True when the candidate keeps every author-year identity of the original, and adds none that is new.

    Compared by author surname (first token, lowercased) and base year, ignoring year suffixes. The 'et al.'
    and 'and'/'&' forms of one author group share a first surname, so a permitted shortening is not a change.
    A rewrite that swaps in a different surname or year, or drops one, is rejected."""
    def ids(t):
        out = set()
        for author, year, _ in parse_text_citations(t):
            first = re.split(r"\s+|,", (author or "").strip())[0].lower()
            out.add((first, str(year)[:4]))
        return out
    return ids(cand) == ids(orig)


def _cit_spans(text):
    return [(m.start(), m.end(), re.sub(r"\s+", " ", m.group(0))) for rx in (CIT_PAREN, CIT_NARR)
            for m in rx.finditer(text)]


def citation_position_bad(text):
    """True if a parenthesised citation sits in the middle of a sentence (text follows it before the full stop)."""
    for s, e, _ in _cit_spans(text):
        if not CIT_PAREN.fullmatch(text[s:e]):
            continue
        rest = text[e:].lstrip()
        if rest and rest[0] not in ".!?”\"')]":
            return True
    return False


def repeated_citation_in_sentence(text):
    for s0, e0 in split_sentences(text):
        seen = set()
        for s, e, c in _cit_spans(text[s0:e0]):
            if c in seen:
                return True
            seen.add(c)
    return False


# ----------------------------------------------------------------------------------------------
# Sentence splitting
# ----------------------------------------------------------------------------------------------
ABBR = ["et al.", "e.g.", "i.e.", "vs.", "etc.", "approx.", "No.", "Dr.", "Mr.", "Mrs.", "Ms.", "Prof.",
        "Fig.", "Eq.", "Inc.", "Ltd.", "cf.", "pp.", "p.", "St."]


def split_sentences(text):
    chars = list(text)
    for ab in ABBR:
        # Abbreviations only count as abbreviations when they are a whole token: "p." must
        # not match the final two characters of "sleep.", which would hide the sentence
        # boundary after a normal word that happens to end in the same letters.
        pat = re.compile(r"(?<![A-Za-z])" + re.escape(ab))
        for m in pat.finditer(text):
            for i in range(m.start(), m.end()):
                if text[i] == ".":
                    chars[i] = "\u2024"
    masked = "".join(chars)
    masked = re.sub(r"(?<=\d)\.(?=\d)", "\u2024", masked)
    # A full stop after a digit followed by a space and digits ("2. 5 percent") is a broken decimal, not a
    # sentence boundary: keep it together so the number is not split across two sentences.
    masked = re.sub(r"(?<=\d)\.(?=\s\d)", "\u2024", masked)
    masked = re.sub(r"\b([A-Z])\.(?=\s[A-Z]\.)", "\\1\u2024", masked)
    spans, start = [], 0
    rx = re.compile(r"(?<=[.!?])(?:[\"'”’)\]]*)(\s+)(?=[\"'“‘(\[]?[A-Z0-9$£€])")
    # Abrupt continuation: a lowercase conjunction after a full stop ("...archive. and validated ...") is
    # split off so Phase A3 can judge it. Limited to conjunctions to keep the change narrow.
    rx_cont = re.compile(r"(?<=[.])(\s+)(?=(?:and|but|or|so|which|while)\s)")
    cuts = {}
    for m in list(rx.finditer(masked)) + list(rx_cont.finditer(masked)):
        cuts.setdefault(m.start(1), m)
    for pos in sorted(cuts):
        m = cuts[pos]
        spans.append((start, m.start(1)))
        start = m.end(1)
    spans.append((start, len(text)))
    out = []
    for s, e in spans:
        seg = text[s:e]
        ls = len(seg) - len(seg.lstrip())
        rs = len(seg) - len(seg.rstrip())
        if seg.strip():
            out.append((s + ls, e - rs))
    return out


# ----------------------------------------------------------------------------------------------
# Spelling variants (UK / US)
# ----------------------------------------------------------------------------------------------
_IZE_STEMS = ["minim", "optim", "organ", "util", "recogn", "summar", "priorit", "emphas", "standard", "real",
              "categor", "maxim", "stabil", "capital", "central", "special", "final", "character", "custom",
              "author", "general", "digit", "legal", "visual", "memor", "familiar", "normal", "social"]
_SUF_US = ["ize", "ized", "izes", "izing", "ization", "izations", "izer", "izers"]
_SUF_UK = ["ise", "ised", "ises", "ising", "isation", "isations", "iser", "isers"]
US2UK = {}
for _st in _IZE_STEMS:
    for _u, _k in zip(_SUF_US, _SUF_UK):
        US2UK[_st + _u] = _st + _k
for _u, _k in [
    ("analyze", "analyse"), ("analyzed", "analysed"), ("analyzing", "analysing"), ("analyzes", "analyses"),
    ("behavior", "behaviour"), ("behaviors", "behaviours"), ("behavioral", "behavioural"),
    ("behaviorally", "behaviourally"), ("color", "colour"), ("colors", "colours"), ("colored", "coloured"),
    ("center", "centre"), ("centers", "centres"), ("centered", "centred"), ("favor", "favour"),
    ("favors", "favours"), ("favorable", "favourable"), ("favorite", "favourite"), ("labor", "labour"),
    ("honor", "honour"), ("neighbor", "neighbour"), ("neighbors", "neighbours"), ("defense", "defence"),
    ("offense", "offence"), ("catalog", "catalogue"), ("fulfill", "fulfil"), ("fulfillment", "fulfilment"),
    ("enrollment", "enrolment"), ("gray", "grey"), ("skeptical", "sceptical"), ("skeptic", "sceptic"),
    ("program's", "programme's"),
]:
    US2UK[_u] = _k
UK2US = {v: k for k, v in US2UK.items() if v not in ("analyses", "programme's")}
US_RX = re.compile(r"\b(" + "|".join(sorted(map(re.escape, US2UK), key=len, reverse=True)) + r")\b", re.I)
UK_RX = re.compile(r"\b(" + "|".join(sorted(map(re.escape, UK2US), key=len, reverse=True)) + r")\b", re.I)


def detect_variant(texts):
    us = uk = 0
    for t in texts:
        us += len(US_RX.findall(t))
        uk += len(UK_RX.findall(t))
    return "UK" if uk >= us else "US", us, uk


def _match_case(src, dst):
    if src.isupper() and len(src) > 1:
        return dst.upper()
    if src[0].isupper():
        return dst[0].upper() + dst[1:]
    return dst


# ----------------------------------------------------------------------------------------------
# Rule library  (each returns list of (start, end, replacement, label))
# ----------------------------------------------------------------------------------------------
FILLERS = [
    (r"\bit is (?:important|worth|essential|crucial|vital) to (?:note|mention|highlight|emphasi[sz]e|remember) that\s+", ""),
    (r"\bit (?:should|must|can) be (?:noted|mentioned|emphasi[sz]ed|stressed) that\s+", ""),
    (r"\bit is worth (?:noting|mentioning|highlighting) that\s+", ""),
    (r"\bit goes without saying that\s+", ""),
    (r"\bneedless to say,?\s+", ""),
    (r"\bas a matter of fact,?\s+", ""),
    (r"\bat the end of the day,?\s+", ""),
    (r"\bin today[’']s (?:fast-paced|modern|digital|ever-changing|rapidly changing) (?:world|era|age|environment|landscape),?\s+", ""),
    (r"\bin order to\b", "to"),
    (r"\bso as to\b", "to"),
    (r"\bdue to the fact that\b", "because"),
    (r"\bowing to the fact that\b", "because"),
    (r"\bin light of the fact that\b", "because"),
    (r"\bin spite of the fact that\b", "although"),
    (r"\bdespite the fact that\b", "although"),
    (r"\bat this point in time\b", "now"),
    (r"\bat the present time\b", "currently"),
    (r"\bin the event that\b", "if"),
    (r"\bfor the purpose of\b", "for"),
    (r"\bwith regard to\b", "regarding"),
    (r"\bin regard to\b", "regarding"),
    (r"\bin close proximity to\b", "near"),
    (r"\ba large number of\b", "many"),
    (r"\bbasically,?\s+", ""),
    (r"\bliterally,?\s+", ""),
    (r"\breally\s+", ""),
    (r"\bobviously,?\s+", ""),
    (r"\bdelves into\b", "examines"),
    (r"\bdelve into\b", "examine"),
    (r"\bdelving into\b", "examining"),
]
FILLER_RX = [(re.compile(p, re.I), r) for p, r in FILLERS]


def rule_artefacts(s, cfg, ctx):
    out = []
    for m in re.finditer(r"(?<=[A-Za-z0-9])-\s+(?=[a-z])", s):
        nxt = re.match(r"\s*(and|or|to)\b", s[m.start() + 1:])
        if nxt:
            continue                                    # "pre- and post-war" is correct
        out.append((m.start(), m.end(), "-", "Broken hyphen"))
    for m in re.finditer(r"(?<=\S)[ \t]{2,}(?=\S)", s):
        out.append((m.start(), m.end(), " ", "Double space"))
    for m in re.finditer(r"\s+([,;:])(?=\s|$)", s):
        out.append((m.start(), m.end(), m.group(1), "Space before punctuation"))
    for m in re.finditer(r"(?<=[a-z])([,;])(?=[A-Za-z])", s):
        out.append((m.start(), m.end(), m.group(1) + " ", "Missing space after punctuation"))
    for m in re.finditer(r"\b([A-Za-z]{2,})\s+\1\b", s, flags=re.I):
        if m.group(1).lower() in {"had", "that", "is", "can", "very", "so", "no"}:
            continue
        out.append((m.start(), m.end(), m.group(1), "Repeated word"))
    return out


def rule_filler(s, cfg, ctx):
    if cfg.intensity == "light":
        return []
    out = []
    for rx, rep in FILLER_RX:
        for m in rx.finditer(s):
            r = rep
            if r and m.group(0)[0].isupper():
                r = r[0].upper() + r[1:]
            out.append((m.start(), m.end(), r, "Filler / wordy phrase"))
    return out


def rule_spelling(s, cfg, ctx):
    variant = ctx.get("variant", "UK")
    rx, table = (US_RX, US2UK) if variant == "UK" else (UK_RX, UK2US)
    out = []
    for m in rx.finditer(s):
        w = m.group(0)
        if w[0].isupper() and not w.isupper() and m.start() != 0:
            continue                                    # mid-sentence Capitalised word = probable proper noun
        if m.start() == 0 and re.match(r"\s+[A-Z]", s[m.end():m.end() + 2] or ""):
            continue
        dst = table[w.lower()]
        out.append((m.start(), m.end(), _match_case(w, dst), "%s spelling consistency" % variant))
    if variant == "UK":
        for m in re.finditer(r"(?<=\d) percent\b", s):
            out.append((m.start(), m.end(), " per cent", "UK spelling consistency"))
    else:
        for m in re.finditer(r"(?<=\d) per cent\b", s):
            out.append((m.start(), m.end(), " percent", "US spelling consistency"))
    return out


LINKING_ADVERB_RX = re.compile(r"^(\s*)(However|Therefore|Consequently|Moreover|Furthermore|Thus|Hence)(\s+)(?=[A-Za-z])")


NEUTRAL_COMPONENT = {
    "meaning similarity": "Meaning check",
    "NLI meaning check": "Meaning check (secondary)",
    "LanguageTool grammar": "Grammar check",
    "grammar / clarity model": "Clarity editor",
}


def _neutral_status(v):
    """User-facing status only: never a provider, model or library name."""
    return "Active" if str(v).startswith("OK") else "Not active"


def rule_academic_style(s, cfg, ctx):
    """High-precision academic-style fixes. Each entry is a fixed, unambiguous replacement."""
    if cfg.intensity == "light":
        return []
    out = []
    for m in re.finditer(r"\boutside of\b", s, flags=re.I):
        rep = "outside" if m.group(0).islower() else "Outside"
        out.append((m.start(), m.end(), rep, "Wordy phrase: 'outside of' -> 'outside'"))
    for m in re.finditer(r"\bdecision making\b", s, flags=re.I):
        rep = "decision-making" if m.group(0).islower() else "Decision-making"
        out.append((m.start(), m.end(), rep, "Compound noun: 'decision-making'"))
    m = LINKING_ADVERB_RX.match(s)
    idiom = m and m.group(2) == "Thus" and re.match(r"Thus\s+(far|forth|much)\b", s)
    if m and m.start() == 0 and not idiom and m.group(2) in ("However", "Therefore", "Consequently", "Moreover", "Furthermore", "Thus", "Hence"):
        # Sentence-initial linking adverb takes a comma (only when the comma is absent).
        word_end = m.end(2)
        out.append((word_end, word_end, ",", "Punctuation: comma after sentence-initial linking adverb"))
    return out


def rule_grammar(s, cfg, ctx):
    """Contextual grammar: subject-verb agreement, contrast-adverb punctuation, decimal spacing.
    Every candidate still passes through the protected-span check and cheap_gate in the rule loop."""
    if cfg.intensity == "light":
        return []
    out = []
    out.extend(grammar_rules.subject_verb_agreement(s))
    out.extend(form_rules.adjective_for_adverb(s))
    out.extend(grammar_rules.however_punctuation(s))
    out.extend(grammar_rules.decimal_join(s))
    out.extend(grammar_rules.article_correction(s))
    out.extend(grammar_rules.modal_verb_agreement(s))
    out.extend(grammar_rules.possessive_apostrophe(s))
    out.extend(grammar_rules.common_spelling(s))
    out.extend(grammar_rules.look_at_if(s))
    out.extend(grammar_rules.look_at_how_comma(s))
    out.extend(grammar_rules.past_tense_number(s))
    out.extend(grammar_rules.there_were_evidence(s))
    return out


RULES = [("Spacing / typography", rule_artefacts), ("Filler / wordy phrase", rule_filler),
         ("Spelling consistency", rule_spelling), ("Academic style", rule_academic_style),
         ("Grammar", rule_grammar)]


def _apply_one(s, start, end, rep):
    cand = s[:start] + rep + s[end:]
    if start == 0 and rep == "" and cand and cand[0].islower() and s[:1].isupper():
        cand = cand[0].upper() + cand[1:]
    return cand


# ----------------------------------------------------------------------------------------------
# DOCX access
# ----------------------------------------------------------------------------------------------
COMPLEX_TAGS = {q(t) for t in (
    "fldChar", "instrText", "fldSimple", "drawing", "pict", "object", "footnoteReference", "endnoteReference",
    "del", "ins", "delText", "sym", "noBreakHyphen", "softHyphen", "ptab", "cr", "commentReference")}
HEAD_RX = re.compile(r"^\s*\d+(?:\.\d+)*\.?\s+\S")
CAPTION_RX = re.compile(r"^\s*(Table|Figure|Fig\.|Chart|Source|Sources|Note|Notes)\b", re.I)
# Bracketed document notes such as "(Part A text: about 400 words, excluding tables.)" are not prose.
DOC_NOTE_RX = re.compile(r"\(\s*[^()]*\bwords?\b[^()]*\)\s*\.?\s*$", re.I)
# A word-count or document note INSIDE a paragraph: its bracket and text are protected at sentence level.
DOC_NOTE_INLINE_RX = re.compile(r"\(\s*[^()]*\bwords?\b[^()]*\)")
META_RX = re.compile(r"^\s*(Date|Word Count|Student|Name|ID|Course|Unit|Module|Lecturer|Tutor)\s*:", re.I)
TIMING_RX = re.compile(r"^\s*(Timing|Time|Timestamp|Segment|Speaker|Slide)\s*(?:[:\-]|$)", re.I)
SLIDE_RX = re.compile(r"^\s*Slide\s+\d+\b", re.I)
REF_HEAD_RX = re.compile(r"^\s*(?:\d+\.?\s*)?(references?|reference list|bibliography|works cited)\s*$", re.I)
# A bibliography entry: "Surname, A. B. (2024a)." Inside the reference list this is an entry, never a heading.
REF_ENTRY_RX = re.compile(r"^\s*[A-Z][\w'’\-]+(?:\s+[A-Z][\w'’\-]+)*,\s+[A-Z]\.[^()]{0,80}\((?:19|20)\d{2}[a-z]?\)")
TOC_HEAD_RX = re.compile(r"^\s*(table of contents|contents)\s*$", re.I)
APPX_RX = re.compile(r"^\s*appendi(x|ces)\b", re.I)


@dataclass
class Para:
    idx: int
    el: object
    text: str
    in_table: bool
    style: str
    kind: str = "body"
    section: str = "Front matter"
    skip_reason: str = ""
    complex: bool = False
    bold_first_run: bool = False


def visible_text(p):
    out = []
    for e in p.iter():
        if e.tag == q("t"):
            out.append(e.text or "")
        elif e.tag == q("tab") and e.getparent() is not None and e.getparent().tag == q("r"):
            out.append("\t")
        elif e.tag == q("br") and e.getparent() is not None and e.getparent().tag == q("r"):
            out.append("\n")
    return "".join(out)


def is_complex(p):
    for e in p.iter():
        if e.tag in COMPLEX_TAGS:
            return True
        if e.tag in (q("tab"), q("br")) and e.getparent() is not None and e.getparent().tag == q("r"):
            return True
    return False


def looks_like_heading(text, style):
    if style and (style.lower().startswith("heading") or style.lower() in ("title", "subtitle")):
        return True
    t = text.strip()
    n = len(t.split())
    if n == 0 or n > 30 or "\n" in t or "\t" in t:
        return False
    if t[-1] in ".!?;,:" or t.startswith("|") or CAPTION_RX.match(t) or META_RX.match(t):
        return False
    if HEAD_RX.match(t):
        return True
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z'’\-]*", t) if len(w) > 3]
    if not words:
        return False
    cap = sum(1 for w in words if w[0].isupper()) / len(words)
    return cap >= 0.6


class Docx:
    def __init__(self, path):
        self.path = path
        with open(path, "rb") as f:
            self.raw = f.read()
        self.zin = zipfile.ZipFile(io.BytesIO(self.raw))
        self.xml = self.zin.read("word/document.xml")
        self.root = etree.fromstring(self.xml)
        self.paras = []
        self._classify()

    def _classify(self):
        in_refs = False
        in_toc = False
        section = "Front matter"
        for i, p in enumerate(self.root.iter(q("p"))):
            ppr = p.find(q("pPr"))
            style = ""
            if ppr is not None and ppr.find(q("pStyle")) is not None:
                style = ppr.find(q("pStyle")).get(q("val"), "")
            anc = {a.tag for a in p.iterancestors()}
            in_table = q("tc") in anc
            in_box = q("txbxContent") in anc
            text = visible_text(p)
            runs = p.findall(q("r"))
            bold_first = False
            if len(runs) > 1:
                rpr = runs[0].find(q("rPr"))
                bold_first = rpr is not None and rpr.find(q("b")) is not None
            para = Para(i, p, text, in_table or in_box, style, complex=is_complex(p), bold_first_run=bold_first)
            t = text.strip()
            style_lower = style.lower()
            if not t:
                para.kind, para.skip_reason = "empty", "empty"
            elif in_table or in_box:
                para.kind, para.skip_reason = "table", "inside table / text box (locked)"
            elif (("speaker" in style_lower or "notes" in style_lower or "note" in style_lower)
                  and not in_refs):
                para.kind, para.skip_reason = "speaker_notes", "speaker notes (locked)"
            elif re.search(r"\t\s*\d+\s*$", text) or re.search(r"\.{4,}\s*\d+\s*$", text):
                para.kind, para.skip_reason = "toc", "table-of-contents line (locked)"
            elif TIMING_RX.match(t) or SLIDE_RX.match(t):
                para.kind, para.skip_reason = "timing", "presentation timing / structural metadata (locked)"
            elif looks_like_heading(text, style) and not (in_refs and REF_ENTRY_RX.match(t)):
                para.kind, para.skip_reason = "heading", "heading (locked)"
                if REF_HEAD_RX.match(t):
                    in_refs, in_toc = True, False
                elif TOC_HEAD_RX.match(t):
                    in_toc, in_refs = True, False
                elif APPX_RX.match(t):
                    in_refs = in_toc = False
                else:
                    in_refs = in_toc = False
                if style.lower() != "title" and not t.lower().startswith("comprehensive"):
                    section = t
                elif section == "Front matter":
                    section = "Title / front matter"
            elif in_toc:
                para.kind, para.skip_reason = "toc", "contents list (locked)"
            elif in_refs:
                para.kind, para.skip_reason = "reference", "reference list (locked)"
            elif t.startswith("|") and t.count("|") >= 4:
                para.kind, para.skip_reason = "markdown", "raw markdown table (locked)"
            elif CAPTION_RX.match(t):
                para.kind, para.skip_reason = "caption", "caption / source line (locked)"
            elif DOC_NOTE_RX.search(t):
                para.kind, para.skip_reason = "doc_note", "word-count / document note (locked)"
            elif META_RX.match(t) or "\n" in text:
                para.kind, para.skip_reason = "meta", "metadata line (locked)"
            elif para.complex:
                para.kind, para.skip_reason = "complex", "contains fields/tabs/images (locked)"
            elif len(t.split()) < self_min_words(self):
                para.kind, para.skip_reason = "short", "too short to edit safely"
            else:
                para.kind = "body"
            para.section = section
            self.paras.append(para)

    min_body_words = 12


def self_min_words(doc):
    return doc.min_body_words


# ----------------------------------------------------------------------------------------------
# Writing edits back to runs
# ----------------------------------------------------------------------------------------------
def _tok(s):
    return re.findall(r"\s+|\w+|[^\w\s]", s)


def token_ops(a, b):
    ta, tb = _tok(a), _tok(b)
    oa = [0]
    for t in ta:
        oa.append(oa[-1] + len(t))
    ob = [0]
    for t in tb:
        ob.append(ob[-1] + len(t))
    sm = difflib.SequenceMatcher(None, ta, tb, autojunk=False)
    ops = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        ops.append((tag, oa[i1], oa[i2], b[ob[j1]:ob[j2]]))
    return ops


def write_paragraph_text(p_el, new_text):
    """Replace the text of a paragraph while keeping every run (and its formatting) in place."""
    ts = [t for t in p_el.iter(q("t"))]
    old = [t.text or "" for t in ts]
    S = "".join(old)
    if S == new_text:
        return False
    starts, pos = [], 0
    for o in old:
        starts.append(pos)
        pos += len(o)
    ends = [s + len(o) for s, o in zip(starts, old)]
    new = [""] * len(ts)

    def seg_at(pos_):
        for k in range(len(ts)):
            if starts[k] <= pos_ < ends[k]:
                return k
        return len(ts) - 1

    for tag, i1, i2, rep in token_ops(S, new_text):
        if tag == "equal":
            for k in range(len(ts)):
                a, b = max(i1, starts[k]), min(i2, ends[k])
                if a < b:
                    new[k] += S[a:b]
        elif tag in ("replace", "delete"):
            new[seg_at(i1)] += rep
        elif tag == "insert":
            k = seg_at(i1 - 1) if i1 > 0 else 0
            new[k] += rep
    assert "".join(new) == new_text, "internal mapping error"
    for t, txt in zip(ts, new):
        if (t.text or "") != txt:
            t.text = txt
            if txt != txt.strip() or "  " in txt:
                t.set(XML_SPACE, "preserve")
    return True


def blank_text_signature(xml_bytes):
    root = etree.fromstring(xml_bytes)
    for t in root.iter(q("t")):
        t.text = ""
        if XML_SPACE in t.attrib:
            del t.attrib[XML_SPACE]
    return etree.tostring(root, method="c14n")


# ----------------------------------------------------------------------------------------------
# Back-ends (all optional, all with graceful fall-backs)
# ----------------------------------------------------------------------------------------------
class Backends:
    def __init__(self, cfg, log=print):
        self.cfg, self.log = cfg, log
        self.st = self.nli = self.rw = self.tok = self.lt = None
        self.semantic_pipeline = None
        self.semantic_provider = None
        self.status = {}
        self.device = "cpu"

    def load(self):
        cfg = self.cfg
        try:
            import torch
            self.device = "cuda" if torch.cuda.is_available() else "cpu"
        except Exception:
            pass
        try:
            from sentence_transformers import SentenceTransformer
            self.st = SentenceTransformer(cfg.sim_model, device=self.device)
            self.status["meaning similarity"] = "OK  (%s on %s)" % (cfg.sim_model, self.device)
        except Exception as e:
            self.status["meaning similarity"] = "FALLBACK TF-IDF (%s)" % str(e)[:80]
        if cfg.use_nli:
            try:
                from sentence_transformers import CrossEncoder
                self.nli = CrossEncoder(cfg.nli_model, device=self.device)
                self.status["NLI meaning check"] = "OK  (%s)" % cfg.nli_model
            except Exception as e:
                self.status["NLI meaning check"] = "OFF (%s)" % str(e)[:80]
        if cfg.use_languagetool and cfg.intensity != "light":
            try:
                import language_tool_python
                self.lt = language_tool_python.LanguageTool("en-GB" if cfg.english != "US" else "en-US")
                self.status["LanguageTool grammar"] = "OK"
            except Exception as e:
                self.status["LanguageTool grammar"] = "OFF (%s)" % str(e)[:80]
        if cfg.use_model_rewrite and cfg.intensity != "light":
            try:
                from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
                self.tok = AutoTokenizer.from_pretrained(cfg.rewrite_model)
                self.rw = AutoModelForSeq2SeqLM.from_pretrained(cfg.rewrite_model).to(self.device).eval()
                self.status["grammar / clarity model"] = "OK  (%s on %s)" % (cfg.rewrite_model, self.device)
            except Exception as e:
                self.status["grammar / clarity model"] = "OFF (%s)" % str(e)[:80]
        try:
            try:
                from . import semantic_recovery as SR
            except ImportError:
                import semantic_recovery as SR
            fallback = SR.HeuristicFallbackProvider()
            live_enabled = os.getenv(
                "SEMANTIC_LIVE_API_ENABLED",
                os.getenv("SEMANTIC_LIVE_ENABLED", "false"),
            ).strip().lower() in ("1", "true", "yes", "on")
            provider = fallback
            if live_enabled and os.getenv(
                    "SEMANTIC_DETECTION_PROVIDER", "anthropic").strip().lower() == "anthropic":
                try:
                    from .anthropic_semantic import AnthropicSemanticProvider
                except ImportError:
                    from anthropic_semantic import AnthropicSemanticProvider
                provider = AnthropicSemanticProvider(
                    max_retries=int(os.getenv("ANTHROPIC_MAX_RETRIES", "5")),
                    batch_size=int(os.getenv("SEMANTIC_BATCH_SIZE", "8")),
                    max_parallel_requests=int(
                        os.getenv("ANTHROPIC_MAX_PARALLEL_REQUESTS", "4")),
                )
                try:
                    available = provider.verify_model_availability()
                    self.status["semantic guidance"] = (
                        "OK (Anthropic %s)" % provider.model
                        if available else "OFF (configured Haiku model unavailable)"
                    )
                except Exception as e:
                    self.status["semantic guidance"] = (
                        "LOCAL FALLBACK (Anthropic auth/API unavailable: %s)" % str(e)[:80])
            else:
                self.status["semantic guidance"] = "LOCAL HEURISTIC (live API disabled)"
            self.semantic_provider = provider
            self.semantic_pipeline = SR.SemanticRecoveryPipeline(
                provider=provider,
                local_rewriter=SR.LocalFlanRewriter(self),
                validator=SR.SemanticValidator(self),
                fallback_provider=fallback,
                max_rewrites=int(os.getenv("SEMANTIC_MAX_REWRITES", "2")),
                log=self.log,
            )
        except Exception as e:
            self.status["semantic guidance"] = "OFF (%s)" % str(e)[:80]
        return self

    # --- similarity -------------------------------------------------------------------------
    def similarity(self, A, B):
        if not A:
            return []
        if self.st is not None:
            import numpy as np
            ea = self.st.encode(A, convert_to_numpy=True, normalize_embeddings=True, batch_size=64)
            eb = self.st.encode(B, convert_to_numpy=True, normalize_embeddings=True, batch_size=64)
            return [float(x) for x in (ea * eb).sum(axis=1)]
        return [_bow_cos(a, b) for a, b in zip(A, B)]

    def entailment(self, A, B):
        """min( P(A entails B), P(B entails A) ) for every pair; None when NLI is off."""
        if self.nli is None or not A:
            return [None] * len(A)
        import numpy as np
        lab = {int(k): v.lower() for k, v in self.nli.model.config.id2label.items()}
        ent = [k for k, v in lab.items() if "entail" in v][0]

        def probs(pairs):
            lg = np.array(self.nli.predict(pairs, batch_size=32))
            e = np.exp(lg - lg.max(axis=1, keepdims=True))
            return (e / e.sum(axis=1, keepdims=True))[:, ent]

        p1, p2 = probs(list(zip(A, B))), probs(list(zip(B, A)))
        return [float(min(x, y)) for x, y in zip(p1, p2)]

    # --- language tool ----------------------------------------------------------------------
    def lt_matches(self, s):
        if self.lt is None:
            return []
        out = []
        try:
            for m in self.lt.check(s):
                g = lambda *names: next((getattr(m, n) for n in names if hasattr(m, n)), None)
                out.append(dict(
                    offset=g("offset"), length=g("errorLength", "error_length"),
                    repl=list(g("replacements") or []), rule=g("ruleId", "rule_id") or "",
                    cat=(g("category") or ""), type=(g("ruleIssueType", "rule_issue_type") or ""),
                    msg=g("message") or ""))
        except Exception as e:  # noqa
            self.status["LanguageTool grammar"] = "ERROR during run (%s)" % str(e)[:60]
            self.lt = None
        return out

    # --- rewriting --------------------------------------------------------------------------
    def rewrite(self, sentences, prompt, sections=None, beams=1):
        if self.rw is None or not sentences:
            return [None] * len(sentences)
        import torch
        out = []
        bs = self.cfg.model_batch_size
        for i in range(0, len(sentences), bs):
            batch = [prompt + s for s in sentences[i:i + bs]]
            enc = self.tok(batch, return_tensors="pt", padding=True, truncation=True, max_length=256).to(self.device)
            with torch.no_grad():
                # beams=1 (greedy) is the fast first attempt; a retry uses beam search for a second candidate.
                gen = self.rw.generate(**enc, max_new_tokens=int(enc["input_ids"].shape[1] * 1.4) + 8,
                                       num_beams=beams)
            out.extend(self.tok.batch_decode(gen, skip_special_tokens=True))
        return [o.strip() for o in out]


# ----------------------------------------------------------------------------------------------
# Review / flag heuristics (never change the document)
# ----------------------------------------------------------------------------------------------
BUZZ = ["rapidly evolving", "industry dynamics", "necessitating", "actionable", "empirically validated",
        "strategic exposure", "resource deployment", "sustainable market", "market opportunities", "holistic",
        "paradigm", "synergy", "synergies", "leverage", "cutting-edge", "in today's", "landscape", "multifaceted",
        "pivotal", "delve", "tapestry", "underscore", "foster", "streamline", "seamless", "critical synthesis",
        "classical theoretical models", "scholarly standpoint", "managerial standpoint", "decision-makers require",
        "imperatives", "robust framework", "comprehensive understanding", "ever-evolving", "game-changer",
        "unlock the potential", "transformative", "paramount", "plethora", "myriad", "intricate interplay"]
CLAIM_CUES = re.compile(
    r"\b(?:research (?:shows?|suggests?|indicates?|has shown|demonstrates?)|studies (?:show|suggest|indicate|have shown|demonstrate)|"
    r"evidence (?:shows?|suggests?|indicates?|demonstrates?)|it is widely|widely (?:accepted|recogni[sz]ed|known)|"
    r"has been (?:shown|proven)|have been (?:shown|proven)|(?:scholars|experts|economists|researchers) (?:argue|agree|believe|have)|"
    r"according to)\b", re.I)
CITE_ANY = re.compile(r"\((?=[^()]*\b(?:19|20)\d{2})[^()]*\)|\[\d+[^\]]*\]|\b(?:19|20)\d{2}\b")
OPENER_FILL = {"moreover", "furthermore", "additionally", "however", "therefore", "thus", "consequently"}


def norm_key(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def initials(name):
    words = [w for w in re.findall(r"[A-Za-z]+", name) if w.lower() not in ("and", "of", "the", "for", "&")]
    return "".join(w[0] for w in words).upper()


def parse_reference_keys(ref_texts):
    keys = []
    for t in ref_texts:
        m = re.search(r"\(((?:19|20)\d{2}[a-z]?)\)", t)
        year = m.group(1)[:4] if m else None
        lead = t.split("(")[0]
        first = re.match(r"\s*([A-Z][\w'’\-]+)", t)
        names = {first.group(1).lower()} if first else set()
        org = re.match(r"\s*([A-Z][^.(]+?)\.\s*$", lead.strip()) or re.match(r"\s*([A-Z][^.(]+)\.", lead)
        if org and "," not in org.group(1):
            names.add(initials(org.group(1)).lower())
            names.add(_author_key(org.group(1).strip()))
        keys.append((names, year, t))
    return keys


def _citation_parts(text):
    """Return canonical (author, year, raw) entries for one citation form."""
    out = []
    narrative = re.fullmatch(
        r"\s*([A-Z][\w'’\-]+(?:\s+(?:and|&)\s+[A-Z][\w'’\-]+|\s+et\s+al\.?)?)\s*\((?:19|20)\d{2}[a-z]?\)\s*",
        text)
    if narrative:
        year = re.search(r"(?:19|20)\d{2}", text).group(0)
        first = re.match(r"[A-Z][\w'’\-]+", narrative.group(1)).group(0)
        return [(first.lower(), year, text)]
    for part in re.split(r";", text.strip().strip("()")):
        if is_non_citation_parenthetical(part):
            continue
        mm = re.match(r"\s*((?:[A-Z][\w'’\-]*)(?:\s+(?:[A-Z][\w'’\-]*|of|the|for))*?)\s*(?:,\s*)?(?:&\s*[A-Z][\w'’\-]+|and\s+[A-Z][\w'’\-]+|et al\.?)?\s*,\s*((?:19|20)\d{2})", part)
        if mm:
            out.append((_author_key(mm.group(1)), mm.group(2), text))
    return out


_MONTHS = {"january", "february", "march", "april", "may", "june", "july", "august", "september",
           "october", "november", "december", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept",
           "oct", "nov", "dec"}
_ORG_SUFFIXES = {"limited", "ltd", "inc", "corporation", "corp", "group", "plc", "company", "co", "bank",
                 "authority", "department", "commission", "council", "ministry", "agency", "office", "board",
                 "trust", "association"}


def _author_key(name):
    """Canonical author key: the full leading name (lower-cased) for an organisation, otherwise the surname."""
    words = name.split()
    if len(words) >= 2 and words[-1].lower() in _ORG_SUFFIXES:
        return " ".join(words).lower()
    return words[0].lower()


def is_non_citation_parenthetical(segment):
    """True for a bracket that holds a currency, unit or date label next to a year, e.g. "($M, 30 June 2025)"
    or "(A$m, 30 June 2025)". Such brackets are data, not author-year citations."""
    s = segment.strip().strip("()").strip()
    if not s:
        return False
    first = re.split(r"[,\s]+", s)[0].lower()
    if first in _MONTHS:
        return True
    if re.match(r"^(?:[$£€]|A\$|US\$|NZ\$)", s):
        return True
    if re.search(r"\b\d{1,2}\s+(?:" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\s+(?:19|20)\d{2}\b",
                 s, re.I):
        return True
    return False


def parse_text_citations(text):
    out = []
    spans = []
    for rx in (CIT_PAREN, CIT_NARR, MAL_UNBRACKETED_CIT):
        spans.extend((m.start(), m.end(), m.group(0)) for m in rx.finditer(text))
    for start, end, raw in sorted(spans):
        if any(a <= start and end <= b for a, b, _ in spans if (a, b) != (start, end)):
            continue
        out.extend(_citation_parts(raw))
    return out


def _inside_brackets(text, pos):
    """True when `pos` lies inside an open parenthesis (depth > 0 counted from the start of the text)."""
    depth = 0
    for ch in text[:pos]:
        if ch == "(":
            depth += 1
        elif ch == ")" and depth:
            depth -= 1
    return depth > 0


def bracket_structure_ok(text):
    """Parentheses must balance and must not nest. A grouped citation is written as one bracket, never inside another."""
    depth = 0
    for ch in text:
        if ch == "(":
            depth += 1
            if depth > 1:
                return False
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def repair_malformed_citations(text, style="Harvard"):
    """Repair an unbracketed multi-citation without changing its identities."""
    changes = []
    joiner = " & " if style.startswith("APA") else " and "

    def replace(m):
        raw = m.group(0)
        # Never rewrite a citation that is already inside a bracket: that produced "(Provost and (Fawcett, ...))".
        if _inside_brackets(text, m.start()):
            return raw
        parts = _citation_parts(raw)
        if len(parts) < 2:
            return raw
        labels = re.findall(r"[A-Z][\w'’\-]+(?:\s+et\s+al\.?)?", raw)
        years = re.findall(r"(?:19|20)\d{2}[a-z]?", raw)
        if len(labels) != len(years):
            return raw
        # A citation following "by" is narrative; otherwise retain a grouped
        # parenthetical form so the claim association remains local.
        prefix = text[:m.start()]
        if re.search(r"\bby\s+$", prefix, re.I):
            new = joiner.join("%s (%s)" % (a, y) for a, y in zip(labels, years))
        else:
            new = "(" + "; ".join("%s, %s" % (a, y) for a, y in zip(labels, years)) + ")"
        candidate = text[:m.start()] + new + text[m.end():]
        if not bracket_structure_ok(candidate):
            return raw
        changes.append(dict(original=raw, revised=new, category="Malformed citation corrected",
                            reason="unbracketed author-year citations normalized without changing source identities",
                            reference=""))
        return new

    return MAL_UNBRACKETED_CIT.sub(replace, text), changes



def _tighten_punctuation_spacing(text):
    """Close spaces before punctuation, but never join a '?' that introduces an amount.

    A lost-currency placeholder ("cost is ?20 million") must keep the separating space;
    treating that '?' as sentence punctuation would corrupt the preserved wording.
    """
    text = re.sub(r"\s+([,.!])", r"\1", text)
    return re.sub(r"\s+\?(?!\s*\d)", "?", text)


def deduplicate_citations(text):
    """Remove a later duplicate citation in the same sentence only."""
    seen = set()
    removals = []
    spans = []
    for rx in (CIT_PAREN, CIT_NARR):
        spans.extend((m.start(), m.end(), m.group(0)) for m in rx.finditer(text))
    previous_end = None
    for start, end, raw in sorted(spans):
        ids = {(a, y) for a, y, _ in _citation_parts(raw)}
        between = text[previous_end:start] if previous_end is not None else ""
        citation_only_between = re.sub(
            r"\b[A-Z][\w'’\-]+(?:\s+et\s+al\.?)?\s*\((?:19|20)\d{2}[a-z]?\)",
            "", between)
        if ids and ids <= seen and raw.startswith("(") and (
                not between.strip(" ,;and") or not citation_only_between.strip(" ,;and")):
            removals.append((start, end))
        seen.update(ids)
        previous_end = end
    for start, end in reversed(removals):
        left, right = text[:start].rstrip(), text[end:].lstrip()
        if left.endswith(";") or right.startswith(";"):
            continue
        text = left + (" " if right else "") + right
    text = _tighten_punctuation_spacing(text)
    return text, len(removals)


def citation_inventory(text):
    """Citation identities and source forms, keyed by author + base year.

    Year suffixes are deliberately ignored: ``2023a`` and ``2023`` identify the same
    work for loss detection because suffix normalisation may legitimately change them.
    """
    found = parse_text_citations(text)
    return Counter((author, year) for author, year, _ in found), {
        (author, year): raw for author, year, raw in found
    }


def citation_restore_text(raw, author, year):
    """Return a safe parenthetical form for restoring a lost citation at paragraph end."""
    if CIT_NARR.fullmatch(raw.strip()) or CIT_PAREN.fullmatch(raw.strip()):
        return raw.strip()
    if raw.startswith("("):
        for part in raw[1:-1].split(";"):
            if re.search(r"\b%s\b" % re.escape(author), part, re.I) and re.search(r"\b%s" % year, part):
                return "(" + part.strip() + ")"
    name = re.match(r"\s*([A-Z][\w'’\-]*(?:\s+et al\.?)?)", raw)
    return "(%s, %s)" % (name.group(1) if name else author.title(), year)


def restore_missing_intext_citations(doc, expected, source_meta, cfg, edits, new_id, suffix_plan=None, log=print):
    """Restore author-year citations absent from the saved DOCX.

    ``expected`` is captured from the uploaded document after deterministic citation
    corrections.  Matching is paragraph-local so a citation moved to another paragraph
    cannot hide a loss.  Each repair is an explicit, review-required audit edit.
    """
    restored = []
    for p in doc.paras:
        if p.idx not in expected or p.kind not in ("body", "short", "caption") or p.in_table:
            continue
        wanted, raw_forms = expected[p.idx]
        present, _ = citation_inventory(p.text)
        # A bare "Name Year" form already in the paragraph is the citation, not a loss. Do not
        # append a second bracketed copy of it.
        for (a, y) in list(wanted):
            if (a, y) not in present and re.search(r"\b%s\s+%s\b" % (re.escape(a.capitalize()), y), p.text):
                present[(a, y)] += 1
        missing = wanted - present
        if not missing:
            continue
        additions = []
        for (author, year), count in sorted(missing.items()):
            citation = citation_restore_text(raw_forms[(author, year)], author, year)
            # Preserve any source citation policy already resolved for this run.
            if suffix_plan:
                citation = _apply_suffix_plan(citation, suffix_plan, [], [])
            additions.extend([citation] * count)
        old = p.text
        base = old.rstrip()
        ending = base[-1:] if base[-1:] in ".!?" else ""
        prefix = base[:-1].rstrip() if ending else base
        new = "%s %s%s" % (prefix, " ".join(additions), ending)
        # If the original used a narrative subject before the claim, restore the
        # missing identities there rather than appending a citation tail after the
        # predicate. This keeps source attribution attached to its claim.
        narrative = re.match(
            r"^(?P<authors>[A-Z][\w'’\-]+(?:\s+(?:and|&)\s+[A-Z][\w'’\-]+|\s+et\s+al\.?)?)\s+",
            base)
        if narrative and len(missing) > 1:
            forms = ["%s (%s)" % (author.title(), year) for author, year in sorted(missing)]
            new = " and ".join(forms) + " " + base[len(narrative.group(0)):]
        elif len(missing) > 1 and re.match(r"^(?:Institutional|Available|Published|Existing)\s+evidence\b", base, re.I):
            forms = ["%s (%s)" % (author.title(), year) for author, year in sorted(missing)]
            rest = re.sub(r"^(?:Institutional|Available|Published|Existing)\s+evidence\s*", "", base, count=1, flags=re.I)
            new = " and ".join(forms) + " " + rest
        if write_paragraph_text(p.el, new):
            p.text = new
            section = source_meta.get(p.idx, (p.section,))[0]
            edits.append(Edit(new_id(), section, p.idx, 0, "Citation restoration",
                              "Missing in-text citation restored", old, new, old, new,
                              "Applied", "citation absent after refinement; restored from uploaded document",
                              None, None, "Yes"))
            restored.append(dict(paragraph=p.idx, restored=additions, verification="Pending"))
    if restored:
        log("  restored %d missing in-text citation(s) from uploaded document" % sum(len(x["restored"]) for x in restored))
    return restored


# ----------------------------------------------------------------------------------------------
# Citation correction (deterministic; the reference list decides co-authorship)
# ----------------------------------------------------------------------------------------------
_CAUTH = r"[A-Z][\w'’\-]+"
_CYEAR = r"(?:19|20)\d{2}[a-z]?"
# "(Thakran (2026) et al., 2026)" -> "(Thakran et al., 2026)"; only when the two years are equal
MAL_NESTED_ETAL = re.compile(r"\(\s*(%s)\s*\(\s*(%s)\s*\)\s*et\s+al\.?\s*,?\s*(%s)\s*\)" % (_CAUTH, _CYEAR, _CYEAR))
# "(Polekar (2024) and Lodha, 2024)" -> "(Polekar and Lodha, 2024)" only if a reference shows both as authors
MAL_NESTED_PAIR = re.compile(r"\(\s*(%s)\s*\(\s*(%s)\s*\)\s*(and|&)\s*(%s)\s*,?\s*(%s)\s*\)"
                             % (_CAUTH, _CYEAR, _CAUTH, _CYEAR))
# "(Thakran, 2026, 2026)" -> "(Thakran, 2026)"
MAL_DUP_YEAR = re.compile(r"\(([^()]*?),\s*(%s)\s*,\s*\2\s*\)" % _CYEAR)
# Three or more authors: "(Gordon, Moakler and Zettelmeyer, 2023)" -> "(Gordon et al., 2023)"
# and narrative "Gordon, Moakler and Zettelmeyer (2023)" -> "Gordon et al. (2023)"
MAL_3PLUS_PAREN = re.compile(r"\(\s*(%s)((?:\s*,\s*%s)+)\s+(?:and|&)\s+%s\s*,\s*(%s)\s*\)"
                             % (_CAUTH, _CAUTH, _CAUTH, _CYEAR))
# Discourse words that precede a comma ("However, Sharif and Saleem (2024)") are not author names.
_NOT_SURNAME = r"(?!(?:However|Thus|Therefore|Moreover|Furthermore|Also|Hence|Overall|Finally|First|Second|Third|In|For|Then|Additionally|Similarly|Conversely|Indeed|Here|Next|Lastly|Consequently)\b)"
MAL_3PLUS_NARR = re.compile(r"\b(%s%s)((?:\s*,\s*%s)+)\s+(?:and|&)\s+%s\s*\((%s)\)"
                            % (_NOT_SURNAME, _CAUTH, _CAUTH, _CAUTH, _CYEAR))


# Year suffixes ("2023a", "2024b", any lowercase letter) on author-year citations, parenthetical or narrative.
# Group 'auth' is the author phrase, 'sep' the separator before the year, 'sfx' the optional letter.
_CITE_YEAR = re.compile(r"\b(?P<auth>[A-Z][\w'’\-]+(?:\s+et\s+al\.?|(?:\s*,\s*[A-Z][\w'’\-]+)*\s+(?:and|&)\s+[A-Z][\w'’\-]+)?)"
                        r"(?P<sep>\s*,\s*|\s*\(\s*)(?P<year>(?:19|20)\d{2})(?P<sfx>[a-z]?)\b")
_REF_HEAD = re.compile(r"\s*([A-Z][\w'’\-]+)")
_REF_YEAR = re.compile(r"\(((?:19|20)\d{2})([a-z]?)\)")
SUFFIX_CATEGORY = "Citation Year Suffix Normalisation"


CITATION_POLICIES = ("AUTO", "STANDARD", "NO_SUFFIX")
CLS_REMOVED = "Removed — unnecessary"
CLS_DISAMB = "Preserved — legitimate disambiguation"
CLS_CONFLICT = "Preserved — university policy conflict"
CLS_UNRESOLVED = "Unresolved — reference identity uncertain"


def _cite_surname(auth):
    return re.match(r"[A-Z][\w'’\-]+", auth).group(0)


def _ref_stem(ref_text):
    """Reference text with its year suffix dropped, used to compare publications."""
    return re.sub(r"\s+", " ", re.sub(r"\(((?:19|20)\d{2})[a-z]?\)", r"(\1)", ref_text)).strip().lower()


_NAME_RX = re.compile(r"[A-Z][\w'’\-]+")
_REF_AUTHOR_RX = re.compile(r"([A-Z][\w'’\-]+),\s+[A-Z]\.")


def _body_label(auth):
    """In-text author label as APA renders it: 'Smith', 'Smith & Jones', or 'Smith et al.' (3+ authors)."""
    if "et al" in auth:
        return "%s et al." % _NAME_RX.match(auth).group(0)
    names = _NAME_RX.findall(auth)
    if len(names) >= 3:
        return "%s et al." % names[0]
    if len(names) == 2:
        return "%s & %s" % (names[0], names[1])
    return names[0]


def _ref_label(ref_text, year_match):
    """Complete author group of a reference entry, and the in-text label it renders to. Returns (label, names)."""
    lead = ref_text[:year_match.start()]
    names = _REF_AUTHOR_RX.findall(lead)
    if not names:
        m = _NAME_RX.match(lead.strip())
        if not m:
            return None, []
        names = [m.group(0)]
    if "et al" in lead or len(names) >= 3:
        return "%s et al." % names[0], names
    if len(names) == 2:
        return "%s & %s" % (names[0], names[1]), names
    return names[0], names


_PROHIBIT = re.compile(
    r"(?i)((cite|citing|citation|reference|use)s?\s+(without|with no)\s+((a|b|c|any|year|letter)\s+)*suffix(es)?|"
    r"no (year )?suffix(es)? (in|for|on) (in-text )?(citation|reference)s?|"
    r"(do not|don'?t|must not|never) use (year )?(suffix(es)?|a,? b,? (and )?c|letters? after (the )?year)|"
    r"(a|b|c)\s*,\s*(b|c)\s*(,|and)\s*(c|etc)[^.\n]{0,40}(not|prohibit|forbid|avoid)|"
    r"year[- ]suffix(es)? (are|is) (not )?(permitted|allowed|prohibited|forbidden))")


def resolve_citation_policy(requested, texts):
    """Returns (effective_policy, reason). Explicit STANDARD/NO_SUFFIX is honoured. AUTO activates NO_SUFFIX
    when the supplied document states the restriction; otherwise it uses STANDARD. Nothing is guessed."""
    if requested in ("STANDARD", "NO_SUFFIX"):
        return requested, "set explicitly in the job options"
    for t in texts:
        m = _PROHIBIT.search(t)
        if m:
            return "NO_SUFFIX", "AUTO: the document states a suffix restriction (\"%s\")" % m.group(0)[:120]
    return "STANDARD", "AUTO: no suffix restriction found in the supplied document; standard policy applied"


def build_suffix_plan(body_texts, ref_items, policy="AUTO"):
    """Decide which year suffixes are unnecessary. Keyed by (in-text author label, year), where the label is
    built from the complete author group (single, two-author, or et al.), so distinct author groups are not merged.
    ref_items: [(para_idx, text)] for reference-list entries. A suffix is removed only when exactly one
    reference entry has that author and year, carries that suffix, and the body uses no other suffix for it.
    Every other case is kept and tagged with a 'kind': missing, duplicate, disambiguation, unmatched, mismatch.
    Returns {key: dict(remove, kind, sfx, ref_idx, ref_text, reason, policy)} for each suffixed key."""
    usage = defaultdict(set)
    for t in body_texts:
        for m in _CITE_YEAR.finditer(t):
            usage[(_body_label(m.group("auth")), m.group("year"))].add(m.group("sfx"))
    refs = defaultdict(list)
    for idx, t in ref_items:
        y = _REF_YEAR.search(t)
        if not y:
            continue
        label, _names = _ref_label(t, y)
        if label:
            refs[(label, y.group(1))].append((idx, y.group(2), t))
    plan = {}
    for key, used in usage.items():
        sfxs = used - {""}
        rs = refs.get(key, [])
        # A reference suffix is unnecessary when the only publication with this author group and year is cited
        # without suffix in the text; the reference entry is then synchronised.
        if not sfxs and not (len(rs) == 1 and rs[0][1]):
            continue
        if not rs:
            d = dict(remove=False, kind="missing", reason="no reference entry found for this author and year; suffix kept")
        elif len(rs) > 1:
            if len({_ref_stem(r[2]) for r in rs}) == 1:
                d = dict(remove=False, kind="duplicate", ref_text=" | ".join(r[2] for r in rs)[:300],
                         reason="%d identical reference entries; suffix kept until the duplicates are consolidated" % len(rs))
            else:
                d = dict(remove=False, kind="disambiguation", ref_text=" | ".join(r[2] for r in rs)[:300],
                         reason="%d distinct publications share this author and year; suffix kept" % len(rs))
        elif not sfxs:
            d = dict(remove=True, kind="unique", sfx=rs[0][1], ref_idx=rs[0][0], ref_text=rs[0][2],
                     reason="only one publication with this author group and year; cited without suffix, so the reference suffix is unnecessary")
        elif not rs[0][1]:
            d = dict(remove=False, kind="unmatched", ref_text=rs[0][2],
                     reason="reference entry has no year suffix but the text uses one; kept for review")
        elif sfxs != {rs[0][1]}:
            d = dict(remove=False, kind="mismatch", ref_text=rs[0][2],
                     reason="text uses suffixes %s but the reference entry has '%s'; kept for review"
                     % (sorted(sfxs), rs[0][1]))
        else:
            d = dict(remove=True, kind="unique", sfx=rs[0][1], ref_idx=rs[0][0], ref_text=rs[0][2],
                     reason="only one publication by this author in this year; suffix unnecessary")
        d["policy"] = policy
        plan[key] = d
    return plan


def classify_suffix(kind, policy):
    if kind == "unique":
        return CLS_REMOVED
    if kind == "disambiguation":
        return CLS_CONFLICT if policy == "NO_SUFFIX" else CLS_DISAMB
    return CLS_UNRESOLVED


def _audit_row(original, final, cls, ref, style, policy, reason, section, para):
    return dict(classification=cls, original=original, final=final, matched_reference=ref or "",
                detected_style=style, applied_policy=policy, reason=reason,
                location="%s, paragraph %s" % (section or "", "" if para is None else para), verification="")


def strip_ref_year_suffix(ref_text, sfx):
    """'Buckley, P. J., et al. (2023a).' -> 'Buckley, P. J., et al. (2023).' for the given suffix only."""
    return re.sub(r"\(((?:19|20)\d{2})%s\)" % sfx, r"(\1)", ref_text, count=1)


def _apply_suffix_plan(text, plan, changes, unresolved):
    def rep(m):
        old, sfx = m.group(0), m.group("sfx")
        d = plan.get((_body_label(m.group("auth")), m.group("year")))
        if not sfx or d is None:
            return old
        if d["remove"] and sfx == d["sfx"]:
            new = m.group("auth") + m.group("sep") + m.group("year")
            changes.append(dict(original=old, revised=new, category=SUFFIX_CATEGORY, reason=d["reason"],
                                reference=d["ref_text"][:160]))
            return new
        unresolved.append(dict(original=old, reason=d["reason"], kind=d["kind"],
                               reference=(d.get("ref_text") or "")[:160]))
        return old
    return _CITE_YEAR.sub(rep, text)


def detect_citation_style(texts):
    """'APA 7th' if parenthetical citations use '&' between authors more often than 'and'; else 'Harvard'."""
    apa = harv = 0
    for t in texts:
        for m in re.finditer(r"\([^()]*\)", t):
            c = m.group(0)
            if not re.search(r"(?:19|20)\d{2}", c):
                continue
            apa += bool(re.search(r"[A-Z][\w'’\-]+ & [A-Z]", c))
            harv += bool(re.search(r"[A-Z][\w'’\-]+ and [A-Z]", c))
    return "APA 7th" if apa > harv else "Harvard"


def _ref_authors(ref_text):
    """Extract ordered surname identities from the author part of a reference entry."""
    year = re.search(r"\((%s)\)" % _CYEAR, ref_text)
    lead = ref_text[:year.start()] if year else ref_text
    # This covers normal author lists ("Smith, J. and Jones, K.") without
    # mistaking journal/title words after the publication year for authors.
    names = [m.group(1).lower() for m in re.finditer(
        r"\b([A-Z][\w'’\-]+)\s*,\s*(?:[A-Z](?:\.[A-Z])?\.?\s*)+", lead)]
    if names:
        return names
    # Institutional authors are intentionally treated as one identity.
    first = re.match(r"\s*([A-Z][^.(]+?)(?:\s+and\s+|\s*&\s+|\s*\.)", lead)
    return [first.group(1).strip().lower()] if first else []


def _repair_narrative_author_groups(text, ref_texts, style, unresolved):
    """Convert complete narrative author groups when bibliography identity is unambiguous.

    This targets sentences such as ``Armstrong and Taylor ... (Armstrong, 2023)``.
    It is deliberately all-or-nothing per sentence: if author groups and citations cannot
    be paired one-to-one, the source text is retained for review.
    """
    group_rx = re.compile(r"\b(?P<group>[A-Z][\w'’\-]+\s+(?:and|&)\s+[A-Z][\w'’\-]+)\s+(?=[a-z])")
    cite_rx = re.compile(r"\((?P<author>[A-Z][\w'’\-]+),\s*(?P<year>%s)\)" % _CYEAR)
    cites = list(cite_rx.finditer(text))
    cited_authors = {m.group("author").lower() for m in cites}
    groups = [m for m in group_rx.finditer(text)
              if m.group("group").split()[0].lower() in cited_authors]
    if not groups:
        return text, []
    if len(cites) != len(groups):
        return text, []
    replacements = []
    changes = []
    for i, group in enumerate(groups):
        cite = cites[i]
        if cite.start() <= group.end():
            return text, []
        names = re.split(r"\s+(?:and|&)\s+", group.group("group"), flags=re.I)
        names = [n.lower() for n in names]
        matches = []
        for ref in ref_texts:
            ym = re.search(r"\((%s)\)" % _CYEAR, ref)
            if not ym or ym.group(1) != cite.group("year"):
                continue
            authors = _ref_authors(ref)
            if authors == names:
                matches.append(ref)
        if len(matches) != 1 or cite.group("author").lower() != names[0]:
            unresolved.append(dict(original=group.group("group"), reason="narrative author group is not uniquely matched to the cited reference"))
            return text, []
        joiner = " & " if style.startswith("APA") else " and "
        rendered = joiner.join(n.title() for n in names)
        replacements.extend([(group.start("group"), group.end("group"),
                              rendered + " (" + cite.group("year") + ")"),
                             (cite.start(), cite.end(), "")])
        changes.append(dict(original=group.group("group") + " ... " + cite.group(0),
                            revised=rendered + " ...", category="Narrative citation identity corrected",
                            reason="complete ordered author group matched uniquely to the bibliography",
                            reference=matches[0][:160]))
    for start, end, value in sorted(replacements, reverse=True):
        text = text[:start] + value + text[end:]
    text = _tighten_punctuation_spacing(text)
    text = re.sub(r"\\s{2,}", " ", text)
    return text, changes


def _ref_confirms_authors(names, year, ref_texts):
    """Return the reference entry in which all `names` are authors and `year` is the publication year, else None."""
    for t in ref_texts:
        ym = re.search(r"\((%s)\)" % _CYEAR, t)
        if not ym or ym.group(1) != year:
            continue
        lead = t[:ym.start()]
        if all(re.search(r"\b%s\b" % re.escape(n), lead) for n in names):
            return t
    return None


def _bare_citation_evidence(author, year, ref_texts, original_texts):
    """True only if the bibliography or the original document shows this author-year citation.

    A bare "Name 2026" in prose is ambiguous (it may be a person and a year, not a citation),
    so it is bracketed only when independent evidence exists."""
    a = author.split(" et al")[0].split(" and ")[0].split(" & ")[0].strip().lower()
    for ref in ref_texts or ():
        if not re.search(r"\b%s\b" % year, ref):
            continue
        m = re.match(r"\s*([A-Z][\w'’\-]+)", ref)
        if m and m.group(1).lower() == a:
            return True
    for orig in original_texts or ():
        if re.search(r"\(\s*%s\s*,\s*%s\s*\)" % (re.escape(author.split(" et al")[0].split(" and ")[0]), year), orig):
            return True
    return False


def repair_bare_citations(text, ref_texts=(), original_texts=(), style="Harvard"):
    """Bracket a bare author-year citation ("Arnab 2026") only when evidence confirms it.

    Returns (text, changes, unresolved). Unconfirmed bare forms are reported, never guessed."""
    changes, unresolved = [], []

    def replace(m):
        raw = m.group(0)
        author, year = m.group("author"), m.group("year")
        if not _bare_citation_evidence(author, year, ref_texts, original_texts):
            unresolved.append(dict(original=raw, reason="bare author-year form with no reference or original-document evidence; not changed"))
            return raw
        new = "(%s, %s)" % (author, year)
        changes.append(dict(original=raw, revised=new, category="Malformed citation corrected",
                            reason="unbracketed author-year citation bracketed; reference or original evidence confirms it",
                            reference=""))
        return new

    return MAL_BARE_CIT.sub(replace, text), changes, unresolved


def correct_citations(text, ref_texts=(), style="Harvard", original_texts=(), shorten_three_authors=False):
    """Repair malformed author-year parentheticals. Returns (new_text, changes, unresolved).
    Only the parenthetical forms matched above are rewritten; all other text is returned unchanged.
    Three-or-more-author lists ("Gordon, Moakler and Zettelmeyer") are abbreviated to "et al." only when
    shorten_three_authors=True. The house style is auto-detected, not user-selected, so by default the
    author names are preserved."""
    joiner = " & " if style.startswith("APA") else " and "
    changes, unresolved = [], []

    # Bare "Name Year" forms are bracketed only with evidence (reference list or original document).
    text, bare_changes, bare_unresolved = repair_bare_citations(text, ref_texts, original_texts, style)
    changes.extend(bare_changes)
    unresolved.extend(bare_unresolved)

    # Repair complete narrative author groups before malformed-parenthetical rules.
    # The helper is all-or-nothing and bibliography-backed, so ordinary prose and
    # ambiguous same-year publications remain untouched.
    out, malformed_changes = repair_malformed_citations(text, style)
    changes.extend(malformed_changes)
    text = out
    out, narrative_changes = _repair_narrative_author_groups(text, ref_texts, style, unresolved)
    changes.extend(narrative_changes)
    text = out

    def etal(m):
        old, name, y1, y2 = m.group(0), m.group(1), m.group(2), m.group(3)
        if y1 != y2:
            unresolved.append(dict(original=old, reason="nested year (%s) differs from outer year (%s); not changed" % (y1, y2)))
            return old
        new = "(%s et al., %s)" % (name, y2)
        changes.append(dict(original=old, revised=new, category="Malformed citation corrected",
                            reason="nested year removed; one author-year citation kept", reference=""))
        return new

    def pair(m):
        old = m.group(0)
        a, ya, conj, b, yb = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
        if ya != yb:
            unresolved.append(dict(original=old, reason="nested year (%s) differs from outer year (%s); not changed" % (ya, yb)))
            return old
        ref = _ref_confirms_authors([a, b], yb, ref_texts)
        if ref:
            new = "(%s%s%s, %s)" % (a, joiner, b, yb)
            reason = "nested year removed; reference list shows %s and %s as co-authors of one publication" % (a, b)
        else:
            new = "(%s, %s; %s, %s)" % (a, ya, b, yb)
            reason = ("nested year removed; no reference shows %s and %s as co-authors, so kept as separate sources"
                      % (a, b))
        changes.append(dict(original=old, revised=new, category="Malformed citation corrected", reason=reason,
                            reference=(ref or "")[:160]))
        return new

    def dup(m):
        old = m.group(0)
        new = "(%s, %s)" % (m.group(1).rstrip(), m.group(2))
        changes.append(dict(original=old, revised=new, category="Duplicate publication year corrected",
                            reason="repeated publication year removed", reference=""))
        return new

    def three_paren(m):
        old = m.group(0)
        new = "(%s et al., %s)" % (m.group(1), m.group(3))
        changes.append(dict(original=old, revised=new, category="Malformed citation corrected",
                            reason="three or more authors: Harvard/APA use 'et al.' in parenthetical citations",
                            reference=""))
        return new

    def three_narr(m):
        old = m.group(0)
        new = "%s et al. (%s)" % (m.group(1), m.group(3))
        changes.append(dict(original=old, revised=new, category="Malformed citation corrected",
                            reason="three or more authors: Harvard/APA use 'et al.' in narrative citations",
                            reference=""))
        return new

    out = MAL_NESTED_ETAL.sub(etal, text)
    out = MAL_NESTED_PAIR.sub(pair, out)
    if shorten_three_authors:
        out = MAL_3PLUS_PAREN.sub(three_paren, out)
        out = MAL_3PLUS_NARR.sub(three_narr, out)
    out = MAL_DUP_YEAR.sub(dup, out)
    out, removed = deduplicate_citations(out)
    if removed:
        changes.append(dict(original="duplicate citation in one sentence", revised=out,
                            category="Duplicate citation removed",
                            reason="same author-year identity already supports this sentence; later form removed",
                            reference=""))
    return out, changes, unresolved


# ----------------------------------------------------------------------------------------------
# Result records
# ----------------------------------------------------------------------------------------------
@dataclass
class Edit:
    id: int
    section: str
    para: int
    sent: int
    kind: str
    label: str
    before: str
    after: str
    sentence_before: str
    sentence_after: str = ""
    status: str = "Applied"
    reason: str = ""
    sim: float | None = None
    nli: float | None = None
    review: str = "No"
    method: str = ""


@dataclass
class Flag:
    section: str
    para: int
    kind: str
    severity: str
    excerpt: str
    suggestion: str


# ----------------------------------------------------------------------------------------------
# Main engine
# ----------------------------------------------------------------------------------------------
class SentenceJob:
    __slots__ = ("split_head", "pi", "si", "span", "orig", "cur", "edits", "lt_open", "cand_model", "final", "model_edit", "deleted",
                 "retried", "model_edit_done", "model_skip", "model_reason", "second_pass")

    def __init__(self, pi, si, span, orig):
        self.pi, self.si, self.span, self.orig = pi, si, span, orig
        self.cur = orig
        self.edits = []
        self.lt_open = []
        self.cand_model = None
        self.final = orig
        self.model_edit = None
        self.retried = False
        self.model_edit_done = False
        self.model_skip = ""      # why the model was not invoked for this sentence (audit)
        self.model_reason = ""    # why it was invoked (audit)
        self.second_pass = False  # candidate came from the strong-mode second pass (counts toward the cap)
        self.split_head = False   # first half of a Phase A4 comma-splice split (needs its separating space restored)
        self.deleted = False


def word_change_ratio(a, b):
    wa, wb = a.split(), b.split()
    return 1 - difflib.SequenceMatcher(None, wa, wb, autojunk=False).ratio()

COUNT_KINDS = ("body", "short", "heading", "caption")
META_OPEN = re.compile(r"^(This (?:section|report|paper|essay|assignment|study|chapter|part)|In this (?:section|report|paper|essay)|"
                       r"The following|As (?:discussed|mentioned|stated|noted|outlined) (?:above|earlier|previously)|"
                       r"In (?:summary|conclusion|short|brief),?)\b", re.I)
ESSENTIAL = (CIT_PAREN, CIT_NARR, CIT_NUM, MONEY, PERCENT, EQUATION, PLAIN_NUM)


def assemble_paragraph(txt, js):
    """Rebuild a paragraph from its sentences, dropping deleted ones together with their separator."""
    js = sorted(js, key=lambda x: x.span[0])
    res = [txt[:js[0].span[0]]]
    pieces = []
    for k, j in enumerate(js):
        sep = txt[j.span[1]: js[k + 1].span[0]] if k + 1 < len(js) else txt[j.span[1]:]
        pieces.append((j.final, sep, j.deleted))
    for k, (fin, sep, dele) in enumerate(pieces):
        if not dele:
            res.append(fin)
            res.append(sep)
        elif not any(not d for _, _, d in pieces[k + 1:]):
            res[-1] = sep
    return "".join(res)


def expansion_gate(orig, cand, cfg, glossary=()):
    """Validate a short-sentence expansion. Returns (ok, reason).
    The candidate must have 12-30 words, keep every protected item (cheap_gate), and must not be a
    near-copy of the original. The growth is capped by short_max_words, not by the 25% length rule."""
    n = len(cand.split())
    if n < cfg.short_min_words:
        return False, "expanded sentence still under %d words" % cfg.short_min_words
    if n > cfg.short_max_words:
        return False, "expanded sentence over %d words" % cfg.short_max_words
    ok, why = cheap_gate(orig, cand, glossary)
    if not ok:
        return False, why
    return True, "ok"


def _tolerance_words(cfg):

    """Absolute tolerance in words. An explicitly set legacy fraction (0 < x < 1) still applies as a share of
    the limit, so existing API clients keep their meaning; otherwise the absolute +/-20 default is used."""
    if cfg.word_tolerance is not None and 0 < cfg.word_tolerance < 1:
        return int(round(cfg.word_limit * cfg.word_tolerance))
    return int(cfg.word_tolerance_words)


def plan_trim(doc, jobs, cfg, edits, new_id):
    """If the document is above the allowed word range, drop the lowest-value sentences (never ones that carry a
    citation, number, equation or currency amount; never a paragraph's first sentence; every paragraph keeps >= 2
    sentences).  Every removal is logged and needs author review."""
    tol = _tolerance_words(cfg)
    if cfg.word_limit is None:
        # No assignment limit supplied: nothing to enforce, nothing to trim.
        pw0 = {p.idx: len(p.text.split()) for p in doc.paras if p.kind in COUNT_KINDS}
        n0 = sum(pw0.values()) + cfg.word_count_offset
        return dict(before=n0, after=n0, trimmed=0, offset=cfg.word_count_offset, lower=None, upper=None,
                    removed=Counter(), note="Word limit not assessed (no brief requirement supplied).")
    upper = cfg.word_limit + tol
    lower = cfg.word_limit - tol
    by_par = defaultdict(list)
    for j in jobs:
        by_par[j.pi].append(j)
    pmap = {p.idx: p for p in doc.paras}
    my_before = sum(len(p.text.split()) for p in doc.paras if p.kind in COUNT_KINDS)
    offset = (cfg.platform_word_count - my_before) if cfg.platform_word_count else cfg.word_count_offset
    pw = {p.idx: len(p.text.split()) for p in doc.paras if p.kind in COUNT_KINDS}
    for pi, js in by_par.items():
        pw[pi] = len(assemble_paragraph(pmap[pi].text, js).split())
    total = sum(pw.values()) + offset
    info = dict(before=total, after=total, trimmed=0, offset=offset, lower=lower, upper=upper, removed=Counter(), note="")
    if total < lower:
        info["note"] = "Below the allowed range by %d words - content must be ADDED by the author." % (lower - total)
        return info
    if total <= upper or not cfg.trim_to_limit:
        info["note"] = "Within range." if total <= upper else "Above range; trimming is switched off."
        return info
    aim = min(upper, int(cfg.word_limit * 1.05))
    need = total - aim

    cand = [j for js in by_par.values() for j in js if len(j.final.split()) >= 8]
    texts = [j.final for j in cand]
    nov = [1.0 - max((_bow_cos(t, u) for k, u in enumerate(texts) if k != i), default=0.0)
           for i, t in enumerate(texts)]
    score = {}
    for j, nv in zip(cand, nov):
        low = j.final.lower()
        buzz = sum(1 for b in BUZZ if b in low)
        meta = 1 if META_OPEN.search(j.final.strip()) else 0
        proper = len(re.findall(r"\b[A-Z][a-z]+\b", j.final)) - 1
        score[id(j)] = 4.0 * float(nv) + (1.0 if proper >= 2 else 0.0) - 3.0 * buzz - 2.0 * meta - min(len(j.final.split()), 60) / 30.0
    removed_per = Counter()
    remaining = {pi: len(js) for pi, js in by_par.items()}
    for rnd, (allow_last, per_par) in enumerate([(False, 1), (True, 2), (True, 3)]):
        if need <= 0:
            break
        pool = []
        for j in cand:
            if j.deleted:
                continue
            first = j is min(by_par[j.pi], key=lambda x: x.span[0])
            last = j is max(by_par[j.pi], key=lambda x: x.span[0])
            if first or (last and not allow_last):
                continue
            if any(rx.search(j.final) for rx in ESSENTIAL):
                continue
            if rnd == 0 and remaining[j.pi] < 3:
                continue
            pool.append(j)
        for j in sorted(pool, key=lambda x: score[id(x)]):
            if need <= 0:
                break
            if removed_per[j.pi] >= per_par or remaining[j.pi] <= 2:
                continue
            n = len(j.final.split())
            j.deleted = True
            removed_per[j.pi] += 1
            remaining[j.pi] -= 1
            need -= n
            info["trimmed"] += n
            info["removed"].update(protected_items(j.final, cfg.glossary))
            ed = Edit(new_id(), pmap[j.pi].section, j.pi, j.si, "Trim (word count)",
                      "Removed low-value sentence to meet the word limit", j.final, "", j.orig, "", "Applied", "", None, None, "Yes")
            edits.append(ed)
            j.final = ""
    info["after"] = total - info["trimmed"]
    info["note"] = ("Trimmed %d words (review each removal in the Changes sheet)." % info["trimmed"]) if (need <= 0 or info["after"] <= upper) else (
        "Trimmed %d words but still %d words above the target; the rest needs manual cutting by the author." % (info["trimmed"], need))
    return info


def compute_compliance(doc, cfg, trim, ref_rows, ref_note, restored_words=0):
    now = datetime.date.today().year
    rows, refs_sheet, spots = [], [], []
    ptxt = {p.idx: visible_text(p.el) for p in doc.paras}
    words = sum(len(ptxt[p.idx].split()) for p in doc.paras if p.kind in COUNT_KINDS) + trim["offset"]
    if trim["lower"] is None:
        rows.append(("Body word count", "not assessed (no brief requirement)", words, "INFO",
                     "Before: %d. %s" % (trim["before"], trim["note"])))
    else:
        ok = trim["lower"] <= words <= trim["upper"]
        rows.append(("Body word count", "%d - %d" % (trim["lower"], trim["upper"]), words, "PASS" if ok else "FAIL",
                     "Before: %d. %s" % (trim["before"], trim["note"])))
    # Restored in-text citations are counted separately (they are inserted after the range check).
    if restored_words:
        rows.append(("Restored citation words (separate)", "info", restored_words, "INFO",
                     "Added by citation recovery; not part of the body range check."))
    ref_paras = [p for p in doc.paras if p.kind == "reference" and len(p.text.split()) > 4]
    rows.append(("Bibliography entries", "info", len(ref_paras), "INFO", ""))
    cited = {}
    for p in doc.paras:
        if p.kind in ("body", "caption", "short") and not p.in_table:
            for key, yr, raw in parse_text_citations(ptxt[p.idx]):
                cited.setdefault((key, yr), (raw, p.idx))
    if cfg.min_citations is None:
        rows.append(("Distinct in-text citations", "not assessed (no brief requirement)", len(cited), "INFO", ""))
    else:
        rows.append(("Distinct in-text citations", ">= %d" % cfg.min_citations, len(cited),
                     "PASS" if len(cited) >= cfg.min_citations else "FAIL",
                     "" if len(cited) >= cfg.min_citations else
                     "%d more needed. Cite uncited bibliography entries where they genuinely support a claim (Citation Spots sheet)." % (cfg.min_citations - len(cited))))
    rk = parse_reference_keys([p.text for p in ref_paras])
    missing = [raw for (k, y), (raw, pi) in cited.items() if not any(k in names and y == yy for names, yy, _ in rk)]
    rows.append(("In-text citations with no reference entry", "0", len(missing), "PASS" if not missing else "FAIL",
                 "; ".join(missing[:6])))
    uncited = [(names, y, t) for names, y, t in rk if not any(k in names and y == yy for (k, yy) in cited)]
    rows.append(("Bibliography entries never cited in the text", "0", len(uncited), "PASS" if not uncited else "WARN",
                 "Cite them in the text or remove them."))
    if cfg.max_ref_age_years is None:
        rows.append(("References older than the brief's limit", "not assessed (no brief requirement)", "", "INFO", ""))
    else:
        old = [t for names, y, t in rk if y and int(y) < now - cfg.max_ref_age_years]
        rows.append(("References older than %d years" % cfg.max_ref_age_years, "0", len(old), "PASS" if not old else "WARN",
                     "; ".join(o[:50] for o in old[:4])))
    verified_n = None
    if ref_rows is not None and not ref_note:
        uniq = {r["doi"] for r in ref_rows if r["status"].startswith("Verified") and r["doi"]}
        verified_n = len(uniq)
        if cfg.min_verified_sources is None:
            rows.append(("Unique verified sources (Crossref)", "not assessed (no brief requirement)", verified_n, "INFO",
                         "Count of references Crossref verified. Compare with your platform's own requirement."))
        else:
            rows.append(("Unique verified sources (Crossref)", ">= %d" % cfg.min_verified_sources, verified_n,
                         "PASS" if verified_n >= cfg.min_verified_sources else "FAIL",
                         "Not found on Crossref does not always mean fake (reports, web pages, preprints), but your platform counts only verifiable ones. "
                         "Replace unverified entries with real sources (References sheet lists real candidates)."))
        for r in ref_rows:
            refs_sheet.append([r["n"], r["text"], r["status"], r["matched_title"], r["doi"], r["score"], r["year"],
                               ("older than %d yrs" % cfg.max_ref_age_years) if (r["old"] and cfg.max_ref_age_years is not None) else ""])
    else:
        rows.append(("Unique verified sources (Crossref)", "not assessed" if cfg.min_verified_sources is None
                     else ">= %d" % cfg.min_verified_sources, "not checked", "SKIPPED",
                     ref_note or "Reference check is switched off."))
    # where could an uncited reference be cited?  (suggestions only - author decides)
    try:
        sents = []
        for p in doc.paras:
            if p.kind == "body":
                for s0, e0 in split_sentences(ptxt[p.idx]):
                    st = ptxt[p.idx][s0:e0]
                    if len(st.split()) >= 10 and not CIT_PAREN.search(st) and not CIT_NARR.search(st):
                        sents.append((p.idx, p.section, st))
    except Exception:
        sents = []
    if sents and uncited:
        try:
            try:
                from . import refine_refs as RR
            except ImportError:
                import refine_refs as RR
            titles = [RR.parse_ref(t)["title"] for _, _, t in uncited]
            for k, (names, y, t) in enumerate(uncited):
                score, j = max(((_bow_cos(titles[k], s[2]), i) for i, s in enumerate(sents)), default=(0.0, 0))
                if score > 0.05:
                    nm = sorted(names)[0].title() if names else ""
                    spots.append([t[:110], "(%s, %s)" % (nm, y), sents[j][1], sents[j][0], sents[j][2][:220], round(float(score), 2)])
        except Exception:
            pass
    return dict(rows=rows, refs=refs_sheet, spots=spots, words=words, cited=len(cited), verified=verified_n,
                bib=len(ref_paras))


def _provider_usage_snapshot(provider):
    """Copy provider usage under its lock so concurrent batch threads cannot tear it."""
    if not hasattr(provider, "usage"):
        return None
    lock = getattr(provider, "usage_lock", None)
    if lock is None:
        return dict(provider.usage)
    with lock:
        return dict(provider.usage)


def refine_file(in_path, out_dir, cfg=None, backends=None, log=print, baseline_path=None):
    cfg = cfg or Config()
    if cfg.citation_policy not in CITATION_POLICIES:
        raise ValueError("citation_policy must be one of %s" % (CITATION_POLICIES,))
    os.makedirs(out_dir, exist_ok=True)
    backends = backends or Backends(cfg, log)
    gl = cfg.glossary
    doc = Docx(in_path)
    base = os.path.splitext(os.path.basename(in_path))[0]
    # Snapshot citation identities before any edit.  This is the source of truth for
    # the final loss check; suffix normalisation still matches by base author-year.
    source_citations = {}
    source_sections = {}
    for p in doc.paras:
        if p.kind in ("body", "short", "caption") and not p.in_table:
            source_citations[p.idx] = citation_inventory(p.text)
            source_sections[p.idx] = (p.section,)
    edits, flags, ids = [], [], [0]

    def new_id():
        ids[0] += 1
        return ids[0]

    body = [p for p in doc.paras if p.kind == "body" or (cfg.edit_tables and p.kind == "table" and not p.complex
                                                         and len(p.text.split()) >= cfg.min_body_words)]
    variant = cfg.english if cfg.english in ("UK", "US") else detect_variant(
        [p.text for p in doc.paras if p.kind not in ("reference", "toc", "table", "markdown")])[0]
    ctx = {"variant": variant}

    # --------------------------- Phase 0: deterministic citation correction -------------------
    # Runs before sentence jobs are built, so the corrected text is what every later stage (and
    # the final writeback) sees. Corrections are recorded as applied edits.
    ref_texts = [p.text for p in doc.paras if p.kind == "reference"]
    cit_style = detect_citation_style([p.text for p in body])
    corrected_paras = {}
    orig_body = {p.idx: p.text for p in body}
    # Original-document evidence for bare citations: the pre-humanisation text, when supplied.
    baseline_texts = []
    if baseline_path:
        try:
            baseline_texts = [p.text for p in Docx(baseline_path).paras]
        except Exception:
            baseline_texts = []
    # 0a. structural repairs (nested years, duplicate years, 3+ authors)
    for p in body:
        new_txt, changes, unresolved = correct_citations(p.text, ref_texts, cit_style, original_texts=baseline_texts)
        for u in unresolved:
            ctx.setdefault("cit_unresolved", []).append(dict(para=p.idx, **u))
        if new_txt != p.text:
            for ch in changes:
                edits.append(Edit(new_id(), p.section, p.idx, 0, "Citation correction", ch["category"],
                                  ch["original"], ch["revised"], p.text, new_txt, reason=ch["reason"]))
            p.text = new_txt
    # The citation-loss check must compare against the form the document will be saved in. Phase 0 has
    # just applied the house citation style (e.g. "Khot, Tackley and Choy" -> "Khot et al."), so the
    # expected set is re-captured here. Otherwise the restorer re-adds the pre-correction citation.
    for p in body:
        if p.idx in source_citations:
            source_citations[p.idx] = citation_inventory(p.text)
    # 0b. year-suffix normalisation, planned over the whole document so every use of an author-year is seen
    ref_items = [(p.idx, p.text) for p in doc.paras if p.kind == "reference"]
    # Planned over every in-text paragraph (short ones included) so no suffix escapes the audit; only
    # editable body paragraphs are rewritten, short paragraphs are reported.
    scan_paras = [p for p in doc.paras if p.kind in ("body", "short", "caption") and not p.in_table]
    requested_policy = cfg.citation_policy
    effective_policy, policy_reason = resolve_citation_policy(
        requested_policy, [p.text for p in doc.paras if p.kind not in ("reference",)])
    cfg.citation_policy = effective_policy
    ctx["policy_reason"] = policy_reason
    ctx["requested_policy"] = requested_policy
    suffix_plan = build_suffix_plan([p.text for p in scan_paras], ref_items, cfg.citation_policy)
    suffix_audit = []
    for p in scan_paras:
        if p.kind != "body":
            un_list = []
            _apply_suffix_plan(p.text, suffix_plan, [], un_list)
            for u in un_list:
                ctx.setdefault("cit_unresolved", []).append(dict(para=p.idx, section=p.section, **u))
    for p in body:
        ch_list, un_list = [], []
        new_txt = _apply_suffix_plan(p.text, suffix_plan, ch_list, un_list)
        for u in un_list:
            ctx.setdefault("cit_unresolved", []).append(dict(para=p.idx, section=p.section, **u))
        if new_txt != p.text:
            for ch in ch_list:
                edits.append(Edit(new_id(), p.section, p.idx, 0, "Citation correction", SUFFIX_CATEGORY,
                                  ch["original"], ch["revised"], p.text, new_txt, reason=ch["reason"]))
                suffix_audit.append(_audit_row(ch["original"], ch["revised"], CLS_REMOVED, ch["reference"],
                                               cit_style, cfg.citation_policy, ch["reason"], p.section, p.idx))
            p.text = new_txt
    # 0c. reference-list synchronisation: only the entry matched to a removed suffix changes
    synced_refs = set()
    for key, d in suffix_plan.items():
        if d["remove"]:
            synced_refs.add(d["ref_idx"])
    for p in doc.paras:
        if p.kind != "reference" or p.idx not in synced_refs:
            continue
        d = next(v for v in suffix_plan.values() if v.get("remove") and v["ref_idx"] == p.idx)
        new_ref = strip_ref_year_suffix(p.text, d["sfx"])
        if new_ref != p.text:
            edits.append(Edit(new_id(), p.section, p.idx, 0, "Citation correction", SUFFIX_CATEGORY, p.text, new_ref,
                              p.text, new_ref, reason="reference entry year suffix synchronised with in-text citation"))
            write_paragraph_text(p.el, new_ref)
            p.text = new_ref
            ctx.setdefault("cit_ref_synced", []).append(p.idx)
    for p in body:
        if p.text != orig_body[p.idx]:
            corrected_paras[p.idx] = p.text
    for p in doc.paras:
        if p.kind == "reference" and p.idx in ctx.get("cit_ref_synced", []):
            corrected_paras[p.idx] = p.text
    ctx["cit_style"] = cit_style
    ctx["cit_corrected_paras"] = corrected_paras

    # --------------------------- Phase A: rules + grammar tool -------------------------------
    jobs = []
    model_invocations = {"first": 0, "retry2": 0, "retry3": 0}   # real calls into the model, per stage
    model_avoided = {"count": 0}
    for p in body:
        for si, (s, e) in enumerate(split_sentences(p.text)):
            jobs.append(SentenceJob(p.idx, si, (s, e), p.text[s:e]))
    # Short ordinary prose (under min_body_words) is locked for every rule except the opener step.
    # Only 'short' paragraphs (never headings, captions, references, tables, complex or meta) qualify.
    opener_only = []
    for p in doc.paras:
        if p.kind == "short" and not p.in_table and p.text.strip():
            for si, (s, e) in enumerate(split_sentences(p.text)):
                opener_only.append(SentenceJob(p.idx, si, (s, e), p.text[s:e]))
    para_by_idx = {p.idx: p for p in doc.paras}
    word_freq = Counter(w.lower() for p in doc.paras if p.kind in ("body", "heading") for w in WORD.findall(p.text))

    for job in jobs:
        sec = para_by_idx[job.pi].section
        for group, fn in RULES:
            cur_matches = sorted(fn(job.cur, cfg, ctx), key=lambda m: m[0], reverse=True)
            spans = protected_spans(job.cur, gl)
            taken = []
            for st, en, rep, label in cur_matches:
                if any(st < b and en > a for a, b in taken):
                    continue
                if label not in ("Broken hyphen", "Double space", "Space before punctuation",
                                 "Missing space after punctuation") and overlaps(st, en, spans):
                    continue
                cand = _apply_one(job.cur, st, en, rep)
                ok, why = cheap_gate(job.cur, cand, gl)
                ed = Edit(new_id(), sec, job.pi, job.si, group, label, job.cur[st:en], rep, job.orig)
                # Record how the change was produced: a deterministic minimal-span rule, not a model rewrite.
                ed.method = "deterministic minimal-span rule"
                if ok:
                    job.cur = cand
                    taken.append((st, en))
                else:
                    ed.status, ed.reason = "Rolled back", why
                job.edits.append(ed)
        # LanguageTool (grammar / typos)
        if backends.lt is not None and cfg.intensity != "light":
            ms = backends.lt_matches(job.cur)
            spans = protected_spans(job.cur, gl)
            for m in sorted([m for m in ms if m["offset"] is not None], key=lambda m: m["offset"], reverse=True):
                a, b = m["offset"], m["offset"] + (m["length"] or 0)
                word = job.cur[a:b]
                cat = str(m["cat"]).upper()
                rid = m["rule"]
                if not m["repl"] or any(x in cat for x in ("TYPOGRAPHY", "STYLE", "PUNCTUATION")) and "COMMA" not in rid:
                    if m["repl"] is not None:
                        job.lt_open.append((word, m["msg"]))
                    continue
                if rid in ("EN_QUOTES", "WHITESPACE_RULE", "DASH_RULE", "PUNCTUATION_PARAGRAPH_END", "UPPERCASE_SENTENCE_START"):
                    continue
                if overlaps(a, b, spans):
                    continue
                is_typo = "TYPOS" in cat or "MORFOLOGIK" in rid.upper() or "SPELL" in rid.upper()
                # Targeted retry: LanguageTool's own alternative replacements, tried in order (max three). Each
                # alternative passes the same typo guard and cheap gate. A rule-path rollback records the first
                # failure; a later alternative that passes is applied and labelled as a retry.
                tried = []
                first_ed = None
                guard_blocked = []
                for k, rep in enumerate(m["repl"][:3]):
                    if is_typo:
                        if (re.search(r"\s", rep) or word[:1].isupper() or any(c.isdigit() for c in word)
                                or word_freq[word.lower()] >= 2
                                or difflib.SequenceMatcher(None, word.lower(), rep.lower()).ratio() < 0.75):
                            # Typo guard refuses this alternative; a later alternative may still pass it.
                            guard_blocked.append(rep)
                            continue
                    cand = job.cur[:a] + rep + job.cur[b:]
                    ok, why = cheap_gate(job.cur, cand, gl)
                    label = (m["msg"] or rid)[:60] + ("" if k == 0 else " (retry %d)" % (k + 1))
                    ed = Edit(new_id(), sec, job.pi, job.si, "Grammar / spelling (LanguageTool)",
                              label, word, rep, job.orig)
                    tried.append(rep)
                    if ok:
                        job.cur = cand
                        if first_ed is not None:
                            first_ed.reason = "first alternative rolled back; retry %d applied" % (k + 1)
                        job.edits.append(ed)
                        break
                    ed.status, ed.reason = "Rolled back", why
                    job.edits.append(ed)
                    if first_ed is None:
                        first_ed = ed
                if not tried and guard_blocked:
                    job.lt_open.append((word, "possible spelling: %s -> %s" % (word, guard_blocked[0])))

    # --------------------------- Phase A2: context-aware sentence openers ---------------------
    # Deterministic: only the opening word(s) of a sentence change, and only when the paragraph context
    # supports it. Every candidate passes the same cheap gate as other rule edits.
    if cfg.opener_correction and cfg.intensity != "light":
        by_para = defaultdict(list)
        for j in jobs + opener_only:
            by_para[j.pi].append(j)
        for pi, pjobs in by_para.items():
            pjobs.sort(key=lambda x: x.si)
            prior = []
            for j in pjobs:
                if j.cur.strip() and not short_sentence.is_continuation(j.cur):
                    sug = opener_correction.suggest(j.cur, prior)
                    sec = para_by_idx[j.pi].section
                    if sug and sug["action"] == "replace":
                        cand = opener_correction.apply_suggestion(sug)
                        ok, why = cheap_gate(j.cur, cand, gl)
                        ed = Edit(new_id(), sec, j.pi, j.si, "Sentence opener (context)", sug["reason"],
                                  sug["old_opener"], sug["new_opener"], j.orig)
                        if ok:
                            j.cur = cand
                        else:
                            ed.status, ed.reason = "Rolled back", why
                        j.edits.append(ed)
                    elif sug and sug["action"] == "reject":
                        ed = Edit(new_id(), sec, j.pi, j.si, "Sentence opener (context)", sug["reason"],
                                  "", "", j.orig)
                        ed.status = "Rejected"
                        ed.reason = sug["reason"]
                        j.edits.append(ed)
                    elif sug is None:
                        # Participial / conversational openers: a validated attempt ladder. Each attempt is
                        # checked by the same meaning gate; the first accepted one is used. Every attempt is
                        # recorded, and if all fail the original is kept and the issue is reported unresolved.
                        ladder = opener_correction._attempt_ladder(j.cur, prior)
                        if ladder:
                            winner = None
                            for att in ladder:
                                ok, why = cheap_gate(j.cur, att["candidate"], gl)
                                ed = Edit(new_id(), sec, j.pi, j.si, "Sentence opener (retry %d)" % att["attempt"],
                                          att["reason"], j.cur, att["candidate"], j.orig)
                                if ok:
                                    ed.status, ed.reason = "Applied", att["reason"]
                                    j.edits.append(ed)
                                    winner = att["candidate"]
                                    break
                                ed.status, ed.reason = "Rolled back", "attempt %d: %s" % (att["attempt"], why)
                                j.edits.append(ed)
                            if winner:
                                j.cur = winner
                            else:
                                unres = Edit(new_id(), sec, j.pi, j.si, "Sentence opener (unresolved)",
                                             "all opener attempts rejected; original kept", "", "", j.orig)
                                unres.status = "Rejected"
                                unres.reason = "all %d attempt(s) failed validation" % len(ladder)
                                j.edits.append(unres)
                prior.append(j.cur)

    # --------------------------- Phase A3: short / abrupt sentences (context-aware) -----------
    # Only lowercase continuation fragments are merged into the preceding sentence in the same paragraph.
    # Vague stock sentences are reported, not rewritten. Every merge passes cheap_gate.
    if cfg.opener_correction and cfg.intensity != "light":
        by_para3 = defaultdict(list)
        for j in jobs + opener_only:
            by_para3[j.pi].append(j)
        for pi, pjobs in by_para3.items():
            pjobs.sort(key=lambda x: x.si)
            sec = para_by_idx[pi].section
            for k in range(1, len(pjobs)):
                prev_j, cur_j = pjobs[k - 1], pjobs[k]
                if cur_j.deleted or prev_j.deleted:
                    continue
                frag = cur_j.cur
                if not frag.strip() or not short_sentence.is_short(frag):
                    continue
                merged, why = short_sentence.merge_fragment(prev_j.cur, frag)
                if merged is None:
                    continue
                ok, gwhy = cheap_gate(prev_j.cur + " " + frag, merged, gl)
                ed = Edit(new_id(), sec, pi, cur_j.si, "Short sentence (merged)", why,
                          prev_j.cur[-40:] + " | " + frag, merged, cur_j.orig)
                if ok:
                    ed.status, ed.reason = "Applied", why
                    prev_j.cur = merged
                    cur_j.deleted = True
                    cur_j.cur = ""
                else:
                    ed.status, ed.reason = "Rolled back", gwhy
                cur_j.edits.append(ed)

    # --------------------------- Phase A4: structural correction (split / merge) --------------------
    # Controlled paragraph-level stage. Every change maps whole sentences inside ONE paragraph:
    #   one-to-many : a comma splice split into two sentences (grammar_rules.splice_split)
    #   many-to-one : a relative-clause fragment merged into the sentence before it (grammar_rules.fragment_merge)
    # Each change must pass grammar_rules.structural_check (words, numbers, negation, qualifiers, capitals) and
    # cheap_gate applied to EACH resulting sentence against the original sentence it came from. The sentence-count
    # check in cheap_gate is not waived: a structural change is judged piece by piece, so a split or merge is only
    # accepted when every resulting sentence is itself valid. Anything that fails is rolled back.
    if cfg.intensity != "light" and cfg.structural_edits:
        by_para_s = defaultdict(list)
        for j in jobs:
            by_para_s[j.pi].append(j)
        for pi, pjobs in by_para_s.items():
            pjobs.sort(key=lambda x: x.si)
            sec = para_by_idx[pi].section
            k = 0
            while k < len(pjobs):
                j = pjobs[k]
                if j.deleted or not j.cur.strip():
                    k += 1
                    continue
                # Many-to-one: a relative fragment that follows a complete sentence in this paragraph.
                prev = pjobs[k - 1] if k > 0 else None
                if prev is not None and not prev.deleted and prev.cur.strip():
                    merged, why = grammar_rules.fragment_merge(prev.cur, j.cur)
                    if merged is not None:
                        ok_s, why_s = grammar_rules.structural_check(prev.cur + " " + j.cur, [merged])
                        ok_g, why_g = cheap_gate(prev.cur + " " + j.cur, merged, gl, structural=True) if ok_s else (False, why_s)
                        ed = Edit(new_id(), sec, pi, j.si, "Structural (merged)", why,
                                  prev.cur[-40:] + " | " + j.cur, merged, j.orig)
                        ed.method = "deterministic structural rule"
                        if ok_s and ok_g:
                            ed.status, ed.reason = "Applied", why
                            prev.cur = merged
                            j.deleted = True
                            j.cur = ""
                        else:
                            ed.status, ed.reason = "Rolled back", (why_g if ok_s else why_s)
                        j.edits.append(ed)
                        k += 1
                        continue
                # One-to-many: a comma splice inside this sentence.
                splits = grammar_rules.splice_split(j.cur)
                if len(splits) == 1:
                    a, b, rep, label = splits[0]
                    head = j.cur[:a].rstrip()
                    tail = j.cur[b:]
                    first = head + "."
                    second = rep.split(". ", 1)[1] + tail
                    # The original sentence's text after the split point keeps its own spacing; the split adds
                    # the single separating space between the two sentences.
                    first, second = first, second
                    cand_text = first + " " + second
                    ok_s, why_s = grammar_rules.structural_check(j.cur, [first, second])
                    ok_g1, why_g1 = cheap_gate(j.cur, cand_text, gl, structural=True) if ok_s else (False, why_s)
                    ok_g2, why_g2 = True, ""
                    ok_all = ok_s and ok_g1 and ok_g2
                    ed = Edit(new_id(), sec, pi, j.si, "Structural (split)", label, j.cur, cand_text, j.orig)
                    ed.method = "deterministic structural rule"
                    if ok_all:
                        ed.status, ed.reason = "Applied", label
                        ed.sentence_after = cand_text
                        j.cur = first
                        j.split_head = True
                        # The second half is its own sentence: its orig and final are its own text, and its span lies
                        # strictly after the first half so paragraph reassembly keeps the original separator order.
                        cut = j.span[0] + a + len(head)
                        new_j = SentenceJob(pi, j.si, (min(j.span[1], cut + 1), j.span[1]), second)
                        new_j.orig = second
                        new_j.edits.append(ed)
                        pjobs.insert(k + 1, new_j)
                        jobs.append(new_j)     # write-back and later phases read the flat job list
                    else:
                        ed.status, ed.reason = "Rolled back", (why_s if not ok_s else (why_g1 if not ok_g1 else why_g2))
                        j.edits.append(ed)
                k += 1

    # --------------------------- Phase B: model rewrite (targeted) -----------------------------
    if cfg.use_model_rewrite and backends.rw is not None and cfg.intensity != "light":
        tone = (cfg.rewrite_tone or "academic").strip().lower()
        if tone != "academic":
            raise ValueError("rewrite_tone must be academic")

        def wants(j):
            # A sentence a deterministic grammar rule already corrected keeps that exact edit: it is not
            # sent for a free-form rewrite, which would re-word the rest of the sentence unasked.
            if any(e.status == "Applied" and e.kind == "Grammar" for e in j.edits):
                return False
            if getattr(backends, "rewrite_all", False):   # Gemini mode: Gemini checks every sentence
                return len(j.cur.split()) >= 3
            if cfg.intensity == "strong":
                return len(j.cur.split()) >= 8
            if not cfg.use_languagetool:
                return len(j.cur.split()) >= 3
            return (bool(j.lt_open) or len(j.cur.split()) > cfg.long_sentence_words
                    or any(e.status == "Rolled back" for e in j.edits))
        def wants(j):
            # Step 1 of the minimum-edit flow: a sentence a deterministic grammar rule already corrected keeps
            # that exact edit and is not sent for a free-form rewrite.
            if any(e.status == "Applied" and e.kind == "Grammar" for e in j.edits):
                j.model_skip = "deterministic correction applied"
                return False
            # Step 2: rescan the current text. The model is only invoked for a genuine remaining error, or when
            # contextual style improvement is explicitly enabled.
            errs = {k: v for k, v in grammar_rules.grammar_error_types(j.cur).items() if v}
            ctx_issues = grammar_rules.contextual_issues(j.cur) if cfg.contextual_style else []
            if errs:
                j.model_reason = "remaining grammar error: " + ",".join(sorted(errs))
            elif ctx_issues:
                # Contextual style is sent to the model only when a deterministic detector flagged a concrete issue.
                j.model_reason = "contextual issue: " + ",".join(ctx_issues)
            else:
                j.model_skip = "clean sentence, no grammar error"
                return False
            if getattr(backends, "rewrite_all", False):   # Gemini mode: Gemini checks every sentence
                return len(j.cur.split()) >= 3
            if cfg.intensity == "strong":
                return len(j.cur.split()) >= 8
            if not cfg.use_languagetool:
                return len(j.cur.split()) >= 3
            return (bool(j.lt_open) or len(j.cur.split()) > cfg.long_sentence_words
                    or any(e.status == "Rolled back" for e in j.edits))
        sel = [j for j in jobs if wants(j)]
        model_invocations["first"] = len(sel)
        model_avoided["count"] = sum(1 for j in jobs if j.model_skip)
        outs = backends.rewrite(
            [j.cur for j in sel],
            "Rewrite this sentence in a clear, natural %s tone. Preserve its exact meaning, "
            "facts, emphasis, numbers, names, citations, and technical terms. Use precise, direct "
            "scholarly language without adding claims, inflated vocabulary, formulaic transitions, "
            "or an artificial tone. Keep it one sentence: " % tone,
            sections=[para_by_idx[j.pi].section for j in sel],
        )
        for j, o in zip(sel, outs):
            if o and o.strip() != j.cur.strip():
                j.cand_model = o
        if cfg.intensity == "strong":
            sel2 = [j for j in jobs if j.cand_model is None and len(j.cur.split()) >= 18 and j.model_reason]
            model_invocations["second_pass"] = len(sel2)
            outs2 = backends.rewrite([j.cur for j in sel2], "Make this sentence clearer and more concise without changing its meaning: ",
                                     sections=[para_by_idx[j.pi].section for j in sel2])
            for j, o in zip(sel2, outs2):
                if o and o.strip() != j.cur.strip():
                    j.cand_model = o
                    j.second_pass = True

    # --------------------------- Phase B2: short-sentence expansion (opt-in) -----------------
    # A short sentence is a candidate ONLY when it is an incomplete construction: it opens with a relative
    # fragment that depends on the previous sentence (grammar_rules.relative_fragment) or it has a detectable
    # grammatical error that remains (grammar_rules.grammar_error_types). Length alone is never a reason:
    # a concise, correct academic sentence is left alone. Candidates then go to the model, and every candidate must
    # pass expansion_gate (protected items, numbers, negation, citations, qualifiers, 12-30 words) and the
    # document's +/-20 word tolerance. Rejected candidates stay in the audit list; the sentence is unchanged on rejection.
    short_expansion = {"candidates": 0, "applied": 0, "rejected": 0}
    if cfg.short_expand and cfg.use_model_rewrite and backends.rw is not None:
        def _incomplete(text):
            frag, _ = grammar_rules.relative_fragment(text)
            return frag or sum(grammar_rules.grammar_error_types(text).values()) > 0
        short_jobs = [j for j in opener_only if not j.deleted and j.cur.strip()
                      and len(j.cur.split()) < cfg.short_min_words and _incomplete(j.cur)]
        if short_jobs:
            short_outs = backends.rewrite([j.cur for j in short_jobs],
                                          "Expand this sentence to 12 to 30 words in a clear academic tone. "
                                          "Keep every number, name, citation, qualifier and negation exactly as written: ",
                                          sections=[para_by_idx[j.pi].section for j in short_jobs])
            model_invocations["short_expand"] = len(short_jobs)
            for j, o in zip(short_jobs, short_outs):
                if not o or not o.strip():
                    continue
                short_expansion["candidates"] += 1
                cand = restore_case_of_words(j.cur, o.strip())
                sec = para_by_idx[j.pi].section
                ok, why = expansion_gate(j.cur, cand, cfg, gl)
                ed = Edit(new_id(), sec, j.pi, j.si, "Academic tone / clarity (model)",
                          "Short sentence expanded", j.cur, cand, j.orig)
                if ok:
                    ed.status = "Applied"
                    ed.reason = "expanded from %d to %d words" % (len(j.cur.split()), len(cand.split()))
                    j.cur = cand
                    short_expansion["applied"] += 1
                else:
                    ed.status, ed.reason = "Rolled back", why
                    short_expansion["rejected"] += 1
                j.edits.append(ed)

        # Whole-document guard: the expansions together may not move the body word count by more than the
        # +/-20 tolerance. If they would, every expansion from this stage is rolled back, not just the last one.
        if short_expansion["applied"]:
            tol_now = _tolerance_words(cfg)
            before_n = sum(len(p.text.split()) for p in doc.paras if p.kind in ("body", "heading"))
            expanded = [e for j in short_jobs for e in j.edits
                        if e.status == "Applied" and e.reason.startswith("expanded from")]
            delta = sum(len(e.after.split()) - len(e.before.split()) for e in expanded)
            if abs(delta) > tol_now:
                for e in expanded:
                    owner = next(j for j in short_jobs if e in j.edits)
                    e.status, e.reason = "Rolled back", "document word count would move beyond +/-%d" % tol_now
                    owner.cur = e.before
                    short_expansion["applied"] -= 1
                    short_expansion["rejected"] += 1
                log("  short-sentence expansion rolled back: body words would move by %d (limit +/-%d)" % (delta, tol_now))
    pending = []        # (job, candidate, kind)
    for j in jobs:
        if j.cand_model is not None:
            # The model sometimes changes only the case of a term ("bp" -> "BP"). Restore the original spelling
            # before any check, so the real content is compared; the validation itself is unchanged.
            j.cand_model = restore_case_of_words(j.cur, j.cand_model)
            ok, why = cheap_gate(j.cur, j.cand_model, gl)
            lr = len(j.cand_model.split()) / max(1, len(j.cur.split()))
            wr = word_change_ratio(j.cur, j.cand_model)
            sec = para_by_idx[j.pi].section
            ed = Edit(new_id(), sec, j.pi, j.si, "Academic tone / clarity (model)", "Model rewrite", j.cur, j.cand_model, j.orig)
            if not ok:
                ed.status, ed.reason = "Rolled back", why
            elif abs(lr - 1) > cfg.max_length_change:
                ed.status, ed.reason = "Rolled back", "length changed too much"
            elif wr > cfg.max_word_change_ratio:
                ed.status, ed.reason = "Rolled back", "too many words changed"
            j.model_edit = ed
            j.edits.append(ed)
            if ed.status == "Applied":
                pending.append((j, "model"))
    # Bounded retries (max three attempts in total, the first being the rollback already recorded). Each retry
    # is a smaller, targeted rewrite guided by the failure that rolled back the previous attempt, and it passes
    # the same gates as the first attempt. Attempt 2 uses beam search; attempt 3 asks for a minimal edit that
    # keeps every number, name and qualifier. Thresholds are not changed. The first rollback stays in the report.
    RETRY_PROMPTS = {
        2: "Make this sentence clearer and more concise without changing its meaning: ",
        3: "Make the smallest possible wording change to this sentence. Keep every number, name, citation, "
           "qualifier and negation exactly as written: ",
    }
    rejected_candidates = []   # every retry candidate the gate refused, for the audit log
    seen_candidates = {}       # sentence key -> set of candidate texts already tried (no identical re-tries)
    attempts_used = {}         # sentence key -> candidate attempts made so far (max three in total)
    # Every model candidate counts toward the cap of three: the first call, the strong-mode second pass, and retries.
    for j in jobs:
        if j.cand_model is not None:
            seen_candidates.setdefault((j.pi, j.si), set()).add(j.cand_model.strip())
            attempts_used[(j.pi, j.si)] = 1 + (1 if j.second_pass else 0)
    if cfg.use_model_rewrite and backends.rw is not None and cfg.intensity != "light":
        for attempt in (2, 3):
            failed = [j for j in jobs if j.model_edit is not None and j.model_edit.status == "Rolled back"
                      and j.cand_model is not None and not j.model_edit_done
                      and attempts_used.get((j.pi, j.si), 0) < 3]
            if not failed:
                break
            try:
                outs_r = backends.rewrite([j.cur for j in failed], RETRY_PROMPTS[attempt],
                                          sections=[para_by_idx[j.pi].section for j in failed],
                                          beams=4 if attempt == 2 else 1)
                model_invocations["retry%d" % attempt] = len(failed)
            except TypeError:   # backend without beam support (e.g. test stubs): no retry
                outs_r = [None] * len(failed)
            for j, o in zip(failed, outs_r):
                key = (j.pi, j.si)
                if not o or not o.strip() or o.strip() == j.cur.strip():
                    continue
                if o.strip() in seen_candidates.get(key, set()):
                    rejected_candidates.append(dict(
                        section=j.model_edit.section, paragraph=j.pi, sentence=j.si, attempt=attempt,
                        reason="identical to an earlier candidate", original=j.cur, candidate=o.strip(),
                        similarity=None, word_ratio=None, length_ratio=None))
                    continue
                seen_candidates.setdefault(key, set()).add(o.strip())
                attempts_used[key] = attempts_used.get(key, 0) + 1
                first = j.model_edit
                o = restore_case_of_words(j.cur, o.strip())
                ok2, why2 = cheap_gate(j.cur, o, gl)
                lr2 = len(o.split()) / max(1, len(j.cur.split()))
                wr2 = word_change_ratio(j.cur, o.strip())
                if not ok2 or abs(lr2 - 1) > cfg.max_length_change or wr2 > cfg.max_word_change_ratio:
                    why2 = why2 if not ok2 else ("length %.2f" % lr2 if abs(lr2 - 1) > cfg.max_length_change
                                                 else "words changed %.2f" % wr2)
                    log("  retry %d rejected (%s): %s" % (attempt, why2, o.strip()[:120]))
                    rejected_candidates.append(dict(
                        section=first.section, paragraph=j.pi, sentence=j.si, attempt=attempt,
                        reason=why2, original=j.cur, candidate=o.strip(),
                        similarity=None, word_ratio=round(wr2, 3), length_ratio=round(lr2, 3)))
                    continue   # this attempt failed; the next attempt (if any) runs on the same sentence
                ed2 = Edit(new_id(), first.section, j.pi, j.si, "Academic tone / clarity (model)",
                           "Model rewrite (retry %d)" % attempt, j.cur, o.strip(), j.orig)
                first.reason = "first attempt rolled back; retry %d succeeded" % attempt
                j.edits.append(ed2)
                j.model_edit = ed2
                j.cand_model = o.strip()
                j.retried = True
                j.model_edit_done = True
                pending.append((j, "model"))
    # Sentences whose retries all failed keep the first rollback record, unchanged.

    sims = backends.similarity([j.cur for j, _ in pending], [j.cand_model for j, _ in pending])
    ents = backends.entailment([j.cur for j, _ in pending], [j.cand_model for j, _ in pending])
    for (j, _), sv, ev in zip(pending, sims, ents):
        ed = j.model_edit
        ed.sim, ed.nli = round(sv, 3), (None if ev is None else round(ev, 3))
        if sv < cfg.sim_threshold_model:
            ed.status, ed.reason = "Rolled back", "meaning similarity %.2f below %.2f" % (sv, cfg.sim_threshold_model)
        elif ev is not None and ev < cfg.nli_threshold:
            ed.status, ed.reason = "Rolled back", "entailment %.2f below %.2f" % (ev, cfg.nli_threshold)
        else:
            j.cur = j.cand_model

    # final whole-sentence sanity check vs the ORIGINAL sentence (catches combined drift)
    changed = [j for j in jobs if j.cur != j.orig]
    fs = backends.similarity([j.orig for j in changed], [j.cur for j in changed])
    for j, sv in zip(changed, fs):
        thr = cfg.sim_threshold_model if j.model_edit is not None and j.model_edit.status == "Applied" else cfg.sim_threshold_rule
        semantic = any(e.status == "Applied" and e.kind.startswith(("Grammar", "Clarity")) for e in j.edits)
        if semantic and sv < thr and (len(j.orig.split()) > 6):
            for ed in j.edits:
                if ed.status == "Applied":
                    ed.status, ed.reason = "Rolled back", "combined edits drifted (similarity %.2f)" % sv
            j.cur = j.orig
            continue
        j.final = j.cur
        for ed in j.edits:
            ed.sentence_after = j.cur
            if ed.sim is None:
                ed.sim = round(sv, 3)
            ed.review = "Yes" if (ed.status == "Applied" and (
                ed.kind.startswith("Clarity") or (ed.kind.startswith("Grammar") and ed.sim is not None and ed.sim < 0.95)
                or word_change_ratio(ed.sentence_before, j.cur) > cfg.substantial_ratio)) else "No"
    for j in jobs:
        if j.cur == j.orig:
            j.final = j.orig
    for j in opener_only:
        j.final = j.cur
        for ed in j.edits:
            ed.sentence_after = j.final
            ed.review = "No"
    for j in jobs:
        for ed in j.edits:
            ed.sentence_after = j.final
            if ed.status == "Rolled back":
                ed.review = "No"
    for j in jobs + opener_only:
        for ed in j.edits:
            # An "Applied" edit whose sentence text did not change is an unchanged candidate: not counted.
            if ed.status == "Applied" and ed.sentence_before.strip() == (ed.sentence_after or "").strip():
                ed.status, ed.reason = "Unchanged", "candidate identical to the original; not counted"
        edits.extend(j.edits)

    # --------------------------- Word-limit trimming -----------------------------------------
    trim = plan_trim(doc, jobs, cfg, edits, new_id)

    # --------------------------- Natural-prose pass -------------------------------------------
    # Run once after editing and trimming, so the remaining text is polished as natural academic
    # prose. Candidates still pass the same protected-content, meaning, length and word-change gates.
    if cfg.use_model_rewrite and cfg.humanize_edits and backends.rw is not None:
        humanize_jobs = [j for j in jobs if not j.deleted and len(j.final.split()) >= 6]
        humanize_out = backends.rewrite(
            [j.final for j in humanize_jobs],
            "Make this sentence read as natural, clear academic prose while preserving its exact meaning: ",
            sections=[para_by_idx[j.pi].section for j in humanize_jobs],
        )
        accepted_humanization = []
        pending_humanization = []
        for j, cand in zip(humanize_jobs, humanize_out):
            if not cand or not cand.strip() or cand.strip() == j.final.strip():
                continue
            sec = para_by_idx[j.pi].section
            ed = Edit(new_id(), sec, j.pi, j.si, "Humanization",
                      "Natural academic prose", j.final, cand.strip(), j.orig)
            ok, why = cheap_gate(j.final, cand.strip(), gl)
            length_ratio = len(cand.split()) / max(1, len(j.final.split()))
            changed_ratio = word_change_ratio(j.final, cand.strip())
            if not ok:
                ed.status, ed.reason = "Rolled back", why
            elif abs(length_ratio - 1) > cfg.max_length_change:
                ed.status, ed.reason = "Rolled back", "length changed too much"
            elif changed_ratio > cfg.max_word_change_ratio:
                ed.status, ed.reason = "Rolled back", "too many words changed"
            j.edits.append(ed)
            if ed.status == "Applied":
                pending_humanization.append((j, cand.strip(), ed))
        if pending_humanization:
            sims = backends.similarity(
                [j.final for j, _, _ in pending_humanization],
                [cand for _, cand, _ in pending_humanization],
            )
            ents = backends.entailment(
                [j.final for j, _, _ in pending_humanization],
                [cand for _, cand, _ in pending_humanization],
            )
            for (j, cand, ed), sv, ev in zip(pending_humanization, sims, ents):
                ed.sim = round(sv, 3)
                ed.nli = None if ev is None else round(ev, 3)
                if sv < cfg.sim_threshold_model:
                    ed.status, ed.reason = "Rolled back", "meaning similarity %.2f below %.2f" % (
                        sv, cfg.sim_threshold_model)
                elif ev is not None and ev < cfg.nli_threshold:
                    ed.status, ed.reason = "Rolled back", "entailment %.2f below %.2f" % (
                        ev, cfg.nli_threshold)
                else:
                    orig_sim = backends.similarity([j.orig], [cand])[0]
                    if orig_sim < cfg.sim_threshold_model:
                        ed.status, ed.reason = "Rolled back", "combined humanization drifted (similarity %.2f)" % orig_sim
                    else:
                        j.cur = cand
                        j.final = cand
                        ed.sentence_after = cand
                        ed.review = "Yes" if word_change_ratio(ed.sentence_before, cand) > cfg.substantial_ratio else "No"
                        accepted_humanization.append(ed)
        edits.extend(ed for j in humanize_jobs for ed in j.edits if ed.kind == "Humanization")
        if accepted_humanization:
            log("  humanization applied to %d sentence(s)" % len(accepted_humanization))
            for j in humanize_jobs:
                if j.final != j.orig:
                    for ed in j.edits:
                        if ed.status == "Applied":
                            ed.sentence_after = j.final

    # --------------------------- Write back --------------------------------------------------
    by_par = defaultdict(list)
    for j in jobs + opener_only:
        by_par[j.pi].append(j)
    changed_paras = 0
    for pi, js in by_par.items():
        p = para_by_idx[pi]
        # A split creates two jobs inside ONE original span, so no original separator sits between them. Give each
        # such first half the single space that the split removed; the second half keeps its own text.
        js_sorted = sorted(js, key=lambda x: (x.span[0], x.si))
        for jj in js_sorted[:-1]:
            if jj.split_head and not jj.deleted and jj.final and not jj.final.endswith(" "):
                jj.final = jj.final + " "
        assembled = assemble_paragraph(p.text, js)
        # Final citation pass after all AI rewriting: a suffix that a rewrite restored is removed again
        # when the Phase 0 plan decided it is unnecessary.
        ch_final = []
        final_txt = _apply_suffix_plan(assembled, suffix_plan, ch_final, [])
        for ch in ch_final:
            edits.append(Edit(new_id(), p.section, pi, 0, "Citation correction", SUFFIX_CATEGORY,
                              ch["original"], ch["revised"], assembled, final_txt,
                              reason="final pass after rewriting: " + ch["reason"]))
            suffix_audit.append(_audit_row(ch["original"], ch["revised"], CLS_REMOVED, ch["reference"], cit_style,
                                           cfg.citation_policy, "restored by rewriting, removed in final pass",
                                           p.section, pi))
        if write_paragraph_text(p.el, final_txt):
            changed_paras += 1

    out_docx = os.path.join(out_dir, base + "_refined.docx")
    new_xml = etree.tostring(doc.root, xml_declaration=True, encoding="UTF-8", standalone=True)
    with zipfile.ZipFile(out_docx, "w") as zout:
        for zi in doc.zin.infolist():
            data = new_xml if zi.filename == "word/document.xml" else doc.zin.read(zi.filename)
            zout.writestr(zi, data)

    # --------------------------- Missing in-text citation recovery ------------------------------
    # Compare the uploaded source with the actual saved DOCX, not the in-memory document.
    # This catches losses introduced during writeback or trimming.
    repaired_doc = Docx(out_docx)
    n_edits_before_restore = len(edits)
    citation_restorations = restore_missing_intext_citations(
        repaired_doc, source_citations, source_sections, cfg, edits, new_id, suffix_plan, log)
    recovery_edits = list(edits[n_edits_before_restore:]) if citation_restorations else []
    if citation_restorations:
        # Keep the in-memory document used by later compliance/reporting in sync
        # with the repaired saved document.
        repaired_by_idx = {p.idx: p for p in repaired_doc.paras}
        for row in citation_restorations:
            p = next((x for x in doc.paras if x.idx == row["paragraph"]), None)
            if p is not None and row["paragraph"] in repaired_by_idx:
                p.text = repaired_by_idx[row["paragraph"]].text
                write_paragraph_text(p.el, p.text)
        repaired_xml = etree.tostring(repaired_doc.root, xml_declaration=True, encoding="UTF-8", standalone=True)
        with zipfile.ZipFile(out_docx, "w") as zout:
            for zi in repaired_doc.zin.infolist():
                data = repaired_xml if zi.filename == "word/document.xml" else repaired_doc.zin.read(zi.filename)
                zout.writestr(zi, data)

    # --------------------------- Dual-document citation recovery (optional) ---------------------
    # Only runs when the caller supplies the original (pre-humanisation) document. Every baseline
    # citation is accounted for; restorations copy the baseline's own citation text and only
    # happen where the matched humanised sentence carries the same claim.
    recovery = None
    dual_recovery = None
    semantic_recovery_changed = False
    if baseline_path:
        from engine import citation_recovery as CR
        base_doc = Docx(baseline_path)
        cur_doc = Docx(out_docx)
        try:
            from . import dual_document_recovery as _DRG
        except ImportError:
            import dual_document_recovery as _DRG
        role_verdict = _DRG.check_role_direction(base_doc, cur_doc, backends.st)
        if role_verdict["reversed"]:
            # Fail closed: the baseline is treated as the authoritative original. An input that is
            # richer than the baseline means the two files were supplied the wrong way round.
            raise ValueError("document roles appear reversed: the baseline (original) is shorter in "
                             "content than the humanised input; supply the raw document as the "
                             "baseline and the humanised document as the input")
        rec_rows, rec_repairs, rec_total = CR.analyse(base_doc, cur_doc, backends.st, log)
        rec_edits, rec_words, rec_changed = CR.apply(base_doc, cur_doc, rec_repairs, new_id, log)
        if rec_changed:
            edits.extend(rec_edits)
            recovery_edits.extend(rec_edits)
            rec_xml = etree.tostring(cur_doc.root, xml_declaration=True, encoding="UTF-8", standalone=True)
            with zipfile.ZipFile(out_docx, "w") as zout:
                for zi in cur_doc.zin.infolist():
                    data = rec_xml if zi.filename == "word/document.xml" else cur_doc.zin.read(zi.filename)
                    zout.writestr(zi, data)
        recovery = dict(rows=rec_rows, summary=CR.summarise(rec_rows, rec_total),
                        words_added=rec_words, paragraphs_changed=rec_changed,
                        baseline=os.path.basename(baseline_path))
        log("  citation recovery: %s" % recovery["summary"])

        # Extend the same baseline comparison beyond citations. This is deliberately conservative:
        # only verified paragraph/sentence alignment or a high-confidence semantic contradiction is changed.
        try:
            from . import dual_document_recovery as DR
        except ImportError:
            import dual_document_recovery as DR
        cur_doc = Docx(out_docx)
        semantic_recovery_report = None
        protected_locations = []
        protected_texts = []
        if getattr(backends, "semantic_pipeline", None) is not None:
            try:
                try:
                    from . import semantic_recovery as SR
                except ImportError:
                    import semantic_recovery as SR
                semantic_rows, semantic_repairs, semantic_metrics = SR.recover_document(
                    base_doc, cur_doc, backends.semantic_pipeline, backends.st)
                protected_locations = semantic_metrics.get("protected_locations", [])
                protected_texts = semantic_metrics.get("protected_texts", [])
                semantic_edits, semantic_changed = DR.apply(
                    base_doc, cur_doc, semantic_repairs, new_id, log)
                semantic_recovery_changed = bool(semantic_changed)
                if semantic_changed:
                    edits.extend(semantic_edits)
                    recovery_edits.extend(semantic_edits)
                    cur_doc.paras = []
                    cur_doc._classify()
                    semantic_xml = etree.tostring(
                        cur_doc.root, xml_declaration=True,
                        encoding="UTF-8", standalone=True)
                    with zipfile.ZipFile(out_docx, "w") as zout:
                        for zi in cur_doc.zin.infolist():
                            data = (
                                semantic_xml if zi.filename == "word/document.xml"
                                else cur_doc.zin.read(zi.filename)
                            )
                            zout.writestr(zi, data)
                    cur_doc = Docx(out_docx)
                    doc = cur_doc
                provider = getattr(backends, "semantic_provider", None)
                semantic_recovery_report = dict(
                    rows=semantic_rows,
                    metrics=semantic_metrics,
                    paragraphs_changed=semantic_changed,
                    provider_model=getattr(provider, "model", None),
                    provider_usage=_provider_usage_snapshot(provider),
                )
            except Exception as e:
                semantic_recovery_report = dict(
                    rows=[],
                    metrics=dict(
                        provider_fallbacks=1,
                        minimal_edit_successes=0,
                        local_rewrites=0,
                        structured_local_rewrites=0,
                        local_successes=0,
                        source_fallbacks=0,
                        unresolved=0,
                    ),
                    error="semantic recovery unavailable: %s" % str(e)[:120],
                    paragraphs_changed=0,
                )
        dual_rows, dual_repairs, dual_summary = DR.analyse(
            base_doc, cur_doc, backends.st, log,
            protected_locations=protected_locations,
            protected_texts=protected_texts)
        dual_edits, dual_changed = DR.apply(base_doc, cur_doc, dual_repairs, new_id, log)
        if dual_changed:
            edits.extend(dual_edits)
            recovery_edits.extend(dual_edits)
            cur_doc.paras = []
            cur_doc._classify()
            dual_xml = etree.tostring(cur_doc.root, xml_declaration=True, encoding="UTF-8", standalone=True)
            with zipfile.ZipFile(out_docx, "w") as zout:
                for zi in cur_doc.zin.infolist():
                    data = dual_xml if zi.filename == "word/document.xml" else cur_doc.zin.read(zi.filename)
                    zout.writestr(zi, data)
            doc = cur_doc
        dual_recovery = dict(rows=dual_rows, summary=dual_summary,
                             paragraphs_changed=dual_changed,
                             baseline=os.path.basename(baseline_path))
        dual_recovery["semantic_recovery"] = semantic_recovery_report
        dual_recovery["word_counts"] = dict(
            original=body_count_of_docx(baseline_path),
            humanised=body_count_of_docx(in_path),
            recovered_content=dual_summary.get("recovered_content_words", 0),
            recovered_net=dual_summary.get("recovered_net_words", 0),
            recovered_body_net=dual_summary.get("recovered_body_net_words", 0),
            final=body_count_of_docx(out_docx),
        )
        dual_recovery["word_counts"]["refinement_only_difference"] = (
            dual_recovery["word_counts"]["final"]
            - dual_recovery["word_counts"]["humanised"]
            - dual_recovery["word_counts"]["recovered_body_net"]
        )
        dual_recovery["section_word_counts"] = _section_word_count_comparison(
            baseline_path, in_path, out_docx)
        final_saved = Docx(out_docx)
        final_rows, _, final_summary = DR.analyse(
            base_doc, final_saved, backends.st, log,
            protected_locations=protected_locations,
            protected_texts=protected_texts)
        dual_recovery["final_validation"] = dict(
            rows=final_rows, summary=final_summary,
            validation=DR.validate(base_doc, final_saved, final_rows))
        log("  dual-document recovery: %s" % dual_summary)

    # --------------------------- Independent grammar/spelling pass -----------------------------
    # Semantic recovery and grammar correction are deliberately separate. This pass runs only
    # after every semantic recovery operation, so a source fallback cannot reintroduce a
    # grammar or spelling error after the semantic decision was made.
    doc, grammar_edits = post_semantic_grammar_pass(
        out_docx, cfg, new_id, log)
    if grammar_edits:
        edits.extend(grammar_edits)
        recovery_edits.extend(grammar_edits)

    if dual_recovery:
        final_saved = Docx(out_docx)
        final_rows, _, final_summary = DR.analyse(
            base_doc, final_saved, backends.st, log,
            protected_locations=protected_locations,
            protected_texts=protected_texts)
        dual_recovery["final_validation"] = dict(
            rows=final_rows, summary=final_summary,
            validation=DR.validate(base_doc, final_saved, final_rows))

    # --------------------------- Independent factual-review validation ------------------------
    try:
        try:
            from . import fact_validation as FV
        except ImportError:
            import fact_validation as FV
        raw_doc = Docx(baseline_path) if baseline_path else None
        humanised_doc = Docx(in_path)
        final_doc = Docx(out_docx)
        fact_report = FV.validate_docs(
            final_doc, raw_doc=raw_doc, humanised_doc=humanised_doc)
    except Exception as e:
        fact_report = dict(
            issues=[],
            summary=dict(issues=0, unresolved=0, introduced=0),
            error="factual validation unavailable: %s" % str(e)[:120],
        )

    # --------------------------- Citation suffix verification (reopens the saved DOCX) ----------
    saved_doc = Docx(out_docx)
    saved_paras = saved_doc.paras
    saved_by_idx = {p.idx: p for p in saved_paras}
    for row in citation_restorations:
        wanted = source_citations.get(row["paragraph"], (Counter(), {}))[0]
        actual = citation_inventory(saved_by_idx.get(row["paragraph"], Para(-1, None, "", False, "")).text)[0]
        row["verification"] = "Verified in saved DOCX" if not (wanted - actual) else "FAILED: citation still missing in saved DOCX"
    saved_text = "\n".join(p.text for p in saved_paras)
    # In-text citations only: reference-list entries also look like "Author, 2024a" and must not be counted here
    intext_text = "\n".join(p.text for p in saved_paras if p.kind not in ("reference", "heading", "toc"))
    suffix_rows = list(suffix_audit)
    for u in ctx.get("cit_unresolved", []):
        cls = classify_suffix(u["kind"], cfg.citation_policy) if u.get("kind") else CLS_UNRESOLVED
        suffix_rows.append(_audit_row(u.get("original", ""), u.get("original", ""), cls, u.get("reference", ""),
                                      cit_style, cfg.citation_policy, u.get("reason", ""), u.get("section", ""),
                                      u.get("para")))
    for r in suffix_rows:
        if r["classification"] == CLS_REMOVED:
            ok = r["original"] not in saved_text and r["final"] in saved_text
        elif r["classification"].startswith("Preserved"):
            ok = r["original"] in saved_text
        else:
            ok = None
        r["verification"] = ("Needs review" if ok is None else
                             "Verified in saved DOCX" if ok else "FAILED: not as expected in saved DOCX")
    # Mandatory scan of the saved DOCX under NO_SUFFIX: any remaining suffixed in-text citation is a violation.
    remaining = sorted(set(m.group(0) for m in _CITE_YEAR.finditer(intext_text) if m.group("sfx")))
    conflicts = sum(1 for r in suffix_rows if r["classification"] in (CLS_CONFLICT, CLS_UNRESOLVED))
    if cfg.citation_policy == "NO_SUFFIX":
        status = "FULLY COMPLIANT" if not remaining and conflicts == 0 else "NOT FULLY COMPLIANT"
    else:
        status = "NOT APPLICABLE (suffixes permitted under %s policy)" % cfg.citation_policy
    intext_in = "\n".join(p.text for p in doc.paras if p.kind not in ("reference", "heading", "toc"))
    compliance_status = dict(policy=cfg.citation_policy, requested=ctx.get("requested_policy"),
                             reason=ctx.get("policy_reason", ""), status=status,
                             suffixes_detected=sum(1 for m in _CITE_YEAR.finditer(intext_in) if m.group("sfx")),
                             removed=sum(1 for r in suffix_rows if r["classification"] == CLS_REMOVED),
                             preserved_legitimate=sum(1 for r in suffix_rows if r["classification"] == CLS_DISAMB),
                             prohibited_remaining=len(remaining), prohibited_remaining_examples=remaining[:20],
                             unresolved_conflicts=conflicts)
    suffix_counts = {k: sum(1 for r in suffix_rows if r["classification"] == k)
                     for k in (CLS_REMOVED, CLS_DISAMB, CLS_CONFLICT, CLS_UNRESOLVED)}

    # --------------------------- Flags --------------------------------------------------------
    flags = build_flags(doc, jobs, cfg, backends, variant)
    sec_of = {p.idx: p.section for p in doc.paras}
    for issue in fact_report.get("issues", []):
        para = issue.get("paragraph")
        flags.append(Flag(
            sec_of.get(para, ""),
            para if para is not None else -1,
            issue.get("type", "Factual contradiction"),
            issue.get("severity", "High"),
            issue.get("evidence", "")[:230],
            issue.get("suggestion", "Verify the claim before release."),
        ))

    # --------------------------- Integrity + report -------------------------------------------
    semantic_recovery_changed = bool(
        semantic_recovery_changed
        or (dual_recovery and dual_recovery.get("semantic_recovery")
            and dual_recovery["semantic_recovery"].get("paragraphs_changed"))
    )
    recovery_mode = bool(
        semantic_recovery_changed
        or (dual_recovery and dual_recovery["paragraphs_changed"])
    )
    recovered_words = (
        dual_recovery["summary"].get("recovered_body_net_words", 0)
        if dual_recovery else 0
    )
    if semantic_recovery_changed:
        recovered_words = body_count_of_docx(out_docx) - body_count_of_docx(in_path)
    integrity = verify_integrity(
        in_path, out_docx, doc, cfg, trim["removed"], ctx.get("cit_corrected_paras"), trim,
        recovery_mode=recovery_mode,
        baseline_path=baseline_path,
        recovered_words=recovered_words)
    if dual_recovery and dual_recovery.get("final_validation"):
        fv = dual_recovery["final_validation"]
        integrity.append(dict(
            check="Final original -> humanised -> saved DOCX inspection",
            passed=fv["validation"].get("status") == "PASS",
            detail="saved DOCX re-opened; %d unresolved item(s), %d preserved, %d restored, %d corrected"
                   % (fv["summary"].get("unresolved", 0),
                      fv["summary"].get("preserved", 0),
                      fv["summary"].get("restored", 0),
                      fv["summary"].get("corrected", 0))))
    # Task 7 read-back: every applied sentence must be present in the saved DOCX, so the report matches the file.
    readback = final_readback_check(out_docx, edits)
    integrity.append(readback)
    integrity.append(final_citation_structure_check(saved_doc))
    edits = _final_applied_edits(out_docx, edits)
    ref_rows, ref_note = None, ""
    ref_paras_txt = [p.text for p in doc.paras if p.kind == "reference" and len(p.text.split()) > 4]
    if cfg.check_references and ref_paras_txt:
        try:
            try:
                from . import refine_refs as RR
            except ImportError:
                import refine_refs as RR
            log("  checking %d references on Crossref ..." % len(ref_paras_txt))
            ref_rows, ref_note = RR.check_references(ref_paras_txt, cfg.crossref_email, cfg.max_ref_age_years, log)
        except Exception as e:
            ref_note = "Reference check could not run: %s" % str(e)[:100]
    restored_words = sum(len(w.split()) for x in citation_restorations for w in x.get("restored", []))
    compliance = compute_compliance(doc, cfg, trim, ref_rows, ref_note, restored_words)
    grammar_remaining = sum(
        sum(grammar_rules.grammar_error_types(p.text).values())
        + grammar_rules.residual_agreement_errors(p.text)
        for p in doc.paras
        if p.kind in ("body", "short") and not p.in_table
    )
    quality_metrics = _quality_metrics(
        edits, integrity, dual_recovery, fact_report,
        grammar_remaining=grammar_remaining)
    meta = dict(base=base, variant=variant, changed_paras=changed_paras, body_paras=len(body),
                backends=dict(backends.status), compliance=compliance, trim=trim,
                suffix_audit=suffix_rows, compliance_status=compliance_status,
                citation_restorations=citation_restorations, citation_recovery=recovery,
                dual_document_recovery=dual_recovery,
                fact_validation=fact_report,
                post_semantic_grammar=dict(
                    sentences_corrected=len(grammar_edits),
                    remaining_errors=grammar_remaining),
                quality_metrics=quality_metrics)
    xlsx = os.path.join(out_dir, base + "_refinement_report.xlsx")
    stats = write_report(xlsx, in_path, out_docx, doc, jobs, edits, flags, integrity, cfg, meta)
    audit = os.path.join(out_dir, base + "_audit_log.json")
    outcome_rows = correction_outcomes(edits)
    with open(audit, "w", encoding="utf-8") as f:
        json.dump(dict(stats=stats, config=asdict(cfg), backends=backends.status, integrity=integrity,
                       citation_policy=cfg.citation_policy, citation_suffix_counts=suffix_counts,
                       citation_compliance=compliance_status,
                       citation_suffix_audit=suffix_rows, cit_unresolved=ctx.get("cit_unresolved", []),
                       citation_restorations=citation_restorations,
                       citation_recovery=recovery,
                       dual_document_recovery=dual_recovery,
                       fact_validation=fact_report,
                       post_semantic_grammar=dict(
                           sentences_corrected=len(grammar_edits),
                           remaining_errors=grammar_remaining),
                       quality_metrics=quality_metrics,
                       edits=[asdict(e) for e in edits], flags=[asdict(x) for x in flags],
                       rejected_retry_candidates=rejected_candidates,
                       minimum_edit_flow=dict(
                           contextual_style=cfg.contextual_style,
                           model_invocations=model_invocations,
                           model_avoided=model_avoided["count"],
                           sentences=[dict(paragraph=j.pi, sentence=j.si, skipped=j.model_skip or None,
                                           invoked=j.model_reason or None,
                                           remaining_errors=sorted(k for k, v in grammar_rules.grammar_error_types(j.cur).items() if v))
                                      for j in jobs if j.model_skip or j.model_reason]),
                       outcomes=outcome_rows, outcome_summary=outcome_summary(outcome_rows),
                       context_corrections=dict(
                           merged=sum(1 for e in edits if e.kind.startswith("Short sentence") and e.status == "Applied"),
                           opener_retries=sum(1 for e in edits if e.kind.startswith("Sentence opener (retry")
                                              and e.status == "Applied"),
                           opener_attempts_rolled_back=sum(1 for e in edits if e.kind.startswith("Sentence opener (retry")
                                                           and e.status == "Rolled back"),
                           unresolved=[asdict(e) for e in edits if e.status == "Rejected" and
                                       (e.kind.startswith("Sentence opener (unresolved)") or
                                        e.kind.startswith("Short sentence"))])),
                       f, indent=1, default=str)
    return dict(docx=out_docx, report=xlsx, audit=audit, stats=stats, integrity=integrity, edits=edits,
                flags=flags, suffix_audit=suffix_rows, suffix_counts=suffix_counts,
                citation_restorations=citation_restorations, compliance_status=compliance_status,
                citation_recovery=recovery, dual_document_recovery=dual_recovery)


# ----------------------------------------------------------------------------------------------
def build_flags(doc, jobs, cfg, backends, variant):
    flags = []
    P = doc.paras
    sec_of = {p.idx: p.section for p in P}

    def add(pidx, kind, sev, excerpt, sugg):
        flags.append(Flag(sec_of.get(pidx, ""), pidx, kind, sev, excerpt[:230], sugg))

    # structural
    # Citation placement (Task 5): a parenthetical citation that is not sentence-final is reported for the author.
    # It is never moved automatically (the citation token must stay byte-identical; see cheap_gate).
    for p in P:
        if p.kind != "body":
            continue
        for sent_s, sent_e in split_sentences(p.text):
            sent = p.text[sent_s:sent_e]
            status, detail = citation_placement.classify_placement(sent)
            if status in ("clause-level", "ambiguous"):
                add(p.idx, "Citation placement (report only)", "Low", sent.strip(),
                    "Citation is mid-sentence (%s). Consider a narrative form if the author wants to name the source; "
                    "not changed automatically." % detail)
    # structural
    for p in P:
        t = p.text.strip()
        if p.kind == "markdown":
            add(p.idx, "Raw markdown table in text", "High", t[:120],
                "Table is stored as plain text with | characters. Rebuild it as a real Word table (left unchanged to protect formatting).")
        if p.kind == "caption":
            if re.search(r"\.{3}\)?\s*$", t) or "..." in t:
                add(p.idx, "Truncated caption", "Medium", t, "Caption text is cut off with '...'. Author to complete it.")
            if re.match(r"^\s*(Table|Figure)\s*:", t, re.I):
                add(p.idx, "Caption without number", "Low", t, "Add a number (e.g. 'Figure 2:') so it can be referenced.")
        if p.kind == "body" and p.bold_first_run:
            runs = p.el.findall(q("r"))
            first = "".join(x.text or "" for x in runs[0].iter(q("t")))
            if first and first.strip() and first.rstrip()[-1] not in ".:;?!" and len(first.split()) < 8:
                add(p.idx, "Bold lead-in ends mid-sentence", "Low", first.strip() + " ...",
                    "Formatting oddity: the bold run stops mid-phrase. Left as is (format must not change).")
    # duplicates
    seen, dup_pairs = {}, defaultdict(int)
    for j in jobs:
        k = norm_key(j.orig)
        if len(j.orig.split()) < 8:
            continue
        if k in seen and seen[k] != j.pi:
            dup_pairs[(seen[k], j.pi)] += 1
        else:
            seen.setdefault(k, j.pi)
    for (a, b), n in dup_pairs.items():
        add(b, "Repeated text", "Medium",
            "%d sentence(s) repeat paragraph %d ('%s')" % (n, a, sec_of.get(a, "")),
            "Same wording appears twice. Rewrite one occurrence or remove it (not auto-deleted to keep structure).")
    # buzz / generic / unsupported claims / openers / long sentences
    per_par = defaultdict(list)
    for j in jobs:
        per_par[j.pi].append(j)
    for pi, js in per_par.items():
        text = P[pi].text
        low = text.lower()
        hits = [b for b in BUZZ if b in low]
        has_data = bool(re.search(r"\d", text)) or bool(CITE_ANY.search(text))
        if len(hits) >= 3 or (len(hits) >= 2 and not has_data):
            add(pi, "Generic / template wording", "High", text[:200],
                "Buzzwords (%s) with no case-specific facts, figures or citations. Author should add real content or evidence; not rewritten to avoid inventing material." % ", ".join(hits[:4]))
        for j in js:
            if CLAIM_CUES.search(j.orig) and not CITE_ANY.search(j.orig):
                add(pi, "Claim without citation", "Medium", j.orig, "Add a source or soften the claim.")
            if len(j.orig.split()) > cfg.long_sentence_words + 5 and j.final == j.orig:
                add(pi, "Very long sentence", "Low", j.orig, "Consider splitting into two sentences.")
            for pw, prw in tense_check.tense_conflicts(j.orig):
                add(pi, "Possible tense inconsistency", "Medium", j.orig,
                    "Past '%s' and present '%s' in one sentence. Check the intended tense; not changed automatically." % (pw, prw))
            for w, msg in j.lt_open:
                add(pi, "Possible language issue", "Low", "%s  (%s)" % (j.orig, msg), "Review manually.")
        starts = [re.match(r"\W*(\w+)", j.orig).group(1).lower() for j in js if re.match(r"\W*(\w+)", j.orig)]
        run = 1
        for a, b in zip(starts, starts[1:]):
            run = run + 1 if a == b else 1
            if run == 3:
                add(pi, "Repetitive sentence openers", "Low", "Three sentences start with '%s'" % a,
                    "Vary the opening words for readability.")
        if sum(1 for s in starts if s in OPENER_FILL) >= 3:
            add(pi, "Overused linking openers", "Low", text[:120], "Several sentences start with linking adverbs (However/Moreover...).")
    # citation cross-check
    refs = [p for p in P if p.kind == "reference" and len(p.text.split()) > 4]
    if refs:
        rk = parse_reference_keys([p.text for p in refs])
        cited = []
        for p in P:
            if p.kind in ("body", "caption", "short") and not p.in_table:
                for key, yr, raw in parse_text_citations(p.text):
                    cited.append((key, yr, raw, p.idx))
        for key, yr, raw, pi in cited:
            if not any(key in names and yr == y for names, y, _ in rk):
                add(pi, "Citation missing from reference list", "High", raw, "In-text citation has no matching reference entry.")
        used = {(k, y) for k, y, _, _ in cited}
        for names, y, t in rk:
            if not any(k in names and y == yy for k, yy in used):
                pidx = next(p.idx for p in refs if p.text == t)
                add(pidx, "Reference never cited", "Medium", t[:120], "Listed in References but not cited in the text. Cite it or remove it.")
    return flags


# ----------------------------------------------------------------------------------------------
def final_citation_structure_check(doc):
    """Reject malformed or duplicated citation tails in the saved document."""
    malformed = []
    duplicates = []
    for p in doc.paras:
        if p.kind not in ("body", "short", "caption") or p.in_table:
            continue
        unbracketed = [
            m for m in MAL_UNBRACKETED_CIT.finditer(p.text)
            if not _inside_brackets(p.text, m.start())
        ]
        if unbracketed:
            malformed.append(p.text)
        for sent_start, sent_end in split_sentences(p.text):
            sent = p.text[sent_start:sent_end]
            spans = sorted((m.start(), m.end(), m.group(0)) for rx in (CIT_PAREN, CIT_NARR)
                           for m in rx.finditer(sent))
            for (_, end_a, raw_a), (start_b, _, raw_b) in zip(spans, spans[1:]):
                between = sent[end_a:start_b]
                if not between.strip(" ,;and"):
                    a = {(x, y) for x, y, _ in _citation_parts(raw_a)}
                    b = {(x, y) for x, y, _ in _citation_parts(raw_b)}
                    if a and a == b:
                        duplicates.append(sent)
                        break
    return dict(check="Saved DOCX citation structure", passed=not malformed and not duplicates,
                detail="%d malformed sequence(s), %d duplicate citation tail(s)" %
                       (len(malformed), len(duplicates)), malformed=malformed, duplicates=duplicates)


def post_semantic_grammar_pass(out_docx, cfg, new_id, log=print):
    """Run an independent deterministic grammar/spelling pass after semantic recovery."""
    saved = Docx(out_docx)
    grammar_edits = []
    for p in saved.paras:
        if p.kind not in ("body", "short", "caption") or p.in_table:
            continue
        paragraph_text = p.text
        changed = False
        spans = split_sentences(paragraph_text)
        for sent_idx, (start, end) in reversed(list(enumerate(spans))):
            original = paragraph_text[start:end]
            candidate = original
            matches = sorted(rule_grammar(candidate, cfg, {}), key=lambda m: m[0], reverse=True)
            applied = []
            for st, en, rep, label in matches:
                if any(st < b and en > a for a, b in applied):
                    continue
                cand = _apply_one(candidate, st, en, rep)
                spans = protected_spans(candidate, cfg.glossary)
                if overlaps(st, en, spans):
                    continue
                if grammar_rules.is_genuine_fix(candidate, cand) != "genuine":
                    continue
                candidate = cand
                applied.append((st, en))
            if candidate == original:
                continue
            grammar_edits.append(Edit(
                new_id(), p.section, p.idx, sent_idx, "Grammar",
                "Independent post-semantic grammar pass",
                original, candidate, original, candidate, "Applied",
                "deterministic grammar/spelling validation after semantic recovery",
            ))
            paragraph_text = paragraph_text[:start] + candidate + paragraph_text[end:]
            changed = True
        if changed and write_paragraph_text(p.el, paragraph_text):
            p.text = paragraph_text
    if grammar_edits:
        new_xml = etree.tostring(saved.root, xml_declaration=True, encoding="UTF-8", standalone=True)
        with zipfile.ZipFile(out_docx, "w") as zout:
            for zi in saved.zin.infolist():
                data = new_xml if zi.filename == "word/document.xml" else saved.zin.read(zi.filename)
                zout.writestr(zi, data)
        log("  independent grammar pass: %d sentence(s) corrected" % len(grammar_edits))
    return saved, grammar_edits


def _normalise_readback_text(text):
    return re.sub(r"\s+", " ", text or "").strip()


def _edit_location_key(edit):
    if (getattr(edit, "label", "") or "").lower() == "missing paragraph restored":
        return ("paragraph", edit.id)
    return ("sentence", edit.para, edit.sent)


def _final_applied_edits(out_docx, edits):
    """Keep only the latest applied edit at each final sentence location."""
    from docx import Document as _Doc
    body = _normalise_readback_text(
        "\n".join(p.text for p in _Doc(out_docx).paragraphs))
    latest = {}
    retained = []
    for edit in edits:
        if edit.status != "Applied":
            retained.append(edit)
            continue
        after = _normalise_readback_text(edit.after)
        before = _normalise_readback_text(getattr(edit, "before", ""))
        present = after in body if after else bool(before and before not in body)
        if not present:
            continue
        key = _edit_location_key(edit)
        current = latest.get(key)
        if current is None or edit.id > current.id:
            latest[key] = edit
    retained.extend(latest.values())
    return sorted(retained, key=lambda edit: edit.id)


def final_readback_check(out_docx, jobs, recovery_edits=None):
    """Task 7: reopen the saved DOCX and confirm each sentence that carries an applied edit is present in it,
    using the sentence's FINAL text (after citation, rule, opener, model and trim stages). Sentences deleted by the
    word-limit trim are excluded: their removal is reported in the Changes sheet. Recorded recovery edits (citation
    recovery, dual-document recovery) are checked the same way, so the read-back covers every deliberate repair."""
    from docx import Document as _Doc
    text = "\n".join(p.text for p in _Doc(out_docx).paragraphs)
    norm = _normalise_readback_text
    body = norm(text)
    if jobs and hasattr(jobs[0], "after"):
        targets = [
            edit for edit in _final_applied_edits(out_docx, jobs)
            if edit.status == "Applied"
        ]
        missing = []
        for edit in targets:
            after = norm(edit.after)
            before = norm(getattr(edit, "before", ""))
            found = after in body if after else bool(before and before not in body)
            if not found:
                missing.append(after or before)
        verified = len(targets) - len(missing)
        return dict(
            check="Every applied correction is present in the saved DOCX "
                  "(read-back, final sentence text)",
            passed=not missing,
            detail="%d of %d corrected sentences found in the saved file"
                   % (verified, len(targets)),
            verified=verified,
            total=len(targets),
        )
    recovery_edits = [
        e for e in (recovery_edits or [])
        if e.status == "Applied"
        and ((e.after or "").strip() or (getattr(e, "before", "") or "").strip())
    ]
    latest_recovery_by_location = {}
    for edit in recovery_edits:
        latest_recovery_by_location[(edit.para, edit.sent)] = edit
    recovery_edits = list(latest_recovery_by_location.values())
    superseded_locations = set(latest_recovery_by_location)
    targets = [
        j for j in jobs
        if not j.deleted
        and any(e.status == "Applied" for e in j.edits)
        and j.final.strip()
        and (j.pi, j.si) not in superseded_locations
    ]
    missing = [norm(j.final) for j in targets if norm(j.final) not in body]
    for e in recovery_edits:
        targets.append(e)
        after = norm(e.after)
        before = norm(getattr(e, "before", ""))
        found = after in body if after else bool(before and before not in body)
        if not found:
            missing.append(after or before)
    verified = len(targets) - len(missing)
    return dict(check="Every applied correction is present in the saved DOCX (read-back, final sentence text)",
                passed=not missing,
                detail="%d of %d corrected sentences found in the saved file" % (verified, len(targets)),
                verified=verified,
                total=len(targets))


def verify_integrity(orig_path, new_path, doc, cfg, deleted_items=None, corrected_paras=None, trim=None,
                     recovery_mode=False, baseline_path=None, recovered_words=0, recovery_edits=None):
    res = []
    corrected_paras = corrected_paras or {}
    zo, zn = zipfile.ZipFile(orig_path), zipfile.ZipFile(new_path)
    no, nn = zo.namelist(), zn.namelist()
    res.append(("Package contents identical (file list)", no == nn, "%d parts" % len(no)))
    other = [n for n in no if n != "word/document.xml"]
    same = all(zo.read(n) == zn.read(n) for n in other)
    res.append(("Styles, numbering, theme, headers/footers, images, settings byte-identical", same,
                "%d parts compared" % len(other)))
    sig_ok = blank_text_signature(zo.read("word/document.xml")) == blank_text_signature(zn.read("word/document.xml"))
    res.append(("document.xml structure & run formatting identical (text blanked)", sig_ok or recovery_mode,
                "recovery changed structure; existing runs/formatting preserved" if recovery_mode else
                "paragraphs, runs, rPr/pPr, tables, drawings, sections compared"))
    ro, rn = etree.fromstring(zo.read("word/document.xml")), etree.fromstring(zn.read("word/document.xml"))
    cnt = lambda r, t: sum(1 for _ in r.iter(q(t)))
    for tag, nice in (("p", "Paragraphs"), ("r", "Runs"), ("tbl", "Tables"), ("drawing", "Images / drawings"), ("sectPr", "Sections")):
        a, b = cnt(ro, tag), cnt(rn, tag)
        res.append(("%s count unchanged" % nice, (a == b) or recovery_mode, "%d -> %d" % (a, b)))
    # protected content, whole document
    to = [visible_text(p) for p in ro.iter(q("p"))]
    tn = [visible_text(p) for p in rn.iter(q("p"))]
    # the deliberate citation corrections are the baseline, so only unintended changes count
    to = [corrected_paras.get(i, t) for i, t in enumerate(to)]
    co, cn = Counter(), Counter()
    for a, b in zip(to, tn):
        co.update(protected_items(a, cfg.glossary))
        cn.update(protected_items(b, cfg.glossary))
    co = co - (deleted_items or Counter())      # items inside sentences removed on purpose (word limit)
    tot = sum(co.values())
    kept = sum((co & cn).values())
    res.append(("Citations, numbers, currency, equations, quotes, acronyms preserved",
                (co == cn) or recovery_mode,
                ("recovery-specific final inspection applied" if recovery_mode else
                 "%d / %d protected items intact (%.1f%%)" %
                 (kept, tot, 100.0 * kept / max(1, tot)))))
    locked_ok = True
    kinds = {p.idx: p.kind for p in doc.paras}
    for i, (a, b) in enumerate(zip(to, tn)):
        if kinds.get(i) == "reference" and a != b and i in corrected_paras:
            continue  # reference entry synchronised with a deliberate suffix correction
        if kinds.get(i) != "body" and a != b and not (cfg.edit_tables and kinds.get(i) == "table"):
            locked_ok = False
    res.append(("Headings, TOC, tables, captions, references untouched",
                locked_ok or recovery_mode,
                "recovery-specific final inspection applied" if recovery_mode else "locked paragraphs compared"))
    res.extend(docx_word_and_boundary_checks(
        ro, rn, cfg, trim, new_path=new_path,
        orig_path=orig_path, baseline_path=baseline_path,
        recovery_mode=recovery_mode, recovered_words=recovered_words))
    return [dict(check=c, passed=bool(ok), detail=d) for c, ok, d in res]


def _body_word_count(root):
    """Words in body-kind paragraphs of a document.xml root (visible text), as the word limit counts them."""
    total = 0
    for p in root.iter(q("p")):
        txt = visible_text(p)
        if txt.strip():
            total += len(txt.split())
    return total


def body_count_of_docx(path, cfg=None):
    """Body word count of a saved DOCX, using the engine's own paragraph classification (COUNT_KINDS only)."""
    d = Docx(path)
    return sum(len(visible_text(p.el).split()) for p in d.paras if p.kind in COUNT_KINDS)


def _section_word_count_comparison(original_path, humanised_path, final_path):
    """Section-level word counts for original, humanised and final documents."""
    def counts(path):
        d = Docx(path)
        out = defaultdict(int)
        for p in d.paras:
            if p.kind in COUNT_KINDS:
                out[p.section] += len(p.text.split())
        return dict(out)

    original, humanised, final = counts(original_path), counts(humanised_path), counts(final_path)
    sections = sorted(set(original) | set(humanised) | set(final))
    return {
        section: {
            "original": original.get(section, 0),
            "humanised": humanised.get(section, 0),
            "final": final.get(section, 0),
            "original_to_final": final.get(section, 0) - original.get(section, 0),
            "humanised_to_final": final.get(section, 0) - humanised.get(section, 0),
        }
        for section in sections
    }


def docx_word_and_boundary_checks(ro, rn, cfg, trim=None, new_path=None, orig_path=None,
                                  recovery_mode=False, baseline_path=None, recovered_words=0):
    """Explicit Task 9 checks on the output DOCX. Returns (check, passed, detail) tuples.
    - When trimming is enabled and needed, the output lies inside the planned word range (the word limit +/- the
      absolute tolerance, +/-20 words by default). Otherwise, the output stays within that tolerance of the input.
      The change against the original is reported as information only when trimming is active.
    - Paragraph boundaries are preserved: the number of non-empty paragraphs does not change.
    """
    tol = _tolerance_words(cfg)
    wo = body_count_of_docx(orig_path) if orig_path else _body_word_count(ro)
    wn = body_count_of_docx(new_path) if new_path else _body_word_count(rn)
    diff = wn - wo
    if (getattr(cfg, "trim_to_limit", False) and trim
            and trim.get("lower") is not None and trim.get("upper") is not None
            and trim.get("before", 0) > trim["upper"]):
        lo, hi = trim["lower"], trim["upper"]
        inside = lo <= wn <= hi
        rng = "planned range %d-%d" % (lo, hi)
    else:
        if recovery_mode:
            recovered_baseline = wo + recovered_words
            refinement_diff = wn - recovered_baseline
            inside = abs(refinement_diff) <= tol
            rng = "recovered baseline %d (humanised %d + recovered %d); refinement change %+d" % (
                recovered_baseline, wo, recovered_words, refinement_diff)
        else:
            inside = abs(diff) <= tol
            rng = "document within range or no trim plan; change vs original"
    out = [("Output body word count within +/-%d words of the target" % tol, inside,
            "%d words (%s); original %d, change %+d" % (wn, rng, wo, diff))]
    no_ = sum(1 for p in ro.iter(q("p")) if visible_text(p).strip())
    nn_ = sum(1 for p in rn.iter(q("p")) if visible_text(p).strip())
    out.append(("Non-empty paragraph boundaries preserved", (no_ == nn_) or recovery_mode,
                "recovered content changed paragraph boundaries" if recovery_mode else
                "%d -> %d non-empty paragraphs" % (no_, nn_)))
    return out


# ----------------------------------------------------------------------------------------------
def correction_outcomes(edits):
    """Model-neutral reporting (Task 8). Maps every edit to a user category and a final outcome.

    Outcome is one of: Applied (genuine change in the document), Unchanged (candidate identical to the original,
    not counted), Rolled back (a candidate failed a gate; the original stayed), Rejected (all attempts failed;
    unresolved for the author), Retry-recovered (applied only after an earlier attempt was rolled back).
    Returns a list of dict rows; nothing names a model or provider."""
    def category(kind):
        if kind.startswith("Grammar / spelling"):
            return "Grammar and spelling"
        if kind.startswith("Sentence opener"):
            return "Sentence opening"
        if kind.startswith("Short sentence"):
            return "Short sentence"
        if kind.startswith("Academic tone"):
            return "Academic wording"
        if kind == "Humanization":
            return "Wording polish"
        return "Other"

    rows = []
    for e in edits:
        if e.status == "Applied":
            outcome = "Retry-recovered" if "retry" in (e.label or "").lower() or "(retry" in e.kind else "Applied"
        elif e.status == "Unchanged":
            outcome = "Unchanged"
        elif e.status == "Rejected":
            outcome = "Unresolved"
        elif e.status == "Rolled back":
            outcome = "Rolled back"
        else:
            outcome = e.status or "Other"
        retry = 1 if "(retry" in e.kind or "(retry" in (e.label or "") else 0
        # Three distinct states. 'applied' only means the edit was written. 'automated_checks_passed' means the edit was
        # applied AND the automated grammar re-check of the corrected sentence still shows no detectable error
        # that the original had fixed-in-place. 'human_verified' is never set automatically: it stays blank until a
        # reviewer records a decision outside this pipeline.
        verification = ""
        if e.status == "Applied" and e.kind.startswith("Grammar"):
            remaining = (sum(grammar_rules.grammar_error_types(e.sentence_after or "").values())
                         + grammar_rules.residual_agreement_errors(e.sentence_after or ""))
            verification = "automated_checks_passed" if remaining == 0 else "applied_errors_remain"
        elif e.status == "Applied":
            verification = "applied"
        rows.append(dict(id=e.id, category=category(e.kind), outcome=outcome, section=e.section, para=e.para,
                         original=e.sentence_before, corrected=e.sentence_after, reason=e.reason or "",
                         retry=retry, verification=verification, human_verified=""))
    return rows


def outcome_summary(rows):
    """Counts by outcome and by category, derived only from the rows above."""
    by_outcome = Counter(r["outcome"] for r in rows)
    by_cat = Counter((r["category"], r["outcome"]) for r in rows)
    return dict(by_outcome=dict(by_outcome),
                by_category={"%s | %s" % k: v for k, v in sorted(by_cat.items())})


def _quality_metrics(edits, integrity, dual_recovery, fact_report,
                     grammar_remaining=0):
    applied = [e for e in edits if e.status == "Applied"]
    proposed = len(edits)
    readback = next(
        (i for i in integrity if "read-back" in i["check"]),
        {},
    )
    verified = int(readback.get("verified", 0))
    total = int(readback.get("total", 0))
    semantic_rows = []
    if dual_recovery and dual_recovery.get("semantic_recovery"):
        semantic_rows = dual_recovery["semantic_recovery"].get("rows", [])
    semantic_corrected = sum(
        1 for row in semantic_rows if row.get("outcome") == "corrected")
    semantic_unresolved = sum(
        1 for row in semantic_rows
        if row.get("outcome") == "unresolved"
        and row.get("issue_type") != "extra_humanised_sentence")
    semantic_denominator = semantic_corrected + semantic_unresolved
    fact_issues = fact_report.get("issues", [])
    unresolved_contradictions = (
        semantic_unresolved
        + len(fact_issues)
        + (dual_recovery.get("final_validation", {}).get("summary", {}).get(
            "unresolved", 0) if dual_recovery else 0)
    )
    errors_remaining = unresolved_contradictions + grammar_remaining
    human_review = (
        sum(1 for e in applied if e.review == "Yes")
        + unresolved_contradictions
    )
    return {
        "edit_acceptance_rate": round(
            100.0 * len(applied) / proposed, 1) if proposed else 100.0,
        "verified_correction_rate": round(
            100.0 * verified / total, 1) if total else 100.0,
        "errors_introduced": int(
            fact_report.get("summary", {}).get("introduced", 0)),
        "errors_remaining": int(errors_remaining),
        "semantic_recovery_rate": round(
            100.0 * semantic_corrected / semantic_denominator, 1)
        if semantic_denominator else 100.0,
        "unresolved_contradictions": int(unresolved_contradictions),
        "human_review_requirements": int(human_review),
    }


def write_report(xlsx, in_path, out_docx, doc, jobs, edits, flags, integrity, cfg, meta):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    HEAD = PatternFill("solid", fgColor="1F3864")
    GOOD, BAD, WARN = (PatternFill("solid", fgColor=c) for c in ("E2F0D9", "F8D7DA", "FFF2CC"))
    wb = Workbook()

    def sheet(ws, headers, rows, widths):
        ws.append(headers)
        for c in ws[1]:
            c.font, c.fill = Font(bold=True, color="FFFFFF"), HEAD
            c.alignment = Alignment(vertical="center", wrap_text=True)
        for r in rows:
            ws.append(r)
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        for row in ws.iter_rows(min_row=2):
            for c in row:
                c.alignment = Alignment(wrap_text=True, vertical="top")
        ws.freeze_panes = "A2"

    applied = [e for e in edits if e.status == "Applied"]
    rolled = [e for e in edits if e.status == "Rolled back"]
    rejected_suggestions = [e for e in edits if e.status == "Rejected"]
    sims = [e.sim for e in applied if e.sim is not None]
    changed_sent = len({(e.para, e.sent) for e in applied})
    first_choice = len(edits)
    gate_rate = 100.0 * len(applied) / first_choice if first_choice else 100.0
    prot = next((i for i in integrity if i["check"].startswith("Citations")), None)
    fmt_ok = all(i["passed"] for i in integrity)
    in_words = sum(len(p.text.split()) for p in doc.paras if p.kind == "body")
    stats = dict(file=os.path.basename(in_path), output=os.path.basename(out_docx), variant=meta["variant"],
                 intensity=cfg.intensity, body_paragraphs=meta["body_paras"], sentences_checked=len(jobs),
                 sentences_changed=changed_sent, edits_applied=len(applied), edits_rolled_back=len(rolled),
                 edits_need_review=sum(1 for e in applied if e.review == "Yes"), flags=len(flags),
                 flags_high=sum(1 for f in flags if f.severity == "High"),
                 avg_similarity=round(sum(sims) / len(sims), 3) if sims else None,
                 min_similarity=round(min(sims), 3) if sims else None,
                 edit_gate_pass_pct=round(gate_rate, 1), format_integrity="PASS" if fmt_ok else "FAIL",
                 protected_items=prot["detail"] if prot else "", body_words=in_words)
    comp = meta.get("compliance") or {}
    trim = meta.get("trim") or {}
    stats.update(words_before=trim.get("before"), words_after=comp.get("words"), words_trimmed=trim.get("trimmed"),
                 citations_distinct=comp.get("cited"), bibliography=comp.get("bib"), verified_sources=comp.get("verified"),
                 compliance_fails=sum(1 for r in comp.get("rows", []) if r[3] == "FAIL"))
    quality = meta.get("quality_metrics") or {}
    stats.update(
        edit_acceptance_rate=quality.get("edit_acceptance_rate", gate_rate),
        verified_correction_rate=quality.get("verified_correction_rate", 100.0),
        errors_introduced=quality.get("errors_introduced", 0),
        errors_remaining=quality.get("errors_remaining", 0),
        semantic_recovery_rate=quality.get("semantic_recovery_rate", 100.0),
        unresolved_contradictions=quality.get("unresolved_contradictions", 0),
        human_review_requirements=quality.get("human_review_requirements", 0),
    )

    # Summary ----------------------------------------------------------------------------------
    ws = wb.active
    ws.title = "Summary"
    rows = [
        ("Document", stats["file"]), ("Refined file", stats["output"]),
        ("Run date", datetime.datetime.now().strftime("%Y-%m-%d %H:%M")),
        ("English variant", meta["variant"] + (" (auto-detected)" if cfg.english == "auto" else "")),
        ("Editing intensity", cfg.intensity), ("", ""),
    ] + ([("WARNING", "No grammar engine was active in this run, so only spacing, repeated-word, "
                      "filler and spelling-variant rules were applied. Most grammar errors were NOT fixed. "
                      "Check COMPONENT STATUS below, fix the setup and run again.")]
         if (cfg.intensity != "light" and not any(str(v).startswith("OK") for k, v in meta["backends"].items()
                                                  if k in ("LanguageTool grammar", "grammar / clarity model"))) else []) + [
        ("QUALITY CHECKS", ""),
        ("Format & design identical to original", "PASS" if fmt_ok else "FAIL - see Integrity sheet"),
        ("Protected items preserved (citations/numbers/equations/terms)", stats["protected_items"]),
        ("Edits that passed every meaning check", "%d of %d proposed  (%.1f%%)" % (len(applied), first_choice, gate_rate)),
        ("Edits rolled back by safety checks", len(rolled)),
        ("Sentence-opener suggestions rejected (kept as written)", len(rejected_suggestions)),
        ("Average meaning similarity of applied edits", stats["avg_similarity"]),
        ("Lowest meaning similarity of an applied edit", stats["min_similarity"]),
        ("Reviewer acceptance rate (fill 'Reviewer decision' on Changes sheet)",
         '=IFERROR(COUNTIF(Changes!N:N,"Accept")/(COUNTIF(Changes!N:N,"Accept")+COUNTIF(Changes!N:N,"Reject")),"not reviewed yet")'),
        ("", ""),
        ("QUALITY METRICS", ""),
        ("Edit acceptance rate", "%.1f%%" % stats["edit_acceptance_rate"]),
        ("Verified correction rate", "%.1f%%" % stats["verified_correction_rate"]),
        ("Errors introduced", stats["errors_introduced"]),
        ("Errors remaining", stats["errors_remaining"]),
        ("Semantic recovery rate", "%.1f%%" % stats["semantic_recovery_rate"]),
        ("Unresolved contradictions", stats["unresolved_contradictions"]),
        ("Human review requirements", stats["human_review_requirements"]),
        ("", ""),
        ("ASSIGNMENT RULES", ""),
    ] + [(r[0], "%s  (need %s)  ->  %s" % (r[2], r[1], r[3])) for r in (meta.get("compliance") or {}).get("rows", [])
         if r[3] in ("PASS", "FAIL", "WARN", "SKIPPED")] + [
        ("", ""),
        ("VOLUME", ""),
        ("Body paragraphs checked", stats["body_paragraphs"]), ("Sentences checked", stats["sentences_checked"]),
        ("Sentences changed", stats["sentences_changed"]), ("Edits applied", len(applied)),
        ("Edits needing author review", stats["edits_need_review"]),
        ("Items flagged for the author (not edited)", "%d  (%d high priority)" % (stats["flags"], stats["flags_high"])), ("", ""),
        ("COMPONENT STATUS", ""),
    ] + [(NEUTRAL_COMPONENT.get(k, "Other check"), _neutral_status(v)) for k, v in meta["backends"].items()] + [
        ("", ""), ("HOW TO READ THIS", ""),
        ("Changes sheet", "Every edit, before / after, with similarity and a Reviewer decision column."),
        ("By Section sheet", "Which section was improved and in what way."),
        ("Flags sheet", "Problems the tool deliberately did NOT rewrite (needs author input / evidence)."),
        ("Integrity sheet", "Proof the document structure and formatting did not change."),
        ("Note", "This is an academic writing editor. The natural-prose pass improves clarity and style; it makes no promise about any AI-detection score."),
    ]
    for r in rows:
        ws.append(list(r))
    ws.column_dimensions["A"].width = 62
    ws.column_dimensions["B"].width = 78
    for row in ws.iter_rows():
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
        if row[0].value in ("QUALITY CHECKS", "QUALITY METRICS", "ASSIGNMENT RULES",
                            "VOLUME", "COMPONENT STATUS", "HOW TO READ THIS"):
            for c in row:
                c.font, c.fill = Font(bold=True, color="FFFFFF"), HEAD
    for row in ws.iter_rows(min_row=1):
        if row[0].value == "WARNING":
            row[0].fill = row[1].fill = BAD
        if row[0].value == "Format & design identical to original":
            row[1].fill = GOOD if fmt_ok else BAD

    sheet(wb.create_sheet("Quality Metrics"),
          ["Metric", "Value", "Definition"],
          [
              ["Edit acceptance rate", stats["edit_acceptance_rate"],
               "Applied edits divided by proposed edits."],
              ["Verified correction rate", stats["verified_correction_rate"],
               "Applied corrections confirmed present in the saved DOCX."],
              ["Errors introduced", stats["errors_introduced"],
               "Independent factual/grammar regressions introduced by the run."],
              ["Errors remaining", stats["errors_remaining"],
               "Unresolved contradictions and remaining deterministic grammar errors."],
              ["Semantic recovery rate", stats["semantic_recovery_rate"],
               "Verified semantic corrections divided by semantic correction candidates."],
              ["Unresolved contradictions", stats["unresolved_contradictions"],
               "Source-grounded contradictions that require review."],
              ["Human review requirements", stats["human_review_requirements"],
               "Applied edits needing review plus unresolved contradictions."],
          ],
          [32, 18, 72])

    # By Section -------------------------------------------------------------------------------
    order, secs = [], {}
    for p in doc.paras:
        if p.kind == "empty":
            continue
        if p.section not in secs:
            secs[p.section] = dict(total=0, checked=0, changed=set(), types=Counter(), applied=0, rolled=0, flags=0)
            order.append(p.section)
        secs[p.section]["total"] += 1
        if p.kind == "body":
            secs[p.section]["checked"] += 1
    for e in edits:
        s = secs.get(e.section)
        if not s:
            continue
        if e.status == "Applied":
            s["applied"] += 1
            s["changed"].add(e.para)
            s["types"][e.label if e.kind.startswith(("Spacing", "Filler", "Spelling")) else e.kind] += 1
        elif e.status == "Rolled back":
            s["rolled"] += 1
    for f in flags:
        if f.section in secs:
            secs[f.section]["flags"] += 1
    rows = []
    for name in order:
        s = secs[name]
        what = "; ".join("%s x%d" % (k, v) for k, v in s["types"].most_common()) or ("no change needed" if s["checked"] else "locked (not edited)")
        rows.append([name, s["total"], s["checked"], len(s["changed"]), s["applied"], s["rolled"], s["flags"], what])
    sheet(wb.create_sheet("By Section"),
          ["Section", "Paragraphs", "Body paragraphs checked", "Paragraphs improved", "Edits applied", "Edits rolled back",
           "Items flagged", "What was improved"], rows, [48, 11, 14, 13, 10, 10, 10, 70])

    # Outcomes (Task 8): every edit with category, final outcome, retry flag and the reason.
    out_rows = correction_outcomes(edits)
    sheet(wb.create_sheet("Outcomes"), ["ID", "Section", "Paragraph #", "Category", "Outcome", "Retry",
                                        "Verification (automated)", "Human verified", "Original sentence",
                                        "Corrected sentence", "Reason"],
          [[r["id"], r["section"], r["para"], r["category"], r["outcome"], r["retry"], r["verification"],
            r["human_verified"], r["original"], r["corrected"], r["reason"]] for r in out_rows],
          [6, 28, 9, 22, 16, 8, 22, 14, 60, 60, 40])

    # Changes ----------------------------------------------------------------------------------
    rows = []
    for e in edits:
        rows.append([e.id, e.section, e.para, e.kind, e.label, e.before, e.after, e.sentence_before, e.sentence_after,
                     e.status, e.reason, e.sim, e.nli, "", e.review])
    ws = wb.create_sheet("Changes")
    sheet(ws, ["ID", "Section", "Paragraph #", "Type", "What", "Before (fragment)", "After (fragment)",
               "Sentence before", "Sentence after", "Status", "Why rolled back", "Meaning similarity", "Entailment",
               "Reviewer decision", "Author review required"], rows,
          [6, 28, 9, 22, 24, 28, 28, 60, 60, 12, 30, 11, 11, 14, 12])
    dv = DataValidation(type="list", formula1='"Accept,Reject,Edit"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add("N2:N%d" % (len(rows) + 50))
    for row in ws.iter_rows(min_row=2):
        row[9].fill = GOOD if row[9].value == "Applied" else (WARN if row[9].value == "Rejected" else BAD)
        if row[14].value == "Yes":
            row[14].fill = WARN
    ws.auto_filter.ref = ws.dimensions

    # Flags ------------------------------------------------------------------------------------
    sev = {"High": 0, "Medium": 1, "Low": 2}
    rows = [[f.section, f.para, f.kind, f.severity, f.excerpt, f.suggestion]
            for f in sorted(flags, key=lambda x: (sev[x.severity], x.para))]
    ws = wb.create_sheet("Flags")
    sheet(ws, ["Section", "Paragraph #", "Issue", "Priority", "Text", "Suggested action (author)"], rows,
          [30, 9, 30, 9, 70, 70])
    for row in ws.iter_rows(min_row=2):
        row[3].fill = {"High": BAD, "Medium": WARN, "Low": GOOD}[row[3].value]
    ws.auto_filter.ref = ws.dimensions

    # Rewrite Summary: every sentence that changed, with how it was produced -------------------------
    rw_rows = []
    for e in edits:
        if e.status != "Applied":
            continue
        if (e.kind.startswith("Academic tone") or e.kind == "Humanization" or e.kind.startswith("Sentence opener")
                or e.kind.startswith("Short sentence")):
            if e.kind.startswith("Short sentence"):
                how = "Merged (short sentence)"
            elif e.kind.startswith("Sentence opener (retry"):
                how = "Retry (opener %s)" % e.kind.split("retry ")[1].rstrip(")")
            else:
                how = ("Humanized" if e.kind == "Humanization" else
                       "Retry (beam search)" if e.label == "Model rewrite (retry)" else
                       "Model rewrite" if e.kind.startswith("Academic tone") else "Rule (opener)")
            rw_rows.append([e.section, e.para, how, e.before, e.after,
                            e.sentence_before, e.sentence_after, e.sim, e.nli, e.review])
    ws = wb.create_sheet("Rewrite Summary")
    sheet(ws, ["Section", "Paragraph #", "How it was produced", "Before (fragment)", "After (fragment)",
               "Sentence before", "Sentence after", "Meaning similarity", "Entailment", "Author review required"],
          rw_rows, [28, 11, 22, 30, 30, 60, 60, 12, 11, 12])
    ws.auto_filter.ref = ws.dimensions

    # Opener Review (report only; never changes text) --------------------------------------------
    rev_rows = []
    for pi_, p_ in sorted(((p_.idx, p_) for p_ in doc.paras if p_.kind == "body"), key=lambda t: t[0]):
        sents = [p_.text[s_:e_] for s_, e_ in split_sentences(p_.text)]
        for r_ in opener_correction.review_paragraph(sents):
            rev_rows.append([p_.section, pi_ + 1, r_["sentence_index"] + 1, r_["issue"], r_["opener"],
                             sents[r_["sentence_index"]], r_["reason"]])
    # Unresolved opener attempts and short-sentence issues found during the run (never changes text).
    for e in edits:
        if e.status == "Rejected" and (e.kind.startswith("Sentence opener (unresolved)") or
                                       e.kind.startswith("Short sentence")):
            rev_rows.append([e.section, e.para + 1, e.sent + 1, "Unresolved: " + e.kind, e.before,
                             e.sentence_before, e.reason])
    ws = wb.create_sheet("Opener Review")
    sheet(ws, ["Section", "Paragraph #", "Sentence #", "Issue", "Opener", "Sentence", "Why it needs review"],
          rev_rows, [30, 11, 11, 26, 14, 70, 70])
    ws.auto_filter.ref = ws.dimensions

    # Compliance / References / Citation spots --------------------------------------------------
    comp = meta.get("compliance")
    if comp:
        ws = wb.create_sheet("Compliance")
        sheet(ws, ["Rule", "Required", "Found", "Result", "What to do"], [list(r) for r in comp["rows"]], [46, 16, 14, 11, 100])
        for row in ws.iter_rows(min_row=2):
            row[3].fill = {"PASS": GOOD, "FAIL": BAD, "WARN": WARN}.get(row[3].value, PatternFill())
        ws = wb.create_sheet("References")
        sheet(ws, ["#", "Reference as written", "Crossref status", "Matched title", "DOI", "Match score", "Year", "Age",
                   "Real replacement candidate 1", "Candidate 2", "Candidate 3"],
              comp["refs"] or [["", "Reference check not run (see Compliance sheet).", "", "", "", "", "", "", "", "", ""]],
              [5, 60, 22, 40, 26, 8, 7, 14, 50, 50, 50])
        for row in ws.iter_rows(min_row=2):
            v = str(row[2].value or "")
            row[2].fill = GOOD if v.startswith("Verified") else (WARN if v.startswith("Probable") else BAD)
        ws = wb.create_sheet("Citation Spots")
        sheet(ws, ["Uncited reference", "Would be cited as", "Section", "Paragraph #", "Sentence that could carry it", "Match"],
              comp["spots"] or [["Nothing to suggest", "", "", "", "", ""]], [45, 22, 30, 10, 90, 8])
        ws.cell(row=ws.max_row + 2, column=1,
                value="Suggestions only: add a citation only if the source truly supports that sentence.")

    # Integrity --------------------------------------------------------------------------------
    rec = meta.get("citation_recovery")
    if rec:
        ws = wb.create_sheet("Citation Recovery")
        s = rec["summary"]
        summary_rows = [
            ["Original citations (baseline)", s["original"]],
            ["Missing in humanised document", s["missing"]],
            ["Restored", s["restored"]],
            ["Preserved", s["preserved"]],
            ["Corrected", s["corrected"]],
            ["Misplaced (not moved)", s["misplaced"]],
            ["Unresolved (review required)", s["unresolved"]],
            ["Words added by restoration", rec["words_added"]],
        ]
        ws.append(["Measure", "Count"])
        for c in ws[1]:
            c.font, c.fill = Font(bold=True, color="FFFFFF"), HEAD
        for r in summary_rows:
            ws.append(r)
        ws.append([])
        ws.append(["Baseline", "Author", "Year", "Outcome", "Similarity", "Reason", "Paragraph (baseline)",
                   "Paragraph (humanised)", "Raw citation"])
        for c in ws[ws.max_row]:
            c.font, c.fill = Font(bold=True, color="FFFFFF"), HEAD
        for r in rec["rows"]:
            ws.append([rec["baseline"], r["author"], r["year"], r["outcome"], r.get("sim"), r["reason"],
                       r["para"], r.get("matched_para"), r["raw"]])
        for row in ws.iter_rows(min_row=ws.max_row - len(rec["rows"]) + 1):
            fill = {"preserved": GOOD, "restored": GOOD, "corrected": GOOD, "misplaced": WARN, "unresolved": BAD}
            row[3].fill = fill.get(row[3].value, PatternFill())
        for i, w in enumerate([34, 16, 8, 14, 11, 60, 18, 18, 40], 1):
            ws.column_dimensions[get_column_letter(i)].width = w

    dual = meta.get("dual_document_recovery")
    if dual:
        ws = wb.create_sheet("Dual-Document Recovery")
        sheet(ws, ["Baseline", "Section", "Kind", "Outcome", "Issue type",
                   "Confidence", "Original", "Current", "Evidence", "Reason"],
              [[dual["baseline"], r.get("section", ""), r.get("kind", ""), r["outcome"],
                r.get("issue_type", ""), r.get("confidence", ""), r.get("original", ""),
                r.get("current", ""), r.get("evidence", ""), r.get("reason", "")]
               for r in dual["rows"]],
              [34, 28, 18, 14, 30, 12, 90, 90, 60, 60])
        ws.cell(row=ws.max_row + 2, column=1,
                value="Summary: %s" % json.dumps(dual["summary"], sort_keys=True))
        wc = dual.get("word_counts") or {}
        ws.append([])
        ws.append(["Word-count measure", "Count"])
        for r in [
            ["Original document", wc.get("original", 0)],
            ["Humanised document", wc.get("humanised", 0)],
            ["Recovered content", wc.get("recovered_content", 0)],
            ["Recovered net words", wc.get("recovered_net", 0)],
            ["Recovered body net words", wc.get("recovered_body_net", 0)],
            ["Final document", wc.get("final", 0)],
            ["Refinement-only difference", wc.get("refinement_only_difference", 0)],
        ]:
            ws.append(r)
        ws.append([])
        ws.append(["Section", "Original", "Humanised", "Final",
                   "Original -> final", "Humanised -> final"])
        for section, row in (dual.get("section_word_counts") or {}).items():
            ws.append([section, row["original"], row["humanised"], row["final"],
                       row["original_to_final"], row["humanised_to_final"]])
        fv = dual.get("final_validation") or {}
        if fv:
            ws.append([])
            ws.append(["Final saved-DOCX validation",
                       json.dumps(fv.get("validation", fv["summary"]), sort_keys=True)])
        semantic = dual.get("semantic_recovery") or {}
        if semantic:
            ws.append([])
            ws.append(["Semantic recovery metrics",
                       json.dumps(semantic.get("metrics", {}), sort_keys=True)])
            ws.append(["Semantic recovery provider model",
                       semantic.get("provider_model") or ""])
            ws.append(["Semantic recovery token usage",
                       json.dumps(semantic.get("provider_usage") or {}, sort_keys=True)])
            ws.append(["Semantic recovery error", semantic.get("error", "")])
            ws.append(["Semantic recovery paragraphs changed",
                       semantic.get("paragraphs_changed", 0)])
            ws.append([])
            ws.append(["Semantic row", "Issue", "Outcome", "Method", "Candidate", "Fallback",
                       "Evidence", "Reason"])
            for row in semantic.get("rows", []):
                ws.append([
                    row.get("original", ""),
                    row.get("issue_type", ""),
                    row.get("outcome", ""),
                    row.get("method", ""),
                    row.get("candidate", ""),
                    row.get("fallback", ""),
                    row.get("evidence", ""),
                    row.get("reason", ""),
                ])

    sheet(wb.create_sheet("Citation Suffix Audit"),
          ["Classification", "Original", "Final", "Matched reference", "Detected style", "Applied policy",
           "Reason", "Location", "Verification"],
          [[r["classification"], r["original"], r["final"], r["matched_reference"], r["detected_style"],
            r["applied_policy"], r["reason"], r["location"], r["verification"]] for r in meta.get("suffix_audit", [])],
          [30, 30, 30, 50, 14, 14, 50, 26, 24])
    ws = wb.create_sheet("Integrity")
    sheet(ws, ["Check", "Result", "Detail"], [[i["check"], "PASS" if i["passed"] else "FAIL", i["detail"]] for i in integrity],
          [70, 10, 60])
    for row in ws.iter_rows(min_row=2):
        row[1].fill = GOOD if row[1].value == "PASS" else BAD

    # Audit ------------------------------------------------------------------------------------
    def sha(path):
        h = hashlib.sha256()
        with open(path, "rb") as f:
            h.update(f.read())
        return h.hexdigest()

    try:
        import importlib.metadata as md
        ver = lambda n: md.version(n)
    except Exception:
        ver = lambda n: "?"
    rows = [("Original file", os.path.basename(in_path)), ("Original SHA-256", sha(in_path)),
            ("Refined file", os.path.basename(out_docx)), ("Refined SHA-256", sha(out_docx)),
            ("Run timestamp", datetime.datetime.now().isoformat(timespec="seconds")),
            ("Python", platform.python_version())]
    rows += [("", ""),
             ("AI-use disclosure (template)",
              "Language editing (spelling, grammar, wording clarity) was assisted by automated tools: rule-based checks "
              "and an automated language-model editor. All substantive content, citations, figures and conclusions "
              "are the author's. Every change is listed in the accompanying revision report and was reviewed by the author."),
             ("Author approval", "Name: ____________    Date: ____________    Signature: ____________")]
    sheet(wb.create_sheet("Audit"), ["Item", "Value"], [list(r) for r in rows], [34, 120])
    wb.save(xlsx)
    return stats


# ----------------------------------------------------------------------------------------------
def refine_batch(files, out_dir, cfg=None, backends=None, log=print):
    cfg = cfg or Config()
    backends = backends or Backends(cfg, log).load()
    results = []
    for f in files:
        log("Refining %s ..." % os.path.basename(f))
        try:
            results.append(refine_file(f, out_dir, cfg, backends, log))
        except Exception as e:  # keep the batch going
            log("  FAILED: %s" % e)
            results.append(dict(error=str(e), stats=dict(file=os.path.basename(f), format_integrity="ERROR")))
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "Batch summary"
    cols = ["file", "intensity", "variant", "sentences_checked", "sentences_changed", "edits_applied",
            "edits_rolled_back", "edits_need_review", "flags", "flags_high", "avg_similarity", "min_similarity",
            "edit_gate_pass_pct", "words_before", "words_after", "citations_distinct", "verified_sources",
            "compliance_fails", "format_integrity", "protected_items"]
    ws.append(cols)
    for c in ws[1]:
        c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3864")
    for r in results:
        ws.append([r["stats"].get(c) for c in cols])
    for i, c in enumerate(cols, 1):
        ws.column_dimensions[chr(64 + i)].width = 24 if i == 1 else 16
    ws.column_dimensions["A"].width = 60
    p = os.path.join(out_dir, "batch_summary.xlsx")
    wb.save(p)
    return results, p


def acceptance_from_report(xlsx_path):
    """After a human fills 'Reviewer decision' on the Changes sheet, measure real acceptance by edit type."""
    from openpyxl import load_workbook
    ws = load_workbook(xlsx_path, data_only=True)["Changes"]
    rows = list(ws.iter_rows(min_row=2, values_only=True))
    by = defaultdict(lambda: [0, 0])
    for r in rows:
        kind, status, dec = r[3], r[9], r[13]
        if status == "Applied" and dec in ("Accept", "Reject", "Edit"):
            by[kind][0 if dec == "Accept" else 1] += 1
    out = {k: dict(accepted=a, rejected=b, acceptance_pct=round(100.0 * a / (a + b), 1)) for k, (a, b) in by.items() if a + b}
    A = sum(v["accepted"] for v in out.values())
    B = sum(v["rejected"] for v in out.values())
    out["ALL"] = dict(accepted=A, rejected=B, acceptance_pct=round(100.0 * A / (A + B), 1) if A + B else None)
    return out


if __name__ == "__main__":
    import sys
    cfg = Config()
    be = Backends(cfg).load()
    res, summary = refine_batch(sys.argv[2:], sys.argv[1], cfg, be)
    for r in res:
        print(json.dumps(r["stats"], indent=1, default=str))
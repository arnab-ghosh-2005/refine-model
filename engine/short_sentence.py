"""Context-aware short / vague sentence correction. Deterministic and model-free.

Rules (all candidates are checked by the caller's cheap_gate; nothing here adds facts):
  * A known vague sentence is reworded using only words already in the sentence or its paragraph
    (e.g. "The choice of technique matters" -> "The choice of technique matters for the results").
    The reword must name a topic that appears in the neighbouring sentences, otherwise it is refused.
  * An abrupt fragment that clearly continues the previous sentence is merged into it with a comma
    or colon. A fragment that is a standalone claim, or that carries a number/citation, is kept.
  * Short sentences are never merged on word count alone.
"""
import re

# Vague stock sentences (matched case-insensitively after stripping final punctuation).
_VAGUE = {
    "the choice of technique matters", "this is important", "the results are clear", "this is useful",
    "this is significant", "this is interesting", "this matters", "it matters",
}

_CITE = re.compile(r"\([A-Z][^()]*\d{4}[a-z]?\)|\b\d")
_STOP = {"the", "a", "an", "of", "and", "or", "to", "in", "on", "for", "is", "are", "was", "were", "be", "this",
         "that", "these", "those", "it", "its", "by", "with", "as", "at", "from", "than", "any", "one", "more",
         "effectively", "alone", "matters", "important", "clear", "useful", "significant", "interesting"}
_WORD = re.compile(r"[A-Za-z][A-Za-z\-]+")
_CONTINUATION_WORDS = {"and", "but", "or", "so", "which", "while"}


def _norm(s):
    return re.sub(r"\s+", " ", s.strip().rstrip(".!?").lower())


def _topic_words(text):
    return [w.lower() for w in _WORD.findall(text) if w.lower() not in _STOP and len(w) > 3]


def has_protected(text):
    """Numbers, citations or capitalised technical terms make a short sentence worth keeping as written."""
    return bool(_CITE.search(text)) or bool(re.search(r"\b[A-Z]{2,}\b", text))


def reword_vague(sentence, neighbours):
    """Reword a known vague sentence using a topic already present in the neighbouring sentences.
    Returns (candidate, reason) or (None, reason)."""
    key = _norm(sentence)
    if key not in _VAGUE:
        return None, "not a known vague sentence"
    context = " ".join(neighbours)
    own = set(_topic_words(sentence))
    # Anchor on a content word from the neighbouring sentences that the vague sentence does not already
    # use, so the reword adds a topic rather than repeating one. Most frequent wins; ties sort alphabetically.
    counts = {}
    for w in _topic_words(context):
        if w not in own:
            counts[w] = counts.get(w, 0) + 1
    if not counts:
        return None, "no topic in neighbouring sentences to anchor the reword"
    anchor = max(sorted(counts), key=lambda w: counts[w])
    # Only a topic that is already in the paragraph is named, so no new claim is introduced.
    core = sentence.strip().rstrip(".!?")
    if key in ("the choice of technique matters", "this matters", "it matters"):
        cand = "%s for the %s." % (core, anchor)
    else:
        # "This is important/useful/significant/interesting" and "The results are clear" are left for the
        # author: rewording them would have to assert what they are important or clear for.
        return None, "needs the author's own claim; reported, not rewritten"
    return cand, "vague sentence reworded using context topic '%s'" % anchor


def merge_fragment(prev, frag):
    """Merge an abrupt fragment into the previous sentence when it clearly continues it. Returns
    (merged_prev, reason) or (None, reason). The fragment's own words are kept; only one joint is added."""
    f = frag.strip()
    if not f or has_protected(f):
        return None, "fragment carries a number, citation or term; kept as written"
    if not f[0].islower():
        return None, "fragment is a standalone sentence"
    p = prev.rstrip()
    if not p.endswith("."):
        return None, "previous sentence does not end with a full stop"
    merged = p[:-1] + ", " + f
    return merged, "fragment merged into the previous sentence"


def is_continuation(fragment):
    """A sentence that begins with a lowercase conjunction: an abrupt continuation, merged in Phase A3."""
    f = fragment.strip()
    if not (bool(f) and f.split()[0].lower() in _CONTINUATION_WORDS and f[0].islower()):
        return False
    # A bibliography author list ("and Madichie, N.O.") is not an abrupt sentence: it has initials.
    if re.search(r"\b[A-Z]\.", f):
        return False
    return True


def is_short(sentence, min_words=10):
    return len(sentence.split()) < min_words


def review(sentences):
    """Report-only: short / vague sentences in a paragraph (used for the Short Sentence Review sheet)."""
    out = []
    for i, s in enumerate(sentences):
        if not s.strip():
            continue
        if _norm(s) in _VAGUE:
            out.append({"sentence_index": i, "issue": "Vague statement", "sentence": s.strip(),
                        "reason": "generic evaluative sentence; needs a specific claim from the author"})
        elif is_short(s) and not has_protected(s):
            out.append({"sentence_index": i, "issue": "Short sentence", "sentence": s.strip(),
                        "reason": "fewer than 10 words; check it states a complete point"})
    return out


_FRAGMENT_ADJ = re.compile(r"^(?P<frag>(?:significant|important|useful|relevant|sufficient|critical|valuable|"
                           r"effective|enough|necessary)\b[\s\S]*?)[.!?]?$", re.I)


def complete_fragment(fragment, prev):
    """Predicate fragment ("Significant enough to act upon.") that lacks its subject and verb. Its intended
    meaning depends on what the author judged significant, which the sentence does not state. It is therefore
    reported for the author and never merged or completed automatically. Returns (candidate, reason)."""
    if not _FRAGMENT_ADJ.match(fragment.strip()):
        return None, "not a predicate fragment"
    return None, "predicate fragment lacks a subject and verb; reported for the author, not completed"

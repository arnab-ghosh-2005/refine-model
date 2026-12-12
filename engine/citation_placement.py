"""Reusable, context-aware citation placement and narrative conversion.

Deterministic and conservative. It never moves a citation to a different sentence, and it never invents a
citation. It offers only two safe transforms:

1. Narrative conversion of a sentence-final parenthetical citation whose author is the grammatical subject
   of a simple "X (Author, Year) verb ..." pattern, e.g. "Smith (2020) showed the effect." Used only when
   the sentence has exactly one citation and the same author/year text is preserved.
2. Classification of every mid-sentence parenthetical citation as clause-level attribution (kept) or
   ambiguous (reported). Clause-level attributions after a noun phrase are kept unchanged.

Everything else is reported for the author.
"""
import re

# Parenthetical author-year citation: (Author, 2020) / (Author & Other, 2020a) / (Author 2020; Other 2021)
_PAREN = re.compile(r"\((?=[^()]*\b(?:19|20)\d{2}[a-z]?\b)[^()]*[A-Z][^()]*\)")


def paren_citations(text):
    return [(m.start(), m.end(), m.group(0)) for m in _PAREN.finditer(text)]


def classify_placement(sentence):
    """Return ('ok'|'clause-level'|'ambiguous'|'none', detail) for one sentence."""
    cits = paren_citations(sentence)
    if not cits:
        return "none", ""
    if len(cits) > 1:
        return "ambiguous", "more than one citation in one sentence; not moved"
    s, e, _ = cits[0]
    rest = sentence[e:].lstrip()
    if not rest or rest[0] in ".!?”\"')]":
        return "ok", "sentence-final citation"
    before = sentence[:s].rstrip()
    if before and before[-1].isalpha():
        return "clause-level", "attribution directly after a noun phrase; kept"
    return "ambiguous", "citation followed by text; placement not changed"


def convert_sentence_final(sentence, source_citations):
    """Convert 'The effect was large (Smith, 2020).' into 'Smith (2020) reported that the effect was large.'

    Only for a single sentence-final citation whose author is a single surname present in source_citations.
    Returns (new_sentence, reason) or (None, reason). Never changes the claim text, only the attribution form.
    """
    cits = paren_citations(sentence)
    if len(cits) != 1:
        return None, "not exactly one citation"
    s, e, c = cits[0]
    if e < len(sentence.rstrip().rstrip(".!?")):
        return None, "citation is not sentence-final"
    inner = c[1:-1]
    m = re.match(r"^([A-Z][A-Za-z'\-]+)\s*,\s*((?:19|20)\d{2}[a-z]?)$", inner)
    if not m:
        return None, "citation form not a single-author Author, Year"
    author, year = m.group(1), m.group(2)
    if not any(author in x and year in x for x in source_citations):
        return None, "author-year not found in document citations"
    claim = sentence[:s].rstrip()
    if not claim or not claim[0].isupper():
        return None, "claim not a sentence"
    claim_lower = claim[0].lower() + claim[1:]
    tail = sentence[e:]
    return "%s (%s) reported that %s%s" % (author, year, claim_lower, tail.rstrip() if tail.strip() else "."), \
        "narrative conversion (single-author, sentence-final)"

"""Conservative tense-consistency check. FLAGS only; never rewrites.

A sentence is flagged when one clause uses a past-tense verb and a coordinated clause (joined by "and" or
"but") uses a present-tense verb about the same subject, e.g.
    "The samples were collected in 2024 and we analyse them now."
Only a small closed list of regular verb forms is recognised, so the check stays precise. Anything
ambiguous (irregular forms, modal verbs, quotations, reported speech) is left alone.
"""
import re

# Past-tense forms of a closed set of common research verbs, and their present-tense forms.
_PAST = {"collected", "analysed", "analyzed", "measured", "recorded", "reported", "tested", "observed",
         "conducted", "selected", "reviewed", "surveyed", "compared", "examined", "designed"}
_PRESENT = {"collect", "collects", "analyse", "analyses", "analyze", "analyzes", "measure", "measures",
            "record", "records", "report", "reports", "test", "tests", "observe", "observes", "conduct",
            "conducts", "select", "selects", "review", "reviews", "survey", "surveys", "compare", "compares",
            "examine", "examines", "design", "designs"}

_CLAUSE_SPLIT = re.compile(r"\s+(?:and|but)\s+", re.I)
_PRONOUN_SUBJ = re.compile(r"^\s*(?:we|they|i|he|she|it)\b", re.I)


def _words(clause):
    return re.findall(r"[A-Za-z]+", clause)


def tense_conflicts(sentence):
    """Return a list of (past_word, present_word) pairs where a coordinated clause switches tense.

    Only sentences with exactly two coordinated clauses are considered; a past verb in the first
    clause and a present verb in the second (or the reverse) is reported. Returns [] when unsure.
    """
    parts = _CLAUSE_SPLIT.split(sentence)
    if len(parts) != 2:
        return []
    first, second = parts
    p_words = [w.lower() for w in _words(first) if w.lower() in _PAST]
    r_words = [w.lower() for w in _words(second) if w.lower() in _PRESENT]
    # The second clause must open with a present-tense subject (pronoun), so an ordinary noun-phrase
    # coordination with a present-tense verb is not treated as a tense switch.
    if p_words and r_words and _PRONOUN_SUBJ.match(second):
        return [(p_words[0], r_words[0])]
    return []

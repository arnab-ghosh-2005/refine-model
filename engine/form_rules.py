"""Conservative verb-form and adjective/adverb corrections.

Each rule is a closed pattern: a fixed auxiliary or verb followed by one fixed word. Nothing here changes
meaning, adds or removes words, or touches qualifiers. Each function returns a list of
(start, end, replacement, reason) spans in the input string, like grammar_rules.subject_verb_agreement.
"""
import re

# "were clearly shows" is NOT corrected. The only repairs that produce a grammatical sentence are a change of
# meaning-bearing words (delete the adverb, or use a passive participle such as "shown"), and a bare base-form
# verb after "were" is itself ungrammatical ("were clearly show"). So verb_form_after_auxiliary proposes nothing.
# Left as a function so the public name stays stable; it is removed from rule_grammar.


def verb_form_after_auxiliary(s):
    """Always returns []. See the comment above: no candidate repair preserves grammar and meaning."""
    return []


def _match_case(src, dst):
    return dst[:1].upper() + dst[1:] if src[:1].isupper() else dst


# Verb + adjective where the adverb is required: "work good" -> "work well". Closed list of verbs and the
# adjective that must become an adverb. Only fires when the adjective is the last word before punctuation
# or a closed function word, so "a good work" or "good work" noun phrases are not touched.
_VERB_ADJ_RX = re.compile(
    r"\b(?P<verb>work|works|worked|working|perform|performs|performed|performing|function|functions|functioned|"
    r"operate|operates|operated|run|runs|ran|behave|behaves|behaved)\s+(?P<adj>good|bad|quick|slow|careful|easy|hard)"
    r"(?=\s*(?:[,.;:!?)]|\s(?:and|but|or|when|in|under|with|for|because|although|while)\b|$))",
    re.I)
_ADJ_TO_ADV = {"good": "well", "bad": "badly", "quick": "quickly", "slow": "slowly", "careful": "carefully",
               "easy": "easily", "hard": "hard"}


def adjective_for_adverb(s):
    """'The method can work good' -> 'The method can work well'. Only the adjective word is replaced; the verb
    is left as written. 'hard' is excluded because it is already the adverb form."""
    out = []
    for m in _VERB_ADJ_RX.finditer(s):
        adj = m.group("adj").lower()
        if adj == "hard":
            # "work hard" is already correct as an adverb; "hard" is the adverb form. Leave it.
            continue
        out.append((m.start("adj"), m.end("adj"), _match_case(m.group("adj"), _ADJ_TO_ADV[adj]),
                    "Adjective used where an adverb is required (verb modifier)"))
    return out

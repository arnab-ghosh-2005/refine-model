"""Context-aware correction of awkward, informal or repeated sentence openers.

Deterministic and model-free. A suggestion changes only the opening word(s) of one sentence and
keeps the rest of the sentence unchanged. The caller must still pass every candidate through its
own meaning gate (citations, numbers, negation, qualifiers).

Rules:
  * Valid academic openers are left alone. An opener is considered only when it is informal
    (And / But / So / Also) or a transition already used earlier in the same paragraph.
  * A change is proposed only when the surrounding context supports it. Otherwise the case is
    returned as a 'reject' suggestion with a reason, and the text is not changed.
"""
import re

TRANSITIONS = {"however", "therefore", "thus", "consequently", "moreover", "furthermore", "additionally",
               "similarly", "conversely", "nevertheless", "nonetheless", "in contrast", "as a result"}
CONTRAST_SET = {"however", "nevertheless", "nonetheless", "conversely", "in contrast"}
CAUSAL_SET = {"therefore", "thus", "consequently", "as a result"}

# Causal replacements for "So". Contrastive words must never be used here.
CAUSAL_ALTERNATIVES = ["consequently", "therefore", "as a result", "thus"]
# Contrastive replacements for "But". Causal or additive words must never be used here.
CONTRAST_ALTERNATIVES = ["however", "nevertheless", "in contrast", "conversely"]
# Additive replacements for repeated additive transitions (Moreover / Furthermore / Additionally).
ADDITIVE_ALTERNATIVES = ["in addition", "additionally", "furthermore", "moreover"]

CONTRAST_CUE = re.compile(r"\b(?:not|never|although|rather than|instead|whereas|unlike|despite|yet|while)\b", re.I)
CAUSE_CUE = re.compile(r"\b(?:because|since|due to|as a result|leads? to|led to|results? in|cause[sd]?|"
                       r"therefore|hence)\b", re.I)
# Sentence-initial function words that are lower-cased when a transition is put in front of them.
_DETERMINERS = {"the", "this", "these", "that", "those", "it", "they", "there", "such", "their", "its",
                "a", "an", "some", "many", "most", "other", "both", "his", "her", "our", "we"}

_LEAD_RX = re.compile(r"^(?P<word>[A-Za-z]+)(?P<gap>,?\s+)(?P<rest>[\s\S]*)$")
_PHRASES = ("in contrast", "as a result")


def _cap(w):
    return w[:1].upper() + w[1:]


def _decap_first(rest):
    """Lower-case the first word only when it is a common determiner or pronoun (not a proper noun)."""
    m = re.match(r"([A-Za-z]+)", rest)
    if not m:
        return rest
    w = m.group(1)
    if w.lower() in _DETERMINERS and w[:1].isupper() and w != w.upper():
        return w.lower() + rest[len(w):]
    return rest


def _lead(sentence):
    s = sentence.strip()
    low = s.lower()
    for ph in _PHRASES + ("such as", "for example", "for instance"):
        if low.startswith(ph) and (len(s) == len(ph) or not s[len(ph)].isalpha()):
            rest = s[len(ph):].lstrip(" ,")
            return ph, s[:len(ph)], rest
    m = _LEAD_RX.match(s)
    if not m:
        return None
    return m.group("word").lower(), m.group("word"), m.group("rest")


def _seen_openers(prior_sentences):
    seen = {}
    for s in prior_sentences:
        lead = _lead(s)
        if lead:
            seen[lead[0]] = seen.get(lead[0], 0) + 1
    return seen


def suggest(sentence, prior_sentences=()):
    """Return a suggestion dict for ``sentence``, or None when its opener is fine.

    ``prior_sentences`` are the earlier sentences of the same paragraph, in order.
    action "replace": keys old_opener, new_opener, candidate, reason.
    action "reject":  key reason (a case was noticed but no safe change was made).
    """
    lead = _lead(sentence)
    if not lead:
        return None
    lw, raw, rest = lead
    if not rest.strip():
        return None
    if _starts_with(sentence.strip(), KEEP_AS_IS):
        return None   # "As such" is valid academic linking; never rewritten
    comp = check_completeness(sentence, prior_sentences)
    if comp:
        return comp
    seen = _seen_openers(prior_sentences)
    prev_context = " ".join(prior_sentences[-1:])  # immediately preceding sentence, for causal/contrast cues

    # 1. Informal connectives.
    if lw == "also":
        if seen.get("also", 0) == 0:
            return None   # a first "Also" is acceptable
        return {"action": "replace", "old_opener": raw, "new_opener": "", "reason": "repeated 'Also' opener",
                "candidate": _cap(rest)}

    if lw == "and":
        # Clause-initial "And" after a full sentence is informal; drop it and capitalise the remainder.
        return {"action": "replace", "old_opener": raw, "new_opener": "", "reason": "informal 'And' opener",
                "candidate": _cap(rest)}

    if lw == "but":
        if not (CONTRAST_CUE.search(rest) or CONTRAST_CUE.search(prev_context)):
            return {"action": "reject", "reason": "'But' opener with no clear contrast in the sentence or previous sentence; kept"}
        alt = next((c for c in CONTRAST_ALTERNATIVES if seen.get(c, 0) == 0), None)
        if alt is None:
            return {"action": "reject", "reason": "'But' opener; no unused contrast transition available"}
        return {"action": "replace", "old_opener": raw, "new_opener": _cap(alt) + ",",
                "candidate": _cap(alt) + ", " + _decap_first(rest), "reason": "informal 'But' opener; contrast supported by context"}

    if lw == "so":
        if not (CAUSE_CUE.search(prev_context) or CAUSE_CUE.search(rest)):
            return {"action": "reject", "reason": "'So' opener with no causal link in context; kept"}
        alt = next((c for c in CAUSAL_ALTERNATIVES if seen.get(c, 0) == 0), None)
        if alt is None:
            return {"action": "reject", "reason": "'So' opener; no unused causal transition available"}
        return {"action": "replace", "old_opener": raw, "new_opener": _cap(alt) + ",",
                "candidate": _cap(alt) + ", " + _decap_first(rest), "reason": "informal 'So' opener; causal link supported by context"}

    # 2. Repeated transitions within one paragraph: swap for an unused transition of the same family.
    if lw in TRANSITIONS and seen.get(lw, 0) >= 1:
        if lw in CONTRAST_SET:
            family = CONTRAST_ALTERNATIVES
        elif lw in CAUSAL_SET:
            family = CAUSAL_ALTERNATIVES
        else:
            family = ADDITIVE_ALTERNATIVES
        alt = next((c for c in family if c != lw and seen.get(c, 0) == 0), None)
        if alt is None:
            return {"action": "reject", "reason": "repeated '%s' opener; no unused alternative of the same kind" % raw}
        return {"action": "replace", "old_opener": raw, "new_opener": _cap(alt) + ",",
                "candidate": _cap(alt) + ", " + _decap_first(rest), "reason": "repeated '%s' opener" % raw}

    # 3. Dangling or ambiguous openers are reported, never rewritten.
    if lw == "being":
        return {"action": "reject", "reason": "'Being' opener may dangle; the main clause subject is needed to fix it"}
    if lw == "since":
        # "Since" + a clause with a verb and a comma after it is usually causal; "Since <date/year>" is temporal.
        temporal = re.match(r"(?:\d{4}|the\s+(?:19|20)\d{2}|(?:january|february|march|april|may|june|july|august|"
                            r"september|october|november|december)\b)", rest, re.I)
        no_cause = not CAUSE_CUE.search(rest)
        no_comma = "," not in rest[:80]
        if temporal or (no_cause and no_comma):
            return {"action": "reject", "reason": "'Since' may be temporal rather than causal; kept"}
        return None
    return None


# ---------------------------------------------------------------------------------------------
# Sentence-completeness and subordinate-opener checks (academic writing).
# A sentence that opens with a subordinator or an example phrase must still contain a main clause
# after the introductory part. These checks never invent content: they either report the problem
# (reject) or merge a fragment into the sentence before it, keeping every original word.
# ---------------------------------------------------------------------------------------------
SUBORDINATORS = ("although", "even though", "while", "whereas", "despite", "in spite of", "though",
                 "because", "as", "if", "when", "unless", "whether", "since", "after", "before")
# Example/elaboration openers. Academic text never starts a full sentence with these.
FRAGMENT_OPENERS = ("such as", "for example", "for instance", "including", "e.g.", "i.e.", "like", "namely")
# Bare linking phrases that are valid in academic writing when they refer back (kept, never rewritten).
KEEP_AS_IS = ("as such",)

_STRICT_VERB_RX = re.compile(
    r"\b(?:is|are|was|were|be|been|being|has|have|had|do|does|did|can|could|will|would|shall|should|"
    r"may|might|must|show|shows|showed|found|suggest|suggests|suggested|indicate|indicates|indicated|"
    r"lead|leads|led|increase|increased|decrease|decreased|remain|remained|became|become)\b", re.I)
_FINITE_VERB_RX = re.compile(
    r"\b(?:is|are|was|were|be|been|being|has|have|had|do|does|did|can|could|will|would|shall|should|"
    r"may|might|must|show|shows|showed|found|finds|find|suggest|suggests|suggested|report|reports|"
    r"reported|indicate|indicates|indicated|make|makes|made|lead|leads|led|increase|increased|"
    r"decrease|decreased|improve|improved|remain|remained|became|become|continue|continued|"
    r"continues|changed|changes|fell|rose|grew|affected|affects|produced|produces|provided|provides)\b"
    r"|\b\w+(?:ed|es)\b", re.I)


def _starts_with(sentence, phrases):
    low = sentence.strip().lower()
    for ph in sorted(phrases, key=len, reverse=True):
        if low.startswith(ph) and (len(low) == len(ph) or not low[len(ph)].isalpha()):
            return ph
    return None


def check_completeness(sentence, prior_sentences=()):
    """Return a suggestion for a sentence that opens with a subordinator or example phrase, or None.

    Only two outcomes are produced:
      * 'reject' with a reason when the sentence is an incomplete fragment or its subordinate
        opener has no main clause (the text is left unchanged for an author to fix).
      * None when the sentence is complete and its opener is valid.
    Rewriting a subordinate clause into a new main clause is deliberately not automated.
    """
    s = sentence.strip()
    if not s:
        return None
    frag = _starts_with(s, FRAGMENT_OPENERS)
    if frag:
        # "Such as X" is a fragment unless it contains a finite verb (then it is a full clause).
        if not _STRICT_VERB_RX.search(s):
            return {"action": "reject",
                    "reason": "sentence starts with '%s' and has no main verb: incomplete fragment; "
                              "attach it to the preceding sentence" % frag}
        return None
    sub = _starts_with(s, SUBORDINATORS)
    if sub in ("although", "even though", "while", "whereas", "despite", "in spite of", "though"):
        # A concessive opener needs a comma and a main clause with a finite verb after it.
        body = s[len(sub):]
        comma = body.find(",")
        if comma < 0:
            return {"action": "reject",
                    "reason": "'%s' clause has no separating comma before the main clause; "
                              "the sentence may be incomplete" % sub.capitalize()}
        main = body[comma + 1:]
        if not _FINITE_VERB_RX.search(main):
            return {"action": "reject",
                    "reason": "'%s' clause is not followed by a main clause with a verb; incomplete sentence"
                              % sub.capitalize()}
    return None


def apply_suggestion(suggestion):
    """Return the full replacement sentence for a 'replace' suggestion, otherwise None."""
    if not suggestion or suggestion.get("action") != "replace":
        return None
    cand = suggestion.get("candidate", "").strip()
    return cand or None


def review_paragraph(sentences):
    """Report-only review of one body paragraph. Never changes text.

    Returns a list of dicts {sentence_index, issue, opener, reason} for:
      * repeated transitions/openers within the paragraph (e.g. two "However" openers)
      * sentences rejected or flagged by ``suggest`` / ``check_completeness``
    """
    out = []
    seen = {}
    for i, s in enumerate(sentences):
        lead = _lead(s)
        if lead:
            key = lead[0]
            if key in TRANSITIONS or key in ("also", "and", "but", "so"):
                if seen.get(key, 0) >= 1:
                    out.append({"sentence_index": i, "issue": "Repeated opener", "opener": lead[1],
                                "reason": "'%s' already opens an earlier sentence in this paragraph" % lead[1]})
                seen[key] = seen.get(key, 0) + 1
        sug = suggest(s, sentences[:i])
        if sug and sug.get("action") == "reject":
            out.append({"sentence_index": i, "issue": "Opener needs author review",
                        "opener": lead[1] if lead else "", "reason": sug["reason"]})
    return out


# ---------------------------------------------------------------------------------------------
# Participial and conversational openers, with a validated retry ladder.
# Every candidate is produced here and then checked by the caller's meaning gate. A candidate is
# accepted only if the caller accepts it; this module never bypasses validation.
# ---------------------------------------------------------------------------------------------

# Participle-led opener "<Participle> <adverb/prep?> , <main clause>": Used together, Taken together, Based on, ...
_PARTICIPLE_OPENER = re.compile(
    r"^(?P<opener>(?P<verb>used|taken|based|given|having|looking|putting|being|combined|considered|"
    r"viewed|seen|judged|applied|assessed|compared|measured|analysed|analyzed|treated|grouped|"
    r"summarised|summarized)(?P<tail>(?:\s+[a-z]+){0,2}))\s*,\s*(?P<rest>[\s\S]+)$", re.I)

# Conversational or vague openers mapped to a direct academic form (opener only; rest is kept).
CONVERSATIONAL_OPENERS = {
    "having said that": "However",
    "that said": "However",
    "as can be seen": "As shown",
    "when it comes to": "For",
    "it is worth mentioning that": "Notably",
    "it is important to note that": "Notably",
    "it should be noted that": "Notably",
}


# Base-form verbs that can head the plural subject of "Used together, the X <verb> ..." (plural agreement in
# the source). Each maps to its singular third-person form, which the new subject "The combined use" needs.
_PLURAL_TO_SINGULAR_VERBS = {
    "support": "supports", "enable": "enables", "allow": "allows", "provide": "provides",
    "guide": "guides", "inform": "informs", "shape": "shapes", "drive": "drives", "help": "helps",
    "improve": "improves", "reduce": "reduces", "address": "addresses", "offer": "offers",
    "require": "requires", "show": "shows", "give": "gives", "make": "makes", "influence": "influences",
}
_VERB_ALT = "|".join(sorted(_PLURAL_TO_SINGULAR_VERBS, key=len, reverse=True))


def _combined_use(sentence):
    """'Used together, the three types of analytics support X' -> 'The combined use of the three types of
    analytics supports X'. Returns (candidate, reason) or (None, reason). The verb must come from the closed
    list above, so the noun phrase cannot run on into the rest of the sentence."""
    m = re.match(r"^used together\s*,\s*(?P<det>the|these|this|those)\s+(?P<noun>[^,]+?)\s+"
                 r"(?P<verb>%s)\s+(?P<rest>[\s\S]+)$" % _VERB_ALT, sentence.strip(), re.I)
    if not m:
        return None, "no pattern"
    noun = m.group("noun").strip()
    verb = _PLURAL_TO_SINGULAR_VERBS[m.group("verb").lower()]
    rest = m.group("rest")
    return "The combined use of the %s %s %s" % (noun, verb, rest), "participial 'Used together' opener"


def _attempt_ladder(sentence, prior_sentences):
    """Ordered candidate constructions for a participial/conversational opener. Each is a dict with
    'attempt' (1, 2, 3), 'candidate' and 'reason'. The caller validates each in turn."""
    s = sentence.strip()
    out = []
    low = s.lower()
    # Attempt 1: context-aware minimal rewrite of the opener.
    cand, why = (None, "") if any(low.startswith(k) for k in CONVERSATIONAL_OPENERS) else _combined_use(s)
    if cand:
        out.append({"attempt": 1, "candidate": cand, "reason": why})
    # Attempt 2: smaller targeted edit that removes the participial opener. Skipped when the opener is a
    # known conversational phrase ("Having said that"), which has its own mapping below.
    conv = any(low.startswith(k) for k in CONVERSATIONAL_OPENERS)
    m = None if conv else _PARTICIPLE_OPENER.match(s)
    if m:
        verb = m.group("verb").lower()
        tail = (m.group("tail") or "").strip()
        rest = m.group("rest")
        lead = (verb + (" " + tail if tail else "")).strip()
        out.append({"attempt": 2,
                    "candidate": _cap(rest),
                    "reason": "removed participial opener '%s' (main clause stands alone)" % lead})
    for opener, repl in CONVERSATIONAL_OPENERS.items():
        if low.startswith(opener):
            rest = s[len(opener):].lstrip(" ,")
            out.append({"attempt": 1, "candidate": "%s, %s" % (repl, _decap_first(rest)) if rest else None,
                        "reason": "conversational opener '%s' replaced" % opener})
            out = [o for o in out if o.get("candidate")]
            break
    if not out:
        out = _mandatory_openers(s)
    return out


# ---------------------------------------------------------------------------------------------
# Mandatory vague / conversational openers. Each rule only rearranges words already in the sentence.
# ---------------------------------------------------------------------------------------------
_TOGETHER_RX = re.compile(r"^together\s*,?\s+(?P<subj>(?:these|those|this|the|both|all)\b[\s\S]+)$", re.I)
_THERE_ARE_HOWEVER_RX = re.compile(r"^there\s+(?P<verb>is|are)\s*,?\s*(?P<adv>however|nevertheless|nonetheless)\s*,?\s*"
                                   r"(?P<rest>[\s\S]+)$", re.I)
_LOOKING_AT_RX = re.compile(r"^looking\s+at\s+(?P<obj>[^,]+?)\s*,\s*(?P<rest>[\s\S]+)$", re.I)


def _mandatory_openers(sentence):
    """Return a list of attempt dicts (attempt, candidate, reason) for the mandatory vague openers."""
    s = sentence.strip()
    out = []
    m = _TOGETHER_RX.match(s)
    if m:
        # "Together these methods move X" -> "These methods move X": the subject is kept and the vague
        # opener is removed. No word is added.
        out.append({"attempt": 1, "candidate": _cap(m.group("subj")),
                    "reason": "vague 'Together' opener removed; subject kept"})
    m = _LOOKING_AT_RX.match(s)
    if m and m.group("rest").strip():
        # "Looking at the data, the trend is clear." -> "The trend is clear." Only when the object already
        # appears in the main clause, so the opener is redundant and removing it loses no content.
        obj = m.group("obj").strip()
        core = re.sub(r"^(?:the|these|those|this|a|an)\s+", "", obj, flags=re.I).strip().lower()
        if core and core in m.group("rest").lower():
            out.append({"attempt": 1, "candidate": _cap(m.group("rest").strip()),
                        "reason": "redundant 'Looking at' opener removed; object already in main clause"})
    m = _THERE_ARE_HOWEVER_RX.match(s)
    if m and not _is_however_comma_form(s):
        # "There are however several limitations." (no comma after "however") is a grammar error: it is
        # repaired to "There are, however, several limitations." - the comma form the author uses correctly.
        # The earlier reorder to "However, there are..." is NOT applied: it contradicted correct writing.
        out.append({"attempt": 1, "candidate": "%s, %s, %s" % (
            "There " + m.group("verb").lower(), m.group("adv").lower(), m.group("rest")),
            "reason": "'There are however' missing comma; repaired to 'There are, however,'"})
    return out


_THERE_ARE_HOWEVER_NO_COMMA_RX = re.compile(r"^there\s+(?:is|are)\s+(?:however|nevertheless|nonetheless)\s+(?!,)\S",
                                            re.I)


def _is_however_comma_form(s):
    """True when the sentence already has the correct comma form (or no 'however' opener at all)."""
    return not _THERE_ARE_HOWEVER_NO_COMMA_RX.match(s)

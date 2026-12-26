"""General-purpose, narrowly scoped grammar corrections for academic prose.

Each rule returns (start, end, replacement, label) matches over one sentence. The caller applies them
through the same cheap_gate as every other rule, so a rule can never change a number, citation,
negation or proper noun.

Scope is deliberately narrow. A rule fires only when the subject noun and the verb form are read
from the immediate words. Subjects are classified by a closed list of common singular nouns and by
the explicit "and" compound form. Anything else is left unchanged.
"""
import re

# Singular count nouns that take a singular verb directly after "The <noun>".
SINGULAR_SUBJECT_NOUNS = {
    "university", "pilot", "system", "study", "project", "service", "organisation", "organization",
    "department", "team", "programme", "program", "trial", "experiment", "model", "policy",
    "intervention", "tool", "platform", "survey", "analysis", "framework", "review", "interface",
    "method", "approach", "evaluation", "result", "finding", "research", "government", "council",
    "institution", "college", "school", "company", "firm", "authority", "board", "committee",
    "supervisor", "employee", "participant", "student", "author",
    "table", "figure", "chart", "graph", "report", "paper", "article", "book", "question",
}

# Plural subject nouns that take a bare verb after "The <noun>" ("The results indicate").
PLURAL_SUBJECT_NOUNS = {
    "results", "findings", "pilots", "systems", "studies", "universities", "teams", "policies",
    "tables", "figures", "charts", "analyses", "participants", "students", "staff", "data",
    "resources", "services", "outcomes", "measures", "trials", "companies",
    "employees", "managers", "supervisors", "authors",
}

# Verb pairs: the form used with a singular subject ("has", "shows", ...) and with a plural subject.
# Only these forms are changed, and only when they disagree with the subject number.
VERB_SINGULAR_PLURAL = {
    "has": "have", "have": "has",
    "shows": "show", "show": "shows",
    "presents": "present", "present": "presents",
    "indicates": "indicate", "indicate": "indicates",
    "reduces": "reduce", "reduce": "reduces",
    "is": "are", "are": "is",
    "was": "were", "were": "was",
}
SINGULAR_FORMS = {"has", "shows", "presents", "indicates", "reduces", "is", "was"}
PLURAL_FORMS = {"have", "show", "present", "indicate", "reduce", "are", "were"}

_SUBJ_RX = re.compile(
    r"\b(?P<det>The|the|This|this|That|that|Its|its)\s+(?P<noun>[A-Za-z][A-Za-z\-]*)\s+"
    r"(?P<verb>has|have|shows|show|presents|present|indicates|indicate|reduces|reduce|is|are|was|were)\b")

# "The table and figure presents": two nouns joined by "and" form a plural subject.
_COMPOUND_RX = re.compile(
    r"\b(?P<det>The|the)\s+(?P<a>[A-Za-z][A-Za-z\-]*)\s+and\s+(?P<b>[A-Za-z][A-Za-z\-]*)\s+"
    r"(?P<verb>has|have|shows|show|presents|present|indicates|indicate|reduces|reduce|is|are)\b")

_BARE_SUBJECT_RX = re.compile(
    r"\b(?P<noun>companies|employees|managers|supervisors|participants|"
    r"students|staff|authors|systems|policies|departments|teams|studies|"
    r"results|findings|services|outcomes|measures|trials)\s+"
    r"(?P<verb>has|have|shows|show|presents|present|indicates|indicate|"
    r"reduces|reduce|is|are|was|were|implements|implement|uses|use|"
    r"reports|report|requires|require|does|do)\b")

_INTERVENING_SUBJECT_RX = re.compile(
    r"\b(?P<noun>outcomes|findings|results|studies|employees|participants|"
    r"students|staff|data|companies|managers|supervisors|authors)\s+"
    r"(?:[A-Za-z0-9][A-Za-z0-9\-]*\s+){0,4}"
    r"(?P<verb>does|do|is|are|was|were)\b")

_PAST_TENSE_SUBJECT_RX = re.compile(
    r"\b(?P<det>A|a|An|an|The|the|This|this|That|that)\s+"
    r"(?P<noun>[A-Za-z][A-Za-z\-]*)\s+"
    r"(?P<verb>send|do|choose)\b")
_PAST_TENSE_SUBJECT_TARGET = {"send": "sent", "do": "did", "choose": "chose"}

# Relative-clause subject-verb agreement: a plural human/actor head noun followed by "who/that"
# and a finite singular verb ("workers who sets", "managers who investigates"). Only closed noun
# and verb sets, so the rule stays narrow and cannot touch a valid sentence.
_RELATIVE_PLURAL_NOUNS = {
    "workers", "employees", "managers", "supervisors", "participants", "students",
    "staff", "authors", "people", "analysts", "researchers", "teams", "companies",
    "organisations", "organizations", "departments", "respondents",
}
_RELATIVE_PLURAL_VERB_TARGET = {
    "sets": "set", "feels": "feel", "chooses": "choose", "investigates": "investigate",
    "implements": "implement", "sends": "send", "requires": "require",
    "reports": "report", "shows": "show", "makes": "make", "uses": "use",
    "has": "have", "does": "do", "is": "are", "was": "were",
    "receives": "receive", "works": "work", "needs": "need", "wants": "want",
    "knows": "know", "thinks": "think", "takes": "take", "gets": "get",
    "gives": "give", "finds": "find", "keeps": "keep", "leaves": "leave",
    "behaves": "behave", "responds": "respond",
}
_RELATIVE_SUBJECT_RX = re.compile(
    r"\b(?P<noun>" + "|".join(sorted(_RELATIVE_PLURAL_NOUNS, key=len, reverse=True)) +
    r")\s+(?:who|that)\s+(?P<verb>[A-Za-z]+)\b", re.I)


def relative_clause_agreement(s):
    """Correct a finite singular verb after a plural relative-clause subject: 'workers who sets'."""
    out = []
    for m in _RELATIVE_SUBJECT_RX.finditer(s or ""):
        noun = m.group("noun").lower()
        verb = m.group("verb").lower()
        if noun not in _RELATIVE_PLURAL_NOUNS:
            continue
        target = _RELATIVE_PLURAL_VERB_TARGET.get(verb)
        if target is None:
            continue
        out.append((m.start("verb"), m.end("verb"), _match_case(m.group("verb"), target),
                    "Subject-verb agreement (relative clause plural subject)"))
    return out


def _match_case(src, dst):
    return dst[:1].upper() + dst[1:] if src[:1].isupper() else dst


_DISTRIB_RX = re.compile(
    r"\b(?:Each|each|Every|every|Neither|neither|Either|either)(?:\s+one)?\s+of\s+(?:the|these|those|our|their)\s+"
    r"(?:[A-Za-z][A-Za-z\-]*\s+)?(?P<noun>[A-Za-z][A-Za-z\-]*s)\s+(?P<verb>were|are)\b")


_DISTRIB_PREFIX_RX = re.compile(
    r"\b(?:Each|each|Every|every|Neither|neither|Either|either)"
    r"(?:\s+one)?\s+of\s+(?:(?:the|these|those|our|their)\s+)?$"
)


_PREP_BEFORE_NOUN_RX = re.compile(
    r"\b(?:of|within|in|for|to|from|with|by|on|at|across|among|between|under|over|about|into|through)\s+$", re.I)


def _noun_is_prepositional_object(s, det_start):
    """True when the 'det + noun' phrase is the object of a preposition ('within the organization are...'),
    so the noun is not the grammatical subject and the verb after it must agree with a different head."""
    return bool(_PREP_BEFORE_NOUN_RX.search(s[:det_start]))


def subject_verb_agreement(s):
    """Correct a verb that disagrees with a directly preceding subject noun.

    Singular subject from SINGULAR_SUBJECT_NOUNS with a plural verb: plural verb -> singular verb.
    Plural subject from PLURAL_SUBJECT_NOUNS with a singular verb: singular verb -> plural verb.
    Compound subject "The A and B" (both singular nouns) takes a plural verb.
    Anything not in these lists is left unchanged.
    """
    out = []
    for m in _SUBJ_RX.finditer(s):
        noun = m.group("noun").lower()
        verb = m.group("verb").lower()
        # "Every one of the participants was" -- the distributive subject is singular;
        # the noun after "of the" is not the subject, so leave it to _DISTRIB_RX.
        if _DISTRIB_PREFIX_RX.search(s[:m.start("det")]):
            continue
        # "...within the organization are" / "...of the research are": the noun is a prepositional object,
        # so it is not the subject. The verb belongs to a head that this rule cannot identify; leave it.
        if _noun_is_prepositional_object(s, m.start("det")):
            continue
        if noun in SINGULAR_SUBJECT_NOUNS and verb in PLURAL_FORMS:
            target = VERB_SINGULAR_PLURAL[verb]
            out.append((m.start("verb"), m.end("verb"), _match_case(m.group("verb"), target),
                        "Subject-verb agreement (singular subject)"))
        elif noun in PLURAL_SUBJECT_NOUNS and verb in SINGULAR_FORMS:
            target = VERB_SINGULAR_PLURAL[verb]
            out.append((m.start("verb"), m.end("verb"), _match_case(m.group("verb"), target),
                        "Subject-verb agreement (plural subject)"))
    for m in _COMPOUND_RX.finditer(s):
        a, b = m.group("a").lower(), m.group("b").lower()
        verb = m.group("verb").lower()
        if a in SINGULAR_SUBJECT_NOUNS and b in SINGULAR_SUBJECT_NOUNS and verb in SINGULAR_FORMS:
            target = VERB_SINGULAR_PLURAL[verb]
            out.append((m.start("verb"), m.end("verb"), _match_case(m.group("verb"), target),
                        "Subject-verb agreement (compound subject)"))
    # "Each/Every/Neither/Either of the <noun> were": the distributive subject is singular.
    # Only the 'were'/'was' and 'are'/'is' pair is changed, and only when the verb directly follows the noun phrase.
    for m in _DISTRIB_RX.finditer(s):
        verb = m.group("verb").lower()
        if verb in ("were", "are"):
            target = VERB_SINGULAR_PLURAL[verb]
            out.append((m.start("verb"), m.end("verb"), _match_case(m.group("verb"), target),
                        "Subject-verb agreement (distributive subject: each/every/neither/either of)"))
    out.extend(compound_plural_subject(s))
    out.extend(relative_clause_agreement(s))
    for m in _BARE_SUBJECT_RX.finditer(s):
        noun = m.group("noun").lower()
        verb = m.group("verb").lower()
        if _DISTRIB_PREFIX_RX.search(s[:m.start("noun")]):
            continue
        if noun in PLURAL_SUBJECT_NOUNS and verb in SINGULAR_FORMS:
            target = VERB_SINGULAR_PLURAL[verb]
            out.append((m.start("verb"), m.end("verb"), _match_case(m.group("verb"), target),
                        "Subject-verb agreement (bare plural subject)"))
        elif noun in PLURAL_SUBJECT_NOUNS and verb == "implements":
            out.append((m.start("verb"), m.end("verb"), "implement",
                        "Subject-verb agreement (bare plural subject)"))
        elif noun in PLURAL_SUBJECT_NOUNS and verb == "does":
            out.append((m.start("verb"), m.end("verb"), "do",
                        "Subject-verb agreement (bare plural subject)"))
    for m in _INTERVENING_SUBJECT_RX.finditer(s):
        noun = m.group("noun").lower()
        verb = m.group("verb").lower()
        if _DISTRIB_PREFIX_RX.search(s[:m.start("noun")]):
            continue
        if noun in PLURAL_SUBJECT_NOUNS and verb in ("does", "is", "was"):
            target = "do" if verb == "does" else (
                "are" if verb == "is" else "were")
            out.append((m.start("verb"), m.end("verb"), target,
                        "Subject-verb agreement (plural subject with modifier)"))
    for m in _PAST_TENSE_SUBJECT_RX.finditer(s):
        noun = m.group("noun").lower()
        if noun in SINGULAR_SUBJECT_NOUNS:
            verb = m.group("verb").lower()
            target = _PAST_TENSE_SUBJECT_TARGET[verb]
            out.append((m.start("verb"), m.end("verb"), _match_case(m.group("verb"), target),
                        "Past-tense subject-verb agreement"))
    dedup = {}
    for start, end, replacement, label in out:
        dedup[(start, end)] = (start, end, replacement, label)
    return list(dedup.values())


# Compound subject with a plural noun phrase, no determiner: "Skills gaps and resource constraints is examples".
# Both conjuncts must be plural nouns (in PLURAL_SUBJECT_NOUNS or ending in -s and in the closed list below),
# the verb must follow directly, and it must be a singular form. Changes only the verb.
_COMPOUND_PLURAL_RX = re.compile(
    r"(?<![A-Za-z\-])(?P<a>(?:[A-Za-z][A-Za-z\-]*\s+)?[A-Za-z][A-Za-z\-]*s)\s+and\s+"
    r"(?P<b>(?:[A-Za-z][A-Za-z\-]*\s+)?[A-Za-z][A-Za-z\-]*s)\s+"
    r"(?P<verb>is|was|has|shows|presents|indicates|reduces)\b")
_COMPOUND_PLURAL_NOUNS = {"gaps", "constraints", "resources", "barriers", "costs", "benefits", "risks", "limits",
                          "limitations", "findings", "results", "outcomes", "effects", "challenges", "factors",
                          "methods", "measures", "tools", "systems", "studies", "policies", "services",
                          "skills", "needs", "views", "concerns", "issues", "problems", "data", "methods"}
_COMPOUND_PLURAL_VERB = {"is": "are", "was": "were", "has": "have", "shows": "show", "presents": "present",
                         "indicates": "indicate", "reduces": "reduce"}


def _last_word(phrase):
    return phrase.split()[-1].lower()


def compound_plural_subject(s):
    """Plural compound subject ('X and Y') with a singular verb: change the verb only.
    Both conjuncts must be in the closed plural-noun list, so ordinary 'and' phrases are not touched.
    'Skills gaps and resource constraints is examples' -> the verb becomes 'are'."""
    out = []
    for m in _COMPOUND_PLURAL_RX.finditer(s):
        a, b = _last_word(m.group("a")), _last_word(m.group("b"))
        if a in _COMPOUND_PLURAL_NOUNS and b in _COMPOUND_PLURAL_NOUNS:
            v = m.group("verb").lower()
            out.append((m.start("verb"), m.end("verb"), _match_case(m.group("verb"), _COMPOUND_PLURAL_VERB[v]),
                        "Subject-verb agreement (plural compound subject)"))
    return out


def however_punctuation(s):
    """Add a comma before and after a mid-sentence contrast adverb when neither is present:
    'There are however several limitations' -> 'There are, however, several limitations'.
    Replacement covers only the spaces around the adverb, so the words themselves are unchanged.
    A semicolon or colon already before the adverb is a valid break: no comma is added (no ';,')."""
    out = []
    for m in re.finditer(r"(?<=\S)[ \t]+(?P<adv>however|nevertheless|nonetheless)(?=[ \t]+[a-z])", s, re.I):
        before = s[:m.start()]
        if before.rstrip().endswith((",", ";", ":")):
            continue
        out.append((m.start(), m.end(), ", " + m.group("adv") + ",", "Punctuation: commas around mid-sentence contrast adverb"))
    return out


_CLAUSE_START = r"(?:he|she|it|they|we|i|this|these|that|there|the|a|an|our|their|its|his|her)"


def comma_splice_flags(s):
    """Flag (never rewrite) a comma joining two independent clauses: 'A was X, B was Y.'

    Heuristic and conservative: a comma followed by a subject-like word and a finite-looking verb,
    with a comma-free clause on each side. Lists ('cost, time, and quality') are not flagged.
    Returns a list of (start, end, note) for the comma position.
    """
    out = []
    for m in re.finditer(r",\s+(?=" + _CLAUSE_START + r"\s+\w+\s+(?:is|are|was|were|has|have|had|did|does|do|can|will|would|could|may|might|remains?|became|became|shows?|showed)\b)", s, re.I):
        before = s[:m.start()]
        # the text before the comma must itself contain a verb-like clause (not just a list item)
        if not re.search(r"\b(?:is|are|was|were|has|have|had|did|does|do|can|will|would|could|may|might)\b", before, re.I):
            continue
        out.append((m.start(), m.end(), "possible comma splice: two independent clauses joined by a comma"))
    return out


_CONJ_ADVERBS = r"(?:however|therefore|moreover|furthermore|nevertheless|nonetheless|consequently|thus|hence|instead|indeed)"


def splice_semicolon(s):
    """Repair a comma splice that joins two independent clauses with a transition adverb:
    'The sample was small, however the effect was clear.' -> 'The sample was small; however, the effect was clear.'

    Only the comma before the adverb is replaced (by a semicolon), and a comma is added after the adverb when it
    lacks one. No word is added, removed or changed. Applies only when the text before the comma contains a
    finite verb and the text after the adverb does too, so list items and introductory phrases are untouched.
    """
    out = []
    for m in re.finditer(r",(?P<sp>[ \t]+)(?P<adv>" + _CONJ_ADVERBS + r")(?P<tail>,?)(?=[ \t]+[A-Za-z])", s, re.I):
        before = s[:m.start()]
        after = s[m.end():]
        if not re.search(r"\b(?:is|are|was|were|has|have|had|did|does|do|can|will|would|could|may|might|shows?|showed|remains?)\b", before, re.I):
            continue
        if not re.search(r"\b(?:is|are|was|were|has|have|had|did|does|do|can|will|would|could|may|might|shows?|showed|remains?)\b", after.split(".")[0], re.I):
            continue
        adv = m.group("adv")
        rep = ";" + m.group("sp") + _match_case(adv, adv) + ("" if m.group("tail") else ",")
        out.append((m.start(), m.end(), rep, "Comma splice: ', %s' -> '; %s,'" % (adv, adv)))
    return out


def _word_core(text):
    """Words only, lowercased: punctuation and case removed. Used to prove a structural edit changes no word."""
    return re.findall(r"[a-z0-9]+(?:['’\-][a-z0-9]+)*", text.lower())


def splice_split(s):
    """Split a comma splice with a transition adverb into two sentences, when both halves are complete clauses:
    'The sample was small, however the effect was clear.' -> 'The sample was small. However, the effect was clear.'

    Only punctuation and the capital letter of the adverb change; the words are kept (checked by _word_core in
    the caller). Returns [(start, end, replacement, label)] over the sentence text.
    """
    out = []
    rx = re.compile(r",(?P<sp>[ \t]+)(?P<adv>" + _CONJ_ADVERBS + r")(?P<tail>,?)(?=[ \t]+[A-Za-z])", re.I)
    finite = r"\b(?:is|are|was|were|has|have|had|did|does|do|can|will|would|could|may|might|shows?|showed|remains?)\b"
    for m in rx.finditer(s):
        before, after = s[:m.start()], s[m.end():]
        if not re.search(finite, before, re.I) or not re.search(finite, after, re.I):
            continue
        if re.search(r"[,;:]\s*$", before):
            continue
        adv = m.group("adv")
        tail = "" if m.group("tail") else ","
        rep = ". " + adv[0].upper() + adv[1:].lower() + tail
        out.append((m.start(), m.end(), rep, "Split comma splice at '%s'" % adv.lower()))
    return out


_RELATIVE_LEAD_RX = re.compile(r"^(Which|That|Whose|Where|When)\s+\S")


def fragment_merge(prev, frag):
    """Merge a relative-clause fragment ('Which limited the analysis.') into the sentence before it.
    Returns (merged_text, reason) or (None, reason). Only the capital letter of the fragment's first word and
    the full stop at the joint change; no word is added or removed."""
    f = frag.strip()
    p = prev.rstrip()
    if not _RELATIVE_LEAD_RX.match(f):
        return None, "fragment does not open with a relative word"
    if not p.endswith("."):
        return None, "previous sentence does not end with a full stop"
    if p.endswith(("?", "!")) or "?" in f or "!" in f:
        return None, "question or exclamation: not a fragment"
    # Refuse when the antecedent is uncertain. Conservative by design: a merge must be unambiguous.
    if _RELATIVE_NEG_RX.search(f):
        return None, "fragment carries negation or a qualifier: antecedent meaning not certain"
    if _PROTECTED_RX.search(f):
        return None, "fragment carries protected content (statistic or value): not merged"
    if _PLURAL_QUANT_RX.search(p):
        return None, "previous sentence has several candidate antecedents: not merged"
    if f.split()[0].lower() == "which" and not _CONTENT_NOUN_RX.search(p):
        return None, "'Which' has no clear antecedent in the previous sentence: not merged"
    lead = f[0].lower() + f[1:]
    return p[:-1] + ", " + lead, "relative fragment merged into the previous sentence"


_RELATIVE_NEG_RX = re.compile(r"\b(not|no|never|none|neither|nor|cannot|unlikely|unclear|uncertain)\b", re.I)
_PROTECTED_RX = re.compile(r"\b[pP]\s*[=<>]|\d|%")
_PLURAL_QUANT_RX = re.compile(r"\b(two|three|four|five|several|both|various|multiple|many|all)\b", re.I)
_CONTENT_NOUN_RX = re.compile(r"\b(study|trial|analysis|sample|design|model|results?|data|scope|method|approach|"
                              r"review|effect|cohort|system|process|limit\w*|finding\w*|evidence)\b", re.I)


def structural_check(orig, pieces):
    """Validate an authorised sentence split or merge. `orig` is the original sentence text; `pieces` are the
    resulting sentence texts in order. Returns (ok, reason).

    Passes only when: the word sequence is identical (ignoring punctuation and case); every number, negation
    word and qualifier appears the same number of times; and the only capitalisation change is the first letter
    of a sentence that was made by a split or lowered by a merge. Proper nouns and acronyms keep their case.
    """
    joined = " ".join(p.strip() for p in pieces if p.strip())
    if _word_core(orig) != _word_core(joined):
        return False, "word sequence changed by structural edit"
    if re.findall(r"\d+(?:[.,]\d+)?", orig) != re.findall(r"\d+(?:[.,]\d+)?", joined):
        return False, "number changed by structural edit"
    for w in _NEG_QUAL_WORDS:
        if len(re.findall(r"\b%s\b" % w, orig, re.I)) != len(re.findall(r"\b%s\b" % w, joined, re.I)):
            return False, "negation or qualifier changed by structural edit (%s)" % w
    # Capitals. A relative fragment merged into the previous sentence loses its sentence-initial capital
    # ("... study. Which limited ..." -> "... study, which limited ..."). That single letter may change, and only
    # when the lowercase lead word now follows a comma in the joined text.
    for m in re.finditer(r"\b(Which|That|Whose|Where|When)\b", orig):
        if re.search(r",\s+%s\b" % m.group(1).lower(), joined):
            orig = orig[:m.start(1)] + m.group(1).lower() + orig[m.end(1):]
    # A relative word that follows a comma inside a sentence is lowercase. A capital here is a new error.
    if re.search(r",\s+(Which|That|Whose|Where|When)\b", joined):
        return False, "capitalised relative word after a comma"
    orig_caps = [w for w in re.findall(r"\b[A-Z][A-Za-z0-9]*", orig)[1:]]
    joined_caps = set(re.findall(r"\b[A-Z][A-Za-z0-9]*", joined))
    for w in orig_caps:
        if w not in joined_caps:
            return False, "capitalised term or proper noun changed: " + w
    for w in re.findall(r"\b[A-Z]{2,}[A-Za-z0-9]*\b", orig):
        if w not in joined:
            return False, "acronym changed: " + w
    return True, ""


_NEG_QUAL_WORDS = ("not", "no", "never", "none", "neither", "nor", "only", "even", "also", "may", "might",
                   "could", "would", "should", "must", "can", "cannot", "however", "although", "though")


def article_correction(s):
    """Minimal-span fix for an article that disagrees with the sound of the next word.

    Changes only the article ('a' <-> 'an'), keeps its capitalisation, and only where _next_word_sound
    gives a clear verdict. Ambiguous words are left alone."""
    out = []
    for m in _ARTICLE_RX.finditer(s):
        art, word = m.group(1), m.group(2)
        sound = _next_word_sound(word)
        if sound is None:
            continue
        low = art.lower()
        if low == "a" and sound == "vowel":
            new = "an"
        elif low == "an" and sound == "consonant":
            new = "a"
        else:
            continue
        out.append((m.start(1), m.end(1), _match_case(art, new), "Article: '%s' -> '%s' before '%s'" % (art, new, word)))
    return out


_MODAL_VERB_MAP = {
    "feels": "feel", "chose": "choose", "investigates": "investigate",
    "implements": "implement", "sends": "send", "requires": "require",
    "reports": "report", "shows": "show", "makes": "make", "uses": "use",
    "has": "have", "is": "be", "was": "be", "are": "be", "were": "be",
}
_MODAL_RX = re.compile(
    r"\b(?P<modal>can|could|may|might|must|should|would|will|shall)\s+"
    r"(?P<verb>feels|chose|investigates|implements|sends|requires|reports|"
    r"shows|makes|uses|has|is|was|are|were)\b",
    re.I,
)


def modal_verb_agreement(s):
    """Correct a finite verb that follows a modal verb: 'could feels' -> 'could feel'."""
    out = []
    for m in _MODAL_RX.finditer(s):
        verb = m.group("verb").lower()
        target = _MODAL_VERB_MAP[verb]
        out.append((m.start("verb"), m.end("verb"), _match_case(m.group("verb"), target),
                    "Modal verb: base form required after '%s'" % m.group("modal")))
    return out


_POSSESSIVE_NOUNS = {
    "manager", "employee", "supervisor", "author", "participant", "student",
    "system", "policy", "department", "company", "firm", "organisation",
    "organization", "team", "study", "result", "finding", "intervention",
    "service", "platform", "model", "report", "paper", "article", "book",
    "programme", "program", "project",
}
_POSSESSIVE_RX = re.compile(
    r"\b(?P<noun>[A-Za-z]+)s\s+(?P<next>[A-Za-z]+)",
)
_POSSESSIVE_FOLLOW_NOUNS = {
    "behaviour", "behavior", "work", "policy", "response", "recovery",
    "role", "wellbeing", "health", "data", "performance", "schedule",
    "handling", "communication", "information", "choice", "choices",
    "request", "requests", "message", "messages",
}


def possessive_apostrophe(s):
    """Add a singular possessive apostrophe for known nouns: 'managers behaviour'."""
    out = []
    for m in _POSSESSIVE_RX.finditer(s):
        noun = m.group("noun").lower()
        if noun not in _POSSESSIVE_NOUNS:
            continue
        if m.group("next").lower() not in _POSSESSIVE_FOLLOW_NOUNS:
            continue
        replacement = _match_case(m.group("noun"), noun + "'s")
        out.append((m.start("noun"), m.end("noun") + 1, replacement,
                    "Possessive apostrophe: '%s's'" % noun))
    return out


_COMMON_SPELLING = {
    "distiction": "distinction",
    "assignd": "assigned",
    "sumarised": "summarised",
    "recieves": "receives",
    "evidense": "evidence",
    "previuos": "previous",
    "emergancy": "emergency",
    "seperately": "separately",
    "occurence": "occurrence",
    "definate": "definite",
    "adress": "address",
    "begining": "beginning",
    "comitted": "committed",
    "existance": "existence",
    "independant": "independent",
    "maintainance": "maintenance",
    "neccessary": "necessary",
    "publically": "publicly",
    "recomend": "recommend",
    "succesful": "successful",
    "treshold": "threshold",
    "transfered": "transferred",
    "usefull": "useful",
    "wierd": "weird",
    "writting": "writing",
}
_COMMON_SPELLING_RX = re.compile(
    r"\b(" + "|".join(sorted(_COMMON_SPELLING, key=len, reverse=True)) + r")\b",
    re.I,
)


def common_spelling(s):
    """Correct a closed set of frequent academic-prose spelling mistakes."""
    out = []
    for m in _COMMON_SPELLING_RX.finditer(s):
        source = m.group(0)
        target = _COMMON_SPELLING[source.lower()]
        out.append((m.start(), m.end(), _match_case(source, target),
                    "Common spelling: '%s' -> '%s'" % (source, target)))
    return out


def look_at_if(s):
    """Correct the malformed construction 'look at if' -> 'look at how'."""
    out = []
    for m in re.finditer(r"\blook\s+at\s+if,\s*and\s+how,\s*", s, re.I):
        out.append((m.start(), m.end(), "look at how ",
                    "Grammar: 'look at if, and how' -> 'look at how'"))
        return out
    for m in re.finditer(r"\blook\s+at\s+if\b", s, re.I):
        out.append((m.start(), m.end(), "look at how",
                    "Grammar: 'look at if' -> 'look at how'"))
    return out


def look_at_how_comma(s):
    """Remove a comma after 'look at how': 'look at how, setting' -> 'look at how setting'."""
    out = []
    for m in re.finditer(r"\blook\s+at\s+how,\s+", s, re.I):
        out.append((m.start(), m.end(), "look at how ",
                    "Grammar: comma removed after 'look at how'"))
    return out


_PAST_TENSE_NUMBER_RX = re.compile(
    r"\b(?P<number>\d+(?:\.\d+)?)\s+(?P<done>done)\b",
    re.I,
)


def past_tense_number(s):
    """Correct a bare past-tense construction: '16 done' -> '16 did'."""
    out = []
    for m in _PAST_TENSE_NUMBER_RX.finditer(s):
        out.append((m.start("done"), m.end("done"), "did",
                    "Past-tense number construction: 'done' -> 'did'"))
    return out


_THERE_WERE_EVIDENCE_RX = re.compile(
    r"\bthere\s+were\s+(?P<modifier>limited\s+)?evidence\b",
    re.I,
)


def there_were_evidence(s):
    """Correct 'there were limited evidence' -> 'there was limited evidence'."""
    out = []
    for m in _THERE_WERE_EVIDENCE_RX.finditer(s):
        replacement = "there was " + (m.group("modifier") or "") + "evidence"
        out.append((m.start(), m.end(), _match_case(m.group(0), replacement),
                    "Subject-verb agreement: 'there was' with uncountable evidence"))
    return out


def decimal_join(s):
    """Join a number split by a space after its point: '2. 5 minutes' -> '2.5 minutes'.

    Only the spurious full stop and space are removed; the digits are kept exactly. The caller's
    numeric gate then confirms the value is unchanged.
    """
    return [(m.start(), m.end(), ".", "Decimal spacing: '2. 5' -> '2.5'")
            for m in re.finditer(r"(?<=\d)\.\s+(?=\d)", s)]


_FRAGMENT_LEAD_RX = re.compile(r"^(Which|That|Who|Whose|Where|When)\s+(?P<rest>.+)$")


def relative_fragment(sentence):
    """Flag a sentence that opens with a relative pronoun and so depends on the sentence before it.
    Returns (is_fragment, reason). This flags only; the merge is decided by the caller."""
    m = _FRAGMENT_LEAD_RX.match(sentence.strip())
    if not m:
        return False, ""
    return True, "sentence opens with '%s' and depends on the previous sentence" % m.group(1)


# ----------------------------------------------------------------------------------------------
# Grammatical validation: count detectable errors before and after a candidate. A candidate is
# accepted only if it does not add an error and it does not leave an error with new wording.
# This is a conservative detector over closed patterns, not a parser: it can miss errors, so it
# is used to reject harmful candidates, never to certify a sentence as fully correct.
# ----------------------------------------------------------------------------------------------
# Article choice follows the SOUND of the next word, not its first letter. Only the two sound classes below
# are used. A word whose opening sound is not known here is "ambiguous" and gets no verdict (never rejected).
#   VOWEL_SOUND  : the next word begins with a vowel sound            -> "an"
#   CONS_SOUND   : the next word begins with a consonant sound        -> "a"
# Coverage is deliberately narrow and conservative. Known exceptions are listed explicitly:
#   silent h ("hour", "honest", "heir")              -> vowel sound, takes "an"
#   consonant-letter words with a vowel sound ("MBA", "FBI", "SQL" ... spoken letter-by-letter) -> see INITIALISMS
#   vowel-letter words with a consonant sound ("university", "European", "one", "unique", "useful", "user") -> "a"
_SOUND_VOWEL_WORDS = {"hour", "hours", "honest", "honestly", "honour", "honours", "heir", "heiress", "hono",
                      "mba", "mri", "mha", "fbi", "fda", "fao", "llm", "xbox", "x-ray", "x-rays", "eeg", "ecg",
                      "ai", "api", "ocr", "elearning", "e-learning", "email", "e-mail", "ego", "ethic", "ethics",
                      "emu", "ict", "erp", "us", "und", "imf", "nhs", "nhm", "hmm"}
_SOUND_CONS_WORDS = {"university", "universities", "universal", "unique", "uniform", "union", "unit", "units", "unity",
                     "unicorn", "europe", "european", "eu", "one", "once", "usage", "use", "used", "useful",
                     "user", "users", "usual", "usually", "utility", "utilities", "url", "uk", "ufo", "uav",
                     "uni", "eulogy", "euro", "eureka", "ewe", "yoga", "yule", "unanimous", "utopia", "ukrainian"}
# Acronyms pronounced as words: the sound is the spoken word, not the first letter. Explicit, so they are never
# judged by the letter rule. Verdicts are the spoken word's first sound.
# Acronyms with a pronunciation that depends on speaker or context ("SQL" is "sequel" or "es-kew-el"). The article
# is genuinely ambiguous, so no verdict is given and both "a SQL query" and "an SQL query" are accepted.
_AMBIGUOUS_ACRONYMS = {"sql"}
_WORD_READ_ACRONYMS = {
    "nasa": "consonant",    # "NAH-suh"
    "nato": "consonant",    # "NAY-toe"
    "laser": "consonant",   # "LAY-zer"
    "radar": "consonant",   # "RAY-dar"
    "scuba": "consonant",   # "SKOO-buh"
    "unesco": None,         # "you-NES-koh" or "you-NES-co": pronunciation not fixed here, no verdict
    "ram": "consonant",     # "RAM"
    "abs": "consonant",     # "ABS"
    "oecd": None,           # letter-spelled in general use but read "OH-ECD" in some sources: no verdict
}
# Acronyms and initialisms read as letter names: the sound follows the first letter's name.
_LETTER_VOWEL_START = set("AEFHILMNORSX")     # letter names that begin with a vowel sound: "an MBA", "an SQL" ... (SQL: "es")
_LETTER_CONS_START = set("BCDGJKPQTUVWYZ")  # letter names that begin with a consonant sound
_ARTICLE_RX = re.compile(r"\b(a|an)\s+([A-Za-z][A-Za-z\-]*)\b", re.I)
_NUMBER_START_RX = re.compile(r"^\d")
# Vowel-letter starts pronounced with a consonant sound ("a one-time", "a once-only").
_VOWEL_START_CONS_SOUND = {"one", "once", "onerous", "eulogy", "euro", "european", "eureka", "ewe", "yoga", "yule"}
# Consonant-letter starts pronounced with a vowel sound (silent h); "herb" varies by dialect, so it is excluded.
_CONS_START_VOWEL_SOUND = {"hour", "hours", "honest", "honor", "honour", "honorable", "honourable", "heir", "heiress"}
_DOUBLE_WORD_RX = re.compile(r"\b(\w+)\s+\1\b", re.I)
_SPACE_BEFORE_PUNCT_RX = re.compile(r"\s[,.;:!?](?!\d)")
_DOUBLE_PUNCT_RX = re.compile(r"[,;:][,;:]|[.!?]{2,}(?<!\.\.\.)")


def _next_word_sound(word):
    """'vowel', 'consonant', or None (ambiguous: no verdict). Conservative by design."""
    w = word.lower()
    if w in _AMBIGUOUS_ACRONYMS:
        return None
    if w in _WORD_READ_ACRONYMS:
        return _WORD_READ_ACRONYMS[w]
    if w in _SOUND_VOWEL_WORDS:
        return "vowel"
    if w in _SOUND_CONS_WORDS:
        return "consonant"
    if word.isupper() and len(word) <= 5:
        # An initialism is read letter by letter. Only the first letter's name decides, and only when it is clear.
        first = word[0]
        if first in _LETTER_VOWEL_START:
            return "vowel"
        if first in _LETTER_CONS_START:
            return "consonant"
        return None
    # Ordinary words not in the lexicon: a regular first letter gives the sound, except for known exceptions.
    # Ambiguous starts (u-, x-, digits, non-letters) get no verdict.
    if not word.isalpha() or not word.isascii():
        return None
    first = w[0]
    if first in "aeio":
        return "consonant" if w in _VOWEL_START_CONS_SOUND else "vowel"
    if first in "bcdfgjklmnpqrstvwyz":
        return "vowel" if w in _CONS_START_VOWEL_SOUND else "consonant"
    if first == "h":
        return "vowel" if w in _CONS_START_VOWEL_SOUND else "consonant"
    return None   # u-, x-, and other starts: no verdict


def _article_errors(s):
    """(a_before_vowel_sound, an_before_consonant_sound) counts. Ambiguous words are never counted."""
    a_err = an_err = 0
    for m in _ARTICLE_RX.finditer(s):
        art, word = m.group(1).lower(), m.group(2)
        sound = _next_word_sound(word)
        if sound is None:
            continue
        if art == "a" and sound == "vowel":
            a_err += 1
        if art == "an" and sound == "consonant":
            an_err += 1
    return a_err, an_err


def grammar_error_types(s):
    """Return a Counter-like dict of detectable grammatical error types in one sentence."""
    from collections import Counter
    c = Counter()
    s = s or ""
    a_err, an_err = _article_errors(s)
    c["article_a_before_vowel"] += a_err
    c["article_an_before_consonant"] += an_err
    c["repeated_word"] += len([m for m in _DOUBLE_WORD_RX.finditer(s)
                               if m.group(1).lower() not in {"had", "that", "is", "can", "very", "so", "no"}])
    c["space_before_punctuation"] += len(_SPACE_BEFORE_PUNCT_RX.findall(s))
    c["double_punctuation"] += len(_DOUBLE_PUNCT_RX.findall(s))
    c["modal_verb"] += len(modal_verb_agreement(s))
    c["possessive_apostrophe"] += len(possessive_apostrophe(s))
    c["common_spelling"] += len(common_spelling(s))
    c["subject_verb"] += len(subject_verb_agreement(s))
    c["look_at_if"] += len(look_at_if(s))
    c["look_at_how_comma"] += len(look_at_how_comma(s))
    c["past_tense_subject"] += len(
        [m for m in _PAST_TENSE_SUBJECT_RX.finditer(s)
         if m.group("noun").lower() in SINGULAR_SUBJECT_NOUNS])
    c["past_tense_number"] += len(past_tense_number(s))
    c["there_were_evidence"] += len(there_were_evidence(s))
    return c


def error_occurrences(s):
    """Set of (type, locator) for each detected error occurrence. The locator is the word or token involved,
    so two errors of the same type at different places are distinct, and fixing one does not hide another."""
    occ = set()
    for m in _ARTICLE_RX.finditer(s or ""):
        art, word = m.group(1).lower(), m.group(2)
        sound = _next_word_sound(word)
        if sound == "vowel" and art == "a":
            occ.add(("article_a_before_vowel", word.lower()))
        if sound == "consonant" and art == "an":
            occ.add(("article_an_before_consonant", word.lower()))
    for m in _DOUBLE_WORD_RX.finditer(s or ""):
        if m.group(1).lower() not in {"had", "that", "is", "can", "very", "so", "no"}:
            occ.add(("repeated_word", m.group(1).lower()))
    for m in _SPACE_BEFORE_PUNCT_RX.finditer(s or ""):
        occ.add(("space_before_punctuation", m.group(0).strip()))
    for m in _DOUBLE_PUNCT_RX.finditer(s or ""):
        occ.add(("double_punctuation", m.group(0)))
    for m in modal_verb_agreement(s or ""):
        occ.add(("modal_verb", m[3]))
    for m in possessive_apostrophe(s or ""):
        occ.add(("possessive_apostrophe", m[3]))
    for m in common_spelling(s or ""):
        occ.add(("common_spelling", m[3]))
    for m in look_at_if(s or ""):
        occ.add(("look_at_if", m[3]))
    for m in look_at_how_comma(s or ""):
        occ.add(("look_at_how_comma", m[3]))
    for m in _PAST_TENSE_SUBJECT_RX.finditer(s or ""):
        if m.group("noun").lower() in SINGULAR_SUBJECT_NOUNS:
            occ.add(("past_tense_subject", m.group("verb").lower()))
    for m in past_tense_number(s or ""):
        occ.add(("past_tense_number", m[3]))
    for m in there_were_evidence(s or ""):
        occ.add(("there_were_evidence", m[3]))
    for m in subject_verb_agreement(s or ""):
        occ.add(("subject_verb", m[3]))
    return occ


def grammar_regressions(orig, cand):
    """Error types the candidate introduces, compared occurrence by occurrence.

    An occurrence is new when its (type, locator) pair was not in the original. So removing one article error
    and adding a different article error of the same type is still reported. Aggregate counts are not used."""
    worse = sorted({t for t, _ in error_occurrences(cand) - error_occurrences(orig)})
    # Compound plural subject with a singular verb: count mismatches the candidate has that the original did not.
    _cand_bad = {m.group(0).lower() for m in _COMPOUND_PLURAL_RX.finditer(cand)
                 if _last_word(m.group("a")) in _COMPOUND_PLURAL_NOUNS and _last_word(m.group("b")) in _COMPOUND_PLURAL_NOUNS}
    _orig_bad = {m.group(0).lower() for m in _COMPOUND_PLURAL_RX.finditer(orig)
                 if _last_word(m.group("a")) in _COMPOUND_PLURAL_NOUNS and _last_word(m.group("b")) in _COMPOUND_PLURAL_NOUNS}
    if _cand_bad - _orig_bad:
        worse.append("subject_verb")
    # Subject-verb: a candidate that re-introduces a disagreement the original did not have.
    for m in _SUBJ_RX.finditer(cand):
        noun, verb = m.group("noun").lower(), m.group("verb").lower()
        if noun in SINGULAR_SUBJECT_NOUNS and verb in PLURAL_FORMS:
            if not any(x.group("noun").lower() == noun and x.group("verb").lower() == verb for x in _SUBJ_RX.finditer(orig)):
                worse.append("subject_verb")
        if noun in PLURAL_SUBJECT_NOUNS and verb in SINGULAR_FORMS:
            if not any(x.group("noun").lower() == noun and x.group("verb").lower() == verb for x in _SUBJ_RX.finditer(orig)):
                worse.append("subject_verb")
    return sorted(set(worse))


# Finite-verb construction broken by an adverb: "were clearly shows" (bare -s) and "were clearly show" (base form)
# are both ungrammatical. Neither is repaired automatically; any sentence containing one is counted as an error.
_BARE_S_AFTER_PLURAL_AUX_RX = re.compile(
    r"\b(?:were|are|have)\s+(?:clearly|quickly|easily|directly|largely|mostly|strongly|slowly|rapidly|significantly"
    r"|substantially|generally)\s+(?:shows?|presents?|indicates?|reduces?|suggests?)\b", re.I)
_ADJ_FOR_ADV_RX = re.compile(
    r"\b(?:work|works|worked|working|perform|performs|performed|performing|function|functions|functioned|operate|"
    r"operates|operated|run|runs|ran|behave|behaves|behaved)\s+(?:good|bad|quick|slow|careful|easy)"
    r"(?=\s*(?:[,.;:!?)]|\s(?:and|but|or|when|in|under|with|for|because|although|while)\b|$))", re.I)


def residual_agreement_errors(s):
    """Count agreement, verb-form and adverb errors detectable in one sentence.

    Pattern-only counts (no call into form_rules, which calls this function to validate its own proposals):
    subject-verb mismatches from _SUBJ_RX, compound-plural subjects with a singular verb, a bare -s verb after a
    plural auxiliary plus manner adverb, and a verb followed by an adjective that should be an adverb.
    Used by correction_outcomes to decide whether an applied grammar edit still leaves a detectable error."""
    s = s or ""
    n = 0
    for m in _SUBJ_RX.finditer(s):
        noun, verb = m.group("noun").lower(), m.group("verb").lower()
        if noun in SINGULAR_SUBJECT_NOUNS and verb in PLURAL_FORMS:
            n += 1
    for m in _BARE_SUBJECT_RX.finditer(s):
        noun, verb = m.group("noun").lower(), m.group("verb").lower()
        if noun in PLURAL_SUBJECT_NOUNS and (
                verb in SINGULAR_FORMS
                or verb in ("implements", "does")):
            n += 1
    for m in _INTERVENING_SUBJECT_RX.finditer(s):
        noun, verb = m.group("noun").lower(), m.group("verb").lower()
        if noun in PLURAL_SUBJECT_NOUNS and verb in ("does", "is", "was"):
            n += 1
        elif noun in PLURAL_SUBJECT_NOUNS and verb in SINGULAR_FORMS:
            n += 1
    for m in _COMPOUND_PLURAL_RX.finditer(s):
        if _last_word(m.group("a")) in _COMPOUND_PLURAL_NOUNS and _last_word(m.group("b")) in _COMPOUND_PLURAL_NOUNS \
                and m.group("verb").lower() in _COMPOUND_PLURAL_VERB:
            n += 1
    n += len(_BARE_S_AFTER_PLURAL_AUX_RX.findall(s))
    n += len(_ADJ_FOR_ADV_RX.findall(s))
    n += len(relative_clause_agreement(s))
    n += len([
        m for m in _PAST_TENSE_SUBJECT_RX.finditer(s)
        if m.group("noun").lower() in SINGULAR_SUBJECT_NOUNS
    ])
    n += len(past_tense_number(s))
    return n


def is_genuine_fix(orig, cand):
    """Classify a candidate as 'genuine' (fixes a detectable error and adds none), 'optional' (no detectable
    error changed; a style choice), 'noop' (identical text), or 'harmful' (adds a detectable error)."""
    if orig.strip() == cand.strip():
        return "noop"
    if grammar_regressions(orig, cand):
        return "harmful"
    a, b = grammar_error_types(orig), grammar_error_types(cand)
    fixed = any(b.get(k, 0) < a.get(k, 0) for k in a)
    return "genuine" if fixed else "optional"


# ----------------------------------------------------------------------------------------------
# Contextual academic-style detection (deterministic, closed patterns). These only FLAG a sentence as eligible
# for a contextual model rewrite. They never change text. Patterns are conservative: a false positive costs one
# model call, which is still gated; a false negative leaves the sentence as written. Clean sentences are not flagged.
# ----------------------------------------------------------------------------------------------
_INFORMAL_RX = re.compile(
    r"\b(a lot of|lots of|kind of|sort of|pretty much|a bunch of|stuff|things like|really|super|"
    r"big|huge|get|got|gonna|wanna|basically|actually|anyway|you know|so basically)\b", re.I)
_WORDY_RX = re.compile(
    r"\b(due to the fact that|in order to|at this point in time|in the event that|for the purpose of|"
    r"a large number of|the majority of the|with regard to|in spite of the fact that|it is important to note that|"
    r"it should be noted that|in the process of)\b", re.I)
_REDUNDANT_RX = re.compile(
    r"\b(past history|future plans|final outcome|end result|advance planning|free gift|completely finished|"
    r"combined together|each and every|first and foremost|null and void|true fact|revert back|repeat again|"
    r"return back|join together|unexpected surprise|added bonus)\b", re.I)
_AWKWARD_RX = re.compile(
    r"\b(is the one that is|there is a need for the need|the reason why is because|the thing is that|"
    r"what it is is|is a situation where)\b", re.I)



# ----------------------------------------------------------------------------------------------
# Extended contextual detection (flag only; never removes words). Each pattern needs a specific
# construction, not a bare word, so valid academic terms (e.g. "reading and writing", "control and
# treatment", "positive and negative affect") are not flagged.
# ----------------------------------------------------------------------------------------------
_AWKWARD_EXT_RX = re.compile(
    r"\b(regarding the matter of|with respect to the matter of|it is the case that|the fact of the matter is|"
    r"in the area of the|on the subject of the|a great deal of the sense of)\b", re.I)
# Redundant pairs: two near-synonyms joined by 'and' where the pairing repeats one meaning.
# Restricted to closed pairs that are redundant in ordinary academic use.
_REDUNDANT_PAIR_RX = re.compile(
    r"\b(reviewed and examined|examined and reviewed|read and understood|"
    r"each and every|full and complete|past and previous|basic and fundamental|"
    r"close and near|final and last|true and accurate|new and novel|"
    r"sum and total|various different|several different|future and upcoming)\b", re.I)
_COMPLICATED_RX = re.compile(
    r"\b(endeavou?red to ascertain|endeavou?red to commence|in an attempt to ascertain|"
    r"utili[sz]ed in order to|facilitate the commencement of|the commencement of the|"
    r"for the reason that|in view of the fact that|it was determined that the)\b", re.I)
_FILLER_EXT_RX = re.compile(
    r"\b(in fact|as a matter of fact|needless to say|it goes without saying|at the end of the day|"
    r"when all is said and done|for all intents and purposes|in actual fact)\b", re.I)
_INFORMAL_EXT_RX = re.compile(
    r"\b(a whole lot|tons of|loads of|a ton of|kinda|sorta|gotten|figure out|find out about|"
    r"check out|look into|go over|point out that)\b", re.I)


def _repeated_ideas(s):
    """Two sentence-level claims that restate one another (same content words in a short span) inside one
    sentence, joined by a restating connective. Deterministic: requires a restating marker, not word overlap."""
    return bool(re.search(r"\b(in other words|that is to say|put differently|i\.e\.,?)\b", s, re.I)
                and re.search(r"\b\w{5,}\b", s))


_NOT_PROSE_RX = re.compile(r"https?://|doi\.org|www\.|\bAvailable at\b|\bSource:|\bn/d\b|\bpp\.|\bet al\b", re.I)


def _weak_coherence(s):
    """Two claims joined only by a full stop or semicolon, with no connective and no shared content word.
    Excludes reference, source and URL lines. A parallel comparison ('X in FY2025; Y in FY2024') is still
    connected by its shared structure, so it is accepted when both clauses share a word of 4+ letters."""
    if _NOT_PROSE_RX.search(s):
        return False
    parts = re.split(r"[.;]\s+", s.strip())
    if len(parts) != 2:
        return False
    # Compare content words only: year and period labels (FY2025, 2024) do not connect two clauses.
    a = {w for w in re.findall(r"[a-z]{4,}", parts[0].lower())}
    b = {w for w in re.findall(r"[a-z]{4,}", parts[1].lower())}
    if re.search(r"\b(FY|Q[1-4]|\d{4})\w*", parts[0] + " " + parts[1], re.I):
        # Parallel financial/period comparisons are structurally linked; do not flag them as unconnected.
        return False
    connective = re.search(r"\b(however|therefore|thus|because|although|whereas|consequently|moreover|"
                           r"furthermore|in contrast|similarly|as a result|while|whilst|but|and)\b", s, re.I)
    return bool(a and b and not (a & b) and not connective and len(s.split()) <= 20)


def contextual_issues(s):
    """Return a sorted list of contextual style issues in one sentence (empty if none). Deterministic, no model.
    Categories: informal, wordy, redundant, awkward, repetition (a content word repeated within 6 words)."""
    s = s or ""
    issues = []
    if _INFORMAL_RX.search(s):
        issues.append("informal")
    if _WORDY_RX.search(s):
        issues.append("wordy")
    if _REDUNDANT_RX.search(s):
        issues.append("redundant")
    if _AWKWARD_RX.search(s) or _AWKWARD_EXT_RX.search(s):
        issues.append("awkward")
    if _REDUNDANT_PAIR_RX.search(s):
        issues.append("redundant")
    if _COMPLICATED_RX.search(s):
        issues.append("complicated")
    if _FILLER_EXT_RX.search(s):
        issues.append("filler")
    if _INFORMAL_EXT_RX.search(s) and not _NOT_PROSE_RX.search(s):
        issues.append("informal")
    if _repeated_ideas(s):
        issues.append("repeated_idea")
    if _weak_coherence(s):
        issues.append("coherence")
    words = [w.lower() for w in re.findall(r"[A-Za-z]+", s)]
    stop = {"the", "a", "an", "of", "and", "or", "to", "in", "is", "are", "was", "were", "be", "that", "it",
            "for", "on", "with", "as", "by", "this", "these", "those", "at", "from", "which", "not", "but"}
    for i, w in enumerate(words):
        if len(w) > 3 and w not in stop and w in words[i + 1:i + 7]:
            issues.append("repetition")
            break
    return sorted(set(issues))

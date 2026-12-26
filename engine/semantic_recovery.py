"""Source-grounded semantic recovery integrated with the refinery pipeline."""
from __future__ import annotations

import hashlib
import json
import re
import threading
from collections import OrderedDict

try:
    from . import dual_document_recovery as DR
except ImportError:
    import dual_document_recovery as DR

try:
    from . import fact_validation
except ImportError:
    import fact_validation


TARGET_PROMPT = (
    "Restore the damaged sentence using the original source evidence. "
    "Preserve valid wording and formatting. Apply only these instructions: {instructions}. "
    "Original source evidence: {original}. "
    "Damaged sentence: "
)
TARGET_PROMPT_RETRY = (
    "Return only the corrected sentence. Use the original source evidence as authority. "
    "Change only the damaged facts or relationships identified by these instructions: "
    "{instructions}. Preserve all valid wording. Original source: {original}. "
    "Damaged sentence: "
)
# Concise structured prompt: source evidence and minimal edit instruction before the
# damaged sentence, ending with an explicit completion cue.
TARGET_PROMPT_STRUCTURED = (
    "Original: {original}\n"
    "Instruction: {instructions}\n"
    "Damaged: {damaged}\n"
    "Corrected sentence:"
)
TARGET_PROMPT_STRUCTURED_RETRY = (
    "Fix only the incorrect words using the original as authority.\n"
    "Original: {original}\n"
    "Instruction: {instructions}\n"
    "Damaged: {damaged}\n"
    "Corrected sentence:"
)


def apply_minimal_edits(damaged, edits):
    """Apply exact find/replace edits to the damaged sentence.

    Each ``find`` must be a unique substring of the current text. Returns
    ``None`` when the edit list is empty, malformed, or does not apply
    cleanly, so the caller can fall back to the rewrite model or source.
    """
    if not damaged or not isinstance(edits, list) or not edits:
        return None
    text = damaged
    for edit in edits:
        if not isinstance(edit, dict):
            return None
        find = edit.get("find")
        replace = edit.get("replace")
        if not isinstance(find, str) or not find or not isinstance(replace, str):
            return None
        if text.count(find) != 1:
            return None
        if replace == find:
            continue
        text = text.replace(find, replace, 1)
    if text == damaged:
        return None
    return text


def format_structured_instruction(instruction):
    """Build a concise structured edit instruction for the local rewriter."""
    if not isinstance(instruction, dict):
        return str(instruction or "")
    parts = []
    base = (instruction.get("correction_instruction") or "").strip()
    if base:
        parts.append(base)
    edits = instruction.get("edits") or []
    if edits:
        lines = []
        for edit in edits:
            if not isinstance(edit, dict):
                continue
            find = edit.get("find")
            replace = edit.get("replace")
            if isinstance(find, str) and isinstance(replace, str):
                if replace:
                    lines.append('Replace "%s" with "%s".' % (find, replace))
                else:
                    lines.append('Remove "%s".' % find)
        if lines:
            parts.append("Minimal edits: " + " ".join(lines))
    return " ".join(parts)


class LocalFlanRewriter:
    def __init__(self, backends):
        self.backends = backends

    def rewrite(self, original, damaged, instruction, retry=False):
        template = TARGET_PROMPT_RETRY if retry else TARGET_PROMPT
        prompt = template.format(instructions=instruction, original=original)
        candidates = self.backends.rewrite(
            [damaged], prompt, beams=4 if retry else 1)
        return candidates[0] if candidates else None

    def rewrite_structured(self, original, damaged, instruction, retry=False):
        template = TARGET_PROMPT_STRUCTURED_RETRY if retry else TARGET_PROMPT_STRUCTURED
        prompt = template.format(
            instructions=instruction, original=original, damaged=damaged)
        candidates = self.backends.rewrite(
            [""], prompt, beams=4 if retry else 1)
        return candidates[0] if candidates else None


class SemanticValidator:
    def __init__(self, backends=None, nli_threshold=0.72, similarity_threshold=0.55):
        self.backends = backends
        self.nli_threshold = nli_threshold
        self.similarity_threshold = similarity_threshold

    def validate(self, original, candidate):
        if not original.strip():
            return (
                candidate == "",
                "redundant content removed"
                if candidate == "" else "source-less content was not removed",
            )
        if not candidate or not isinstance(candidate, str):
            return False, "empty candidate"
        ratio = DR._ratio(original, candidate)
        issue = DR._semantic_issue_details(original, candidate)
        negation_paraphrase = (
            issue is not None
            and issue["issue_type"] == "negation_changed"
            and _is_negation_paraphrase(original, candidate)
        )
        if issue and not negation_paraphrase:
            return False, "source-grounded semantic issue remains"
        if _normalised_numeric_values(original) != _normalised_numeric_values(candidate):
            return False, "numerical values changed"
        if DR._currency_values(original) != DR._currency_values(candidate):
            return False, "currency values changed"
        nli_score = None
        if self.backends is not None:
            try:
                scores = self.backends.entailment([original], [candidate])
                nli_score = scores[0] if scores else None
                technical_change = (
                    DR._technical_terms(original) != DR._technical_terms(candidate)
                    and not DR._technical_terms_are_equivalent(original, candidate)
                )
                if (nli_score is not None
                        and nli_score < self.nli_threshold
                        and not negation_paraphrase
                        and not (issue is None and technical_change)
                        and not (issue is None and ratio >= 0.45)):
                    return False, "NLI consistency below threshold"
            except Exception:
                pass
        if ratio < self.similarity_threshold and nli_score is None:
            return False, "source similarity below threshold"
        return True, "validated"


_REMOVABLE_FILLER_WORDS = {
    "there", "are", "is", "was", "were", "however", "therefore", "thus", "also",
    "and", "but", "or", "so", "yet", "some", "several", "many", "few", "other",
    "others", "additional", "further", "moreover", "nevertheless", "nonetheless",
    "indeed", "notably", "overall", "generally", "usually", "often", "still",
    "note", "notes", "we", "it", "this", "that", "these", "those", "can", "may",
    "should", "must", "will", "would", "be", "been", "being", "have", "has",
    "had", "do", "does", "did", "a", "an", "the", "of", "to", "in", "on", "for",
    "with", "as", "by", "at", "from", "into", "about", "between", "among",
    "above", "below", "over", "under", "such", "certain", "certainly", "clearly",
    "obviously", "simply", "merely", "just", "only", "very", "quite", "rather",
    "important", "limitation", "limitations", "issue", "issues", "point",
    "points", "factor", "factors", "consideration", "considerations", "note",
    "caveat", "caveats", "aspect", "aspects", "detail", "details",
}


def _is_removable_filler(sentence):
    """True only for a content-free connective sentence that can be safely dropped.

    A humanised sentence that carries substantive words (actors, numbers, claims) is
    never deleted automatically; it is left for review so valid humanised wording and
    missing content are not destroyed.
    """
    from . import dual_document_recovery as _DR
    words = [w.lower() for w in _DR._words(sentence or "")]
    content = [w for w in words if w not in _REMOVABLE_FILLER_WORDS]
    return not content


def _source_is_safe(original):
    """Source text is only a fallback when it is itself grammatically and factually safe."""
    try:
        from . import grammar_rules
    except ImportError:
        import grammar_rules
    if any(grammar_rules.grammar_error_types(original).values()):
        return False
    if grammar_rules.residual_agreement_errors(original):
        return False
    if grammar_rules.subject_verb_agreement(original):
        return False
    if fact_validation.percentage_point_contradiction(original):
        return False
    if fact_validation.unsupported_strengthening("limited evidence", original):
        return False
    return True


class HeuristicFallbackProvider:
    def detect_batch(self, items):
        out = []
        for item in items:
            issue = _heuristic_issue(item["original"], item["damaged"])
            if issue:
                out.append({
                    "id": item["id"],
                    "has_semantic_error": True,
                    "issue_type": issue["issue_type"],
                    "confidence": issue["confidence"],
                    "evidence": issue["evidence"],
                    "correction_instruction": "Restore source evidence and preserve valid wording.",
                    "preserve": [],
                })
            else:
                out.append({
                    "id": item["id"],
                    "has_semantic_error": False,
                    "issue_type": "none",
                    "confidence": 1.0,
                    "evidence": "No source-grounded semantic issue detected.",
                    "correction_instruction": "No correction required.",
                    "preserve": [],
                })
        return out


_ISSUE_MAP = {
    "technical_terminology_changed": "terminology",
    "entity_or_actor_changed": "entity_or_actor",
    "responsibility_changed": "responsibility",
    "numerical_value_changed": "numerical_relationship",
    "currency_changed": "currency",
    "missing_facts_or_details": "missing_facts",
    "fabricated_or_unsupported_claim": "fabricated_claim",
    "cause_and_effect_changed": "semantic_distortion",
    "qualifier_or_modality_changed": "semantic_distortion",
    "negation_changed": "semantic_distortion",
    "missing_sentence_tail": "missing_facts",
    "citation_format_changed": "citation",
    "citation_attribution_changed": "citation",
}
# Deterministic source checks that are precise enough to override a provider "no error" row.
# Each one needs an exact, source-grounded difference (currency, number, negation or citation);
# soft checks such as word coverage are never used to overrule the provider.
_CROSSCHECK_TYPES = {
    "currency_changed", "numerical_value_changed", "negation_changed",
    "citation_format_changed", "citation_attribution_changed",
}
_CROSSCHECK_MIN_CONFIDENCE = 0.95
SEMANTIC_DISTORTION_CUES = {
    "always", "certain", "certainly", "false", "incorrect", "insignificant",
    "issues", "never", "no", "not", "only", "problem", "problems", "prevents",
}
COMMON_PARAPHRASE_VERBS = {
    "examines", "funds", "keeps", "records", "reviews", "supports",
    "uses", "utilises", "provides", "offers", "enhances", "improves",
    "considers", "across", "throughout", "assesses", "gives", "helps", "assists",
}
COMMON_PARAPHRASE_WORDS = COMMON_PARAPHRASE_VERBS | {"before", "prior", "to"}


def _canon_set(words):
    return {DR._canon(w) for w in words}


def _is_paraphrase_word(word):
    return word in {"before", "prior", "to"} or any(
        word in group for group in DR.PARAPHRASE_EQUIVALENTS)


def _paraphrase_only(o_words, c_words):
    """True when every differing word is a known paraphrase (group-canonical comparison)."""
    o_c, c_c = _canon_set(o_words), _canon_set(c_words)
    diff = (o_c - c_c) | (c_c - o_c)
    return all(_is_paraphrase_word(w) for w in diff)


def _is_negation_paraphrase(original, candidate):
    """Recognise a valid negation paraphrase such as 'unchanged' vs 'not changed'."""
    o = re.sub(r"\s+", " ", original or "").strip().lower()
    c = re.sub(r"\s+", " ", candidate or "").strip().lower()
    if "unchanged" in o and re.search(r"\b(?:has|is|was|are|were)?\s*not changed\b", c):
        return True
    if "unchanged" in c and re.search(r"\b(?:has|is|was|are|were)?\s*not changed\b", o):
        return True
    if re.search(r"\bno effect\b", o) and re.search(r"\bnot any effect\b", c):
        return True
    if re.search(r"\bno effect\b", c) and re.search(r"\bnot any effect\b", o):
        return True
    return False



def _citation_identity(text):
    identities = set()
    for m in re.finditer(
            r"\b([A-Z][A-Za-z]+(?:\s+et al\.?)?)\s*\(\s*((?:19|20)\d{2}[a-z]?)\)",
            text):
        identities.add((m.group(1).lower().replace(" ", ""), m.group(2).lower()))
    for m in re.finditer(r"\(([^()]*(?:19|20)\d{2}[a-z]?[^()]*)\)", text):
        for part in m.group(1).split(";"):
            c = re.search(
                r"([A-Z][A-Za-z]+(?:\s+et al\.?)?)\s*,\s*((?:19|20)\d{2}[a-z]?)",
                part)
            if c:
                identities.add((c.group(1).lower().replace(" ", ""), c.group(2).lower()))
    return identities


_NUMBER_WORDS = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
    "twelve": "12", "twenty": "20", "thirty": "30", "forty": "40",
    "fifty": "50", "hundred": "100",
}


def _normalised_numeric_values(text):
    values = []
    for token in re.findall(r"\b(?:\d+(?:\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten|twelve|twenty|thirty|forty|fifty|hundred)\b", text or "", re.I):
        values.append(_NUMBER_WORDS.get(token.lower(), token.lower()))
    return values


def _heuristic_issue(original, damaged):
    issue = DR._semantic_issue_details(original, damaged)
    if issue and DR._ratio(original, damaged) >= 0.55:
        original_citations = _citation_identity(original)
        damaged_citations = _citation_identity(damaged)
        if original_citations and original_citations == damaged_citations:
            issue = None
    if issue:
        if issue["issue_type"] == "qualifier_or_modality_changed":
            if (re.search(r"\bbefore\b", original, re.I)
                    and re.search(r"\bprior to\b", damaged, re.I)):
                issue = None
        if issue and issue["issue_type"] == "technical_terminology_changed":
            if DR._technical_terms_are_equivalent(original, damaged):
                issue = None
        if issue and issue["issue_type"] == "missing_facts_or_details":
            o_content = DR._content_words(original)
            c_content = DR._content_words(damaged)
            if _paraphrase_only(o_content, c_content):
                issue = None
    if issue:
        mapped = _ISSUE_MAP.get(issue["issue_type"], "semantic_distortion")
        return dict(issue, issue_type=mapped, raw_issue_type=issue["issue_type"])

    o_content = DR._content_words(original)
    c_content = DR._content_words(damaged)
    ratio = DR._ratio(original, damaged)
    missing = o_content - c_content
    added = c_content - o_content
    if (missing or added) and _paraphrase_only(missing, added):
        return None
    if ratio >= 0.30 and len(_canon_set(missing) - _canon_set(c_content)) >= 2:
        return {
            "issue_type": "missing_facts",
            "confidence": 0.90,
            "reason": "source facts missing",
            "evidence": "missing content words %s" % sorted(missing)[:12],
        }
    cue_added = added & SEMANTIC_DISTORTION_CUES
    if ratio >= 0.80 and cue_added:
        return {
            "issue_type": "semantic_distortion",
            "confidence": 0.88,
            "reason": "unsupported semantic qualifier added",
            "evidence": "added semantic cues %s" % sorted(cue_added)[:12],
        }
    if ratio >= 0.30 and len(o_content & c_content) / max(1, len(o_content)) < 0.55:
        return {
            "issue_type": "semantic_distortion",
            "confidence": 0.86,
            "reason": "semantic claim changed",
            "evidence": "source overlap is low",
        }
    o_nums = DR._numbers_without_citations(original)
    c_nums = DR._numbers_without_citations(damaged)
    if o_nums != c_nums:
        return {
            "issue_type": "numerical_relationship",
            "confidence": 0.96,
            "reason": "numerical relationship changed",
            "evidence": "original numbers %s; damaged numbers %s"
                         % (o_nums, c_nums),
        }
    return None


def _deterministic_crosscheck(original, damaged, row):
    """Return a derived error instruction when a provider "no error" row contradicts a
    precise source-grounded difference, otherwise None.

    The provider row itself is never changed; the caller uses the derived instruction for
    this one item only and does not cache it as a provider result.
    """
    if not original.strip():
        return None
    issue = _heuristic_issue(original, damaged)
    if not issue or issue.get("raw_issue_type") not in _CROSSCHECK_TYPES:
        return None
    if issue.get("confidence", 0) < _CROSSCHECK_MIN_CONFIDENCE:
        return None
    return {
        "id": row.get("id"),
        "has_semantic_error": True,
        "issue_type": issue["issue_type"],
        "confidence": issue["confidence"],
        "evidence": "deterministic source check: " + str(issue.get("evidence", ""))[:200],
        "correction_instruction": "Restore the source wording; the source states this fact exactly.",
        "preserve": [],
        "edits": [],
        "cross_checked": True,
    }


class SemanticRecoveryPipeline:
    def __init__(
        self,
        provider,
        local_rewriter,
        validator,
        fallback_provider=None,
        max_rewrites=2,
        log=lambda *a: None,
        cache_max_entries=2048,
    ):
        self.provider = provider
        self.local_rewriter = local_rewriter
        self.validator = validator
        self.fallback_provider = fallback_provider or HeuristicFallbackProvider()
        self.max_rewrites = max_rewrites
        self.log = log
        self.cache = OrderedDict()
        self.cache_max_entries = cache_max_entries
        self._lock = threading.RLock()
        self.reset_metrics()

    def reset_metrics(self):
        with getattr(self, "_lock", threading.RLock()):
            self.metrics = {
                "provider_calls": 0,
                "provider_batches": 0,
                "provider_fallbacks": 0,
                "cache_hits": 0,
                "cache_misses": 0,
                "minimal_edit_successes": 0,
                "local_rewrites": 0,
                "structured_local_rewrites": 0,
                "local_successes": 0,
                "source_fallbacks": 0,
                "unresolved": 0,
                "protected_locations": [],
            }

    @staticmethod
    def _cache_key(original, damaged):
        payload = json.dumps(
            [re.sub(r"\s+", " ", original or "").strip(),
             re.sub(r"\s+", " ", damaged or "").strip()],
            ensure_ascii=False,
        ).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    def _cached_instruction(self, original, damaged):
        key = self._cache_key(original, damaged)
        with self._lock:
            if key in self.cache:
                instruction = self.cache.pop(key)
                self.cache[key] = instruction
                self.metrics["cache_hits"] += 1
                return instruction
            self.metrics["cache_misses"] += 1
            return None

    def _store_instruction(self, original, damaged, instruction):
        if self.cache_max_entries <= 0:
            return
        key = self._cache_key(original, damaged)
        with self._lock:
            self.cache[key] = instruction
            self.cache.move_to_end(key)
            while len(self.cache) > self.cache_max_entries:
                self.cache.popitem(last=False)

    def _detect_instruction(self, item):
        cached = self._cached_instruction(item["original"], item["damaged"])
        if cached is not None:
            return cached
        rows, errors = self._detect_provider_rows([item])
        instruction = rows[0] if rows else None
        if instruction is not None:
            # Only confirmed provider-sourced successes are cached.
            self._store_instruction(item["original"], item["damaged"], instruction)
            return instruction
        instruction = self.fallback_provider.detect_batch([item])[0]
        with self._lock:
            self.metrics["provider_fallbacks"] += 1
        self.log("semantic provider fallback: %s" % str(
            errors.get(item["id"], "unknown"))[:120])
        return instruction

    def _local_rewrite(self, original, damaged, instruction, retry=False):
        """Use the concise structured prompt when the rewriter supports it."""
        structured = getattr(self.local_rewriter, "rewrite_structured", None)
        if callable(structured):
            self.metrics["structured_local_rewrites"] += 1
            return structured(
                original,
                damaged,
                format_structured_instruction(instruction),
                retry=retry,
            )
        return self.local_rewriter.rewrite(
            original, damaged, instruction["correction_instruction"],
            retry=retry)

    def process_pair(self, item_id, original, damaged, instruction=None):
        item = {"id": item_id, "original": original, "damaged": damaged}
        if instruction is None:
            instruction = self._detect_instruction(item)

        if not instruction["has_semantic_error"]:
            derived = _deterministic_crosscheck(original, damaged, instruction)
            if derived is not None:
                instruction = derived

        if not instruction["has_semantic_error"]:
            return {
                "id": item_id,
                "original": original,
                "damaged": damaged,
                "outcome": "preserved",
                "candidate": damaged,
                "instruction": instruction,
                "fallback": None,
                "method": "none",
                "validation": "no semantic error",
            }

        # A valid humanised paraphrase is authoritative for wording. The raw sentence
        # is only reference evidence; it never overrides a valid target sentence.
        if not _source_is_safe(original):
            return {
                "id": item_id,
                "original": original,
                "damaged": damaged,
                "outcome": "preserved",
                "candidate": damaged,
                "instruction": instruction,
                "fallback": None,
                "method": "none",
                "validation": "unsafe raw source; humanised wording preserved",
            }
        valid_damaged, damaged_reason = self.validator.validate(original, damaged)
        if (valid_damaged
                and "added semantic cues" not in instruction.get("evidence", "")
                and (instruction["issue_type"] != "missing_facts"
                     or instruction.get("confidence", 0) < 0.80
                     or fact_validation.unsupported_strengthening(
                         original, damaged) is not None)):
            return {
                "id": item_id,
                "original": original,
                "damaged": damaged,
                "outcome": "preserved",
                "candidate": damaged,
                "instruction": instruction,
                "fallback": None,
                "method": "none",
                "validation": "valid humanised wording preserved",
            }

        if not original.strip() and instruction["issue_type"] == "redundant_content":
            if instruction.get("confidence", 0) < 0.99 or not _is_removable_filler(damaged):
                self.metrics["unresolved"] += 1
                return {
                    "id": item_id,
                    "original": original,
                    "damaged": damaged,
                    "outcome": "unresolved",
                    "candidate": damaged,
                    "instruction": instruction,
                    "fallback": "none",
                    "method": "unresolved",
                    "validation": "extra humanised sentence needs review",
                }
            edited = apply_minimal_edits(damaged, instruction.get("edits"))
            if edited is not None and not edited.strip():
                valid, reason = self.validator.validate(original, edited)
                if valid:
                    self.metrics["minimal_edit_successes"] += 1
                    return {
                        "id": item_id,
                        "original": original,
                        "damaged": damaged,
                        "outcome": "corrected",
                        "candidate": edited,
                        "instruction": instruction,
                        "fallback": None,
                        "method": "minimal_edit",
                        "validation": reason,
                    }
            self.metrics["unresolved"] += 1
            return {
                "id": item_id,
                "original": original,
                "damaged": damaged,
                "outcome": "unresolved",
                "candidate": damaged,
                "instruction": instruction,
                "fallback": "none",
                "method": "unresolved",
                "validation": "redundant-content removal was not verified",
            }

        # Deterministic minimal sentence-level edits from the guidance, if any.
        # The unchanged semantic validator gates every candidate, but the candidate
        # may retain valid humanised wording instead of matching the raw sentence.
        edited = apply_minimal_edits(damaged, instruction.get("edits"))
        if edited is not None:
            valid, reason = self.validator.validate(original, edited)
            if valid:
                self.metrics["minimal_edit_successes"] += 1
                return {
                    "id": item_id,
                    "original": original,
                    "damaged": damaged,
                    "outcome": "corrected",
                    "candidate": edited,
                    "instruction": instruction,
                    "fallback": None,
                    "method": "minimal_edit",
                    "validation": reason,
                }

        for attempt in range(self.max_rewrites):
            self.metrics["local_rewrites"] += 1
            try:
                candidate = self._local_rewrite(
                    original, damaged, instruction, retry=attempt > 0)
            except Exception as exc:
                self.log("local rewrite failed: %s" % str(exc)[:120])
                candidate = None
            valid, reason = self.validator.validate(original, candidate)
            if valid:
                self.metrics["local_successes"] += 1
                return {
                    "id": item_id,
                    "original": original,
                    "damaged": damaged,
                    "outcome": "corrected",
                    "candidate": candidate,
                    "instruction": instruction,
                    "fallback": None,
                    "method": "local_rewrite",
                    "validation": reason,
                }

        if _source_is_safe(original):
            self.metrics["source_fallbacks"] += 1
            valid, reason = self.validator.validate(original, original)
        else:
            valid, reason = False, "raw source is not safe for automatic fallback"
        if valid:
            return {
                "id": item_id,
                "original": original,
                "damaged": damaged,
                "outcome": "corrected",
                "candidate": original,
                "instruction": instruction,
                "fallback": "source",
                "method": "source_fallback",
                "validation": reason,
            }
        self.metrics["unresolved"] += 1
        return {
            "id": item_id,
            "original": original,
            "damaged": damaged,
            "outcome": "unresolved",
            "candidate": damaged,
            "instruction": instruction,
            "fallback": "none",
            "method": "unresolved",
            "validation": reason,
        }

    def process_batch(self, items):
        instructions = [None] * len(items)
        sources = [None] * len(items)
        uncached = []
        for i, item in enumerate(items):
            cached = self._cached_instruction(item["original"], item["damaged"])
            if cached is not None:
                instructions[i] = cached
                sources[i] = "cache"
            else:
                uncached.append((i, item))
        if uncached:
            batch_items = [item for _, item in uncached]
            detected, errors = self._detect_provider_rows(batch_items)
            for pos, ((i, item), instruction) in enumerate(zip(uncached, detected)):
                if instruction is not None:
                    instructions[i] = instruction
                    sources[i] = "provider"
                    self._store_instruction(item["original"], item["damaged"], instruction)
                    continue
                # Failed provider rows use the heuristic only for this row, are
                # never cached, and never affect sibling rows.
                fallback = self.fallback_provider.detect_batch([item])[0]
                instructions[i] = fallback
                sources[i] = "fallback"
                with self._lock:
                    self.metrics["provider_fallbacks"] += 1
                self.log("semantic provider row fallback %s: %s" % (
                    item["id"], str(errors.get(item["id"], "unknown"))[:120]))
        return [
            self.process_pair(
                item["id"], item["original"], item["damaged"],
                instruction=instructions[i])
            for i, item in enumerate(items)
        ]

    def _detect_provider_rows(self, items):
        """Return ``(rows, errors)`` aligned with ``items`` from the live provider.

        Providers that support partial results isolate failures per row; other
        providers are called once and any exception marks every row as failed
        (only those rows fall back, and nothing is cached for them).
        """
        partial = getattr(self.provider, "detect_batch_partial", None)
        with self._lock:
            self.metrics["provider_batches"] += 1
            self.metrics["provider_calls"] += len(items)
        if callable(partial):
            rows, errors = partial(items)
            return list(rows) + [None] * (len(items) - len(rows)), dict(errors)
        try:
            rows = self.provider.detect_batch(items)
            return list(rows), {}
        except Exception as exc:
            return [None] * len(items), {
                item["id"]: str(exc)[:200] for item in items}



def recover_document(base, cur, pipeline, st=None):
    """Return verified sentence repairs from source-grounded semantic guidance.

    ``st`` is the sentence encoder used for sentence alignment. Without it, reworded sentences
    fall below the lexical threshold and are misread as missing, so the same encoder the rest of
    the pipeline uses is passed through.
    """
    pipeline.reset_metrics()
    reset_usage = getattr(pipeline.provider, "reset_usage", None)
    if callable(reset_usage):
        reset_usage()
    cur_by_idx = {p.idx: p for p in DR._paragraphs(cur)}
    matches, _ = DR._align_paragraphs(base, cur, st)
    matched_cur = set(matches.values())
    items = []
    meta = []
    for bp in DR._paragraphs(base):
        if bp.idx not in matches:
            continue
        cp = cur_by_idx[matches[bp.idx]]
        bs, cs, sent_matches, _, _ = DR._sentence_matches(bp.text, cp.text, st)
        for bi, ci in sent_matches.items():
            item_id = "%d:%d" % (bp.idx, bi)
            items.append({
                "id": item_id,
                "original": bs[bi],
                "damaged": cs[ci],
            })
            meta.append({
                "paragraph": cp.idx,
                "position": ci,
                "kind": bp.kind,
                "original": bs[bi],
                "damaged": cs[ci],
            })
        for ci, c in enumerate(cs):
            if ci in sent_matches.values():
                continue
            item_id = "extra:%d:%d" % (cp.idx, ci)
            items.append({
                "id": item_id,
                "original": "",
                "damaged": c,
            })
            meta.append({
                "paragraph": cp.idx,
                "position": ci,
                "kind": bp.kind,
                "original": "",
                "damaged": c,
            })

    for cp in DR._paragraphs(cur):
        if cp.idx in matched_cur or cp.kind in ("heading", "reference", "empty"):
            continue
        for si, sentence in enumerate(DR._sentence_tuples(
                type("P", (), {"text": cp.text})())):
            item_id = "extra-paragraph:%d:%d" % (cp.idx, si)
            items.append({
                "id": item_id,
                "original": "",
                "damaged": sentence,
            })
            meta.append({
                "paragraph": cp.idx,
                "position": si,
                "kind": cp.kind,
                "original": "",
                "damaged": sentence,
            })

    repairs = {
        "paragraph_replace": {},
        "paragraph_insert": [],
        "sentence_insert": {},
        "sentence_replace": {},
    }
    rows = []
    if not items:
        return rows, repairs, dict(pipeline.metrics)

    results = pipeline.process_batch(items)
    protected_locations = set()
    protected_texts = set()
    for result, m in zip(results, meta):
        instruction = result["instruction"]
        row = {
            "section": cur_by_idx[m["paragraph"]].section,
            "kind": m["kind"],
            "original": m["original"],
            "current": m["damaged"],
            "outcome": result["outcome"],
            "issue_type": instruction["issue_type"],
            "confidence": instruction["confidence"],
            "evidence": instruction["evidence"],
            "reason": instruction["correction_instruction"],
            "candidate": result["candidate"],
            "fallback": result["fallback"],
            "method": result.get("method"),
        }
        rows.append(row)
        if (result["outcome"] in ("preserved", "corrected")
                or (not m["original"] and result["outcome"] == "unresolved")):
            protected_locations.add((m["paragraph"], m["position"]))
            protected_texts.add((m["paragraph"], m["damaged"]))
        if result["outcome"] == "corrected":
            method = result.get("method")
            if result["fallback"] == "source":
                repair_reason = "reliable source fallback"
            elif method == "minimal_edit":
                repair_reason = "Claude-guided minimal edit"
            else:
                repair_reason = "Claude-guided local rewrite"
            repairs["sentence_replace"].setdefault(m["paragraph"], []).append({
                "original": result["candidate"],
                "current": m["damaged"],
                "kind": m["kind"],
                "position": m["position"],
                "reason": repair_reason,
                "issue_type": instruction["issue_type"],
                "confidence": instruction["confidence"],
                "evidence": instruction["evidence"],
            })
    pipeline.metrics["protected_locations"] = sorted(protected_locations)
    pipeline.metrics["protected_texts"] = sorted(protected_texts)
    return rows, repairs, dict(pipeline.metrics)

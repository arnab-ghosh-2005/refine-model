"""Source-grounded semantic recovery integrated with the refinery pipeline."""
from __future__ import annotations

import re

try:
    from . import dual_document_recovery as DR
except ImportError:
    import dual_document_recovery as DR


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
        if not candidate or not isinstance(candidate, str):
            return False, "empty candidate"
        if DR._ratio(original, candidate) < self.similarity_threshold:
            return False, "source similarity below threshold"
        if DR._semantic_issue_details(original, candidate):
            return False, "source-grounded semantic issue remains"
        if DR._numbers_without_citations(original) != DR._numbers_without_citations(candidate):
            return False, "numerical values changed"
        if DR._currency_values(original) != DR._currency_values(candidate):
            return False, "currency values changed"
        if DR._technical_terms(original) != DR._technical_terms(candidate):
            if not DR._technical_terms_are_equivalent(original, candidate):
                return False, "technical terminology changed"
        if self.backends is not None:
            try:
                scores = self.backends.entailment([original], [candidate])
                score = scores[0] if scores else None
                if score is not None and score < self.nli_threshold:
                    return False, "NLI consistency below threshold"
            except Exception:
                pass
        return True, "validated"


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
}
SEMANTIC_DISTORTION_CUES = {
    "always", "certain", "certainly", "false", "incorrect", "insignificant",
    "issues", "never", "no", "not", "only", "problem", "problems", "prevents",
}
COMMON_PARAPHRASE_VERBS = {
    "examines", "funds", "keeps", "records", "reviews", "supports",
    "uses", "utilises", "provides", "offers", "enhances", "improves",
}
COMMON_PARAPHRASE_WORDS = COMMON_PARAPHRASE_VERBS | {"before", "prior", "to"}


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
            if ((o_content - c_content) | (c_content - o_content)
                    <= COMMON_PARAPHRASE_WORDS):
                issue = None
    if issue:
        mapped = _ISSUE_MAP.get(issue["issue_type"], "semantic_distortion")
        return dict(issue, issue_type=mapped)

    o_content = DR._content_words(original)
    c_content = DR._content_words(damaged)
    ratio = DR._ratio(original, damaged)
    missing = o_content - c_content
    added = c_content - o_content
    if (missing or added) and (missing | added) <= COMMON_PARAPHRASE_WORDS:
        return None
    if ratio >= 0.30 and len(missing) >= 2:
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


class SemanticRecoveryPipeline:
    def __init__(
        self,
        provider,
        local_rewriter,
        validator,
        fallback_provider=None,
        max_rewrites=2,
        log=lambda *a: None,
    ):
        self.provider = provider
        self.local_rewriter = local_rewriter
        self.validator = validator
        self.fallback_provider = fallback_provider or HeuristicFallbackProvider()
        self.max_rewrites = max_rewrites
        self.log = log
        self.metrics = {
            "provider_calls": 0,
            "provider_fallbacks": 0,
            "minimal_edit_successes": 0,
            "local_rewrites": 0,
            "structured_local_rewrites": 0,
            "local_successes": 0,
            "source_fallbacks": 0,
            "unresolved": 0,
        }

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
            try:
                instruction = self.provider.detect_batch([item])[0]
                self.metrics["provider_calls"] += 1
            except Exception as exc:
                instruction = self.fallback_provider.detect_batch([item])[0]
                self.metrics["provider_fallbacks"] += 1
                self.log("semantic provider fallback: %s" % str(exc)[:120])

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

        # Deterministic minimal sentence-level edits from the guidance, if any.
        # The unchanged semantic validator still gates every candidate.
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

        self.metrics["source_fallbacks"] += 1
        valid, reason = self.validator.validate(original, original)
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
        try:
            instructions = self.provider.detect_batch(items)
            self.metrics["provider_calls"] += len(items)
        except Exception as exc:
            instructions = self.fallback_provider.detect_batch(items)
            self.metrics["provider_fallbacks"] += len(items)
            self.log("semantic provider batch fallback: %s" % str(exc)[:120])
        return [
            self.process_pair(
                item["id"], item["original"], item["damaged"],
                instruction=instructions[i])
            for i, item in enumerate(items)
        ]


def recover_document(base, cur, pipeline):
    """Return verified sentence repairs from source-grounded semantic guidance."""
    cur_by_idx = {p.idx: p for p in DR._paragraphs(cur)}
    matches, _ = DR._align_paragraphs(base, cur)
    items = []
    meta = []
    for bp in DR._paragraphs(base):
        if bp.idx not in matches:
            continue
        cp = cur_by_idx[matches[bp.idx]]
        bs, cs, sent_matches, _, _ = DR._sentence_matches(bp.text, cp.text)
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
    return rows, repairs, dict(pipeline.metrics)

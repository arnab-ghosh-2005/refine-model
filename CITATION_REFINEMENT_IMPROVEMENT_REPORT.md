# Citation Refinement Improvement Report (partial)

## Scope of this change

This change implements **deterministic repair of malformed author-year parentheticals** and writes those repairs into the final DOCX. It does **not** implement the full brief. Items not covered are listed under "Not implemented".

## Root causes identified

1. **Nested citations were never corrected.** `CIT_PAREN` forbids nested parentheses, so `(Thakran (2026) et al., 2026)` was only partly protected (its bare year tokens). No stage repaired the structure.
2. **Gemini could not fix them either.** `cheap_gate` rejects any change to a protected item, and `verify_integrity` would have counted a corrected citation as "changed". The malformed form therefore survived every stage.
3. **No citation regression suite existed** in `service/`. The only check was the notebook's self-test cell.

## Files modified

- `service/engine/refine_engine.py`
  - Added `MAL_NESTED_ETAL`, `MAL_NESTED_PAIR`, `MAL_DUP_YEAR`, `detect_citation_style`, `_ref_confirms_authors`, `correct_citations`.
  - `refine_file`: new Phase 0 runs the corrector before sentence jobs are built. Each correction is recorded as an applied `Edit` (kind `Citation correction`).
  - `verify_integrity`: takes the corrected paragraphs as the baseline, so deliberate corrections are not reported as protected-item losses. Other changes are still caught.
- `service/tests/test_citation_correction.py` (new): 15 offline tests.
- `service/CITATION_REFINEMENT_IMPROVEMENT_REPORT.md` (this file).

## Existing functionality reused

Sentence splitting, the `SentenceJob` pipeline, `write_paragraph_text` (run-preserving writeback), `verify_integrity`, the `Edit` record and the Excel/JSON audit paths. No existing component was rewritten.

## New functionality implemented

- Nested `(Author (Year) et al., Year)` → `(Author et al., Year)` when both years match.
- Nested `(A (Year) and B, Year)` → `(A and B, Year)` **only** when a reference entry lists both as authors of the same year. Otherwise → `(A, Year; B, Year)`, kept as separate sources.
- APA style uses `&` in the merged form. Style is detected from the document's parentheticals.
- Repeated year `(Smith, 2020, 2020)` → `(Smith, 2020)`.
- Mismatched nested years are **not** changed and are reported as unresolved.

## Before and after (verified in the output DOCX)

| Before | After |
|---|---|
| (Thakran (2026) et al., 2026) | (Thakran et al., 2026) |
| (Thakran (2026) et al., 2026) and the growing employment in the battery sector | (Thakran et al., 2026) and the growing employment in the battery sector |
| (Polekar (2024) and Lodha, 2024), co-authors in reference list | (Polekar and Lodha, 2024) |
| (Polekar (2024) and Lodha, 2024), separate publications | (Polekar, 2024; Lodha, 2024) |

The Polekar/Lodha merge depends on the reference list. The sample reference list used in the tests does list them as co-authors. A real document must be checked the same way.

## Test results

Command: `cd service && python -m unittest discover -s tests -v`

**15 tests, 15 passed, 0 failed.**

- Positive: nested et al., Thakran sentence, Polekar/Lodha merge, separate-source fallback, APA `&`, duplicate year.
- Negative: correct Harvard unchanged, correct APA unchanged, narrative unchanged, year suffixes `2024a/2024b` kept, mismatched nested year not changed.
- Idempotency: correcting already-corrected text changes nothing; a refined DOCX refined again yields zero citation edits.
- DOCX writeback: corrections appear in the output DOCX; all `verify_integrity` checks pass.

No existing regression suite was present to run, so no "full suite" result is claimed.

## DOCX integrity results

From the end-to-end run on a generated DOCX: package file list, non-document parts, run and paragraph counts, and the protected-item check all pass. Test documents were generated with python-docx, not real assignments.

## Word-count verification

Not run. The word-limit path was not changed, but no test in this change measures word counts against the ±20-word tolerance. Corrections are small (a few tokens each), and they are recorded as edits.

## Not implemented (from the brief)

- Gemini structured correction proposals, and independent validation of them. Gemini is not called for citation decisions.
- Citation placement (moving parentheticals), redundancy removal, adjacent-group consolidation, and paragraph-level narrative rewriting.
- Reference-list cross-checking beyond the co-author check: missing/uncited references, year mismatches, duplicates.
- Separate Excel/JSON categories for each citation category in the brief. Corrections appear only as `Citation correction` edits.
- Final post-refinement citation re-scan after Gemini stages.
- Regression tests for items 1–25 of the brief beyond those listed above (e.g. corporate authors, page locators, contextual-refinement-introduced errors, ambiguous identities).
- Changes to `write_report` to show the new category.

## Remaining limitations

- Only malformed patterns with a fixed shape are handled. Other malformations are untouched.
- The author-match check uses surname matching in the reference text. It has not been tested against real reference lists (Harvard/APA with initials, multiple entries per surname).
- Mock backend only. The real Gemini path was not exercised.

## Live verification status

Not run. Gemini was not called. Nothing here establishes real-world citation correction accuracy.

## Production readiness verdict

**Not ready for production as a complete citation system.** The deterministic fix for the specific malformed patterns is tested offline and writes into the DOCX. Everything else in the brief is outstanding. Nothing has been committed, pushed or deployed.

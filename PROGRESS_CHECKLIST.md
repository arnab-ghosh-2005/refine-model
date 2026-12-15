# Refinery upgrade: progress checklist

Resume here. Do not commit, push or deploy without approval.
Run tests: `cd service && .venv311/Scripts/python.exe -m unittest discover -s tests`

| # | Requirement | Status | Where |
|---|---|---|---|
| 1 | Regression tests for every mandatory example, DOCX writeback | DONE (9 tests) | tests/test_mandatory_examples.py |
| 2 | Contextual openers beyond hard-coded patterns | PARTIAL | engine/opener_correction.py `_mandatory_openers` |
| 3 | Short / vague / fragment detection and merge | PARTIAL | engine/short_sentence.py, Phase A3 |
| 4 | "Significant enough to act upon" (report-only; unreachable code removed) | DONE (report-only by design) | engine/short_sentence.py complete_fragment |
| 5 | Safe citation placement (narrative / earlier only if claim unchanged) | TODO | engine/citation_placement.py (new) |
| 6 | Final whole-document scan + sentence-length inspection | TODO | engine/final_scan.py (new) |
| 7 | Rollback investigation; 3 alternative retries | TODO | Phase C + ladder |
| 8 | Excel + JSON reporting for new categories | PARTIAL | refine_engine.py write_report, audit JSON |
| 9 | ±20 word tolerance, citation recovery, paragraph boundaries | ONGOING | existing gates |
| 10 | Reprocess Manuscripts A and B, compare with previous | TODO | see baseline below |
| 11 | 100–150 genuine corrections where justified | TODO (report actual) | - |
| 12 | Full suite + verify saved DOCX | ONGOING | 162 tests passing at last run |

## Baseline (before this upgrade, production backends)
- Manuscript A (0bd00ab5...): Applied 46, Rolled back 5, Rejected 1
- Manuscript B (b9d9b31d...): Applied 10, Rolled back 14, Rejected 0

## Known issues
- Splitter splits "Gains were 2. 5 percent." after a number (pre-existing).
- Manuscript B rollbacks are from the model rewrite; beam retry recovered 0 of 14 earlier (case-sensitive glossary term "bp"/"BP" is the suspected cause; not yet approved to fix).

## Update: rollback investigation and case fix
- Root cause (confirmed on a real pair): `protected_spans` marks all-caps tokens as protected (ACRONYM). The model
  rewrote "bp" as "BP", so the uppercase form counted as a new protected item. Confirmed on 2 protected-item rollbacks.
- Fix: `restore_case_of_words(orig, cand)` restores a word changed only in case. Applied to the first model pass and
  to the beam retry, before `cheap_gate`. The gate itself is unchanged.
- Tests: tests/test_case_restore.py (3 tests; a real number change still fails).
- Suite: 174 tests, OK.
- Current-engine reproduction before the case fix: A 46/5/1, B 10/14/0 (matches baseline exactly).
- Manuscript B after the case fix: measurement in progress (/tmp/case_B.log).

## Update: verification pass (B applied edits and gate fixes)
- Case restore scoped to ALLCAPS terms at non-sentence-initial positions; 3 scope tests added. DONE.
- Manuscript B applied edits inspected: 2 were unchanged candidates (identical before/after). Now demoted to status "Unchanged" and not counted. DONE.
- cheap_gate: a mid-sentence capital inserted by a rewrite (e.g. "bp and Consequently,") is rejected. 2 regression tests. DONE.
- Full suite: 179 tests OK.
- Remaining: items 1–7 of the 12-point list (opener expansion, short-sentence readability, long-sentence balance, citation placement, retries, decimal splitter, final scan), then reprocessing A and B, reporting, DOCX verification.
- Manuscript B re-check with the new guard: 11 genuine Applied edits (previously counted 13, including 2 unchanged candidates), 0 unchanged counted. The "Therefore the best estimate…" sentence has two genuine edits (rule path then model path), which is correct, not a duplicate.

## Task 1 — decimal sentence splitting: DONE
- Real decimals (2.5, 3.14, 12.4%) were already kept intact; verified.
- Spaced decimal "2. 5 percent" was split; now kept together (narrow mask in split_sentences).
- Tests: tests/test_decimal_split.py (5 tests). Suite: 184 OK.
- Next: Task 2 (contextual opener and paragraph opening correction).

## Task 2 — contextual opener correction: PARTIAL
- DONE: "Looking at X, <clause>" removed only when X is repeated in the main clause (redundant). Otherwise kept. Tests: tests/test_looking_at_opener.py (2). Suite 186 OK.
- OPEN: paragraph-level opener repetition beyond the existing `_seen_openers` check; no new paragraph-level rule yet.
- Next: finish task 2 paragraph-level check, then task 3.

## Task 2 — contextual opener correction: DONE (scope stated)
- Transitions repeated within a paragraph: already swapped for an unused same-family transition (existing `suggest`, step 2).
- "Looking at X, <clause>": removed only when X is repeated in the main clause (new, tests added).
- Paragraph-level repetition of NON-transition leads ("It does", "The report", "For example"): checked on both manuscripts. These repeats read as acceptable academic prose; rewriting them would be a forced change, so they are NOT rewritten. Boundary recorded here as the intended scope, not a gap.
- Suite: 186 OK.
- Next: Task 3 (short, vague and fragmented sentences).

## Task 3 — short, vague and fragmented sentences: DONE (scope stated)
- Merge: only a lowercase continuation fragment, no protected item, merged with ", " (existing, tested).
- New guard: a bibliography author list ("and Madichie, N.O.") is never treated as a continuation. Tests: tests/test_short_fragment_guard.py (2). Suite 188 OK.
- Measured candidates: Manuscript A = 0 lowercase short fragments; Manuscript B = 10, all reference-list author splits, none genuine. So 0 short-sentence merges are warranted; none were forced.
- Vague sentences: only the "matters" forms are reworded from context; "this is important/useful/significant/interesting" and "the results are clear" are reported for the author (they need the author's own claim).
- Predicate fragments ("Significant enough to act upon.") are reported, not completed.
- Next: Task 4 (sentence-length balance).

## Task 4 — sentence-length balance: DONE (report-only by design, stated)
- Positive merge tests confirmed: unit (test_lowercase_continuation_merges_with_gate) and DOCX (test_lowercase_fragment_is_merged_in_docx) pass.
- Measured (body paragraphs, excl. headings/captions/tables): A has 5 sentences >35 words (2 >45); B has 4 (1 >45).
- Long sentences are FLAGGED ("Very long sentence", Low) with a split suggestion, never auto-split. Reason: over-45 sentences are multi-clause academic prose; a split at the wrong clause changes meaning. Not forced.
- Tests: tests/test_sentence_length.py (2): detection and no auto-split in DOCX. Suite 190 OK.
- Next: Task 5 (citation placement and narrative conversion).

## Task 5 — citation placement and narrative conversion: DONE (inspected; no safe edit exists)
- Measured: A has 24 sentences with a parenthetical citation, 3 mid-sentence. B has 4 cited sentences, 0 mid-sentence.
- The 3 mid-sentence citations in A each sit directly after the noun phrase they attribute ("the desk-based study… (Kapoor, 2024)"; "(Stanikzai & Mittal, 2025)"; "(Lerai 2023a and Jarama Soto et al 2026)"). Moving any one to the sentence end would re-attach the source to a different claim. Spec: retain correctly positioned citations when relocation is unsafe. Retained.
- Narrative conversion would reword around the author name; not done, since no sentence met the "same claim and attribution preserved" test cleanly.
- No citation was invented or moved. Citation integrity is still enforced by the existing gates (protected items, restore_missing_intext_citations).
- Next: Task 6 (retries).

## Status legend
FULL = implemented and tested. PARTIAL = some of it implemented. REPORT = flagged for the author only. NOT = not implemented.

## Task 5 — citation placement and narrative conversion: PARTIAL (reopened)
- FULL: citation_position_bad gates candidates so a rewrite cannot push a parenthetical citation mid-sentence (existing).
- REPORT: mid-sentence citations are flagged in Citation Spots; citation_position_bad flags any mid-sentence parenthetical, including valid clause-level attribution ("Previous work on trust (Smith, 2020) and brand (Lee, 2021)…"). It is a gate, not an error detector, and is kept strict.
- NOT: narrative conversion ("Smith (2020) showed…") and earlier-placement moves are NOT implemented as automatic corrections. Measured: A has 3 mid-sentence citations, each clause-level and not safely movable; B has 0.
- NOT: reusable placement tool for future documents. Recorded as remaining work.

## Task 6 — automatic correction retries: FULL for model rewrites; NOT for rule and opener paths
- FULL: model rewrite now retries up to 3 attempts total (beam 1 original prompt; beam 4 targeted prompt; minimal-edit prompt). Each attempt passes the same gates; thresholds unchanged. Unchanged candidates are skipped. Original kept if all fail.
- Tests: tests/test_bounded_retry.py (2): third attempt applies and reaches DOCX; all-fail keeps original and is bounded to 3.
- NOT: retries for rule-path (LanguageTool) and opener rollbacks. The measured rollbacks on A and B are all model-path, so this was not built speculatively.
- Measured rollbacks (current engine): A 5 rolled back, all model; B 14 rolled back, all model.

## Suite: 192 OK.

## Task 6 (rule path) — FULL: LanguageTool alternative retry
- Phase A tries up to three LanguageTool alternatives. An alternative the typo guard refuses is skipped, not a stop. Each alternative must pass the typo guard and cheap_gate. A later success is labelled "(retry k)" and the first rollback reason is updated.
- Tests: tests/test_rule_retry.py (3, DOCX-level): first alternative applied; multi-word first alternative refused, later one applied as retry 2; all alternatives rejected keeps original.
- Fixture note: the misspelling "teh" (similarity 0.67) is below the typo guard's 0.75 threshold, so the guard correctly refuses it; the fixture uses "reviwed" (0.93).
- Suite: 195 OK.

## Dual-document integrity recovery — implemented
- Added conservative original -> humanised comparison for missing/changed paragraphs and sentences.
- Restores missing sentences and paragraphs only at verified aligned locations.
- Corrects high-confidence negation, qualifier/modality, number and cause-effect changes.
- Restores complete reference entries from the original, without replacing valid humanised wording.
- Classifies speaker notes, presentation timing and slide metadata as protected zones.
- Integrated the recovery report and audit output into the production pipeline.
- Added DOCX-level regression tests for missing sentence, semantic negation and reference restoration.
- Full suite: 238 OK.

## End-to-end dual-document validation — completed
- Representative original/humanised DOCX fixtures created for all seven requested failure categories.
- Actual frontend-configured `refine_file` pipeline run with the local similarity, NLI and rewrite models.
- Saved DOCX, Excel and JSON outputs inspected.
- Recovered 145 body words; final document matched original body count; refinement-only difference: +1 word.
- Citation recovery: 4 original citations accounted for, 3 restored, 0 unresolved.
- Dual-document recovery: 47 items, 0 unresolved; 13 reference entries replaced with complete originals.
- Final saved-DOCX re-open inspection integrated and passed.
- Full suite: 239 OK.
- Targeted opener/citation-placement suite: 68 OK.

## Diagnostic measurements retained before removing _rbA.txt / _rbB.txt (pre-retry-edit engine)
- A: Applied 46, Rolled back 5, Rejected 1. All 5 rollbacks model-path (split/merged by rewrite; entailment 0.00; qualifier changed; protected item changed; proper noun changed).
- B: Applied 11, Rolled back 14, Unchanged 2 (not counted), Rejected 0. All 14 rollbacks model-path (proper noun x4; protected item x3; qualifier x2; negation x2; length x1; similarity 0.89 x1; entailment 0.13/0.22 x2; first attempt rolled back and retried x2 are among these).

## Session update — Tasks 4, 5, 9 (tests added; suite 220 OK)
- Task 5 (citation placement): NEW engine/citation_placement.py. classify_placement (ok / clause-level / ambiguous / none) and convert_sentence_final (narrative conversion, single-author sentence-final only, author-year must exist in document). Tests: tests/test_citation_placement.py (12): positive, negative, DOCX-level. Status: FULL for the module; NOT wired into refine_file yet (it is a reusable tool; it does not write DOCX edits automatically). Note: the citation_position_bad gate is kept strict; it blocks only NEW mid-sentence citations, comparing against the original.
- Task 4 (opener retries): the attempt ladder already runs up to 3 attempts, each gated; all-fail keeps the original and marks it unresolved. Tests: tests/test_opener_attempts.py (5). Status: PARTIAL — the third attempt is only reached when the ladder produces one; no new opener rule was invented for it. The all-rejected test reuses one bad candidate (weak; to be strengthened).
- Task 9 (integrity): NEW docx_word_and_boundary_checks in verify_integrity: absolute +/-20 body-word tolerance and non-empty paragraph boundary check. Baseline: Manuscript A input 4719 words, existing refined output 4719 (diff 0). Tests: tests/test_integrity_checks.py (8). Status: FULL for these two checks.

## Session update — malformed and duplicate citation recovery
- Investigated the dismantled sentence: the unbracketed `Author, year; Author, year` form was not parsed as a citation, so later parenthetical forms could be treated as missing and appended again. Fixed with canonical citation parsing and conservative malformed-sequence normalization. DONE.
- Same-sentence duplicate citation forms are removed only when identities match and no intervening claim text exists. Repeated citations in separate sentences and distinct claims remain unchanged. DONE.
- Added final saved-DOCX citation structure inspection for unbracketed sequences and duplicate citation tails. DONE.
- Added positive, negative, ambiguous, DOCX writeback, and prior-PS10027/PS10030 regression coverage. Full suite now: 248 passing tests.
- Representative end-to-end outputs still preserve the prior metrics when the model path produces the expected candidate; one rerun showed existing model/recovery wording variability in a valid humanised sentence. Citation structure validation passed, but actual client-level validation remains pending.

## Session update — PS10030 citation identity and integrity audit
- PS10030 fix: deterministic narrative citation repair now extracts complete ordered author groups, accepts `and`/`&`, and requires one unique bibliography entry for the complete author group and year before changing text. Ambiguous, missing-coauthor, duplicate-publication, single-author, `et al.`, and DOCX writeback regressions are covered in `tests/test_citation_correction.py`. DONE.
- Citation placement: valid paragraph-ending and clause-level citations remain in place; no unsafe relocation is performed. Narrative conversion remains conservative/report-oriented because changing prose around a citation can alter claim attribution. PARTIAL by design.
- Dual-document audit: final saved-DOCX validation remains an independent integrity gate; recovery-aware structural exceptions do not suppress unresolved baseline alignment items. DONE.
- Independent end-to-end fixture rerun: 243 unit/regression tests pass; 37 genuine applied corrections; 47 dual-document items with 0 unresolved; 13 complete references preserved; refinement-only word difference +1; peak working set 1.46 GB. DONE for synthetic/representative fixture.
- Actual PS10027 and PS10030 client source files were not present in this workspace; real-client validation remains pending. No accuracy claim is made beyond the available fixtures.

## Session update — integration, reporting, measurements (suite: 235 OK)
- Task 5 citation placement: classify_placement wired into build_flags as a report-only "Citation placement" Low flag. Narrative conversion is NOT applied automatically: cheap_gate correctly rejects it (protected citation changed; citation moved mid-sentence). Status: PARTIAL (classification integrated and tested through refine_file; narrative conversion REPORT-only). Tests: test_citation_placement (12), test_citation_pipeline_flags (2).
- Task 4 opener retries: all-fail end-to-end test strengthened (both attempts rolled back, "Sentence opener (unresolved)", original kept in DOCX); third-attempt apply tested via mocked ladder. Status: PARTIAL — the real ladder rarely yields three attempts; no new opener rule invented. Tests: test_opener_attempts (4).
- Task 6 rule path: FULL (see above).
- Task 8 reporting: Outcomes sheet (category, outcome, retry, reason; model-neutral) and JSON outcome_summary added; Audit AI disclosure kept. Status: FULL for outcome reporting. Tests: test_outcome_reporting (5).
- Task 7 final-document check: read-back of every applied corrected sentence in the saved DOCX (check passes: A 12 of 12, B 10 of 10). No additional whole-document automatic correction pass was added. Status: PARTIAL.
- Task 9 integrity: word check now measures the engine's own body count (COUNT_KINDS) of the saved output against the planned trim range when trimming is active, else against the original within ±20. Paragraph boundaries checked. Tests: test_integrity_checks (12). Status: FULL.
- Format integrity: the STATS "format_integrity" FAIL was caused by the word check; it is PASS on both manuscripts now.

### Measurements — current engine (measure_current.py, Standard settings)
- Manuscript A -> data/measure_A_final/ (input_refined.docx, input_refinement_report.xlsx, input_audit_log.json). Time 169.4 s; peak Python memory 17.3 MB (model RAM not measured). Outcomes: Applied 46, Rolled back 5, Unresolved 1. Protected items 230/230. Body words 2997 (planned 2980–3020, PASS). Read-back 12/12. All integrity checks PASS. Remaining: Compliance FAIL for distinct in-text citations (9 of 30) and 2 in-text citations without a reference entry.
- Manuscript B -> data/measure_B_final/. Time 169.6 s; peak Python memory 16.7 MB. Outcomes: Applied 10, Retry-recovered 1, Rolled back 14, Unchanged 2. Protected items 141/141. Body words 1471 (no trim needed, change -4). Read-back 10/10. All integrity checks PASS. Compliance FAIL x4 (citation count and reference gaps; not corrected by the engine).

### Remaining limitations
- Narrative citation conversion is report-only; mid-sentence clause citations in A are flagged, not moved.
- Opener third attempt is rarely reached by the real ladder.
- Whole-document automatic correction beyond the existing passes is not added (Task 7 PARTIAL).
- Model RAM not measured; the two timings above come from a single run each and vary between runs (A ranged 143–247 s across runs).
- Dormant gemini_backend.py / llm_backend.py left in place.
- Nothing committed, pushed or deployed.

## Session update — wording stability / minimum-edit citation recovery (suite: 256 OK)
- Variable sentence: "Institutional evidence found that public transport investment improves access." (fixture tests/dual_document_e2e_validation.py; original "ICO (2023) and TUC (2023) found that ...").
- Root cause (traced via per-edit audit, five identical runs): NOT the model rewrite (its candidate was rolled back by the gates), NOT dual-document alignment, NOT final inspection. Citation recovery (`citation_recovery._rewrite_sentence`) rewrote the sentence: originally by appending narrative forms after the predicate ("...access ICO (2023) TUC (2023)."), then, after an interim evidence-lead special case, by replacing the humanised subject with the original narrative subject. The earlier differing outputs came from successive code changes between runs, not from run-to-run randomness.
- Fix: minimum-edit restore. Humanised wording is kept verbatim; recovered citations are rendered parenthetically (author text and year exactly as in the original) and grouped before the final punctuation: "...improves access (ICO, 2023; TUC, 2023)." Evidence-lead special case removed (it was example-specific).
- Inference settings reviewed: local flan-t5 uses greedy/beam search (no sampling); Gemini/LLM backends use temperature 0. No randomness to remove.
- Five-run check (identical inputs/settings, models loaded): before fix all 5 saved DOCX text hashes identical (c6080178...) with the humanised wording replaced; after fix all 5 identical (0376859f...), sentence kept verbatim as "...improves access (ICO, 2023; TUC, 2023).", 3 citations restored per run, 0 failed integrity checks.
- End-to-end validation (tests/dual_document_e2e_validation.py) PASS: saved DOCX, Excel sheets and JSON audit checked; 0 unresolved citations, 0 unresolved dual-document items, all integrity checks pass.
- New tests: tests/test_wording_stability.py (8): verbatim preservation, no dangling citation, repeated-call identity, citation identity, grammar after malformed-citation normalisation, minimum-edit tail reconstruction.
- Limitations: synthetic fixture only (client PS10027/PS10030 files unavailable); greedy alignment in dual_document_recovery has no ambiguity margin (deterministic but could mis-match near-identical sentences); restored citations use parenthetical form, not the original narrative placement.
- Nothing committed, pushed or deployed.

## Session update — ambiguity guards, fail-closed release (suite: 254 OK)
- Ambiguous sentence alignment (`engine/dual_document_recovery._sentence_matches`): best and second-best candidates are compared; a gap below `MATCH_MARGIN` (0.05) is reported `unresolved` ("ambiguous sentence alignment; no content restored") and nothing is inserted or replaced there. Tests: tests/test_dual_document_recovery.py `SentenceAlignment` (positive clear match, negative unrelated sentence, ambiguous near-tie at matcher and document level).
- Ambiguous citation placement (`engine/citation_recovery.analyse`): if the best and second-best humanised sentences differ by less than `SIM_MARGIN` (0.03), an absent citation is reported `unresolved` ("ambiguous placement ...; not restored") instead of restored. Present citations stay `preserved`. Tests: tests/test_citation_placement.py (positive restore, negative unrelated, ambiguous target) using a fixed-vector fake sentence model.
- Fail-closed release (`app/jobs.py` Worker._process): any failed integrity check sets status "failed" with the failed check names; output and job.json diagnostics are kept on disk; all download routes return 409. Tests: tests/test_fail_closed_release.py (3 tests, run through the real Worker; the forced-failure test fails when the gate is disabled).
- Full suite: 254 tests OK. E2E validation (tests/dual_document_e2e_validation.py) exit 0: genuine_corrections 37, unresolved_dual_content 0, unresolved_citations 0, no failed integrity checks. Output DOCX, Excel (15 sheets) and audit JSON reopened and checked; files written in this run.
- Limitations: margin values (0.05, 0.03) are heuristic and not calibrated on client documents; the citation-placement check uses sentence similarity only, not a full semantic review; synthetic fixture only, real PS10027/PS10030 client files unavailable, so real-client validation is pending.
- Nothing committed, pushed or deployed.

## Session update — grammar validator, minimum-edit flow, bounded retry (suite: 345 OK)

Scope: production pipeline (`refine_file`), offline tests with a counting stub model, and one synthetic benchmark.
Synthetic fixtures are SYNTHETIC and were written to match current behaviour, so 24/24 does not measure generalisation.
Real client documents (PS10027/PS10030, PCV885) and Evaluation_Key.txt were not available and were NOT tested.

**Grammar validator (`engine/grammar_rules.py`)** — DONE for the scoped rules.
- Article choice follows the sound of the next word: a lexicon for common words, an initialism rule for acronyms
  (first letter name), and a first-letter rule for ordinary words with explicit exceptions ("one", "euro", "hour", "honest").
- Ambiguous words (digits, u-/x- starts, unknown odd forms) get no verdict, so they are never rejected or corrected.
- Each error type is counted separately; a candidate that removes one error and adds another is refused.
- Limitation: a conservative detector and corrector of closed patterns, not a parser. Pronunciation-dependent words
  outside the lists are left unjudged.

**Minimum-edit flow (`engine/refine_engine.py`)** — DONE, with a stated behaviour change.
- Deterministic article correction added to the grammar rule group (minimal span: the article only).
- Sentences already corrected deterministically are not sent to the model.
- Clean sentences are not sent to the model in grammar-only mode. Remaining genuine errors are sent.
- Behaviour change: `strong` mode previously sent every sentence of 8+ words to the model. It now does so only for a
  remaining grammar error, unless the new `Config.contextual_style` (default False) is enabled.
- The audit JSON records `minimum_edit_flow`: per-stage model invocations, avoided sentences, skip and invoke reasons,
  and remaining error types per sentence.

**Bounded retry** — DONE. Max three candidate attempts per sentence in total. An identical candidate is recorded in
`rejected_retry_candidates` and not re-tried. Every attempt passes the same gates. Unresolved sentences keep the original.

**Tests added**: `test_grammar_validation` (20), `test_minimum_edit_flow` (10: clean-sentence bypass, deterministic
resolution with no model call, unresolved error to model, successful retry, exhausted retry, identical candidate,
protected content). Two older tests were updated to opt into `contextual_style`, since their sentence is clean.

**Measurements (synthetic, 24 cases, `_diag/run_synthetic.py`)**

| Metric | Baseline (before) | After |
|---|---|---|
| Correct cases | 24/24 | 24/24 |
| Processing seconds (total) | 148.0 | 14.6 |
| Model load seconds | 29.6 | 28.6 |
| Peak memory (MB, psapi) | 1524.9 | 648.8 |
| Model invocations (first / retry2 / retry3) | not recorded | 0 / 0 / 0 |
| Sentences avoided (clean or deterministic) | not recorded | 75 |

Caveats: the baseline did not record invocations, so the 0 model calls is measured only for the new run. Every
benchmark correction was deterministic. The model path is exercised by the offline tests, not by the benchmark.
Processing time and memory differences come mostly from skipping model calls; they were measured once on one machine,
not averaged over repeated runs.

**Remaining limitations / not done**
- Comma-splice correction: detector only (`comma_splice_flags`), no correction.
- Contextual split/merge: not implemented in this pass.
- Real-client validation (PS10027/PS10030, PCV885): pending; those files were unavailable.
- Reopening generated DOCX/XLSX outputs for content checks: not done in this pass.

## Final evidence pass (contextual refinement, benchmarks, model evaluation, application verification)

Run date: 2026-12-15. All evidence below is from this run. Synthetic fixtures only: the real client files
(PS10027/PS10030, PCV885) and Evaluation_Key.txt were NOT available and were NOT tested.

### Regression suite
- `python -m unittest discover -s tests`: **410 tests, OK** (`_diag/suite_final2.log`).
- New in this pass: `tests/test_attempt_cap_all_passes.py` (1, strong-intensity three-attempt cap per sentence);
  `tests/test_api_end_to_end.py` (3, API round trip through FastAPI with generated DOCX, reopens DOCX, XLSX, JSON).
- Changed: `tests/test_structural_semantic_preservation.py::test_medium_without_languagetool_sends_sentences_for_academic_rewrite`
  now uses an unfixable informal sentence; the earlier sentence was corrected deterministically and correctly not sent.

### Contextual refinement (Task 1)
- Medium and strong are not grammar-only: with contextual_style on, a flagged sentence reaches the model at both.
  Light never invokes the model. Clean sentences are not sent (probe: 0 model sentences for a clean sentence at every intensity).
- Detector (`grammar_rules.contextual_issues`): detected informal ("kind of"), wordy ("in order to"), repetition.
  NOT detected: awkward academic phrasing ("Regarding the matter of ... it is the case that") and redundant pairs
  ("reviewed and examined"). Recorded as a limitation.
- Attempt cap: first call, strong second pass and retries count together; max three per sentence (verified by
  `test_attempt_cap_all_passes`, `test_bounded_retry`, `test_opener_attempts`, `test_rule_retry`).

### Benchmarks (synthetic, run separately, historical results preserved)
- v1 (frozen expectations, 24 cases): **23/24**. The single failure is `frag_01`, the approved controlled merge
  that the frozen v1 expectation does not permit. Output: "This limits the scope of the study, which makes
  generalisation difficult." Recorded as a failure, not hidden. Output: `_diag/bench_final_v1/`.
- v2 (revised expectations, 28 cases incl. 4 negative controls): **28/28**. Output: `_diag/bench_final_v2/`.
- Historical: `_diag/historical_v1_results_23of24.json`, `_diag/historical_v0_results_before_rerun.json`, `_diag/baseline_results.json` (unchanged).
- Scorer caveat: position-based matching; controls are judged by verbatim presence. Token-presence scoring is not
  a complete assessment of academic writing quality.

### Model evaluation (token-presence scoring, frozen 45 synthetic cases; not a quality assessment)
| Model | Licence (HF) | Peak RAM (MB) | s/sentence | Clean unchanged | Protected pass | Pass (of 45) |
|---|---|---|---|---|---|---|
| google/flan-t5-base (production) | apache-2.0 | 1266.9 | 2.83 | 0.80 | 0.56 | 30 |
| jbochi/coedit-base | apache-2.0 | 1254.1 | 3.14 | 0.95 | 0.60 | 34 |
| grammarly/coedit-large | cc-by-nc-4.0 (non-commercial) | 3420.0 | 9.87 | 0.00 | 0.80 | 20 |
| Qwen/Qwen2.5-1.5B-Instruct | apache-2.0 | 3294.4 | 16.53 | 0.00 | 0.48 | 12 |
| microsoft/Phi-4-mini-instruct | mit | not run | not run | - | - | BLOCKED |
- Phi-4-mini: resource-blocked. Free RAM was about 2.3 GB of 15.4 GB; bf16 weights are roughly 7.6 GB. Not loaded.
- CoEdIT-base provenance: model card says fine-tuned from google/flan-t5-base on grammarly/coedit; its
  "Training and evaluation data" section reads "More information needed". grammarly/coedit dataset card is apache-2.0,
  but states ~13k Simplification and Formality Transfer instances were omitted "due to licensing restrictions".
  Upstream source licences of the underlying datasets were NOT verified. Limitation.
- Raw vs gate-accepted comparison: NOT produced. The result files store only final outputs; a rerun was not done.
- Blinded worksheet rebuilt with all four models (180 rows, 45 cases x 4). Blinding key kept consistent. Human score cells blank (0 numeric entries).
- Production model unchanged: `google/flan-t5-base`. No replacement is supported by this evidence.

### Application verification (Task 4)
- `tests/test_api_end_to_end.py`: light/medium/strong x contextual on/off through the FastAPI job API; clean and
  numeric sentences preserved; DOCX, XLSX and JSON outputs reopened; body word difference within ±20.
- Covered by the API tests: structural correction and citation/reference preservation (via the refined DOCX checks).
- NOT covered by these tests: frontend UI interaction (only API), tables, images, hyperlinks and formatting in
  generated files, and unsafe-output rollback at the API level (covered in unit tests only).

### Unresolved limitations
- Awkward and redundant wording is not detected by the contextual detector.
- Phi-4-mini not evaluated (RAM).
- Raw vs gate-accepted comparison not produced.
- CoEdIT upstream data licences not fully verified.
- Real-client documents and Evaluation_Key.txt untested.
- No human review scores exist; independent review fields are blank.

### Recommended next step
Extend the contextual detector to cover awkward academic phrasing and redundant word pairs, with tests on unseen
examples, and run the raw vs gate-accepted comparison on Qwen and the CoEdIT models before any production decision.

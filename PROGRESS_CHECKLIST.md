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

## Verification pass 2 (2026-12-16): contextual detector, raw vs accepted, browser/API, document integrity, eval scaffolding

All figures below were measured in this pass. Human-review scores are NOT recorded anywhere. Production model: `google/flan-t5-base` (unchanged).

### Regression suite
- Full suite, final rerun after the `jobs.py` read-lock change and the two new test modules: **424 tests, OK** (`_diag/suite_final4.log`). Earlier runs: 410 (`suite_final2.log`), 420 (`suite_final3.log`, before `jobs.py` change and new modules).
- New this pass: `test_contextual_detection_extended.py` (18 tests with the contextual module), `test_attempt_cap_all_passes.py` (1), `test_api_end_to_end.py` (3), `test_rollback_end_to_end.py` (2), `test_rollback_and_docx_integrity.py` (2).

### Benchmarks (frozen; run separately; history preserved)
- Frozen v1: **23/24**. Sole failure `frag_01`, the approved controlled fragment merge, recorded as a failure (`_diag/bench_final_v1_rerun.log`).
- Revised v2: **28/28** (`_diag/bench_final_v2_rerun/results.json`).

### Raw vs gate-accepted correction (45 frozen cases per model; AUTOMATED measurements only)
Sets: 20 clean, 20 fix, 5 protect. Source: `_diag/model_comparison/raw_*.json`, summary `comparison_three.json`.

| Model | Raw changed (fix) | Gate-accepted fix changes | Gate rejected fix changes | Clean rewrites raw | Clean rewrites accepted | Protect changes rejected | Protected items kept | Mean s/case | Peak memory |
|---|---|---|---|---|---|---|---|---|---|
| google/flan-t5-base (production) | 15/20 | 12 | 3 | 4 | 3 | 1 of 1 | 65/73 (89%) | 2.7 | not recorded in this run |
| jbochi/coedit-base | 12/20 | 10 | 2 | 1 | 1 | 1 of 1 | 71/73 (97%) | 2.9 | not recorded in this run |
| Qwen2.5-1.5B-Instruct | 20/20 | 9 | 11 | 20 | 10 | 4 of 5 | 54/73 (74%) | 16.3 | 3412 MB (psapi) |

- Qwen: 0 prompt leaks in 45 outputs (`raw_qwen.json`, `prompt_leaks: 0`).
- Protected-content denominator: numbers, negation words, qualifier words in the SOURCE sentence, plus the case's listed protect tokens, deduplicated per case. Summed over 45 cases: 73 items per model. A kept item = its exact lowercase token appears in the output.
- Limitations: these are token-presence counts, not quality judgments. "Accepted" means the production `cheap_gate` passed, not that a human judged it better. Human review is still required (`_diag/model_comparison/CRITERIA_FROZEN.md`, `review_worksheet.md`, blinded key kept closed).

### Controlled API rollback (synthetic, end to end)
- `test_rollback_end_to_end.py` (2 tests, OK): a mock model returns an unsafe correction ("47 regions" for "12 regions"). Confirmed: model invoked; gate rejected output; saved DOCX keeps the original sentence; audit records outcome `Rolled back` and reason `protected item (citation/number/term) changed`. Passes at strong and medium intensity.

### Document integrity (synthetic complex DOCX, real API run and saved output)
- Fixture: `_diag/complex_docx/SYNTHETIC_complex_input.docx` (synthetic; contains a table, an image, a hyperlink, header, footer, a real footnote part, mixed bold/italic/superscript runs, in-text citations, a reference list and numbers).
- Real API run (strong, contextual on): job done; one model invocation on the informal sentence; the candidate was rolled back, so the saved file keeps the original text.
- All integrity checks PASS on the saved output: table cells, image part, hyperlink target and count, header, footer, run formatting (15 runs), reference list, in-text citations, numeric tokens, and body words **75 -> 75 (diff +0)**, inside the ±20 limit.
- **Footnote preservation: VERIFIED.** The footnote text and footnote reference are identical in the input and saved files (`footnote_preserved: True`). Note: this check is run separately; it is not part of the verifier's `all_passed` list.
- Limitation: the rolled-back edit means no accepted model edit was present in this file, so the test proves preservation under a rejected edit, not under an accepted edit.

### Browser test (headless Chrome, real page on a real server)
- Chrome 159 headless driven via DevTools (`_diag/browser_test.py`, report `_diag/complex_docx/browser_report.json`).
- Verified: page loaded ("Assignment Refinement"); file set on the real `#file` input; Refine enabled; progress messages seen in order `Uploading` → `queued` → `running` → `Done.`; three download links present (Refined document .docx, Report .xlsx, Audit log .json); final status "Format check: PASS".
- Limitation: the download clicks were triggered, but the browser's downloaded bytes were not reopened from disk in this run. The DOCX/XLSX/JSON reopening is covered by the API tests, not by the browser download itself.

### Independent evaluation scaffolding (no training, no scores)
- Inventory: 99 job records collapse to **58 distinct documents** by SHA-256. Privacy screen is metadata only (names, sizes, hashes); no document text is copied anywhere.
- Excluded: 4 documents with identifier-like names (possible client or personal identifiers), pending owner review. Excluded by name only; their content was not opened for this purpose.
- Split (seed 20261216, document level): **27 development / 27 evaluation**, disjoint by hash (leakage check True).
- Files: `_diag/independent_eval/build_eval_framework.py`, `manifest.csv`, `split_summary.json`, `CRITERIA_HUMAN_REVIEW.md` (frozen), `review_worksheet_blank.csv` (27 rows, every score blank).
- Caveat: the existing dataset is mostly pipeline output and test runs, and named dissertation and client-style files are in the job history. Real client files (PS10027, PS10030, PCV885) and `Evaluation_Key.txt` are NOT available here; real-client validation is pending.

### Unresolved limitations
- No human-review scores exist. The independent evaluation has not started.
- Qwen runs at 16 s per sentence on CPU; FLAN-T5 and CoEdIT run in about 3 s. Peak memory for flan and coedit was not captured in this run.
- Detector: `coherence`, `repetition` and `informal` (including the pre-existing "big"/"actually" terms) remain noisy on real text. Precision was not measured.
- CoEdIT upstream training-data licences are not fully verified; CoEdIT Base is not cleared for commercial use.
- Phi-4-mini was not evaluated (resource-blocked earlier).

### Recommendation
- Keep `google/flan-t5-base` as the production model.
- Recommend **jbochi/coedit-base** for further evaluation: it had the highest protected-item retention (97%) and fewest clean rewrites (1), but its licence must be verified first (upstream training data).
- FLAN-T5 stays as the production baseline until blinded human review and licence clearance are complete.
- Next: owner-approved human review of the 27 evaluation documents using `CRITERIA_HUMAN_REVIEW.md`; verify CoEdIT upstream data licences.

## Development pass (2026-12-16): bare citations, article and comma gates, targeted grammar, PCV885 three-way check

Measured results only. No human review was performed; no accuracy or precision figure is claimed from human review.

### Changes made (production engine `engine/refine_engine.py`, `engine/grammar_rules.py`)
- **Bare-citation repair** (`MAL_BARE_CIT`, `repair_bare_citations`): brackets `Author Year` forms, e.g. `He is a good boy Arnab 2026.` -> `He is a good boy (Arnab, 2026).`, only with reference-list or original-document evidence. Unconfirmed forms are flagged, not changed. Restore step no longer appends a duplicate when a bare citation is already present.
- **Article-removal gate** (`_article_removed_before_kept_noun`, in `cheap_gate`): rejects removing an a/an/the before a phrase that survives. Case- and punctuation-insensitive (fixed this pass). Keeps a<->an swaps and phrase deletions.
- **Serial-comma gate** (`_only_serial_comma_added`, in `cheap_gate`): rejects a candidate whose only change is a comma before a final "and"/"or". Real comma corrections (`however`, comma-splice repairs) are not blocked.
- **Distributive subject-verb rule** (`_DISTRIB_RX`, `subject_verb_agreement`): `Each/Every/Neither/Either of the <plural noun> were/are` -> singular verb. Only were/was and are/is.

### New permanent regression tests
- `tests/test_bare_citation_repair.py` (8 tests)
- `tests/test_article_removal_gate.py` (5 tests)
- `tests/test_comma_and_article_gates.py` (serial-comma gate; article gate still allows corrections)
- `tests/test_targeted_grammar_checks.py` (distributive subject-verb; comma-splice flag-not-rewrite; however punctuation)

### Full regression suite
- `_diag/suite_devpass2.log`: **443 tests, OK** (run after all production changes in this pass).

### Frozen benchmarks (rerun this pass, separate output folders, frozen results not overwritten)
- v1 (`_diag/devpass_bench_v1/results.json`): **23/24**. Known failure `frag_01` (approved controlled merge, unchanged). Per-case results identical to frozen `bench_final_v1`.
- v2 (`_diag/devpass_bench_v2/results.json`): **28/28**. Per-case results identical to frozen `bench_final_v2`.
- Note: these are synthetic fixtures, not client documents.

### PCV885 (`_diag/real_doc_runs/`)
- Baseline (pre-change engine): 11 proposals, 2 applied. Changed paragraphs vs input: 21 (`million` -> `million,`), 25 (deleted `a` before `$4 million impairment`).
- After2 (current engine, `after2/`): 11 proposals, **0 applied**, 0 changed paragraphs. The article is kept and the serial-comma edit is blocked.
- Every rejected proposal was reviewed (see final report). Rejections are for deleted qualifiers or numbers, changed meaning, length change, sentence split/merge, capital-letter insertion, semicolon weakened to comma, protected-item change, and the two new gates above. No genuine correction was found among them.
- Word count input 1373, output 1373.
- Zero accepted edits is not counted as an accuracy gain. Missed errors are not measured by human review.

### Targeted grammar checks (deterministic rules, probed on sample sentences)
- Subject-verb (plural/singular subject, compound subject, `The results and the findings is`): detected.
- Subject-verb with `Each of the samples were`: **missed before, fixed this pass** (distributive rule). `Every one of the participants were` remains missed (safe).
- Comma splice `The sample was small, the effect was clear.`: flagged, not rewritten (by design).
- `however` without comma: commas added. `; however,` left unchanged.
- Tense shift (`was collected ... and we analyse them now`): **not detected**. No verb-tense model exists; known limit.

### Browser / API download verification
- Headless Chrome test (`_diag/browser_test_devpass.log`): reported `ok: true`. Note: the test checks the status text only; the `downloads/` folder stayed **empty**, so Chrome-saved bytes were not captured. This gap is not closed.
- API routes (`/api/jobs/{jid}/refined-doc`, `/report`, `/audit`), fetched on a fresh synthetic job: DOCX zip valid, 21 package parts identical to source, 13 paragraphs and 1 table preserved; XLSX opens (13 sheets); JSON loads.

### Privacy and near-duplicate screen (`_diag/independent_eval/content_screen.py`, `content_screen.json/csv`)
- 89 distinct job input documents read; 89 readable.
- Content screen (email / student-or-candidate ID / phone / identifier phrases): 7 documents with pattern hits (4 excluded, 2 evaluation, 1 development). The 2 evaluation hits are a leakage risk and need owner review before any human review uses them.
- Near-duplicates (5-word shingle Jaccard >= 0.5): 1034 pairs. **145 pairs cross the dev/eval split** (38 distinct documents; 101 pairs are exact text matches under different hashes). The hash-based split does not prevent content reuse.
- **Not done:** quarantine and split revision. The brief requires documenting any overlap and quarantining it; that changes the frozen evaluation set, so it needs an explicit owner decision. The manifest (58 entries) also does not cover all 89 documents found in `service/data/jobs` (31 unmatched); reconciliation is pending.

### Remaining blockers
- Client documents PS10027/PS10030 and `Evaluation_Key.txt` unavailable: real-client validation pending.
- No independent human review: no grammar precision/recall, academic quality, or clean-sentence scores are reported.
- Dev/eval cross-split overlap (above) needs an owner decision on quarantine and split revision.
- Tense-shift detection: superseded by the flag-only detector in development pass 4 (recall not measured).
- Chrome-saved download bytes not captured.
- CoEdIT licence unverified; CoEdIT remains an isolated candidate. FLAN-T5 (`google/flan-t5-base`) remains production and unchanged.

## Development pass 4 (2026-12-16): qualifier, tense flag, PCV885 correction quality

Measured results only. No human review scores exist; none are reported.

### Changes
- **Qualifier loss fixed.** `also`, `even`, `still`, `yet`, `already`, `too`, `alone`, `merely` added to `STRENGTH_WORDS` (`engine/refine_engine.py`). Deleting "also" is now rejected by `cheap_gate` ("qualifier / quantity / modality word changed"). Keeping it, and legitimate `was`→`were` agreement fixes, still pass.
- **Capital-letter gate** (from pass 3): the narrow exception now counts only capitals that are not sentence-initial in the original (`_sentence_initial_only`). The existing "Consequently" case is rejected again.
- **Distributive agreement** (from pass 3): the plural-subject rule now skips nouns after "each/every/neither/either (one) of". "Every one of the participants was/results is" are no longer changed.
- **Tense-inconsistency flag** (new `engine/tense_check.py`): flags only, never rewrites. Flags a sentence with exactly two coordinated clauses ("and"/"but") where a past verb from a closed list and a present verb with a pronoun subject appear together. Reported as "Possible tense inconsistency" (Medium) in `build_flags`. Known limits: closed verb list, no irregular forms, no modal or reported-speech handling.
- Tests: `tests/test_qualifier_and_tense.py` (new, 8 tests); `tests/test_capital_gate_narrow.py` updated (the old fixture dropped "also", which the gate now correctly rejects; added a test for that case).

### Results
- Tense flag on the 7 development documents (read-only scan): 0 flags across 1,935 sentences in total (748, 841, 181, 103, 28, 26, 8). This shows the detector is conservative; it does not show recall on real errors.
- PCV885 rerun (`_diag/real_doc_runs/after4/`): 0 changed paragraphs; word count 1373 in and out; paragraph 31 keeps "also"; `a $4 million impairment` kept; DOCX zip valid.
- Previous PCV885 outputs for comparison: baseline (pre-change) changed 2 paragraphs and dropped `a $4 million impairment`; after2 changed 0 paragraphs; after3 changed paragraph 31 and dropped "also" (fixed in after4).
- Full regression: 464 tests OK (`_diag/suite_devpass4.log`).
- Frozen benchmarks (`_diag/devpass4_bench_v1/`, `_diag/devpass4_bench_v2/`): v1 23/24 (`frag_01` the known failure); v2 28/28. Per-case correctness and output text identical to frozen runs.

### Not done / blockers
- **Clarity improvements (brief item 3):** no rewrite added. The development documents gave no verified, specific wording change to make, and no clarity gain is measured. Not claimed.
- **Tense correction:** flag-only by design. No tense rewrites.
- Client files PS10027/PS10030 and Evaluation_Key.txt unavailable; real-client validation pending.
- Evaluation set (7 documents, `_diag/independent_eval/manifest_v3.csv`) too small for accuracy claims. Blinded worksheet `review_worksheet_eval_v3_blinded.csv` prepared; all score fields blank; no human review has taken place.
- FLAN-T5 (`google/flan-t5-base`) unchanged. No new models, paid APIs, commits, pushes or deployments.

## Correction-quality phase (2026-12-16): citation structure and author names

Measured results only. No human-review scores exist; all review fields remain blank.

**Changes**
- `engine/refine_engine.py`: `repair_malformed_citations` skips matches inside existing brackets and refuses any candidate whose brackets are nested or unbalanced (`_inside_brackets`, `bracket_structure_ok`). Fixes `(Provost and (Fawcett, 2013; McAfee et al., 2012))`.
- `engine/refine_engine.py`: `correct_citations(..., shorten_three_authors=False)`. Three-or-more-author lists ("Gordon, Moakler and Zettelmeyer") are no longer abbreviated to "et al." by default. The house style is auto-detected (`detect_citation_style`), not explicitly required by the user, so names are preserved. Opt-in flag retained.
- Regression tests: `tests/test_nested_citation_regression.py` (3 tests, SYNTHETIC fixtures). `tests/test_citation_correction.py` `ThreePlusAuthorsTests` split into default-preserve and opt-in cases.

**Verification**
- Citation modules: 105 tests OK.
- Full suite: 469 tests OK (`_diag/suite_devpass5.log`).
- Frozen benchmarks (`_diag/devpass5_bench_v1`, `_diag/devpass5_bench_v2`): v1 23/24 with `frag_01` the known failure; v2 28/28. Per-case outputs identical to the frozen runs.
- PCV885 `after5` (`_diag/real_doc_runs/after5`): 44 paragraphs, 1,373 words, DOCX valid, zero paragraph differences from `after4`. Source SHA-256 unchanged (195e227e…).

**Not done in this pass**
- Compound-subject agreement and verb-form correction ("were clearly shows", "work good"): not yet implemented.
- Separate "applied" vs "verified correction" audit field: not yet implemented.
- Fresh independent holdout: none available in this session; the 7-document set is not to be used for tuning.
- Real client files PS10027/PS10030 and Evaluation_Key.txt unavailable; real-client validation pending.
- FLAN-T5 (`google/flan-t5-base`) unchanged. No commits, pushes or deployments.

## Correction-quality pass 6 (2026-12-16): compound subject, verb form, adverb, audit verification, citation identity

Measured results only. No human-review scores exist; the human-verified column is blank in every row.

**Changes**
- `engine/grammar_rules.py`: `compound_plural_subject` (plural compound subject with a singular verb, e.g. "Skills gaps and resource constraints is" -> "are"). Closed plural-noun list; conjunct = last word of a one-to-two-word phrase.
- `engine/grammar_rules.py`: `subject_verb_agreement` now skips a noun that is the object of a preposition ("within the organization are", "of the research are"). Before this guard, the existing singular-noun rule proposed wrong changes on two development sentences ("the organization are" -> "is"; "the research are" -> "is").
- `engine/form_rules.py` (new): `verb_form_after_auxiliary` ("were clearly shows" -> "show", closed manner-adverb list) and `adjective_for_adverb` ("works good" -> "well", closed verb list; "hard" excluded). Both are wired into `rule_grammar`.
- `engine/refine_engine.py`: `correction_outcomes` adds a `verification` column: `applied`, `auto_validated` (grammar re-check of the corrected sentence finds no detectable error), or `applied_errors_remain`. `human_verified` is always blank. The Outcomes sheet shows both columns.
- `engine/refine_engine.py`: `cheap_gate` rejects a rewrite that changes an author-year identity (`_citation_identity_kept`) or leaves citation brackets nested or unbalanced. This covers model rewrites and rule rewrites, not only the citation-repair stage.

**Tests**
- `tests/test_grammar_form_rules.py` (new, 13 tests, all synthetic sentences).
- Full suite on final code: 482 tests OK (`_diag/suite_devpass6b.log`), up from 469.
- Frozen benchmarks on final code (`_diag/devpass6b_bench_v1`, `_diag/devpass6b_bench_v2`): v1 23/24 with `frag_01` the known failure; v2 28/28. Per-case outputs identical to the frozen runs.

**Development-document scan** (`_diag/dev_analysis/`, read-only, 7 development documents, 1,698 sentences)
- Before the prepositional guard: 8 subject-verb proposals. On inspection, all 8 were wrong or unverifiable (the existing singular-noun rule misread prepositional objects; the compound sentence was not actually in the dev corpus as an error).
- After the guard: 0 proposals from the subject-verb, verb-form and adverb rules. No development-document correction is added by this pass.
- So, measured: no correction gain on the development set, and the apparent false positives are removed. The compound-plural rule has not been measured on a real document with a true error.

**Not done / blockers**
- Recall of grammar correction on real academic text is not measured. The development set shows no true positives for the new rules, so recall gain cannot be claimed.
- The "applied" edit "The results were clearly shows that the method work good" (eval document 1318701138be) is not reproduced in the development set, so it cannot be used to tune the verb-form rule.
- The separate "applied vs verified" distinction is now in the audit, but "verified" here is automated only. Human verification remains pending.
- The 7-document evaluation set is not used for tuning. No fresh holdout exists.
- Real client files PS10027/PS10030 and Evaluation_Key.txt unavailable; real-client validation pending.
- FLAN-T5 (`google/flan-t5-base`) unchanged. No commits, pushes or deployments.

- PCV885 final-code run (after6, `_diag/real_doc_runs/after6/`): 44 paragraphs, 1,373 words, DOCX zip valid, zero paragraph differences from after5. Audit log has 11 edits, all "Rolled back"; `verification` and `human_verified` are blank for them, as designed. Source PCV885.docx hash prefix 195e227e35b00569 unchanged. PCV885 gives no applied-grammar example, so the verification column is not yet exercised on real text.

## Final-validation preparation pass (1e68, 2026-12-16)

- Engine frozen at 482 tests. Full suite after the last change: 482 OK (`_diag/suite_1e68b.log`). An intermediate run (`_diag/suite_1e68.log`) had 6 errors from an import bug in the new `residual_agreement_errors` helper; fixed and re-verified.
- Frozen benchmarks on the frozen engine (`_diag/bench1e68_v1`, `_diag/bench1e68_v2`): v1 23/24 (only `frag_01` fails), v2 28/28; outputs identical to the frozen runs.
- Grammar probes (`subject_verb_agreement`, `compound_plural_subject`, `verb_form_after_auxiliary`, `adjective_for_adverb`): 10 probe sentences checked. Correct flags: "Skills gaps and resource constraints is" → "are"; "were clearly shows" → "show"; "work good" → "well"; "performs bad" → "badly". Prepositional-object guard keeps "Within the organization are" unchanged. Known gaps, not fixed to avoid rule expansion: "were clearly show" (verb outside the closed list); "Results from the survey and the interviews was" (not caught).
- Audit `verification` bug found and fixed: `auto_validated` originally checked only article, repeated-word and punctuation errors, so it marked sentences with agreement errors as validated. It now also consults `grammar_rules.residual_agreement_errors`. Recomputed on the existing evaluation audit logs (94 rows): auto_validated 8, applied_errors_remain 1, applied 45, blank 40; `human_verified` blank on all rows. The eval runs predate this field, so the figures come from recomputing `correction_outcomes` on their saved edits.
- Remaining audit gap: "Skills gaps and resource constraints within the organization is examples of barriers" is still marked auto_validated. The compound-plural rule does not fire because "within the organization" sits between the subject and the verb. Recorded, not fixed.
- Fresh document set: NOT created. The dataset holds 89 distinct documents: 70 synthetic, 4 quarantined for privacy, 1 regression representative, 7 development and 7 evaluation. No unused real academic documents remain, so the requested 30–50 fresh documents cannot be sourced from it. The existing 7/7 split (zero cross-split near-duplicates) stands.
- Blinded worksheet (`_diag/independent_eval/review_worksheet_eval_v3_blinded.csv`): 14 rows, all score cells and reviewer notes blank. No human review has occurred.
- FLAN-T5 unchanged. No commits, pushes or deployments.

### Release blockers
1. Client documents PS10027/PS10030 and Evaluation_Key.txt unavailable; real-client validation pending.
2. No human review completed; worksheet blank.
3. No fresh, unused real document set; the 7-document evaluation set is too small for accuracy claims.
4. Grammar recall on real academic text unmeasured; the new rules found no true positives in the development set.
5. Audit `auto_validated` still overstates one case (missed subject-verb across an intervening prepositional phrase).
6. Harvard three-author "et al." style: owner decision pending; names preserved by default.
7. CoEdIT licence unverified (isolated candidate only).

## Validation-blocker pass (1e68, second round, 2026-12-16)

- Auxiliary–verb rule (`form_rules.verb_form_after_auxiliary`): fixed. It now validates the whole resulting sentence (`grammar_rules.residual_agreement_errors`) before proposing a change. Plural auxiliary only: "The results were clearly shows" → "show"; singular "The method was clearly shows" left alone. Correct text untouched. Validator is pattern-only (no recursion into form_rules).
- Audit label renamed: `auto_validated` → `automated_checks_passed` in `correction_outcomes` and the Outcomes sheet. Meaning: limited automated checks passed; NOT grammatical correctness. `human_verified` is always blank.
- New regression tests: `tests/test_validation_labels.py` (7 synthetic tests). Pass.
- Google Drive corpus (~5,635 documents): NOT accessible here. No Drive client or mount found. Access request written to `_diag/fresh_sample/ACCESS_REQUEST.md`.
- Fresh sample script written: `_diag/fresh_sample/prepare_fresh_sample.py`. Metadata-only, dedups by SHA-256, excludes split/quarantined/privacy-flagged/synthetic names. Refuses to run without a corpus path. Not yet run on real data.
- Fresh real sample: NOT prepared. No unused real documents exist locally; no synthetic substitute created.
- Three-author citations: preserved by default (opt-in shortening only).
- FLAN-T5 unchanged. No commits, pushes or deployments. No fabricated accuracy.
- Final regression after these changes: full suite 489 OK (`_diag/suite_1e68c.log`; 482 + 7 new label/auxiliary tests). Frozen benchmarks rerun (`_diag/bench1e68c_v1`, `_diag/bench1e68c_v2`): v1 23/24 (only `frag_01` fails), v2 28/28, outputs identical to frozen.
- Release blockers now: (1) Google Drive corpus not accessible (see `_diag/fresh_sample/ACCESS_REQUEST.md`); (2) no fresh real sample, so no real-document evaluation; (3) no human review; (4) grammar recall on real text unmeasured; (5) two known grammar gaps not covered by closed rules ("were clearly show"; "the survey and the interviews was"); (6) "within the organization" between subject and verb not caught, so `automated_checks_passed` can still be given to a sentence with a missed agreement error; (7) Harvard three-author "et al." owner decision; (8) CoEdIT licence unverified; (9) client files PS10027/PS10030 and Evaluation_Key.txt unavailable.

## Validation pass 3 (2026-12-16): auxiliary rule rejected, citation default, fresh-sample screening

- Auxiliary–verb rule REJECTED. "were clearly show" is ungrammatical (finite verb needed after "were"), and the only repairs that make "were clearly shows" grammatical change meaning-bearing words. `form_rules.verb_form_after_auxiliary` now always returns []; it is no longer called from `rule_grammar`. Both "were clearly shows" and "were clearly show" are counted as residual errors by `grammar_rules.residual_agreement_errors`, so a sentence containing either cannot be labelled `automated_checks_passed`.
- Repair during this pass: `_match_case` helper had been removed with the auxiliary block; restored (adverb rule `work good`→`work well` depends on it). Caught by the affected test modules, not by the suite run.
- Three-author citations: preserved by default permanently. Shortening remains opt-in only in code (`shorten_three_authors=False`). No further owner decision required per the user.
- Fresh-sample script (`_diag/fresh_sample/prepare_fresh_sample.py`) verified on a temporary synthetic corpus outside the repo (deleted afterwards). It now performs: file-name privacy screen; exact-duplicate removal (SHA-256); content-level identifier screen (email, student/candidate ID, phone, student-number wording) on `.docx` text; near-duplicate removal (5-word shingle Jaccard ≥ 0.5); non-`.docx` files recorded as unscreened and not admitted. Self-test results: exact copy dropped as duplicate, near copy as near-duplicate, email and ID files as content identifiers, `.txt` as unscreened, and the minimum-size warning correctly raised. The script has NOT been run on the Google Drive corpus.
- Google Drive dataset: pending, per the user's instruction. Development is paused until the path is provided. Access request: `_diag/fresh_sample/ACCESS_REQUEST.md`.
- Regression: full suite 489 OK (`_diag/suite_1e68d.log`). Frozen benchmarks: v1 23/24 (only `frag_01` fails), v2 28/28, outputs identical to frozen (`_diag/bench1e68d_v1`, `_diag/bench1e68d_v2`).
- FLAN-T5 unchanged. No new models, paid APIs, commits, pushes or deployments.

## Kalyan corpus screening and supervised training preparation (2026-12-17)

Source: authorised Kalyan Google Drive folder (`G:/.shortcut-targets-by-id/1x6pxIBXrNRIkuQlQkjGVtNKb1S6yw_Ck/Kalyan`), read-only, processed locally. No production code changed. FLAN-T5 unchanged.

### Corpus screening (checkpoints reused, not rerun)
- 5,760 `.docx` screened via `_diag/corpus_pipeline/state.json` (116 batches): candidate 3,582; content_identifier 2,137; name_flagged 22; too_short 13; unparseable 6. Signatures in `signatures.jsonl` (hashed key/sha12 only; no paths, names or text). Shingles in `_diag/corpus_pipeline/shingles/` (2,961 candidate docs).
- Privacy spot-check completed earlier (masked evidence only).
- Candidate manifest: 2,961 unique candidates after exact-duplicate removal (621 duplicate copies); 122 near-duplicate pairs (5-word shingle Jaccard ≥ 0.5, verified on full sets); 2,841 document families; 105 multi-doc families (225 docs); largest family 5. Previously used reference documents compared: 0 matches. Outputs: `_diag/corpus_pipeline/cluster_summary.json`, `families.json`.

### Split reservation (`_diag/training_prep/splits.json`, `split_summary.json`)
- Seed `refine-kalyan-splits-v1`; unit = document family (near-duplicate cluster); rank = sha256(seed:family).
- train: 2,273 families / 2,375 docs / 10,042,163 words; valid: 284 families / 301 docs / 1,346,809 words; **test: 284 families / 285 docs / 1,285,126 words (reserved, never read for extraction)**.
- 0 flagged families excluded; 0 near-duplicate pairs crossing splits. The test split stays untouched for a future blind evaluation.

### Genuine correction pairs
- `_diag/training_prep/excluded_genuine_pairs.json`: 255 stored job folders scanned; 5 baseline jobs (4 distinct pairs) found. All inputs are evaluation/development benchmark documents (manifest_v3) and baselines are not verified correction targets → **0 usable verified genuine before/after correction pairs**. Revision-word filenames (rework/draft/final/correct/mark/response/feedback/revis; 128 docs) are metadata only, not verified pairs. No stored data was used as a genuine correction target.

### Training-pair extraction (`_diag/training_prep/build_dataset.py`, `train.jsonl`, `valid.jsonl`, `dataset_summary.json`)
- Clean corpus sentences extracted from body paragraphs of reserved train/valid docs (12–45 words, sentence-initial capital, terminal .!?, no detected grammar errors, no residual agreement errors, no contextual issues, no PII patterns, rule fixed point). 233,001 clean train sentences and 31,392 clean validation sentences found.
- Synthetic rule-verified pairs: change-one-error corruptions kept only when the engine's own deterministic rule or citation code maps the corrupted input back to the clean sentence **character-for-character**. Provenance `synthetic_rule_corruption`; `verified: true`.
- Clean-preservation pairs: identical input/target; provenance `clean_preservation`.
- **Actual usable training pairs: train 44,793 + valid 4,559 = 49,352** (synthetic rule-verified 44,952; clean-preservation 4,400; genuine verified correction pairs **0**).
- Category distribution (train / valid):
  - artefact_double_space 3,000 / 299; artefact_hyphen 3,000 / 299; artefact_missing_space 3,000 / 300; artefact_repeated_word 3,000 / 300; artefact_space_before_punct 3,000 / 300
  - grammar_article 3,000 / 299; grammar_sv_singular 3,000 / 287; grammar_sv_plural 483 / 65; grammar_however_comma 209 / 17; grammar_decimal 1,863 / 246; grammar_adjective_adverb 56 / 5; grammar_distributive 4 / 2; grammar_compound_subject 0 / 0; grammar_compound_plural 0 / 0
  - style_filler 3,000 / 295; style_academic 3,000 / 300; spelling_variant 3,000 / 300
  - citation_duplicate_year 3,000 / 300; citation_duplicate_citation 3,000 / 300; citation_nested_et_al 2,174 / 245; citation_nested_pair 4 / 0
  - clean_preservation 4,000 / 400
- Caps: 3,000 per synthetic category per split, 4,000/400 clean preservation. Categories at cap are truncated; under-populated categories reflect actual corpus frequency.
- Unique source documents: train 1,804, valid 216. No file names, paths or un-hashed identifiers stored (sha12 + family id only).

### Dataset validation (`_diag/training_prep/validate_dataset.py` → `dataset_validation.json`)
- **All 8 checks passed**: schema, categories/provenance, duplicates, PII, leakage, clean integrity, roundtrip (44,952 synthetic pairs re-verified through engine, 0 failures), target cleanliness.
- Train/valid split overlap fixed during validation: 28 validation rows whose input text also occurred verbatim in a train document from another family (boilerplate sentences) were removed from validation (`overlap_removed.json`; `prune_split_overlap.py`). Train/valid input overlap now 0; train/valid family overlap 0; test documents in dataset 0.
- Unverified targets flagged separately (`flag_unverified_targets.py` → `unverified_targets_summary.json`): candidates failing the exact roundtrip (1,759 on a 30-doc sample) are excluded and counted only; 4 baseline jobs and 128 revision-word filename docs flagged but not used. No unverified pair in train/valid.

### Blinded human review
- `_diag/training_prep/review_worksheet_training_pairs_blinded.csv`: 120 pairs (60 train, 60 valid; 20 categories), 240 rows, all score cells and reviewer notes blank. Key held separately in `review_key_training_pairs.json`. **No human review has occurred; no scores prefilled or claimed.**

### Google Colab LoRA/PEFT code (candidate only)
- `_diag/training_prep/colab_train_flan_t5_lora.py` and `.ipynb`: LoRA (r=16, alpha=32, T5 q/v) fine-tune of `google/flan-t5-base`; input = the exact production first-pass prompt (academic tone, 301 chars, verified character-identical to `service/engine/refine_engine.py`) + sentence; target = corrected sentence; excludes `clean_preservation`; saves adapter + merged model + sample validation predictions. `peft`/`datasets` not installed in the local venv; install in Colab. No paid APIs. Not run locally.
- Comparison protocol before any production change: train candidate → run candidate and production on the same frozen independent evaluation set → blind human review (`_diag/independent_eval/`) → only then consider replacement. Production model unchanged.

### Notes / limitations
- All pairs are synthetic corruptions of clean corpus sentences, not human-written corrections; their targets are rule-verified, not human-verified.
- Several raw corpus sentences start lowercase or are captions/fragments; only shape-valid body sentences were used.
- No training has been run. No production code changed. No commits, pushes or deployments.
- Existing blockers (client files, no human review, manifest_v3 eval set size) remain unchanged.

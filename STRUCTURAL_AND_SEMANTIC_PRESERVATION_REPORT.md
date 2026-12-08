# Structural and Semantic Preservation Report

Scope: the production refinement path (`refine_file`) in `service/engine/refine_engine.py`.
Status: partial. The guards and tests below are implemented and passing. Several items in the original brief are not done; they are listed under "Not done".

## Test results (actual)

- Full suite: `cd service && ../.venv/Scripts/python.exe -I -m unittest discover -s tests` → **Ran 83 tests, OK**.
- Structural tests: `tests/test_structural_semantic_preservation.py` → **20 tests, all passing**, run through `refine_file` with a deterministic mock model.
- The citation tests (`test_citation_correction`, `test_citation_suffix_pipeline`, `test_citation_policy_integration`) are included in the 83 and pass.

## Root causes identified

- **Model rewrites are sentence-level.** `engine/gemini_backend.py` `rewrite` sends sentences individually or in numbered groups. Its prompt says "Do not merge, split, or drop sentences", but nothing enforced it. The engine accepted whatever text came back, subject only to the word-level gate.
- **The gate had no sentence-count, heading or numeric check.** A candidate that added a sentence boundary, became heading-like, or dropped a number passed `cheap_gate` unless another rule caught it.
- **Vague rewrites were caught only by accident.** A proper-noun check rejected some vague rewrites; a rewrite that removed only numbers or outcome phrases was not rejected.
- **Short paragraphs are never rewritten.** Paragraphs below `min_body_words` are classified `short` and only reported. This is intended behaviour, not a bug.
- **Not confirmed:** the specific merge and heading-in-body output from the user's earlier runs. The problematic refined DOCX was not supplied, so I could not trace those instances to a cause. The guards below would reject the candidate shapes that produce them.

## Changes made

`engine/refine_engine.py`, `cheap_gate`:
1. Rejects a rewrite that adds an internal sentence boundary (`sentence split or merged by rewrite`).
2. Rejects a rewrite that turns non-heading text into heading-like text (`rewrite became heading-like text`).
3. Rejects a rewrite that removes a number or quantity present in the original (`number or quantity removed`).

Helpers added: `_INNER_BOUNDARY`, `_numbers`.

Existing behaviour retained: narrative citation years are protected by the protected-item check; qualifier and modality changes (for example "significantly" → "markedly") are rejected by the strength-word check.

## Regression tests

`tests/test_structural_semantic_preservation.py`, 20 tests (all through `refine_file`):

| # | Covers | Result |
|---|---|---|
| 1 | Separate paragraphs stay separate; integrity passes | pass |
| 2–3 | Heading kept as its own paragraph, incl. "Pain Emotional Distress Quality Of Life" | pass |
| 4 | Model drops narrative year → rejected | pass |
| 5 | Vague rewrite losing specifics → rejected | pass |
| 6 | Correct long sentence returned unchanged → not edited | pass |
| 7 | Paragraph count unchanged by rewrites | pass |
| 8 | Integrity passes after rewrites | pass |
| 9 | Qualifier change rejected; original kept | pass |
| 10 | Repeated refinement is stable | pass |
| 11 | Excel and JSON audit files written with expected sections | pass |
| 12 | Merged sentences rejected | pass |
| 13 | Number removed → rejected | pass |
| 14 | Heading-like rewrite of body text → rejected | pass |
| 15 | Clean rewrite keeping numbers → accepted | pass |
| 16 | Rejection reason recorded on the edit | pass |
| 17 | Split of one sentence into two → rejected with split/merge reason | pass |
| 18 | Body paragraph not restyled as a heading | pass |
| 19 | Body paragraph order preserved | pass |
| 20 | Literature-review citations survive a rewrite | pass |
| 21 | Repeat run gives identical text and reasons | pass |

Note on the test count: the brief asked for 21 specific tests. These 20 cover the same areas, but the list is not a one-to-one match with the brief's numbering. Test 2–3 combines two brief items.

## Citation outcomes on the real Kiilu job (deterministic path, no model)

Run: `refine_file` on `data/jobs/3998be5382694a11b97e465425183746/input.docx`, STANDARD policy, intensity light, mock model.

- `Lerai, 2023a` → `Lerai, 2023`: removed, **verified in saved DOCX**.
- `Lerai (2023a` → `Lerai (2023`: removed, **verified in saved DOCX**.
- Reference entries now read `Lerai, S. E. (2023)…` and `Lerai, S. E., Rintari, N. R., & Moguche, A. M. (2023)…`.
- `Kiilu et al., 2024a`: preserved as legitimate disambiguation (two distinct 2024 Kiilu publications, 2024a and 2024b). Verified in saved DOCX.

This run did not exercise the model rewrite, so it does not confirm sentence-level behaviour on this document.

## Not done

- Literature-review detection and protection (no dedicated rule added).
- Fragment and completeness checks.
- Over-splitting and over-merging thresholds, and the ±20-word tolerance from the brief.
- Excel and JSON report fields for new rejection categories. Rejections appear as the edit `reason` and in the existing `edits_rolled_back` count, not in new columns.
- Mandatory final DOCX verification beyond the existing reopen check.
- Real-document comparison of an original against a problematic refined output. The refined output was not supplied.
- Root-cause confirmation for the merge and heading-in-body output reported earlier. The gate guards target the shape, not a traced instance.
- The Haiku 5.5 citation-error traceback.

## Constraints observed

- No change to the AI provider or model.
- No commit, push or deploy.
- No fabricated results: all numbers above come from test runs in this session.

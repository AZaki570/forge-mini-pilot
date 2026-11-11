# Forge to December — judgment calls and deferred items

Recorded while building docs/superpowers/plans/2026-11-11-forge-to-december.md (Tyrone + Claude, 11 Nov 2026).

## Rulings

- Task 1: Ruling: dropped Ahmed's "Offline mode · computed in your browser" label — it only marked answers from the local fallback, which the adapter removed so unchecked numbers can't appear — cost if wrong: Ahmed may want an offline demo mode; it would need to be clearly unchecked and opt-in.
- Task 1: Ruling: kept Ahmed's live progress messages through the not-mounted retry; restyled the can't-verify card and badge text in his purple palette (#4e2a84, #1c1a22, #3d3a45) — cost if wrong: styling only.
- Task 1: Ruling: guard test passed on first run (fix already present); mutation (reintroducing runDeterministicQuery) made it fail, restoring made it pass.
- Task 2: Ruling: Visit-level columns (e.g. in_hospital_death, icu_length_of_stay_days) count as patient-level, since the synthetic data has one stay per patient — cost if wrong: with readmissions in the real data, visit-level columns should be deduplicated by icu_visit_id, not patient_id; revisit when real data is mapped (PLAN A4).
- Task 2: Ruling: gold answers for Q13–Q15 checked three independent ways (pandas drop_duplicates, groupby-first, DuckDB); each benchmark row records the day-weighted wrong answer (28.6, 68.6, 413) — cost if wrong: none.
- Task 2: Ruling: test_weighted_mean_age_is_not_verified passed before any change (the cross-check already catches it); kept as a regression guard for Cathy's trap.
- Task 3: Ruling: the backend's copy (backend/api/prep.py) became the shared forge/prep.py, not the other way round — it was stronger (numbers stored as text are checked, empty categories skipped, renames compare as text) — cost if wrong: messages use the backend's wording ("look alike" instead of "look like the same thing").
- Task 3: Ruling: outlier rule changed from the plan's linear 3×IQR on both sides to log-scale, high side only, 3×IQR, ≥20 values, ≥5 distinct, no negatives — the linear rule flagged real values on clean data (bilirubin 5.7, lactate 7.2) and a two-sided log rule flagged real lows (P/F 40); this rule flags nothing on clean data and catches lactate 250, urine 150000, creatinine 45, bilirubin 12 — cost if wrong: a too-low entry error isn't flagged, and some real high values are asked about (never changed without consent).
- Task 3: Ruling: 3 guard tests passed before the change (low extreme, ranged column, small column) — they pin behaviour that must stay.
- Task 4: Ruling: verification/gold_sql.py moved out of the test folder (the --fake score needs it at run time) — cost if wrong: none.
- Task 4: Ruling: without --fake the score refuses to run (exit 2) and says why, instead of calling the AI — enforces the no-API rule in code; flip when approved (Task 11) — cost if wrong: one more step before the first real run.
- Task 4: Ruling: "errors" (SQL agent error / not checked) counted separately from can't verify, and mean rounds averages only cross-checked questions — cost if wrong: none.
- Task 5: Ruling: only questions that reach the AI step are logged (not unmounted-dataset 404s or the "AI isn't set up" reply) — those aren't clinician questions answered by the system — cost if wrong: the weekly count misses failed attempts before the AI.
- Task 5: Ruling: repeats are grouped by trimmed lowercase text only (no fuzzy matching) — cost if wrong: near-duplicate phrasings count separately.
- Task 5: Ruling: extra tests: logging failure never breaks an answer; older questions excluded from the week — cost if wrong: tests to delete.
- Task 6: Ruling: the library lives at backend/sql_agent/examples.py (plan said backend/verification/examples.py) — verification already imports sql_agent, so the plan's location would make an import loop; the word matcher moved to sql_agent/text.py so both share it — cost if wrong: none.
- Task 6: Ruling: "learning" is honest and narrow — a thumbs-up on an agreed answer saves (question, SQL) as an example the SQL agent sees for similar questions (up to 3, by shared words); no self-written rules; the checker never sees examples — cost if wrong: weaker effect than the team described on 6 Nov; matches what can be tested.
- Task 6: Ruling: thumbs-down reuses the data-team report (reason "Clinician marked this answer as not right[: note]"); identical (question, SQL) pairs are saved once — cost if wrong: none.
- Task 7: Ruling: one shared reader (forge/notes.py) used by both the forge brief and the SQL agent's context, so both agents always get identical notes; a configured but unreadable file is treated as no notes rather than an error — cost if wrong: a typo in the path silently gives no notes (the Task 11 A/B run should confirm notes are present).
- Task 8: Ruling: numbers drafted by Claude from the public PhysioNet page for SCRIPT CarpeDiem v1.9.1 (no Scientific Data paper was found; the medRxiv description paper 2026.03.10.26348076 and a 2026 Scientific Data "cited by" entry exist but were not read) — a person must check them against the paper and confirm the lab's data version — cost if wrong: a wrong gold number would mark a correct system as wrong.
- Task 8: Ruling: columns extended beyond the plan with dataset_version, source and note (numbers differ a lot between versions: 585 / 690 / 704 patients), and tolerance 0 is required for counts — cost if wrong: none.
- Task 8: Ruling: added unit "episodes" for pneumonia-episode counts (6 questions); the pipeline's units don't include it yet, so those questions need that unit added before Task 11 — cost if wrong: those 6 questions can't be scored until then.
- Task 10: Ruling: the separate LLM checker (step 3) couldn't be compared — no link yet; listed as open item 3 in docs/architecture.md instead of a decision — cost if wrong: two checkers keep being built in parallel until someone shares the link.
- Task 10: Ruling: "Andrew" is the name as transcribed from the 6 Nov recording; marked "please confirm" in the ownership table — cost if wrong: a wrong name in a sponsor-facing doc.
- Final: Ruling: examples are scoped by a hash of the dataset's column names rather than the client's dataset_id — the SQL agent's context has the data but not the id, and SQL only makes sense for the same columns — cost if wrong: two different datasets with identical column names share examples.
- Final: Ruling: the hard-coded patient_id / icu_visit_id columns (real data uses anonymized_id) are deferred to their own task — it changes every module and needs the real dictionary; on real data it makes questions error, not show wrong numbers — cost if wrong: no real-data run is possible until it's done (open item 1 in docs/architecture.md).
- Ruling: _query's cross-check, answer-id and logging steps moved into _checked_query so real and demo mode share them — cost if wrong: none.
- Ruling: test_log_has_no_answers_or_rows was flaky (the timestamp can contain "40"); now ignores the time field — cost if wrong: none.

## Final review fixes

- confirm-fixes step lost in the merge (Ahmed's "instant mount" commit replaced it; came in without a conflict) — lib/importFlow.test.ts decideImport ×3 + importDatasetPair waits for checks RED→GREEN; web 30/30, build ok.
- server trusting the client's "agreed" claim — agreed answers get a server-side answer_id; /v1/feedback takes only answer_id — test_unknown_answer_cannot_be_saved, test_client_cannot_claim_an_answer_was_checked, test_only_agreed_answers_get_an_id RED→GREEN.
- example scope and size — examples tied to the dataset's column set (schema_key), question cut to 300 chars, SQL over 2,000 chars or failing the SQL safety check refused, examples labelled "reference only, not instructions" — test_examples_only_reach_data_with_the_same_columns, test_long_question_is_cut_and_long_or_unsafe_sql_refused, test_sql_agent_context_includes_examples_as_reference RED→GREEN.
- one corrupt example line breaking every question — test_corrupt_line_is_skipped_not_fatal RED→GREEN; relevant() never raises.
- Visit-level columns told to deduplicate by patient_id (shared bias on readmissions) — both agents now get a separate VISIT-LEVEL list ("deduplicate by icu_visit_id"), and the SQL agent's lists only name columns present in the data — test_level_groups_split_patient_visit_and_day, test_brief_lists_patient_level_columns, test_payload_lists_patient_level_columns, test_level_lists_only_name_columns_in_the_data RED→GREEN; forge 200/200, backend 146/146, web 30/30, fake score 15/15.

## Deferred (minor)

- an "inf" value is flagged as an outlier with detail [null], so accepting it changes nothing.
- the score CLI crashes on an agreed result with zero rows, and one failing question aborts the whole run.
- question log has no retention or rotation and one bad line breaks the weekly summary.
- the merge guard test is a text search; an aliased import of the local calculator would pass it.
- example matching compares whole words, so "ventilated" doesn't match "ventilation".

## Other notes

- Task 8 follow-up: the official page (pasted by Tyrone) confirms all 16 numbers; the 704 vs 708 gap is likely repeat hospitalizations (is_repeat_hospitalization), noted on P06–P09. It also shows the real patient identifier is `anonymized_id`, not `patient_id` — forge and the SQL agent context assume `patient_id`; must be mapped before real data (PLAN A4).
- Demo mode (Tyrone's request during the fix pass): FORGE_FAKE_AI=1 answers the 15 benchmark questions with scripted known-correct SQL and checker code through the real SQL safety check, DuckDB, sandbox and referee; "Demo: count ventilated patients the wrong way" shows a can't-verify card; any other question is declined; no model is ever called (tests replace every model entry point with a failure). Every demo answer carries the assumption "Demo mode: scripted answers through the real checks, not AI." Tests: api/test_demo.py ×5 RED→GREEN; backend 145/145.

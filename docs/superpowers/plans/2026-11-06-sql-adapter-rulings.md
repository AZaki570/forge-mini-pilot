# SQL adapter — judgment calls and deferred items

Recorded while building docs/superpowers/plans/2026-11-06-sql-adapter.md (Tyrone + Claude, 2026-11-06). Each ruling says what was decided, why, and what it costs if wrong.

## Rulings

- Task 1: Ruling: added `.superpowers/` to .gitignore (plan workspace must not be committed) — cost if wrong: one line.
- Task 1: Ruling: one extra test (test_sql_response_declared_fields_default_to_empty) so old replies without the fields still parse — cost if wrong: one test to delete.
- Task 3: Ruling: a percent whose denominator is set on one side and missing on the other counts as a mismatch (retry, then can't verify) — fails safe; the checker prompt (Task 6) asks for it — cost if wrong: some percent questions end as can't verify until both sides always declare it.
- Task 3: Ruling: icu_stays added to COUNT_UNITS so ICU-stay counts must match exactly, like patients and days — cost if wrong: none expected.
- Task 3: Ruling: extra tests beyond the plan: matching denominators pass, ICU stays within limit pass, unknown denominator rejected, scalars stay scalar — cost if wrong: tests to delete.
- Task 4: Ruling: an index is turned into columns only when it has a name (groupby keys), not whenever it isn't a RangeIndex — a filtered frame keeps a plain integer index that must not become an "index" column — cost if wrong: an unnamed MultiIndex result would lose its keys (can't verify via shape mismatch, fails safe).
- Task 4: Ruling: date/time cells become ISO text, other odd cells become str; error text keeps "must be a number or short string" so the old test still guards it — cost if wrong: minor message change.
- Task 4: Ruling: extra test test_date_keys_become_text — cost if wrong: one test.
- Task 5: Ruling: Verdict.answer and Answer.answer widened to Scalar | Table | None — Task 3's Interfaces missed that a passing table must travel in the verdict — cost if wrong: none (additive).
- Task 5: Ruling: a table with no key columns is allowed only when it has exactly one row; duplicate group keys count as "groups"; one side blank and the other filled counts as "values"; the n cell is sanity-checked against the row count (loosest limit) since n's unit isn't declared separately — cost if wrong: an impossible n under the row count slips the sanity check (still must match the other side exactly).
- Task 5: Ruling: 7 of 19 table tests passed before the change by accident (old scalar referee labelled tables "values"/"sanity"); they now pass through compare_tables — noted, not a defect.
- Task 5: Ruling: extra tests beyond the plan: key case/spaces, column names by position, blank group on both sides, rounding in cells, n on one side only, value outside dictionary range, count table over limit — cost if wrong: tests to delete.
- Task 6: Ruling: the counting rules (n, bands, ICU stays, "which group") live in the shared brief, so the pandas writer path gets them too, not only the checker — cost if wrong: none expected.
- Task 7: Ruling: SQL dates become "YYYY-MM-DDT00:00:00" and Decimals become floats, to match what the pandas sandbox emits — cost if wrong: date-keyed tables mismatch (can't verify, fails safe). Known gap: if one side keeps a date as plain text ("2025-07-02") and the other casts it to a date, keys differ → can't verify; consider normalising midnight timestamps in forge/tables._key later.
- Task 7: Ruling: a non-success FinalResult becomes a failed attempt ("SQL agent did not return an answer"), and the table row limit reuses forge.sandbox.MAX_TABLE_ROWS so both sides share one limit — cost if wrong: none expected.
- Task 7: Ruling: extra tests beyond the plan: shape_of, decimals/dates normalised, non-success result — cost if wrong: tests to delete.
- Task 8: Ruling: reuses forge.pipeline._attempt (private) for the checker side instead of copying it, so both paths treat broken agents and unsafe code identically — cost if wrong: a rename in forge breaks this import (caught by tests).
- Task 8: Ruling: if run_sql_agent itself raises, return a not_checked error with only the exception type (never its message) — plan silent — cost if wrong: none expected.
- Task 8: Ruling: extra tests beyond the plan: no clinician reason has a digit, checker told the shape, SQL agent crash — cost if wrong: tests to delete.
- Task 9: Ruling: the checker's model is created lazily on each call through the SQL agent's create_chat_model, so it follows the provider the clinician picked (Azure, llama.cpp…) and creating the checker never touches the network — cost if wrong: one model object per checker call.
- Task 9: Ruling: extra test test_feedback_reaches_the_sql_agent (end of the feedback chain through the route) — cost if wrong: one test.
- Task 10: Ruling: AnalysisResult.crossCheck is optional so the local demo engine and chart tests that build results don't change; the backend mapping always sets it (null when absent) — cost if wrong: none expected.
- Task 10: Ruling: the client also drops chart/table/answer values when cross_check is disagreed, as a second guard in case the backend ever sends them — cost if wrong: none.
- Task 11: Ruling: the benchmark path found real bugs in sql_agent/validator/safety.py — with SQLGlot 30 every query using AND or OR was rejected ("Function not permitted: AND"), and CAST was not allowlisted. Fixed with failing tests first (test_validate_sql_accepts_and_or_conditions, test_validate_sql_accepts_cast; guard test that read_csv inside AND is still blocked) — cost if wrong: none; CAST only converts types.
- Task 11: Ruling: the gold checker declares denominator "patients" for the two percent questions (Q04, Q12), since forge.fakes.gold_agent has no denominators — cost if wrong: test-only.

## Final review fixes

- web fallback showing unchecked numbers — agentUnavailableResult test RED→GREEN; DatasetProvider no longer calls runDeterministicQuery and retries once after re-sending a dataset the backend forgot. Web 22/22, build ok.
- date keys never matching ("2025-07-02" vs "2025-07-02T00:00:00") — test_date_keys_match_with_or_without_midnight_time RED→GREEN.
- crash on uncheckable value types (timedelta) — test_uncheckable_value_type_is_failed_run_not_crash RED→GREEN.
- positional column matching (mirrored-key wrong pass; reordered value columns false can't-verify) — test_reordered_key_columns_are_matched_by_name, test_mirrored_key_mistake_does_not_pass, test_reordered_value_columns_are_matched_by_name RED→GREEN.
- cross-check feedback lost on the SQL agent's own retries — test_feedback_survives_the_agents_own_retry RED→GREEN.
- one-row labelled answers checked without their label, and n counted as a value column — test_one_row_with_a_label_is_a_table_so_the_label_is_checked, test_count_column_is_not_a_value_column RED→GREEN; Task 7's test_shape_of updated to the new rule.
- agent.log tracked in git — untracked (kept on disk) and git-ignored; config change, no test.

## Deferred (minor)

- a percent with no denominator on either side passes (forge's own gold fakes have none).
- a real group labelled "(blank)" collides with a missing group.
- a table whose values are all blank counts as agreed.
- CLINICIAN_REASONS["counts"] says "patients" whatever was counted.
- the checker's raw parse error can reach the SQL agent as feedback (agent text, not patient data).
- /v1/data-team-report has no auth or size cap; question text is free-form.

## Not judged by the reviewer

- DuckDB error text in the SQL agent's own retry message may quote cell values (existing code).

# SQL Agent Adapter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Put the forge checker and referee between Vincent's SQL agent and the clinician, so the web app only shows answers two independent methods agree on.

**Architecture:** The SQL agent declares what it counted. A new `backend/verification/` package turns its `FinalResult` into a forge `Attempt`, runs the pandas checker in the forge sandbox, asks an extended forge referee (now able to compare tables), and retries up to 2 times with value-free feedback. `_query()` in `backend/api/main.py` calls it. The web app shows a "checked" badge or a can't-verify card.

**Tech Stack:** Python 3.13, FastAPI, Pydantic 2, LangGraph, DuckDB, SQLGlot, pandas; Next.js + vitest for the web app. Versions pinned in `requirements.txt`.

**Spec:** `docs/superpowers/specs/2026-11-06-sql-adapter-design.md`. Read it first.

## Global Constraints

- **No real API calls.** Every test uses fakes: a fake LangChain generator (`MagicMock` whose `invoke` returns `{"structured_response": SQLResponse(...)}`, as in `backend/sql_agent/test/test_workflow.py`) and a fake checker LLM (`Callable[[str, str], str]` returning JSON). Never press the app's connection-test button or run real `score.py`.
- Synthetic data only (`data/`). LLMs never receive patient rows. Feedback to agents never contains cell values, answers, or exception text.
- Never overload `metadata.verified`; the cross-check lives in `metadata.cross_check`.
- Row limit for checking: `100` (the SQL agent's `DEFAULT_MAX_ROWS`). Truncated or larger tables are can't verify.
- Tolerance: counts exact; other numbers `math.isclose(a, b, rel_tol=1e-3, abs_tol=min(0.051, 0.05 * max(|a|, |b|)))` (existing `forge.referee._answers_agree`).
- `max_rounds = 3` (1 try + 2 retries).
- Test commands (run from `/Users/ty/forge-app`):
  - forge: `uv run --quiet --no-project --with-requirements requirements.txt python -m pytest tests -q`
  - backend: `cd backend && PYTHONPATH=.. uv run --quiet --no-project --with-requirements ../requirements.txt python -m pytest sql_agent/test api verification/test -q`
  - web: `cd securequery && npm test`
- `backend/verification/` imports `forge.*`; the repo root must be on `sys.path` (it is for `dev:api` and via `PYTHONPATH=..` in tests).

## Review Focus

1. The SQL agent's model forgets `counted_by` (old prompt cached, LLM slip) → can't verify, never a crash or an unchecked pass. Task 7.
2. A group whose key is NULL/blank on one side and missing on the other → groups mismatch. Task 5.
3. The checker returns a pandas `groupby` Series (key in the index, not a column) → converted to a table with the key as a column. Task 4.
4. `n` is `20.0` on one side and `20` on the other → equal (exact integer comparison after conversion), not a mismatch. Task 5.
5. The SQL query returns zero rows → can't verify with reason "no rows", not a pass on an empty table. Task 7.

---

### Task 1: SQL agent declares what it counted

**Files:**
- Modify: `backend/sql_agent/state.py`, `backend/sql_agent/result_builder.py` (`build_success_final_result`), `backend/sql_agent/prompts/sql_agent.md`
- Test: `backend/sql_agent/test/test_counted_by.py`

**Interfaces:**
- Produces in `state.py`: `CountedBy = Literal["patients", "icu_stays", "patient_days", "percent", "value", "text"]`; `Denominator = Literal["patients", "icu_stays", "patient_days"]`; `class CrossCheck(BaseModel)`: `status: Literal["agreed", "disagreed", "not_checked"]`, `reason: str | None = None`, `rounds: int = 0`, `interpretations: list[str] = []`.
- `SQLResponse` and `QueryMetadata` both gain `counted_by: CountedBy | None = None`, `denominator: Denominator | None = None`, `key_columns: list[str] = []`, `n_column: str | None = None`. `QueryMetadata` also gains `cross_check: CrossCheck | None = None`.

- [ ] **Step 1: Write the failing tests**: `test_sql_response_accepts_declared_fields` (all four set, round-trip `model_dump`); `test_sql_response_rejects_unknown_counted_by` (`"furlongs"` → `ValidationError`); `test_success_result_carries_declared_fields` (`build_success_final_result(..., generation={"counted_by": "patients", "key_columns": ["sex"], "n_column": "n", ...})` → `result.metadata.counted_by == "patients"` etc., `cross_check is None`); `test_prompt_requires_counted_by_and_n` (prompt text contains `counted_by`, `denominator`, `key_columns`, `n_column`, `18-29`, `65+`).
- [ ] **Step 2: Run** the backend command with `-k counted`. Expected: FAIL (fields missing).
- [ ] **Step 3: Implement** the models; copy the four fields from `generation` into `QueryMetadata` in `build_success_final_result`; add prompt section "Declare what you counted" stating: `counted_by` is always set; `denominator` for every percent; `key_columns` = output names of grouping columns; for grouped means/medians/percents include a count column named in `n_column`, counting units (in `counted_by`'s unit) with a recorded value; computed bands labelled `low-high` (`18-29`) or `65+`; "which group has the most/least" → return one row, one value (the group's label).
- [ ] **Step 4: Run** backend command. Expected: all PASS (52 existing + 4 new).
- [ ] **Step 5: Commit** `feat(sql_agent): declare what each answer counted`.

### Task 2: Cross-check feedback reaches the SQL agent

**Files:**
- Modify: `backend/sql_agent/agent.py` (`ask_agent`), `backend/sql_agent/state.py` (`SQLAgentState`), `backend/sql_agent/workflow.py` (`make_generate_node`)
- Test: `backend/sql_agent/test/test_cross_check_feedback.py`

**Interfaces:**
- Produces: `ask_agent(workflow, question, task_type="sql_only", dataset=None, data_dictionary=None, feedback: str | None = None) -> SQLAgentOutput`. `SQLAgentState` gains `cross_check_feedback: str | None`.
- On attempt 1 with feedback, the generator's user message is `build_generator_user_message(question=..., task_type=..., retry_body=f"User question:\n{question}\n\nAn independent check rejected your previous answer: {feedback}")`. Later internal attempts keep the existing `_build_regeneration_message`.

- [ ] **Step 1: Write the failing tests** with a recording fake generator: `test_feedback_is_in_first_generator_message` (message contains `"An independent check rejected your previous answer: The two independent checks got different answers."`); `test_no_feedback_keeps_original_message` (no "independent check" text).
- [ ] **Step 2: Run** with `-k feedback`. Expected: FAIL (`ask_agent` has no `feedback`).
- [ ] **Step 3: Implement** the parameter, state key and branch.
- [ ] **Step 4: Run** backend command. Expected: all PASS.
- [ ] **Step 5: Commit** `feat(sql_agent): accept cross-check feedback on retry`.

### Task 3: Forge contracts: ICU stays, denominators, tables, verdict categories

**Files:**
- Modify: `forge/contracts.py`, `forge/brief.py` (`dataset_facts`), `forge/referee.py`
- Test: `tests/test_contracts.py`, `tests/test_referee.py`, `tests/test_brief.py` (add cases)

**Interfaces:**
- `Unit` adds `"icu_stays"` (`"days"` still means patient-days).
- `AgentReply` adds `denominator: Literal["patients", "icu_stays", "days"] | None = None`, `key_columns: list[str] = []`, `n_column: str | None = None`.
- New `class Table(BaseModel)`: `columns: list[str]`, `rows: list[dict[str, Scalar | None]]`. `RunResult.answer: Scalar | Table | None`.
- `Verdict` adds `category: Literal["ok", "failed_run", "ambiguous", "unit", "denominator", "shape", "groups", "counts", "values", "columns", "sanity"] = "ok"`. Every existing retry path sets its category (`failed_run`, `unit`, `values`, `columns`, `sanity`; `unclear` → `ambiguous`).
- `dataset_facts` adds `n_stays: int` (distinct `icu_visit_id`).
- Referee: after the unit check, for unit `percent` a differing `denominator` → `retry`, category `denominator`, feedback without values. Sanity: `icu_stays` must be a whole number in `[0, n_stays]`.

- [ ] **Step 1: Write the failing tests**: `test_reply_accepts_icu_stays_and_denominator`; `test_run_result_accepts_table`; `test_dataset_facts_counts_stays` (`n_stays == 100`); `test_percent_denominator_mismatch_is_retry` (`% of patients` vs `% of days`, same 9.0 → `retry`, `category == "denominator"`, `"9.0" not in feedback`); `test_icu_stays_over_limit_fails_sanity` (101); `test_existing_verdicts_have_categories` (unit mismatch → `"unit"`, value mismatch → `"values"`).
- [ ] **Step 2: Run** forge command. Expected: new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** forge command. Expected: all PASS (135 + new).
- [ ] **Step 5: Commit** `feat(forge): icu stays, denominators, table answers, verdict categories`.

### Task 4: Sandbox returns tables

**Files:**
- Modify: `forge/sandbox.py` (`RUNNER` `convert`)
- Test: `tests/test_sandbox.py` (add cases)

**Interfaces:**
- Consumes: `Table` (Task 3). Produces: `MAX_TABLE_ROWS = 100`; a DataFrame or Series `answer` becomes `{"columns": [...], "rows": [...]}` (validated into `Table` by `RunResult`).
- Conversion: Series → `to_frame()`; any index that isn't a default `RangeIndex` → `reset_index()` so keys become columns; NaN/NaT cells → `None`; numpy scalars → Python; column names → `str`. More than 100 rows → `ok=False`, error `"answer table has more than 100 rows, too large to check"`. Empty frame → `ok=False`, error `"answer table has no rows"`.

- [ ] **Step 1: Write the failing tests**: `test_dataframe_answer_becomes_table` (`df.groupby('sex', as_index=False).agg(n=('patient_id','nunique'))` → columns `["sex", "n"]`, 2 rows, `n` values are `int`); `test_groupby_series_key_becomes_column` (`df.groupby('sex').patient_id.nunique()` → columns `["sex", "patient_id"]`); `test_blank_cells_become_none`; `test_table_over_100_rows_is_failure` (`df.head(101)[['patient_id']]`); `test_empty_table_is_failure`. Update `test_non_scalar_answer_is_failure` to use a non-table object (`answer = {1, 2}`).
- [ ] **Step 2: Run** forge command with `-k table`. Expected: FAIL.
- [ ] **Step 3: Implement** in `convert`.
- [ ] **Step 4: Run** forge command. Expected: all PASS.
- [ ] **Step 5: Commit** `feat(forge): sandbox returns small tables`.

### Task 5: Referee compares tables

**Files:**
- Create: `forge/tables.py`
- Modify: `forge/referee.py` (dispatch to tables)
- Test: `tests/test_tables.py`

**Interfaces:**
- Produces: `compare_tables(writer: Attempt, checker: Attempt, facts: dict) -> Verdict | None` (`None` = tables agree; otherwise a `retry` Verdict). `referee` calls it after the unit/denominator checks: one side `Table` and the other not → `retry`, category `shape`; both `Table` → `compare_tables`; then the columns rule and `pass` as today (the `pass` answer is the writer's `Table`).
- Matching: key columns by position in each side's `reply.key_columns` (lengths must be equal, else `shape`); key values normalised `str(v).strip().lower()`, `None` → `"(blank)"`; value columns = each side's columns minus keys minus `n_column`, matched by position (counts must be equal, else `shape`).
- Rules in order: same key set (else `groups`); `n` equal as integers per group when both declare `n_column` (else `counts`; one side declaring `n_column` and the other not → `shape`); every value agrees (`_answers_agree` with the reply's unit; else `values`); sanity per cell (percent 0–100; `value` cells inside the dictionary range when exactly one ranged non-ID column is used; `n` ≤ the unit's limit) → `sanity`.
- Feedback text names the category only (e.g. "The two independent checks found different groups."), never keys or values.

- [ ] **Step 1: Write the failing tests** (build `Attempt`s directly): `test_identical_tables_agree`; `test_row_order_does_not_matter`; `test_missing_group_is_groups`; `test_blank_group_on_one_side_is_groups` (Review Focus 2); `test_same_mean_different_n_is_counts` (Sepsis 3.1 n=20 vs 3.1 n=34); `test_float_and_int_n_are_equal` (20.0 vs 20, Review Focus 4); `test_value_mismatch_is_values`; `test_scalar_vs_table_is_shape`; `test_percent_cell_over_100_is_sanity`; `test_feedback_has_no_keys_or_values` (feedback contains neither `"sepsis"` nor `"3.1"`).
- [ ] **Step 2: Run** forge command with `-k tables`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** `forge/tables.py` and the dispatch.
- [ ] **Step 4: Run** forge command. Expected: all PASS.
- [ ] **Step 5: Commit** `feat(forge): referee compares tables row by row`.

### Task 6: Checker prompt and counting rules

**Files:**
- Modify: `forge/agents.py` (`REPLY_FORMAT`), `forge/brief.py` (`COUNTING_RULES`)
- Test: `tests/test_agents.py`, `tests/test_brief.py` (add cases)

**Interfaces:**
- Produces: `shaped(agent: Agent, shape: Literal["scalar", "table"]) -> Agent` in `forge/agents.py`; it appends to the question `"\n\nAnswer shape: a single value."` or `"\n\nAnswer shape: a table, one row per group, with key_columns and n_column declared."`.
- `REPLY_FORMAT` documents `denominator`, `key_columns`, `n_column`, unit `icu_stays`, and that `answer` may be a small DataFrame. `COUNTING_RULES` adds: the `n` rule (units with a recorded value, in the answer's unit), band labels `low-high` / `65+`, "which group has the most/least" → the group label as a single value, and "ICU stays: count distinct icu_visit_id".

- [ ] **Step 1: Write the failing tests**: `test_reply_format_mentions_new_fields`; `test_counting_rules_define_n_and_bands` (contains `"recorded value"`, `"18-29"`, `"65+"`, `"icu_visit_id"`); `test_shaped_appends_shape_line` (recording fake agent sees the table line); `test_parse_reply_reads_key_columns`.
- [ ] **Step 2: Run** forge command with `-k "reply_format or counting or shaped or key_columns"`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** forge command. Expected: all PASS.
- [ ] **Step 5: Commit** `feat(forge): checker knows tables, n and units`.

### Task 7: SQL result to forge attempt

**Files:**
- Create: `backend/verification/__init__.py`, `backend/verification/sql_side.py`
- Test: `backend/verification/test/__init__.py`, `backend/verification/test/conftest.py` (same path setup as `sql_agent/test/conftest.py`), `backend/verification/test/test_sql_side.py`

**Interfaces:**
- Consumes: `FinalResult`, `QueryMetadata` (Task 1); `Attempt`, `AgentReply`, `RunResult`, `Table` (Task 3).
- Produces: `sql_columns(sql: str, known: Iterable[str]) -> list[str]` (SQLGlot `exp.Column` names that are dataset columns, sorted); `shape_of(final: FinalResult) -> Literal["scalar", "table"]` (`"scalar"` when `data` has 1 row and exactly 1 column outside `key_columns`); `final_to_attempt(final: FinalResult, known_columns: Iterable[str]) -> Attempt` (agent `"writer"`; unit from `counted_by` and `denominator`, each with `patient_days` → `days`; scalar or `Table` answer; `columns_in_code` from `sql_columns`).
- Failure cases return `run.ok=False` with these exact errors: no `counted_by` → `"SQL agent did not say what it counted"`; `data.truncated` → `"answer table has more than 100 rows, too large to check"`; zero rows → `"answer table has no rows"`.

- [ ] **Step 1: Write the failing tests**: `test_single_value_becomes_scalar_attempt` (40 patients); `test_grouped_result_becomes_table_attempt`; `test_patient_days_maps_to_days`; `test_missing_counted_by_is_failed_run` (Review Focus 1); `test_truncated_is_failed_run`; `test_zero_rows_is_failed_run` (Review Focus 5); `test_sql_columns_ignores_aliases_and_tables`.
- [ ] **Step 2: Run** backend command with `verification/test`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** backend command. Expected: all PASS.
- [ ] **Step 5: Commit** `feat(verification): turn SQL agent results into forge attempts`.

### Task 8: The cross-check loop

**Files:**
- Create: `backend/verification/cross_check.py`
- Test: `backend/verification/test/test_cross_check.py`

**Interfaces:**
- Consumes: Tasks 1–7; `forge.sandbox.Sandbox`, `forge.sandbox.columns_in_code`, `forge.referee.referee`, `forge.brief.build_brief`, `forge.brief.dataset_facts`, `forge.prep.parse_dictionary`, `forge.agents.shaped`.
- Produces: `cross_check(question: str, *, frame: pd.DataFrame, dictionary: pd.DataFrame, run_sql_agent: Callable[[str | None], FinalResult], checker: Agent, max_rounds: int = 3) -> FinalResult`. `run_sql_agent(feedback)` runs the SQL agent once.
- Behavior per round: run SQL agent; its `clarification_required` or `error` → return it with `cross_check=CrossCheck(status="not_checked")`. Run `shaped(checker, shape_of(final))` on the forge brief; exceptions → failed attempt (as `forge.pipeline._attempt`). Sandbox-run the checker's code. Referee. `pass` → SQL agent's result with `cross_check=CrossCheck(status="agreed", rounds=n)`. `unclear` → `build_clarification_final_result` with the interpretations joined as the clarification question, `cross_check=CrossCheck(status="not_checked", interpretations=...)`. `retry` → next round with `verdict.feedback` passed to both agents.
- Spend logging: after each question, `logger.info("CROSS CHECK | status=%s rounds=%s", status, rounds)` using `sql_agent.config.logger`, so calls per question are visible (the question text and results are not logged here).
- After `max_rounds`: `build_error_final_result(question=..., error=CANNOT_VERIFY, sql=<last SQL>)` with `metadata.cross_check=CrossCheck(status="disagreed", reason=CLINICIAN_REASONS[last category], rounds=max_rounds)`. `answer`, `data`, `presentation` stay `None`.
- Exact copy: `CANNOT_VERIFY = "I couldn't verify this answer."`; `CLINICIAN_REASONS = {"unit": "Two independent checks counted different things (for example patients vs. ICU days).", "denominator": "Two independent checks used different denominators for the percentage.", "shape": "Two independent checks gave different kinds of answer.", "groups": "Two independent checks found different groups.", "counts": "Two independent checks counted different numbers of patients in a group.", "values": "Two independent checks got different results.", "columns": "Two independent checks used different data.", "sanity": "The result is outside what is possible for this data.", "failed_run": "One of the checks could not run."}`. No reason contains a number.

- [ ] **Step 1: Write the failing tests** with a fake `run_sql_agent` (returns prepared `FinalResult`s) and fake checker (`scripted_agent` from `forge.fakes`): `test_agreement_returns_sql_result_marked_agreed`; `test_disagreement_three_rounds_then_cannot_verify` (`answer is None`, `data is None`, `cross_check.status == "disagreed"`, `rounds == 3`, `metadata.sql` kept, no digit in `reason`); `test_feedback_reaches_both_agents_without_values`; `test_recovers_on_second_round`; `test_sql_clarification_passes_through`; `test_sql_error_passes_through`; `test_checker_ambiguity_becomes_clarification`; `test_checker_exception_is_failed_round`; `test_table_agreement_end_to_end` (real DuckDB via `build_sql_workflow(fake_generator)` returning a grouped SQL with `n`, checker returning the pandas equivalent).
- [ ] **Step 2: Run** backend command. Expected: FAIL (module missing).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** backend command. Expected: all PASS.
- [ ] **Step 5: Commit** `feat(verification): cross-check loop with retries and can't-verify`.

### Task 9: Wire into the API, plus "send to data team"

**Files:**
- Create: `backend/verification/checker_llm.py`
- Modify: `backend/api/main.py` (`_query`, new route), `.gitignore` (add `backend/data_team_reports.jsonl`)
- Test: `backend/api/test_cross_check_route.py`

**Interfaces:**
- Produces: `checker_llm(model_provider: str) -> Callable[[str, str], str]` using `sql_agent.agent.create_chat_model(model_provider).invoke([("system", s), ("user", u)]).content`. `_query` builds `run_sql_agent = lambda feedback: ask_agent(create_sql_workflow(model_provider=...), question, task_type=..., dataset=..., data_dictionary=..., feedback=feedback).result` and returns `QueryResponse(result=cross_check(..., checker=make_checker(checker_llm(model_provider))))`.
- New route `POST /v1/data-team-report` with body `DataTeamReport(question: str (max 4000), reason: str | None (max 500), sql: str | None (max 20000))` → appends one JSON line `{time, question, reason, sql}` to `backend/data_team_reports.jsonl`, returns `{"saved": true}`. No result rows are accepted.

- [ ] **Step 1: Write the failing tests** (monkeypatch `classify_task`, `ask_agent`, `checker_llm` with fakes; the model-not-configured test stays as is): `test_query_returns_cross_checked_result`; `test_query_disagreement_returns_cannot_verify`; `test_data_team_report_appends_line` (tmp path via monkeypatched constant); `test_data_team_report_rejects_rows_field` (extra field `rows` → 422; use `model_config = ConfigDict(extra="forbid")`).
- [ ] **Step 2: Run** backend command. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** backend command. Expected: all PASS.
- [ ] **Step 5: Commit** `feat(api): answers go through the cross-check; data team reports`.

### Task 10: Web app shows the result

**Files:**
- Modify: `securequery/lib/agentClient.ts`, `securequery/components/views/AnalysisWorkspaceView.tsx`
- Create: `securequery/app/api/agent/data-team-report/route.ts` (proxy, same pattern as `app/api/agent/query/route.ts`)
- Test: `securequery/lib/agentClient.test.ts` (add cases)

**Interfaces:**
- Consumes: `metadata.cross_check` (Task 1), route (Task 9).
- Produces: the client's view model gains `crossCheck: { status: "agreed" | "disagreed" | "not_checked"; reason: string | null; rounds: number } | null`, and `sendDataTeamReport(input: { question: string; reason: string | null; sql: string | null }): Promise<boolean>`.
- UI: badge text `Checked by two independent methods` only for `agreed`. For `disagreed`, a card titled `I couldn't verify this answer`, the reason, buttons `Rephrase` (focuses the question box with the question filled in) and `Send to data team`, and a collapsed `Show SQL` section. No number, table or chart. The existing "SQL verified and executed" text stays tied to `metadata.verified`.

- [ ] **Step 1: Write the failing tests**: `maps cross_check agreed`; `maps cross_check disagreed and drops answer values`; `treats missing cross_check as null`.
- [ ] **Step 2: Run** `cd securequery && npm test`. Expected: FAIL.
- [ ] **Step 3: Implement** mapping, view and proxy route.
- [ ] **Step 4: Run** `npm test` and `npm run build`. Expected: all PASS, build succeeds.
- [ ] **Step 5: Commit** `feat(web): checked badge and can't-verify card`.

### Task 11: Benchmark through the backend path, no API

**Files:**
- Create: `backend/verification/test/gold_sql.py`, `backend/verification/test/test_benchmark_path.py`

**Interfaces:**
- Consumes: `cross_check` (Task 8), `build_sql_workflow`, `forge.fakes.gold_agent`, `benchmark.csv`.
- Produces: `GOLD_SQL: dict[str, SQLResponse]` for Q01–Q12 (SQL plus `counted_by`, `denominator`, `key_columns`, `n_column`), each checked against `gold_answer` by running it in DuckDB before use. `test_all_benchmark_questions_agree` asserts 12/12 `cross_check.status == "agreed"` and each answer within 0.06 of `gold_answer` (string equality for Q05). `test_one_wrong_sql_ends_in_cannot_verify` swaps Q01's SQL for the row-count version (110) and asserts `disagreed`.

- [ ] **Step 1: Write the tests and `GOLD_SQL`.**
- [ ] **Step 2: Run** backend command. Expected: PASS once Tasks 1–8 exist (this task only adds tests; if any question fails, the gap is a real bug: fix it in the owning module with its own failing test first).
- [ ] **Step 3: Run all three suites.** Expected: all PASS.
- [ ] **Step 4: Commit** `test(verification): benchmark passes through the backend cross-check`.

## Not in this plan

Real Azure runs (blocked until the team allows API calls), unifying the two data descriptions, the Python/router path, the verified-answer library, the hardened container sandbox.

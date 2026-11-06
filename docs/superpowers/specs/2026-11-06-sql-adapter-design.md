# SQL agent adapter: cross-check before the doctor sees an answer

Date: 2026-11-06 · Author: Tyrone (with Claude) · Branch: `tyrone/sql-adapter`

## Why

Today the web app shows the SQL agent's answer directly. Nothing independent checks it. The project's core promise is that a wrong number is worse than no number: clinicians (first user: Dr. Chiagozie Pickens, ICU, Northwestern) must only see answers that two independent checks agree on. The adapter puts the existing checker and referee (`forge/`) between the SQL agent (`backend/sql_agent/`) and the doctor.

## Goals

- Every answer the web app shows as checked has been produced twice, by two different routes, and the referee agreed.
- Works for single-number answers, tables, and charts.
- On disagreement, retry up to 2 times, then show "can't verify" with a plain reason and no numbers.
- No patient rows ever reach an LLM, including through retry feedback.

## Non-goals (this version)

- Hardened container sandbox (PLAN D2), Python/router path (B3), verified-answer library (F4).
- Showing partly verified tables.
- Changing how the SQL agent writes SQL beyond the reply fields below.

## Anti-goals (a failure even if it "works")

- A number or table marked checked when the two checks did not agree.
- Showing both disagreeing numbers ("40 or 110"). A doctor will pick one.
- Overloading the existing `metadata.verified` flag, which already means "SQL passed the safety check and ran".
- Feedback to either agent that contains cell values, answers, or exception text.

## What exists

- **SQL agent** (Vincent): LangGraph `generate → verify (SQLGlot) → execute (DuckDB) → finalize`, entry `ask_agent(workflow, question, task_type, dataset, data_dictionary) -> SQLAgentOutput` with a `FinalResult` (`status` success / error / clarification_required; `answer` with `type` metric / table / chart / text; `data` = `QueryData` columns + rows; `presentation`; `metadata.sql`, `metadata.verified`). It has its own retry for invalid SQL (`MAX_GENERATION_ATTEMPTS = 3`) and a `retry_body` path in `build_generator_user_message`.
- **Backend**: `backend/api/main.py` `_query()` calls `classify_task`, then `ask_agent`, and returns the result.
- **Pipeline** (`forge/`): pandas checker (`make_checker`), sandbox, referee, retry loop (`ask`), contracts. Today answers are single values only (`Scalar`).

## Decisions made with Tyrone

1. **Disagreement screen**: "I couldn't verify this answer", a reason in clinical words (e.g. "patients vs. ICU days"), choices if the question can mean two things, buttons Rephrase / Send to data team, SQL folded away for the data team. No numbers.
2. **Tables are checked row by row**: same groups (any order; missing, extra, or differently handled blank groups fail), the same `n` per group exactly, the same values per group within the existing tolerance. One miss means the whole answer is "can't verify". Charts pass if their table passes.
3. **The SQL agent declares what it counted**: a `counted_by` field (patients, icu_stays, patient_days, percent, value, text) and, for percentages, a `denominator` (patients, icu_stays, patient_days). This is a small change to Vincent's reply model and prompt; he should agree to it.
4. **Add "ICU stays" as a unit**. The synthetic data has one stay per patient, but the real CarpeDiem data has readmissions.

## Design

```
question
  → classify_task (unchanged)
  → round 1..3:
       SQL agent (ask_agent, with safe feedback on rounds 2-3)
       checker   (forge make_checker, pandas, same question, safe feedback)
       sandbox runs the checker's code
       referee compares SQL result vs checker result
       agree → return result with cross_check = "agreed"
       ambiguous → return clarification (existing clarification_required path)
       disagree → next round with safe feedback
  → after 3 disagreeing rounds: return "can't verify" result
```

### Where it plugs in (my call)

A new module `backend/verification/` called from `_query()` in `backend/api/main.py`, wrapping `ask_agent`. Vincent's LangGraph graph stays as it is; only his reply fields (decision 3) and an optional `retry_body` argument on `ask_agent` change. Reason: the cross-check is a separate concern from SQL generation, and keeping it outside his graph keeps his tests and code paths intact.

### Shapes

- **Answer can be a table.** Extend the forge contracts so a run's answer is either a scalar or a table: `{"key_columns": [...], "n_column": str | None, "value_columns": [...], "rows": [...]}`. The sandbox accepts a pandas DataFrame or Series as `answer` (max 200 rows) and converts it; larger results fail as "too large to check".
- **SQL side.** The adapter converts `FinalResult.data` (`QueryData`) into the same table shape. Key columns = the GROUP BY columns. The SQL agent must include a per-group count column; its prompt is updated to always return `n` per group for grouped results. A single-row, single-value result is compared as a scalar.
- **Checker side.** The checker prompt asks for the same table shape: one row per group, a count column, the value columns. Key and value columns are matched to the SQL side by meaning, not name (e.g. `avg_lactate` vs `mean_lactate`). My call: match key columns by the dataset column they group on (from `columns_in_code` / SQL `GROUP BY`), and value columns by position after keys and `n` are removed. If they can't be matched, the answer is "can't verify".
- **Units.** Extend the forge `Unit` with `icu_stays`; `days` keeps meaning patient-days and maps to the SQL agent's `patient_days`. Add an optional `denominator` to `AgentReply`. The referee compares `denominator` when the unit is `percent`. Sanity check for `icu_stays`: whole number in `[0, number of distinct icu_visit_id]`, added to `dataset_facts` as `n_stays`.
- **Result.** Add `metadata.cross_check` to `FinalResult`: `{"status": "agreed" | "disagreed" | "not_checked", "reason": str | None, "rounds": int}`. `not_checked` is for errors and clarification passthrough. On "disagreed" the result has `status="error"` style handling in the UI: no `answer`, no `data`, no `presentation`, the clinician-safe reason, and `metadata.sql` kept for the folded "show SQL" view.

### Answer shape (my call)

The adapter tells the checker which shape to return, based on the SQL result's shape only (never its values): a **scalar** when the SQL result is one row and one value column, otherwise a **table**. "Which group has the most …" questions are answered as text by both sides: the SQL agent's prompt says to return the single winning group as one value, and so does the checker's. If the shapes still differ, that is a disagreement (retry, then can't verify).

### What `n` means (my call, clinical definition)

`n` per group = the number of units, in the answer's `counted_by` unit (patients, ICU stays or patient-days), that have a **recorded (non-blank) value** for the measure in that group. Example: "mean lactate by sex" → `n` = patients in that sex group with at least one recorded lactate, if the mean is per patient. This rule goes into both prompts and into the brief's COUNTING RULES. For count questions (`counted_by` patients etc.) the count itself is the value and `n` is omitted.

### Key and `n` columns (my call)

The SQL agent declares them by name in its reply, next to `counted_by`: `key_columns` and `n_column`. The checker declares the same in its reply. The adapter never guesses from aliases. Computed groups (CASE age bands, date buckets) match only if their labels match after trimming and lowercasing; both prompts are told to label bands as `low-high` (e.g. `18-29`, `65+` for open-ended). If labels still differ, can't verify. This is a known limitation of this version.

### Row limit (my call)

One limit: the SQL agent's existing row limit. If its result is `truncated`, or the checker's table exceeds that same limit, can't verify.

### Existing referee checks on the SQL side (my call)

- **Same columns rule kept.** The SQL side's columns come from parsing `metadata.sql` with SQLGlot (column references, ID columns ignored as today).
- **Sanity checks run on scalars and on every table cell**: counts in range for their unit, percents in 0–100, values inside the dictionary range of the column they summarise, no answer built on an all-blank column.

### Referee rules for tables (decision 2)

1. Same set of group keys (string keys compared trimmed and case-insensitive; blank/NULL is its own group and must match).
2. Same `n` per group, exactly.
3. Same values per group, using the existing tolerance (`rel_tol=1e-3`, absolute tolerance `min(0.051, 5% of the value)`; counts exact).
4. Unit and denominator must agree, as for scalars.
5. Any failure → retry with safe feedback; after 3 rounds → can't verify.

### Feedback (safety)

Retry feedback to both agents uses the existing `Verdict.feedback` style: what kind of disagreement (unit, denominator, groups, counts, values), never the values, the other agent's answer, rows, or exception text. The SQL agent receives it through `retry_body`.

### Passthroughs

- SQL agent `clarification_required` → return as is (`cross_check = not_checked`); the checker isn't run.
- Checker says the question is ambiguous → return a clarification with the checker's interpretations.
- SQL agent `error` → return as is.
- `QueryData.truncated = True` → can't verify (the table isn't complete).

### Web app

- Show a "Checked by two independent methods" label only when `cross_check.status == "agreed"`.
- Build the disagreement screen from decision 1 when `cross_check.status == "disagreed"`.
- Leave the existing "SQL verified and executed" wording tied to `metadata.verified`.
- **"Send to data team" (my call, v1):** saves a record (question, cross-check reason, SQL, time; no result rows) to a file in the backend's own folder, which stays inside the deployment (inside Azure for real data). No email or outside service. Who reads it and how is for the team to decide.

## Constraints

- Synthetic data only on laptops; real data only in the lab's Azure project with `PROVIDER=azure` GPT models.
- LLMs never read raw rows; the checker gets the forge brief only.
- Only `.env` differs between local and Azure.
- Cost: classification + up to 3 rounds × (SQL agent with its own up-to-3 internal attempts + 1 checker call) = worst case 13 LLM calls per question; a typical agreeing question is 3 calls. My call: keep the SQL agent's internal retries (they fix invalid SQL, a different failure from disagreement) and log calls per question so spend is visible. Watch the $500 Azure budget (PLAN H5).

## Testing (builder decides the details)

- Fake SQL agent + fake checker (no LLM) for: scalar agree, table agree, unit mismatch, denominator mismatch, missing group, `n` mismatch with equal averages, value mismatch, truncated table, clarification passthrough, error passthrough, feedback contains no values.
- The 12 benchmark questions through the backend path with gold fakes: all `agreed`, 0 wrong.
- **No real API calls in this build.** The team isn't allowed to call the Azure API yet, so every test uses local fakes (fake SQL generator, fake checker LLM). A real Azure run on the synthetic benchmark comes later, only once the team says API calls are allowed.

## My calls (Tyrone hasn't decided these)

- The adapter lives outside Vincent's LangGraph, in `backend/verification/`, called from `_query()`.
- Checker stays pandas (a different route from SQL), using the forge brief.
- New `metadata.cross_check` field instead of reusing `verified`.
- Column matching: keys by the dataset column grouped on, values by position.
- One row limit (the SQL agent's); truncated or oversized tables are can't verify.
- The checker is told the expected shape (scalar or table), never the values.
- `n` = units with a recorded value in the group, in the answer's `counted_by` unit.
- Both sides declare `key_columns` and `n_column`; computed bands use `low-high` labels; otherwise can't verify.
- Same-columns rule kept, with SQL columns parsed by SQLGlot; sanity checks on every cell.
- "Send to data team" writes a local record inside the deployment, nothing external.
- SQL agent keeps its internal retries; worst case 13 LLM calls per question.
- The SQL agent and checker keep their own data descriptions for now; unifying them is a later task.

## Left to the builder

File layout inside `backend/verification/`, exact prompt wording, the table conversion code, test structure, and how the web app's components are split.

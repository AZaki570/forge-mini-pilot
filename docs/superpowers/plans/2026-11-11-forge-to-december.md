# Forge to December Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the gap between what the team has told the sponsors and what exists, and get a checked, deployable prototype in front of clinicians before the early-December deadline.

**Architecture:** Builds on branch `tyrone/sql-adapter` (SQL agent → independent pandas checker → plain-code referee). Each task adds one capability behind the existing interfaces: data checks in `forge/prep.py`, context in `forge/brief.py` and `backend/sql_agent/prefetched_context.py`, logging and feedback in `backend/api/` and `backend/verification/`, screens in `securequery/`. Tasks 1–8 can be built and tested offline with fakes; Tasks 9–12 need people, credentials or the API.

**Tech Stack:** Python 3.13, pandas, Pydantic 2, FastAPI, LangGraph, DuckDB, SQLGlot; Next.js + vitest. Versions pinned in `requirements.txt`.

**Spec:** No single design doc. Sources, in order of authority:
1. Sponsor meeting 6 Nov 2026 (Cathy Gao, Sasha Misharin), transcribed locally from Drive `video1613948475.mp4`. Times below are `[mm:ss]` in that recording.
2. Kickoff 16 Oct 2026 transcript (Drive feedback folder).
3. `CLAUDE.md`, `PLAN.md`, `docs/superpowers/specs/2026-11-06-sql-adapter-design.md`.

## What we said vs what exists (11 Nov 2026)

| Said or asked | Source | Status | Task |
|---|---|---|---|
| Each row is a patient-day; separate day-level and patient-level features, or ages get weighted by long stays | Cathy [03:10]–[04:30] | ⚠️ Both agents now get the grain sentence (adapter branch, not merged). No list of which columns are patient-level, no benchmark question for the weighting trap | 2 |
| "Data cleaning agents and a reviewer agent" flag impossible values, blanks and outliers, and ask before continuing | Team [05:27]–[07:21] | ⚠️ Plain-code checks for sentinels (999), dictionary ranges and categories, with a confirm screen. **No outlier check.** Two copies of the prep code (`forge/prep.py`, `backend/api/prep.py`) | 3 |
| Cross-check before the user sees a result | Cathy [07:26] | ✅ On `tyrone/sql-adapter`, **not merged**; conflicts with Ahmed's UI redesign in 2 files | 1 |
| "Writer and checker cooperate, share methodology and rerun" | Team [09:28] | ❌ Built the opposite on purpose: they stay independent and see only value-free feedback. Correct this at the next meeting | 10 |
| "Rating system / continuous learning / rules library" already in the pipeline | Team [10:55], [16:08] | ❌ Nothing exists | 6 |
| How often will it ask the user? How do you test confidence? | Sasha [10:18] | ❌ No clarify / can't-verify rates are measured | 4 |
| Keep a history of user questions | Sasha [16:57] | ❌ | 5 |
| Give agents Cathy's Scientific Data paper as context, compare on the benchmark | Sasha [12:47], Cathy [13:41] | ❌ | 7 |
| Reproduce the paper's demographics and outcome numbers | Cathy [14:23] | ❌ Benchmark has 12 synthetic questions | 8, 11 |
| More complex graphs need Python, not just SQL | Cathy [14:52] | ❌ (PLAN B3) | 12 |
| Diagram of all parts and who owns what, for next meeting | Cathy [09:03] | ❌ | 10 |
| Share GitHub with Cathy (`Cloverbunny`) | Cathy [14:11] | ❓ not visible to us | 9 |
| Deploy on Azure via Max; clinicians click around | Cathy [17:42] | ❌ | 9 |
| A separate "LLM checker" by Andrew/Angelina in another repository | Team [08:34] | ❓ not on GitHub; two checkers would compete | 10 |
| Slides for review before early December | Cathy [19:15] | ❌ | 12 |

## Global Constraints

- **No real API calls** until the team allows it: every test uses fakes; never press the app's connection test or ask a question in the running app.
- Synthetic data only on laptops. Real CarpeDiem data and anything holding question text stay in the lab's Azure project; GPT-family models only for patient data.
- LLMs never receive patient rows, cell values, or the other agent's answer.
- New log and feedback files are written under `backend/` and git-ignored; they never hold result rows.
- Deadline: final deliverable early December 2026; user testing in November.
- Test commands (from the repo root): forge `uv run --quiet --no-project --with-requirements requirements.txt python -m pytest tests -q`; backend `cd backend && PYTHONPATH=.. uv run --quiet --no-project --with-requirements ../requirements.txt python -m pytest sql_agent/test api verification/test -q`; web `cd securequery && npm test && npm run build`. Unset key variables first (`env -u AZURE_OPENAI_API_KEY -u API_KEY -u OPENAI_API_KEY`).

## Review Focus

1. A "mean age" or "mean BMI" question answered over patient-day rows (weighted by long stays) must not pass as checked. Task 2 (`test_weighted_mean_age_is_not_verified`).
2. A real but extreme clinical value (lactate 25, LOS 400 days) must be flagged for the clinician, never silently set to missing. Task 3 (`test_outlier_is_flagged_not_fixed`).
3. A thumbs-up on a "can't verify" or clarification answer must never enter the example library. Task 6 (`test_only_agreed_answers_can_be_saved`).
4. Question text in the log can hold identifiers a clinician typed; the log must never leave the deployment or be committed. Task 5 (`test_question_log_is_git_ignored`).
5. The checker must not see saved examples (it would lose its independence). Task 6 (`test_checker_context_has_no_examples`).

---

### Task 1: Merge Ahmed's UI redesign with the cross-check

**Files:**
- Modify (resolve conflicts): `securequery/components/views/AnalysisWorkspaceView.tsx`, `securequery/context/DatasetProvider.tsx`
- Test: `securequery/lib/agentClient.test.ts` (existing), new `securequery/lib/agentFailure.test.ts`

**Interfaces:**
- Consumes: `agentUnavailableResult(question)`, `sendDataTeamReport(...)`, `AnalysisResult.crossCheck` (adapter branch).
- Produces: one branch `tyrone/merge-ui-adapter` containing both.

- [ ] **Step 1:** `git switch -c tyrone/merge-ui-adapter tyrone/sql-adapter && git merge team/zaki/ui`. Expected: conflicts in exactly the two files above.
- [ ] **Step 2: Resolve.** Keep Ahmed's layout and styling. Re-apply three behaviors from the adapter: the `CannotVerifyCard` for `crossCheck.status === "disagreed"`, the "Checked by two independent methods" badge for `"agreed"`, and in `DatasetProvider.ask` the not-mounted retry plus `agentUnavailableResult` (no `runDeterministicQuery` fallback).
- [ ] **Step 3: Write the failing test** `agentFailure.test.ts`: `it("never imports the local calculator into the ask path")`. Read `context/DatasetProvider.tsx` as text and assert it does not contain `runDeterministicQuery(`.
- [ ] **Step 4: Run** the web command. Expected: all tests pass, build succeeds.
- [ ] **Step 5: Run** the backend and forge commands. Expected: pass (unchanged).
- [ ] **Step 6: Commit** `merge: UI redesign with cross-check screens`.

### Task 2: Patient-level vs day-level columns, and the weighting trap

**Files:**
- Modify: `forge/brief.py`, `backend/sql_agent/prefetched_context.py`, `benchmark.csv`, `backend/verification/test/gold_sql.py`, `forge/fakes.py` (`BENCHMARK_UNITS`)
- Test: `tests/test_brief.py`, `backend/sql_agent/test/test_prefetched_context.py`, `backend/verification/test/test_benchmark_path.py`

**Interfaces:**
- Produces: `level_groups(columns: dict[str, ColumnInfo]) -> dict[str, list[str]]` in `forge/brief.py`, keys `"patient"` (dictionary level Patient or Visit) and `"day"` (level Day), each sorted. The brief adds the lines `PATIENT-LEVEL COLUMNS (same on every row of a patient; deduplicate by patient_id before averaging): ...` and `DAY-LEVEL COLUMNS (one value per ICU day): ...`. The SQL agent payload adds `"patient_level_columns": [...]`.
- Benchmark rows Q13–Q15 (`counted_by` in brackets): Q13 "What is the average BMI of the patients?" (value, deduplicated by patient), Q14 "What is the average age of patients who were ever on vasopressors?" (value), Q15 "On average, how many ICU days did each patient have?" (value). Gold answers computed by independent pandas code that the builder writes and checks against a second method before adding.

- [ ] **Step 1: Write the failing tests**: `test_level_groups_split_patient_and_day` (`"age_years"` in patient, `"lowest_gcs"` in day); `test_brief_lists_patient_level_columns`; `test_payload_lists_patient_level_columns`; `test_weighted_mean_age_is_not_verified` (fake SQL `SELECT AVG(age_years) FROM patients` vs gold checker → `cross_check.status == "disagreed"`).
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement** `level_groups` and the two context additions; add Q13–Q15 to `benchmark.csv`, `BENCHMARK_UNITS` and `GOLD_SQL`.
- [ ] **Step 4: Run** all three suites. Expected: PASS, benchmark path 15/15 agreed.
- [ ] **Step 5: Commit** `feat: separate patient-level and day-level columns; weighting-trap benchmark`.

### Task 3: One prep module, plus outlier flags

**Files:**
- Modify: `forge/prep.py`; `backend/api/main.py` (import from `forge.prep`)
- Delete: `backend/api/prep.py` (after the import switch passes)
- Test: `tests/test_prep.py`, `backend/api/test_connection.py` (unchanged, must still pass)

**Interfaces:**
- Produces: `find_issues` also returns `Issue(id=f"{name}:outlier", action="set_missing", detail={"values": [...]})` for numeric columns **without** a dictionary range, when values lie outside `[Q1 − 3·IQR, Q3 + 3·IQR]` and the column has at least 20 non-blank values. Question text: `'We found {n} values in "{name}" far from the rest (for example {example}). Please check them. Treat them as missing?'`. The clinician decides; nothing changes unless accepted (`apply_fixes` unchanged).

- [ ] **Step 1: Write the failing tests**: `test_outlier_is_flagged_not_fixed` (inject lactate 250 into a copy; id `highest_lactate_mmol_l:outlier` present; `apply_fixes(..., set())` leaves 250); `test_ranged_column_uses_range_not_outliers` (age 94 is not flagged); `test_small_column_has_no_outlier_flag` (<20 values); `test_backend_uses_forge_prep` (`api.main.find_issues is forge.prep.find_issues`).
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement** the outlier rule; switch `backend/api/main.py` to `from forge.prep import ...`; delete `backend/api/prep.py`.
- [ ] **Step 4: Run** all three suites. Expected: PASS; clean synthetic data still has `find_issues == []` (`test_clean_data_has_no_issues`); if it doesn't, the threshold is wrong, not the test.
- [ ] **Step 5: Commit** `feat(prep): flag outliers for the clinician; one prep module`.

### Task 4: Measure how often it asks, can't verify, or is wrong

**Files:**
- Create: `backend/verification/score_backend.py`
- Test: `backend/verification/test/test_score_backend.py`

**Interfaces:**
- Produces: `score(rows: list[dict], run_question: Callable[[dict], FinalResult]) -> ScoreReport`, where `ScoreReport` is a Pydantic model with `total, correct, wrong, cannot_verify, clarify, errors: int`, `mean_rounds: float` and `per_question: list[dict]`; CLI `python -m verification.score_backend --fake` prints `Score: X/N correct, Y wrong, Z can't verify, C clarify, mean rounds R`.
- "wrong" = `cross_check.status == "agreed"` with an answer outside 0.06 of gold. This is the number that must stay 0.

- [ ] **Step 1: Write the failing tests**: `test_counts_each_outcome` (scripted results: agreed-correct, agreed-wrong, disagreed, clarification → 1/1/1/1); `test_fake_run_is_perfect` (`--fake` over `benchmark.csv` → all correct, 0 wrong).
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement**, reusing `run_question` from `test_benchmark_path.py`, moved to `backend/verification/benchmark_runner.py`.
- [ ] **Step 4: Run** the backend command. Expected: PASS.
- [ ] **Step 5: Commit** `feat(verification): benchmark score with clarify and can't-verify rates`.

### Task 5: Question history and weekly summary

**Files:**
- Create: `backend/verification/question_log.py`, `backend/verification/weekly_summary.py`
- Modify: `backend/api/main.py` (`_query`), `.gitignore`
- Test: `backend/verification/test/test_question_log.py`

**Interfaces:**
- Produces: `log_question(path: Path, *, dataset_id: str, question: str, result: FinalResult) -> None` appends `{time, dataset_id, question, status, cross_check, rounds, task_type}`, never answers or rows. `QUESTION_LOG = backend/question_log.jsonl`. `summarize(path: Path, since: datetime) -> dict` returns `{"questions": int, "by_outcome": {...}, "most_asked": [(question, count)] (top 10, case-insensitive)}`; CLI prints it.

- [ ] **Step 1: Write the failing tests**: `test_log_has_no_answers_or_rows`; `test_query_logs_every_question` (route test with fakes, as in `api/test_cross_check_route.py`); `test_summary_counts_outcomes_and_repeats`; `test_question_log_is_git_ignored` (`git check-ignore backend/question_log.jsonl` exits 0).
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement**; call `log_question` in `_query` after `cross_check`, wrapped in try/except so logging never breaks an answer.
- [ ] **Step 4: Run** the backend command. Expected: PASS.
- [ ] **Step 5: Commit** `feat(api): question history and weekly summary`.

### Task 6: Verified-example library (what "learning" means here)

**Files:**
- Create: `backend/verification/examples.py`
- Modify: `backend/api/main.py` (new route), `backend/sql_agent/prefetched_context.py`, `securequery/lib/agentClient.ts`, `securequery/components/views/AnalysisWorkspaceView.tsx`, `securequery/app/api/agent/feedback/route.ts` (new proxy), `.gitignore`
- Test: `backend/verification/test/test_examples.py`, `securequery/lib/agentClient.test.ts`

**Interfaces:**
- Produces: `POST /v1/feedback` with body `Feedback(question: str, sql: str, cross_check_status: Literal["agreed","disagreed","not_checked"], rating: Literal["up","down"], note: str | None)`, `extra="forbid"`. "up" on `agreed` → `examples.save(path, question, sql)`; "up" on anything else → 422; "down" → appended to `data_team_reports.jsonl`. `examples.relevant(path, question, k=3) -> list[dict]` ranks by shared tokens (reuse `prefetched_context._tokens`). The SQL agent's context adds `"verified_examples": [{question, sql}]`. **The checker never receives examples.**
- UI: thumbs up / down on agreed answers only; `sendFeedback(...)` in `agentClient.ts`.

- [ ] **Step 1: Write the failing tests**: `test_only_agreed_answers_can_be_saved`; `test_down_vote_goes_to_data_team`; `test_relevant_examples_ranked_by_overlap`; `test_sql_agent_context_includes_examples`; `test_checker_context_has_no_examples` (the forge brief text has no `verified_examples`); web `maps feedback buttons only for agreed results`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** all three suites. Expected: PASS.
- [ ] **Step 5: Commit** `feat: verified-example library from clinician thumbs-up`.

### Task 7: Optional dataset notes (the paper) as context

**Files:**
- Modify: `forge/brief.py`, `backend/sql_agent/prefetched_context.py`, `.env.example`
- Test: `tests/test_brief.py`, `backend/sql_agent/test/test_prefetched_context.py`

**Interfaces:**
- Produces: env var `DATASET_NOTES_PATH` (a plain-text summary of the paper written by a person, never patient rows). When set, both agents get a `DATASET NOTES` block, capped at 4,000 characters. When unset, the output is unchanged.

- [ ] **Step 1: Write the failing tests**: `test_notes_added_when_configured`; `test_notes_capped_at_4000_chars`; `test_no_notes_when_unset`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** forge and backend. Expected: PASS.
- [ ] **Step 5: Commit** `feat: optional dataset notes for both agents`. (The with/without comparison runs in Task 11.)

### Task 8: Paper-numbers benchmark file (structure only)

**Files:**
- Create: `benchmark_paper.csv` (columns `id, question, published_value, unit, source_table, tolerance`), `backend/verification/test/test_benchmark_paper_format.py`

- [ ] **Step 1:** A person copies 15–25 demographic and outcome numbers from the CarpeDiem Scientific Data paper (link from the 6 Nov meeting chat), with table references. No patient data is involved; the numbers are published.
- [ ] **Step 2: Write the test** `test_paper_benchmark_is_well_formed` (unique ids, a unit from the `counted_by` list, numeric values, a tolerance > 0).
- [ ] **Step 3: Run.** Expected: PASS.
- [ ] **Step 4: Commit** `test: published-numbers benchmark (runs on real data in Azure)`.

### Task 9: People and access (not code)

- [ ] Ask Ahmed (repo owner) to add `Cloverbunny` to `AZaki570/forge-mini-pilot`.
- [ ] Agree merge order with Vincent: `tyrone/backend-setup-fixes` → `sql_agent`, then Task 1's branch, then PR #1 to `main`.
- [ ] Get written approval to start API calls; then update the `no-api-calls-yet` rule.
- [ ] With Max: deploy backend + web app in the Azure project (PLAN H3), real data path via `DATA_PATH`.

### Task 10: Diagram, ownership, and one checker

**Files:**
- Create: `docs/architecture.md` (Mermaid diagram plus an ownership table)

- [ ] **Step 1:** Draw the flow: upload → prep and confirm → brief → SQL agent ∥ checker → sandbox and DuckDB → referee → agreed / clarify / can't verify → log and feedback. One row per part: owner, branch, status.
- [ ] **Step 2:** Write one paragraph correcting the 6 Nov claims: agents are independent by design (they don't share methodology); "learning" means the verified-example library (Task 6), not self-written rules.
- [ ] **Step 3:** Get the link to Andrew/Angelina's LLM checker repository, compare it with `backend/verification/`, and record the decision (merge into one or drop one) in `docs/architecture.md`.
- [ ] **Step 4: Commit** `docs: architecture diagram and ownership` and share before the next sponsor meeting.

### Task 11: First real-data runs (after Task 9 approvals)

- [ ] In Azure only: run `score_backend` on the synthetic benchmark with `PROVIDER=azure`, then on `benchmark_paper.csv` against real data, with and without `DATASET_NOTES_PATH`. Record correct / wrong / can't verify / clarify / mean rounds and cost per question. Expected: wrong = 0; if not, add each wrong question to the benchmark and fix before user testing.

### Task 12: Stretch and wrap-up

- [ ] Python path for complex graphs (PLAN B3), only after Task 11 shows the SQL path is reliable.
- [ ] User test sessions with clinicians (PLAN I3), then the top 5 fixes.
- [ ] Slides and handoff document; send slides to Cathy and Sasha for review before early December.

## Not in this plan

The hardened container sandbox (PLAN D2), budget alerts (PLAN H5), and the deferred minor items in `docs/superpowers/plans/2026-11-06-sql-adapter-rulings.md`.

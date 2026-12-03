# SecureQuery handover

For the next coding agent. Read this, then `backend/STRUCTURE.md` and `docs/architecture.md`.

## 1. What the project is

SecureQuery answers clinical (ICU) data questions in plain language. Two parties answer **independently** and must agree:

- **Writer** (`sql_agent/`, `question/query_spec.py`): turns the question into a structured form (Spec) compiled to SQL, or, when the form does not fit, runs the free SQL workflow (generate, validate, repair, execute).
- **Checker** (`llm_checker/`, `verification/llm_checker_side.py`, `question/query_spec_pandas.py`): fills the same form and runs a pandas twin, or runs a free-SQL checker loop.
- **Referee** (`verification/cross_check.py`): compares canonical labels and values, up to 3 rounds, gives value-free feedback, stops on repeat.

Production model: gpt-5.4-nano on Azure. Local Gemma is only for tiny smoke tests (Azure is much stronger: give the agent structure, tools, info, not Gemma tuning).

Flow: API (`api/main.py`) -> `_run_sql_agent` (one call budget per question) -> routing check (non-data question?) -> optional up-front split into parts -> writer vs checker cross-check -> optional relaxation of the minimum-size rule (only after an agreed empty table) -> viz agent -> result.

## 2. Hard rules from the user (do not break)

1. **Never call Azure** yourself. The user tests it. No live end-to-end runs.
2. **No commits** unless asked. Nothing is committed from this work; the tree is dirty on branch `sql_agent`.
3. **Max 2 agents at the same time.**
4. **Generalise across ICU datasets.** Fixes must be wording-driven. Columns are ALWAYS resolved from the data dictionary through `core/dataset_roles.py` (`column_info`, `level_of`, `is_binary`, `is_patient_level`, `is_daily`, `entity_column`, `stay_column`, `day_column`, `day_unit`, `find_role`, `roles_for`, `identifier_columns`). Never infer meaning from column names or data statistics. The form is a template with no hard-coded columns. Clinical vocabulary in wording cues is fine.
5. The synthetic dataset in `data/` is only a fixture: never hard-code its columns. Datasets stay ICU related but their names, units, levels and grain differ.
6. Writer and checker share the "what is answered" objective (answer contract in `core/shared_context.py`) but stay independent in method.
7. Deferred ideas, only if nano accuracy turns out weak: `columns_used` enum, strict schema, further task splitting.

## 2b. Privacy and safety invariants (never weaken)

- Models see only the question, the schema, the dictionary (descriptions, category labels) and the conversation. **Never data rows or cell values.** Prompts built from the form route use the dictionary's labels, not values.
- Feedback between writer and checker is **value-free**: it names the kind of difference ("different groups"), never values, SQL or column names.
- **Do not show an answer when the two methods disagree**; `SECUREQUERY_DEBUG` (default off) only adds detail to the failure card. A general (non-data) answer is labelled "not checked" and has no rating buttons.
- Identifier columns are never returned as plain values (validator rule, `SECUREQUERY_BLOCK_IDENTIFIERS`); aggregates like `COUNT(DISTINCT id)` are fine.
- The Python sandbox only ever sees synthetic data. Secrets live only in the git-ignored `.env`.
- The validator allows one plain `SELECT` (with `WITH`); `UNION/INTERSECT/EXCEPT` are rejected on purpose (a question with a second table of a different grouping is split up front instead).

## 2c. Where quality stands (measured on local Gemma, synthetic data; nothing measured on nano)

- The four hard dev questions (change between two days with bands, ventilated-day bands plus survivors by location, criteria count with coverage, consecutive-day runs with recovery) all agreed and matched a pandas reference. The form route compiles most of them in code (no model-written SQL); Q3 part 1 uses free SQL.
- Held-out baseline (24 unseen questions, run BEFORE the later generalisation fixes): 4 correct, 0 silently wrong, 20 honest failures. Re-measure: `backend/question_bank/run_live.py --server-url ... --out ...` (the user runs it on nano).
- 4 expected failures remain (`backend/generalization/gaps.py`): hourly-index day windows in the form (3 probes, the form refuses clearly) and reading the day unit from the column name instead of the dictionary (1 probe, `core/dataset_roles._day_unit`).
- The thing to watch on any new data: **silently wrong answers** (both methods share a wording hint that fires wrongly). The hint layer logs `HINT | override <field>` for every override; when in doubt it refuses and lets free SQL plus the checker answer.

## 3. What is done

- Layout reorganised into packages (`api core question sql_agent llm_checker verification viz_agent py_sandbox question_bank generalization tools tests`); see `backend/STRUCTURE.md`.
- Dictionary-only column meaning (`core/dataset_roles.py`) with a static contract scan (`python backend/generalization/contract_scan.py` = 0 violations, allowlist `known_violations.py` is empty and must stay empty).
- Azure readiness (`core/azure_runtime.py`): concurrency limiter, 429/5xx/timeout backoff honouring Retry-After, typed errors, one retry with doubled cap after `finish_reason=length`, COST/TOKENS log lines.
- Cross-check loop, referee, feedback, canonical label comparison.
- Split questions (`question/split_question.py`, `_answer_parts` in `api/main.py`): up-front split and failure-triggered split, parts in a parallel pool, `_combine_parts`.
- Minimum-size relaxation (`question/relax.py`): once, only after an agreed empty table; the relaxed rerun runs with `_relaxing=True, _splitting=True`.
- **Token-waste fixes (last pass)**, all with fake-model tests in `backend/tests/test_token_loops.py`:
  1. One shared call budget per question (`core/call_budget.py`). Split questions raise the ceiling to `SECUREQUERY_MAX_MODEL_CALLS_SPLIT` (default 40); each part keeps a floor of `PART_FLOOR=8` so a part cannot starve another (`begin_split`, `part`). Single question limit stays 24.
  2. Cut-off retry no longer re-bills the first request when the doubled-cap request fails (`sql_agent/agent.py` `ReasoningSafeAzureChat._generate`).
  3. Referee feedback reaches every checker attempt (`llm_checker/agent.py` `check_question`).
  4. Failed or cancelled question readings are not cached across questions (`question/understanding.py`; successes cached process-wide, failures only in the question's memo).
  5. Routing check runs once per question, not per part or relaxed rerun (`api/main.py` `_run_sql_agent_inner`, memo key `routed`).
  6. Identical form calls reused within a question: writer plan (`sql_agent/agent.py` `plan`, memo key `writer_form`), checker form (`verification/llm_checker_side.py` `spec_check_result`, memo key `checker_form`).
  7. A permanently failed writer stops the checker from spending and the round does not wait for it (`verification/cross_check.py`, `call_budget.stoppable`).
  8. Viz agent model call limit 3 -> 2 (`viz_agent/agent.py`).
- Tests at last run: backend + tests **2,300 passed, 25 skipped, 4 xfailed**. Frontend (`securequery/`): 256 vitest passed, tsc clean (last checked before the final backend edits; recheck).

## 4. What remains

- Split the big files: `llm_checker/agent.py` (~3.8k lines), `question/query_spec.py` (~3.1k), `api/main.py` (~1.2k). Move code, change no behaviour, keep tests green after each move.
- Measure on nano only: `backend/question_bank/run_live.py` on the held-out set (the user runs it, not you). Use results to decide on the deferred ideas.
- Token accounting: viz calls run outside the question budget (bounded to 2 by middleware, not counted in the COST line). Consider counting them.
- `_query` (non-stream route) has no timeout and can raise before the inner try; the stream route has timeout, cancel and keepalive. Align if needed.
- A part of a split question may still run one relaxation inside the shared budget (intentional, but watch worst-case cost).
- Hourly-index data handling has known gaps (daily is the well-covered case).
- Possible shared-reading risk: successful question readings are cached process-wide per (owner, question, prompt hash); verify they stay dataset independent.
- Optional: guided intro, a ponytail-style audit, structure and dead-code review (the user dropped these for now).
- Frontend untouched in this pass; check `.env.example` and docs stay in sync with new settings.

## 5. How to do things

Run tests (repo root):

```bash
PYTHONPATH=backend:. uv run --with-requirements requirements.txt --with pytest python -m pytest backend tests -q --ignore=backend/py_sandbox
```

Contract scan: `PYTHONPATH=backend:. python backend/generalization/contract_scan.py` must report 0.

- Model-call limits: always go through `core.call_budget` (`spend`, `question_budget`, `memo`, `part`, `stoppable`, `bind` for threads). New model call sites must spend from the budget. Per-question dedupe goes in `call_budget.memo()`.
- New SQL patterns: add recipes in `question/recipes.py`, guards/rewrites in `llm_checker/` or `sql_agent/validator/`, triggered by wording, never by column names. Resolve columns via the roles API.
- Failing question: reproduce with a fake model first (see `backend/tests/test_token_loops.py` helpers `make_final`, `Counter`, `_api_stage_fakes`), fix, add a test.
- No `backend/tests/__init__.py` (clashes with repo-root `tests/`). Package tests live in `<package>/test/`.
- Env knobs are documented in `.env.example` (including `SECUREQUERY_MAX_MODEL_CALLS` and `SECUREQUERY_MAX_MODEL_CALLS_SPLIT`).
- macOS: `sed -i` needs `''`; prefer Python or Edit for file changes.

## 5b. Main settings (all in `.env.example`)

| Setting | Default | Meaning |
|---|---|---|
| `SECUREQUERY_MAX_MODEL_CALLS` / `_SPLIT` | 24 / 40 | model calls per question / per split question (floor 8 per part) |
| `SECUREQUERY_MAX_CONCURRENT_MODEL_CALLS` | 4 | process-wide concurrency cap for model calls |
| `SECUREQUERY_MODEL_MAX_RETRIES`, `_RETRY_SECONDS`, `_TIMEOUT_SECONDS` | 3, 30, 180 | Azure backoff and timeout |
| `AZURE_REASONING_EFFORT`, `AZURE_MAX_COMPLETION_TOKENS` | low, 8192 | reasoning effort and reply cap (cap counts hidden reasoning tokens) |
| `SECUREQUERY_SPEC`, `_CHECKER_SPEC`, `_SPEC_DAY`, `_SPEC_TRIM` | on, on, off, on | form route for writer / checker, day-grain shapes, per-question schema trimming |
| `SECUREQUERY_CHECKER_REVIEW` | auto | checker self-review policy |
| `SECUREQUERY_SPLIT_FIRST`, `_SPLIT_PARALLEL` | on, on | split multi-part questions up front, run parts in parallel |
| `SECUREQUERY_GENERATOR_CALL_LIMIT` | 1 | writer agent-loop calls before the direct capped call |
| `SECUREQUERY_QUESTION_TIMEOUT_SECONDS` | 1200 | stream route time limit |
| `SECUREQUERY_QUESTION_LOG` | backend/question_log.jsonl | history path (point scratch servers elsewhere) |

## 5c. Repo state

- Branch `sql_agent`, large uncommitted tree (about 130 changed or new files). Nothing was committed on the user's behalf.
- `securequery/lib/datasetUtils.ts` shows as deleted in git and was not deleted by this work: check that nothing needs it (`cd securequery && npx tsc --noEmit && npx vitest run`).
- The frontend gained dictionary notes in the import confirmation (`DictionaryNotes.tsx`). The guided intro was started and dropped; do not assume it exists.
- Memory notes for future sessions live in the user's Claude memory (generalise across datasets; max 2 agents; deferred ideas).

## 5d. Verified answer store

- **What:** `backend/core/answer_store.py`, git-ignored SQLite `backend/answer_store.sqlite`. An answer both methods agreed on (status success, `cross_check.status == "agreed"`) is kept after the viz stage, so a repeat costs no model call, cross-check or chart call. Hooked in `api/main.py` `_stored_answer` / `_remember_answer`, used by `_query` and the stream route (one progress line "Reusing a verified answer").
- **Key:** `(dataset fingerprint, normalized question, pipeline key)`. Fingerprint = hash of column names/dtypes, the data and the dictionary (computed at mount). Normalized = lower case, single spaces, no trailing `?.!`. Pipeline key = `PIPELINE_VERSION` + model provider + hash of answer-affecting settings (`SECUREQUERY_SPEC`, `_CHECKER_SPEC`, `_SPEC_DAY`, `_CHECKER`, `_CHECKER_REVIEW`). Exact match only.
- **Reused:** when not `fresh: true`, no conversation history, no scope, entry younger than `SECUREQUERY_ANSWER_STORE_MAX_DAYS` (30, 0 = no limit), store not `off`. Result carries `metadata.reused = {at, calls_saved, tokens_saved}`. Cap `SECUREQUERY_ANSWER_STORE_MAX_ENTRIES` (500, least recently used dropped). A new fingerprint for a dataset drops its older entries. A "down" rating (`/v1/feedback`) deletes the entry.
- **Never stored:** disagreements, errors, general (not checked) answers, follow-ups, scoped questions, split parts (only the combined top-level result).
- **Clear:** delete the sqlite file, or bump `PIPELINE_VERSION` in `answer_store.py`. **Bump `PIPELINE_VERSION` whenever a change can alter answers** (new rewrite, guard, form rule, prompt), or old answers keep being served.
- Store failures are logged once and the question is answered as if there were no store.

## 6. Leave untouched

- User data and runtime files: `.env`, `question_log.jsonl`, `data_team_reports.jsonl`, `sql_agent/agent.log`, `verified_examples.jsonl`, anything in `data/`.
- Repo-root scripts and CSVs (`pilot.py`, `score.py`, `build_benchmark.py`, `benchmark*.csv`, `results.csv`) and `forge-mini-pilot-tyrone-merge-ui-adapter/`.
- Test goldens and held-out question truths in `question_bank/`.
- `known_violations.py` (stays empty); the contract scan.
- Anything that calls Azure from your session. Committing or pushing.
- The four dropped analysis forks (guided intro, token measurement, structure review, ponytail audit): do not resume them unless the user asks.

# Backend structure

Run everything from the repo root with `PYTHONPATH=backend` Top-level packages under `backend/` import by name
(`from core import call_budget`, `from question import query_spec`, `from sql_agent.workflow import ...`).

## Layout

| Folder | What lives there |
|---|---|
| `api/` | FastAPI app (`api.main:app`): dataset mount, query and stream routes, sandbox, charts, feedback |
| `core/` | Shared infrastructure and what the dictionary says about columns: `azure_runtime` (rate limits, retries, typed model errors), `call_budget` (per-question model-call budget, cost line, log tag), `shared_context` (prompt text, answer shape and contract), `dataset_roles` (the only way to ask what a column means), `dictionary_import`, `patient_summary` |
| `question/` | Turning a question into an answer plan: `query_spec` (the structured form, hints, compiler), `query_spec_pandas` (independent pandas twin), `split_question`, `relax` (minimum-size rule), `general_answer` (non-data questions), `understanding` (question reading), `recipes` (SQL patterns injected by wording) |
| `sql_agent/` | The writer: workflow, prompts, validator and repairs, DuckDB execution, result building |
| `forge/` | The pandas writer and checker pipeline and what the cross-check shares with it: `referee` and `tables` (comparing two answers), `sandbox` and `sql` (running a calculation), `prep` (data checks), `contracts`. Its tests are in `forge/tests/` |
| `llm_checker/` | The independent checker: guards, rewrites, generate and review loop |
| `verification/` | Cross-check loop, referee glue, explanations, question log |
| `viz_agent/` | Chart proposals: which charts to draw for a result and how (the browser draws them) |
| `py_sandbox/` | Restricted Python runner |
| `question_bank/` | Dev and held-out questions with pandas truths, live runner |
| `generalization/` | Alien-dataset fixtures, probes, and the dictionary contract scan (test support) |
| `tools/` | Scripts that are not part of the app: `measure_tokens.py` counts prompt tokens per call type, no model calls |
| `tests/` | Backend-wide tests, flat. Package tests live next to their code in `<package>/test/` |

Runtime files (git-ignored, written by the app): `question_log.jsonl`, `data_team_reports.jsonl`, `sql_agent/agent.log`,
`verified_examples.jsonl`. `SECUREQUERY_QUESTION_LOG` redirects the question log.

## Rules

- No loose modules in `backend/`: a new module goes into the package that owns the job.
- Column meaning comes from `core.dataset_roles`; `python backend/generalization/contract_scan.py` must report 0 violations.
- `backend/tests/` must not contain an `__init__.py` (the tests there import each other as plain modules).
- Tests: `PYTHONPATH=backend python -m pytest backend --ignore=backend/py_sandbox`.

## Files above 1,000 lines (to split next)

| Lines | File |
|---|---|
| 3,787 | `llm_checker/agent.py` |
| 3,078 | `question/query_spec.py` |
| 1,166 | `api/main.py` |

## Moves made

`azure_runtime`, `call_budget`, `shared_context`, `dataset_roles`, `dictionary_import`, `patient_summary` moved into `core/`.
`query_spec`, `query_spec_pandas`, `split_question`, `relax`, `general_answer`, `understanding`, `recipes` moved into `question/`.
`tokens/measure.py` became `tools/measure_tokens.py`. `refactor/` was deleted (stale output of a stopped analysis; nothing
referenced it and none of it was tracked).

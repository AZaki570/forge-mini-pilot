# Forge Pipeline Skeleton Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A working end-to-end pipeline on the synthetic ICU data: question in, then writer and checker agents, sandbox, referee, and out comes a verified answer, a clarifying question, or "can't verify". Each stage sits behind a typed interface so teammates can replace one stage without touching the others.

**Architecture:** Stages are plain functions or small classes joined by Pydantic models in `forge/contracts.py`. Prep, brief, sandbox and referee are plain code. Writer and checker are callables `(question, brief, feedback) -> AgentReply`; this plan ships scripted fakes and LLM-backed versions behind the same signature. `forge/pipeline.py` runs writer and checker, executes both in the sandbox, asks the referee, and retries up to 2 times.

**Tech Stack:** Python 3.13, pandas 3.x, Pydantic 2.x, pytest, python-dotenv. No new LLM or database libraries.

**Spec:** `CLAUDE.md` (Design section) and `PLAN.md` (section "Pipeline skeleton" plus tasks A1, A2, C1 to C4, D2, E2). Read both first.

## Fresh-session context (read before Task 1)

- Working directory: `/Users/ty/forge`. A git repo exists with no commits yet.
- Already written but **untested**: `forge/prep.py` (dictionary parsing, issue flags, applying confirmed fixes), `forge/brief.py` (dataset brief and `dataset_facts`), `forge/llm.py` (`call_llm(system, user)`; Azure/OpenAI/Anthropic by `.env`). Do not rewrite them. Task 1 and 2 add tests and fix what the tests find.
- `pilot.py` and `score.py` are the old single-agent pilot and benchmark runner. Tasks 8 rewrites both on top of the pipeline.
- `benchmark.csv` has 12 questions with `id`, `question`, `gold_code`, `gold_answer`. `data/` holds the synthetic ICU files (413 rows, 100 patients, 41 columns).
- The SQL writer is being built separately by a teammate. This plan's writer is pandas-based and sits behind the same `Writer` signature, so the SQL agent can replace it later (task B1 in `PLAN.md`).
- Invoke skills without being asked (see `CLAUDE.md`): `pydantic` for Task 3, `pytest-coverage` for test runs.

## Global Constraints

- Synthetic data only: never open, paste or upload real patient data. Tests make **no** real LLM or network calls.
- No keys in code or tests. Provider, endpoint and key come from `.env` through `forge/llm.py`.
- LLM agents never receive raw patient rows. They receive the brief only.
- A wrong number is worse than no number: when unsure, return "unclear" or "can't verify".
- Code must run unchanged locally and on Azure; only `.env` differs.
- Test command: `python3 -m pytest -q`. Run from `/Users/ty/forge`.
- ID columns ignored when comparing columns between agents: `patient_id`, `icu_visit_id`.
- Number agreement: `math.isclose(a, b, rel_tol=1e-3, abs_tol=0.051)`.

## Review Focus

Failure modes the spec implies but a first test pass would miss, each pinned by a test in the named task.

1. Writer says 14 "patients" and checker says 14 "days" (same number, different unit). Must not pass. Task 5.
2. An all-blank column gives a NaN answer. Must never be shown as an answer. Task 4.
3. Generated code that imports `os`, opens a file or writes a CSV. Must be rejected and the pipeline must retry, not crash. Tasks 4 and 6.
4. An agent returns malformed JSON or a missing field. Must count as a failed attempt, not an exception. Tasks 6 and 7.
5. Generated code that never finishes. Must time out and end as a failed attempt. Task 4.

## File Structure

| File | Responsibility |
|---|---|
| `forge/contracts.py` | Pydantic models and callable types shared by every stage |
| `forge/prep.py`, `forge/brief.py`, `forge/llm.py` | Exist. Tested in Tasks 1, 2 |
| `forge/sandbox.py` | Code validation and isolated execution |
| `forge/referee.py` | Plain-code agreement and sanity checks |
| `forge/fakes.py` | Scripted writer/checker built from `benchmark.csv` |
| `forge/agents.py` | LLM-backed writer and checker, reply parsing |
| `forge/pipeline.py` | `ask()` orchestration with retries |
| `pilot.py`, `score.py` | CLI and benchmark runner on the pipeline |
| `tests/` | One test file per module, shared fixtures in `tests/conftest.py` |

---

### Task 1: Baseline commit and prep tests

**Files:**
- Create: `tests/conftest.py`, `tests/test_prep.py`
- Modify: `requirements.txt` (add `pydantic`, `pytest`), `.gitignore` (add `.pytest_cache/`), `forge/prep.py` only if a test fails

**Interfaces:**
- Produces fixtures in `tests/conftest.py`: `df` (synthetic data as a DataFrame), `dictionary` (DataFrame), `columns` (`dict[str, ColumnInfo]` from `parse_dictionary`).
- Consumes `forge.prep`: `parse_dictionary(dictionary) -> dict[str, ColumnInfo]`, `find_issues(df, columns) -> list[Issue]`, `apply_fixes(df, issues, accepted_ids: set[str]) -> tuple[DataFrame, list[str]]`.

- [ ] **Step 1: Make the baseline commit** of everything except `.env`: `git add -A && git commit -m "chore: baseline pilot, prep, brief, llm, plans"`.
- [ ] **Step 2: Write the fixtures** in `tests/conftest.py` reading `data/icu_synthetic_patient_days.csv` and `data/data_dictionary.csv` relative to the repo root.
- [ ] **Step 3: Write the failing tests** in `tests/test_prep.py`:
  - `test_parse_dictionary_ranges`: `columns["age_years"].valid_range == (18.0, 95.0)`, `columns["lowest_gcs"].valid_range == (3.0, 15.0)`, `columns["patient_id"].valid_range is None`, `columns["sex"].allowed_values == ["Female", "Male"]`.
  - `test_clean_data_has_no_issues`: `find_issues(df, columns) == []`.
  - `test_sentinel_age_is_flagged_and_fixed`: set one `age_years` to 999 on a copy; `[i.id for i in issues] == ["age_years:sentinel"]`; after `apply_fixes(..., {"age_years:sentinel"})` that cell is NaN, the input frame is unchanged, and the log is `["age_years:sentinel: changed 1 rows"]`.
  - `test_out_of_range_age`: value 130 gives id `age_years:range`.
  - `test_case_variant_is_renamed`: `sex` value `"female"` gives id `sex:rename:female`; accepted fix turns it into `"Female"`.
  - `test_unknown_category_set_missing`: `sex` value `"X"` gives id `sex:unknown:X`; accepted fix makes it NaN.
  - `test_unaccepted_fix_changes_nothing`: with an empty accepted set the output equals the input.
- [ ] **Step 4: Run** `python3 -m pytest tests/test_prep.py -v`. Expected: tests that expose bugs in `forge/prep.py` fail; fix `prep.py` minimally until all pass (pandas 3 string columns are the likeliest cause).
- [ ] **Step 5: Commit** `git add -A && git commit -m "test: prep module"`.

---

### Task 2: Dataset brief tests

**Files:**
- Create: `tests/test_brief.py`
- Modify: `forge/brief.py` only if a test fails

**Interfaces:**
- Consumes: `build_brief(df, columns) -> str`, `dataset_facts(df, columns) -> dict` with keys `n_rows`, `n_patients`, `ranges`, `all_columns`, `id_columns`.
- Produces: the `dataset_facts` shape the referee consumes in Task 5.

- [ ] **Step 1: Write the failing tests**:
  - `test_brief_states_size_and_rules`: the brief contains `"413 rows"`, `"100 patients"`, `"COUNTING RULES"`, `"age_years"`.
  - `test_brief_contains_no_patient_rows`: the first data row of the frame, joined with commas, is not in the brief.
  - `test_dataset_facts`: `n_rows == 413`, `n_patients == 100`, `ranges["age_years"] == (18.0, 95.0)`, `id_columns == {"patient_id", "icu_visit_id"}`.
- [ ] **Step 2: Run** `python3 -m pytest tests/test_brief.py -v`. Fix `forge/brief.py` if needed.
- [ ] **Step 3: Commit** `git add -A && git commit -m "test: dataset brief"`.

---

### Task 3: Contracts

**Files:**
- Create: `forge/contracts.py`, `tests/test_contracts.py`

**Interfaces (produces; every later task uses these exactly):**
```python
Unit = Literal["patients", "days", "percent", "value", "text"]
Scalar = int | float | str | bool

class AgentReply(BaseModel):
    code: str
    unit: Unit
    columns_used: list[str] = []
    assumptions: list[str] = []
    question_is_ambiguous: bool = False
    interpretations: list[str] = []

class RunResult(BaseModel):
    ok: bool
    answer: Scalar | None = None
    error: str | None = None
    column_summary: dict[str, list[float]] = {}   # column -> [min, max]

class Attempt(BaseModel):
    agent: Literal["writer", "checker"]
    reply: AgentReply
    run: RunResult
    columns_in_code: list[str]

class Verdict(BaseModel):
    status: Literal["pass", "unclear", "retry"]
    reason: str
    answer: Scalar | None = None
    interpretations: list[str] = []

class Answer(BaseModel):
    status: Literal["pass", "unclear", "cannot_verify"]
    message: str
    answer: Scalar | None = None
    code: str | None = None
    attempts: int

Agent = Callable[[str, str, str | None], AgentReply]   # (question, brief, feedback)
```

- [ ] **Step 1: Write the failing tests** in `tests/test_contracts.py`: `test_reply_rejects_unknown_unit` (`unit="furlongs"` raises `ValidationError`); `test_reply_defaults` (omitted lists are empty, `question_is_ambiguous is False`); `test_answer_requires_status_and_attempts`.
- [ ] **Step 2: Run** `python3 -m pytest tests/test_contracts.py -v`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** `forge/contracts.py` with the exact definitions above (use the `pydantic` skill).
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `git add -A && git commit -m "feat: stage contracts"`.

---

### Task 4: Sandbox

**Files:**
- Create: `forge/sandbox.py`, `tests/test_sandbox.py`

**Interfaces:**
- Consumes: `RunResult` from `forge.contracts`.
- Produces:
  - `class UnsafeCode(ValueError)`.
  - `validate_code(code: str) -> None` raises `UnsafeCode`.
  - `columns_in_code(code: str, columns: Iterable[str]) -> set[str]`: column names that appear as string constants or attribute names in the code.
  - `class Sandbox` with `__init__(self, df: pd.DataFrame)` and `run(self, code: str, timeout: float = 20.0) -> RunResult`.

Rules for `validate_code` (reject if any applies): any `import` or `from ... import`; a call to or reference to a name in `{open, exec, eval, compile, __import__, getattr, setattr, delattr, globals, locals, vars, input, breakpoint}`; any attribute whose name starts with `__`; any attribute named `eval`, `system`, or starting with `read_` or `to_` and ending in one of `csv, pickle, parquet, excel, json, sql, hdf, feather, clipboard`.

Rules for `Sandbox.run`: pickle the frame to a temp directory; run `sys.executable -I -c <runner>` as a subprocess with an empty environment and the temp directory as cwd; the runner executes the code with a whitelisted builtins dict plus `df` (a copy), `pd`, `np`; the answer variable is `answer`. Answer conversion: numpy scalars become Python `int`/`float`; a NaN or infinite float gives `ok=False, error="answer is NaN"`; anything other than a number, string or bool gives `ok=False, error` containing `"must be a number or short string"`; a timeout gives `ok=False, error` containing `"timed out"`; an exception gives `ok=False, error="<ExceptionType>: <message>"`. `column_summary` holds `[min, max]` for each numeric column returned by `columns_in_code`. This is a guard, not a hardened jail; the real isolation is the Azure container (task D2 in `PLAN.md`).

- [ ] **Step 1: Write the failing tests** in `tests/test_sandbox.py`:
  - `test_validate_rejects_unsafe_code` parametrized over `"import os"`, `"open('x')"`, `"df.to_csv('x')"`, `"df.__class__"`, `"pd.read_csv('x')"`, `"eval('1')"`: each raises `UnsafeCode`.
  - `test_validate_accepts_benchmark_gold_code`: every `gold_code` in `benchmark.csv` passes.
  - `test_run_counts_patients`: `Sandbox(df).run("answer = df.patient_id.nunique()")` gives `RunResult(ok=True, answer=100)`.
  - `test_run_returns_python_int_for_numpy`: `type(result.answer) is int`.
  - `test_nan_answer_is_failure`: code `answer = float('nan')` gives `ok False`, error contains `"NaN"`.
  - `test_all_blank_column_mean_is_failure`: `answer = df.lowest_pao2_fio2_ratio.where(False).mean()` gives `ok False`.
  - `test_non_scalar_answer_is_failure`: `answer = df.head()`.
  - `test_timeout`: `while True: pass` with `timeout=2` gives error containing `"timed out"`.
  - `test_column_summary`: `answer = df.age_years.mean()` gives `column_summary["age_years"] == [22.0, 95.0]`.
  - `test_run_does_not_change_caller_frame`: after `df.loc[0, 'age_years'] = 1` in sandboxed code, the fixture frame still has its original value.
  - `test_unsafe_code_returns_failed_run`: `Sandbox(df).run("import os")` gives `ok False` (no exception raised).
- [ ] **Step 2: Run** `python3 -m pytest tests/test_sandbox.py -v`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** `forge/sandbox.py` per the rules above.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `git add -A && git commit -m "feat: sandbox with code guard and timeout"`.

---

### Task 5: Referee

**Files:**
- Create: `forge/referee.py`, `tests/test_referee.py`

**Interfaces:**
- Consumes: `Attempt`, `Verdict` from `forge.contracts`; `dataset_facts` dict from Task 2.
- Produces: `referee(writer: Attempt, checker: Attempt, facts: dict) -> Verdict`.

Decision order (first match wins):
1. Either `run.ok` is False: `retry`, reason names the agent and its error.
2. Either reply has `question_is_ambiguous`: `unclear`, `interpretations` is the union of both replies' lists.
3. Units differ: `retry`, reason contains `"unit"` and both units.
4. Answers disagree (`math.isclose` with the Global Constraints tolerance for numbers; case-insensitive equality for strings): `retry`, reason shows both answers.
5. `columns_in_code` sets differ after removing `facts["id_columns"]`: `retry`, reason names the differing columns.
6. Sanity on the agreed answer: unit `patients` needs an integer-valued answer in `[0, n_patients]`; unit `days` an integer-valued answer in `[0, n_rows]`; unit `percent` in `[0, 100]`; unit `text` must be a string; unit `value` with exactly one non-ID column in `columns_in_code` that has a range in `facts["ranges"]` must fall inside that range. Failure gives `retry` with a reason beginning `"Sanity check failed"`.
7. Otherwise `pass` with `answer` set.

- [ ] **Step 1: Write the failing tests** with a helper `make_attempt(agent, answer, unit, columns, ok=True, ambiguous=False, interpretations=())` and `facts` built from the fixtures:
  - `test_agreeing_attempts_pass`: 40 patients vs 40 patients gives `pass`, `answer == 40`.
  - `test_rounding_difference_passes`: 61.6 vs 61.64.
  - `test_unit_mismatch_is_retry` (Review Focus 1): 14 patients vs 14 days gives `retry` with `"unit"` in the reason.
  - `test_double_counting_is_caught`: writer 40, checker 110 gives `retry`.
  - `test_both_wrong_same_way_fails_sanity`: both say 110 patients gives `retry`, reason starts with `"Sanity check failed"`.
  - `test_percent_over_100_fails_sanity`.
  - `test_mean_age_outside_dictionary_range_fails_sanity`: both say 140 with columns `{"age_years", "patient_id"}`.
  - `test_ambiguity_wins_over_disagreement`: one ambiguous reply with interpretations `["any day", "at admission"]` gives `unclear` containing both.
  - `test_failed_run_is_retry`.
  - `test_column_difference_is_retry`: same answer and unit, different non-ID columns.
  - `test_id_column_difference_is_ignored`.
- [ ] **Step 2: Run** `python3 -m pytest tests/test_referee.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `forge/referee.py` per the decision order.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `git add -A && git commit -m "feat: referee with agreement and sanity checks"`.

---

### Task 6: Scripted fakes and the pipeline

**Files:**
- Create: `forge/fakes.py`, `forge/pipeline.py`, `tests/test_pipeline.py`

**Interfaces:**
- Consumes: `Agent`, `AgentReply`, `Attempt`, `Answer` (contracts); `Sandbox`, `columns_in_code`, `UnsafeCode` (Task 4); `referee` (Task 5); `build_brief`, `dataset_facts` (Task 2).
- Produces:
  - `forge/fakes.py`: `BENCHMARK_UNITS: dict[str, Unit]` mapping Q01 patients, Q02 value, Q03 patients, Q04 percent, Q05 text, Q06 value, Q07 value, Q08 patients, Q09 value, Q10 patients, Q11 days, Q12 percent; `gold_agent(path: str = "benchmark.csv") -> Agent` returning the `gold_code` reply for a benchmark question (raises `KeyError` for others); `scripted_agent(replies: dict[str, AgentReply]) -> Agent`.
  - `forge/pipeline.py`: `ask(question: str, df: pd.DataFrame, columns: dict[str, ColumnInfo], writer: Agent, checker: Agent, max_retries: int = 2) -> Answer`.

Behavior of `ask`: build the brief and facts once; attempt `1 + max_retries` times; each attempt calls writer then checker with `feedback` (None first, then the previous verdict's reason); any exception from an agent or `UnsafeCode` becomes a failed `Attempt` (`run.ok=False`, error text kept) instead of propagating; run both in the sandbox; pass the two attempts to the referee. `pass` returns `Answer(status="pass", message="Verified: both checks agree.", answer, code=writer code, attempts=n)`. `unclear` returns immediately with message `"Your question can mean more than one thing. Which do you mean?"` followed by the interpretations as lines. Exhausted retries return `Answer(status="cannot_verify", answer=None, message="I couldn't verify this answer. Two checks gave different results, so I'm not showing a number. Reason: " + last reason, attempts=1+max_retries)`.

- [ ] **Step 1: Write the failing tests** in `tests/test_pipeline.py`:
  - `test_all_benchmark_questions_pass_with_gold_agents`: for every row of `benchmark.csv`, `ask(...)` with `gold_agent()` for both gives `status == "pass"` and an answer within 0.06 of `gold_answer` (compare as float where numeric, else string equality).
  - `test_double_counting_ends_in_cannot_verify`: writer scripted with Q01 gold code and unit `patients`; checker scripted with `answer = int((df.mechanical_ventilation == 1).sum())`, unit `patients`. Result `status == "cannot_verify"`, `answer is None`, `attempts == 3`, message starts with `"I couldn't verify this answer."`.
  - `test_retry_feedback_reaches_agents`: an agent that records its `feedback` argument sees `None` first, then a non-empty reason.
  - `test_recovers_on_retry`: a checker that is wrong on the first call and right on the second produces `status == "pass"` with `attempts == 2`.
  - `test_ambiguous_question_asks_to_clarify`: a checker returning `question_is_ambiguous=True` with two interpretations gives `status == "unclear"` and both interpretations in the message, `attempts == 1`.
  - `test_unsafe_code_is_retried_not_raised` (Review Focus 3): writer code `import os` ends in `cannot_verify`, no exception.
  - `test_agent_exception_is_failed_attempt` (Review Focus 4): an agent that raises `ValueError("bad json")` ends in `cannot_verify`.
- [ ] **Step 2: Run** `python3 -m pytest tests/test_pipeline.py -v`. Expected: FAIL (modules missing).
- [ ] **Step 3: Implement** `forge/fakes.py` (read `benchmark.csv` with pandas; `gold_agent` keys replies by question text) and `forge/pipeline.py` per the behavior above.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `git add -A && git commit -m "feat: pipeline with fakes, retry loop and verdict handling"`.

---

### Task 7: LLM-backed writer and checker

**Files:**
- Create: `forge/agents.py`, `tests/test_agents.py`

**Interfaces:**
- Consumes: `AgentReply`, `Agent` (contracts); `call_llm(system: str, user: str) -> str` (`forge/llm.py`).
- Produces:
  - `parse_reply(text: str) -> AgentReply`: takes the first fenced ```json block, else the first `{...}` object; raises `ValueError` if none or if validation fails.
  - `WRITER_SYSTEM`, `CHECKER_SYSTEM: str` prompt constants. Both: describe the JSON reply format (`code`, `unit`, `columns_used`, `assumptions`, `question_is_ambiguous`, `interpretations`), state that `code` is pandas code using the existing `df` and `pd` and must set `answer`, and say nothing may read files or import modules. Writer: "Write code that answers the question using the dataset brief." Checker: "Answer the same question yourself, from scratch, by a different route if one exists. Do not trust any earlier work. Re-check the counting rules in the brief. If the question can mean two things, set `question_is_ambiguous` true and list the meanings instead of guessing."
  - `make_writer(llm: Callable[[str, str], str] = call_llm) -> Agent` and `make_checker(llm=...) -> Agent`. The user prompt is `"DATASET BRIEF:\n{brief}\n\nQUESTION: {question}"`, plus `"\n\nYour previous attempt was rejected: {feedback}"` when feedback is given.

- [ ] **Step 1: Write the failing tests** with a fake `llm` callable (never the real client):
  - `test_parse_reply_from_fenced_json`; `test_parse_reply_from_bare_object`.
  - `test_parse_reply_rejects_garbage` (Review Focus 4): `"no json here"` and `'{"code": "x"}'` (missing `unit`) both raise `ValueError`.
  - `test_writer_and_checker_use_different_system_prompts`: the fake records `system` arguments; they differ.
  - `test_prompt_contains_brief_question_and_feedback`.
  - `test_full_pipeline_with_fake_llm`: fake llm returns the Q01 gold reply as JSON for both agents; `ask(...)` gives `status == "pass"` and `answer == 40`.
- [ ] **Step 2: Run** `python3 -m pytest tests/test_agents.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `forge/agents.py` per the interfaces.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `git add -A && git commit -m "feat: llm-backed writer and checker"`.

---

### Task 8: CLI and benchmark runner

**Files:**
- Modify: `pilot.py` (rewrite), `score.py` (rewrite), `README.md` (create, 15 lines)
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `ask`, `gold_agent`, `make_writer`, `make_checker`, `find_issues`, `apply_fixes`, `parse_dictionary`.
- Produces: `python3 pilot.py "<question>" [--fake] [--yes]` and `python3 score.py [--fake]`.

Behavior. `pilot.py`: load data and dictionary; run `find_issues`; for each issue print its question and read y/n from stdin, or accept all with `--yes`; apply accepted fixes and print the change log; call `ask` with `gold_agent()` for both when `--fake`, else `make_writer()` and `make_checker()`; print `ANSWER: <answer>` for `pass`, otherwise the message. `score.py`: run every benchmark question through `ask` (gold agents with `--fake`), print one line per question `PASS|WRONG|CANT_VERIFY  Qnn  gold=...  got=...`, write `results.csv`, and finish with `Score: X/12 correct, Y wrong, Z can't verify`. "Wrong" means the pipeline passed with an answer that does not match gold; this is the number that must stay at 0. Remove the old `--responses` option.

- [ ] **Step 1: Write the failing tests** in `tests/test_cli.py` (use `subprocess.run([sys.executable, ...])`): `test_pilot_fake_answers_q01` (`--fake --yes` with the Q01 question prints `ANSWER: 40`); `test_pilot_fake_unknown_question_exits_cleanly` (prints a message, no traceback); `test_score_fake_is_perfect` (`score.py --fake` prints `Score: 12/12 correct, 0 wrong, 0 can't verify`).
- [ ] **Step 2: Run** `python3 -m pytest tests/test_cli.py -v`. Expected: FAIL.
- [ ] **Step 3: Rewrite** `pilot.py` and `score.py` per the behavior above, and write `README.md` with the two commands, the `.env.example` copy step, and the sentence "Real patient data only through the Azure project."
- [ ] **Step 4: Run** `python3 -m pytest -q`. Expected: all tests PASS.
- [ ] **Step 5: Commit** `git add -A && git commit -m "feat: CLI and benchmark runner on the pipeline"`.

---

## Done when

- `python3 -m pytest -q` passes with no network access and no `.env` file.
- `python3 score.py --fake` prints `Score: 12/12 correct, 0 wrong, 0 can't verify`.
- Replacing the writer needs only a new callable matching `Agent`; nothing else in the repo changes.

## Not in this plan (see `PLAN.md`)

SQL writer (B1), SQL safety gate (B2), Python router (B3), hardened container sandbox (D2), FastAPI backend (F), frontend (G), Azure deployment (H). Run the real-LLM benchmark only after Azure access works, using `PROVIDER=azure`.

## Self-review notes

- Spec coverage: prep (Tasks 1), brief (2), contracts (3), sandbox/execution (4), referee (5), retry and "can't verify" and clarify (6), writer/checker prompts (7), CLI and benchmark (8). Confirm-fixes screens are the CLI y/n in Task 8; the web version is task F3 in `PLAN.md`.
- Type consistency: `Agent`, `AgentReply`, `Attempt`, `Verdict`, `Answer`, `dataset_facts` keys are defined once (Tasks 2, 3) and used unchanged afterward.

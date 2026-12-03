"""Where the tokens go: the exact requests the pipeline would send, counted without calling any model.

Tokens are o200k (the tokenizer family of the gpt-5 models). Nothing here talks to a model or a server: each request is
built by the same functions the pipeline uses (prompt builders, context builders, schemas), and the checker's request is
captured with a recording stand-in for its model call.

What cannot be measured offline: the hidden reasoning tokens a reasoning model spends before it answers. They are billed
as output tokens, so every output figure below is a LOWER BOUND (visible reply only); the cost model takes the reasoning
allowance as a parameter.

Run:  PYTHONPATH=backend:. uv run --with-requirements requirements.txt python backend/tools/measure_tokens.py [--json out.json]
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import statistics
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
for _path in (ROOT / "backend", ROOT):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import tiktoken  # noqa: E402  (a dependency of langchain-openai, so already installed)

_ENCODING = tiktoken.get_encoding("o200k_base")


def tokens(text: str | None) -> int:
    """Number of o200k tokens in a text (None counts as empty)."""
    return len(_ENCODING.encode(text or "", disallowed_special=()))


def token_ids(text: str | None) -> list[int]:
    """The o200k token ids of a text (used to find where two requests stop sharing a prefix)."""
    return _ENCODING.encode(text or "", disallowed_special=())


def compact(value: Any) -> str:
    """JSON with no spaces and no ASCII escaping: the form the pipeline sends payloads in."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, default=str)


# --------------------------------------------------------------------------------------------------------- requests
@dataclass
class Request:
    """One model call: the schema/tool definition sent beside the messages, the system message and the user message.

    `parts` is the same text cut into named sections (in order), so a section's tokens and the section in which two
    requests start to differ can be reported."""

    call: str
    question: str
    schema: str = ""
    system: str = ""
    user: str = ""
    parts: list[tuple[str, str]] = field(default_factory=list)
    family: str = ""  # requests of one family are compared for the stable prefix (default: the call itself)

    def text(self, order: str = "schema_first") -> str:
        """The request as one string. Where a provider renders the response-format schema is not documented, so both
        plausible orders are analysed: the schema before the messages, or between the system and the user message."""
        if order == "schema_after_system":
            return f"<system>\n{self.system}\n{self.schema}\n<user>\n{self.user}"
        return f"{self.schema}\n<system>\n{self.system}\n<user>\n{self.user}"

    @property
    def total(self) -> int:
        """Tokens of the schema, system and user parts together."""
        return tokens(self.schema) + tokens(self.system) + tokens(self.user)

    def sections(self) -> dict[str, int]:
        """Tokens per named section of `parts` (repeated names add up)."""
        out: dict[str, int] = {}
        for name, text in self.parts:
            out[name] = out.get(name, 0) + tokens(text)
        return out


def _json_parts(prefix: str, text: str) -> list[tuple[str, str]]:
    """The top-level keys of a compact JSON object as separate sections (in order)."""
    try:
        keys = list(json.loads(text))
    except (ValueError, TypeError):
        return [(prefix, text)]
    marks: list[tuple[str, int]] = []
    cursor = 0
    for key in keys:
        position = text.find(f'"{key}":', cursor)
        if position < 0:
            continue
        marks.append((key, position))
        cursor = position + 1
    parts: list[tuple[str, str]] = []
    if marks and marks[0][1] > 0:
        parts.append((f"{prefix}.open", text[: marks[0][1]]))
    for index, (key, position) in enumerate(marks):
        end = marks[index + 1][1] if index + 1 < len(marks) else len(text)
        parts.append((f"{prefix}.{key}", text[position:end]))
    return parts or [(prefix, text)]


def _heading_parts(prefix: str, text: str) -> list[tuple[str, str]]:
    """A markdown prompt cut at its `## ` headings (the first block is the preamble)."""
    pieces = re.split(r"(?m)^(?=## )", text)
    parts = []
    for piece in pieces:
        if not piece.strip():
            continue
        title = piece.splitlines()[0].strip("# ").strip() if piece.startswith("## ") else "preamble"
        parts.append((f"{prefix}.{title}", piece))
    return parts


def cacheable(prefix_tokens: int) -> int:
    """What a provider's automatic prompt cache can reuse of a shared prefix: nothing below 1,024 tokens, then whole
    128-token steps (the documented behaviour of the OpenAI / Azure OpenAI prompt cache)."""
    return (prefix_tokens // 128) * 128 if prefix_tokens >= 1024 else 0


def common_prefix(a: list[int], b: list[int]) -> int:
    """Length of the shared start of two token-id lists."""
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def diverges_in(a: Request, b: Request) -> tuple[int, str]:
    """(characters shared, the section of `a` in which the two requests first differ)."""
    ta, tb = a.text(), b.text()
    n = 0
    for x, y in zip(ta, tb):
        if x != y:
            break
        n += 1
    # map the character offset to a section of `a`: the parts are in order and concatenate (roughly) to the request
    schema_len = len(a.schema) + len("\n<system>\n")
    cursor = 0
    system_end = schema_len + len(a.system)
    user_start = system_end + len("\n<user>\n")
    if n < len(a.schema):
        return n, "schema"
    for name, text in a.parts:
        if name.startswith("system."):
            span_start = schema_len + cursor
            cursor_len = len(text)
            if n < span_start + cursor_len:
                return n, name
            cursor += cursor_len
    cursor = 0
    for name, text in a.parts:
        if name.startswith("user."):
            span_start = user_start + cursor
            if n < span_start + len(text):
                return n, name
            cursor += len(text)
    return n, "end"


# ----------------------------------------------------------------------------------------------------------- setup
def _quiet_imports() -> None:
    os.environ.setdefault("SECUREQUERY_QUESTION_LOG", str(ROOT / "backend" / "tokens" / ".scratch_question_log.jsonl"))


def load_questions() -> dict[str, str]:
    """Label -> question text: simple, medium and the four hard questions, a follow-up and a general question, plus the
    24 held-out questions."""
    questions: dict[str, str] = {
        "simple_avg_by_group": "What is the average age for each sex?",
        "simple_percent": "What percentage of patients died in hospital?",
        "simple_avg_los": "What is the average ICU length of stay by primary diagnosis category?",
        "medium_cohort": ("Among patients aged 65 or older, what is the in-hospital mortality rate and the average ICU length "
                          "of stay for each primary diagnosis category?"),
    }
    try:
        from backend.tests import test_recipes as tr  # the four hard questions (Q2 change between days, Q3 two parts, Q4 criteria count, Q5 run)

        questions["hard_q1_cohort_measures"] = tr.Q1
        questions["hard_q2_change_between_days"] = tr.Q2
        questions["hard_q3_ventilated_days_bands"] = tr.Q3
        questions["hard_q4_criteria_count"] = tr.Q4
        questions["hard_q5_consecutive_run"] = tr.Q5
    except Exception:  # the tests may be mid-edit; the held-out set below still gives the shapes
        pass
    try:
        from question_bank.heldout import ENTRIES

        for entry in ENTRIES:
            questions[f"heldout_{entry.id}"] = entry.question
    except Exception:
        pass
    return questions


FOLLOW_UP_QUESTION = "Now only for women."
FOLLOW_UP_HISTORY = [
    {"role": "user", "content": "What is the average ICU length of stay by primary diagnosis category?"},
    {"role": "assistant", "content": ("Headline: Average ICU stay by diagnosis\nSummary: Sepsis has the longest stay.\n"
                                      "SQL (verified when status succeeded):\nSELECT primary_diagnosis_category, "
                                      "AVG(icu_length_of_stay_days) AS avg_los FROM (SELECT DISTINCT patient_id, "
                                      "primary_diagnosis_category, icu_length_of_stay_days FROM patients) "
                                      "GROUP BY primary_diagnosis_category ORDER BY avg_los DESC")},
]
GENERAL_QUESTION = "Explain what the SQL for the last answer does."


@dataclass
class Setup:
    """The dataset (frame and dictionary) the measured requests are built from."""
    frame: Any
    dictionary: Any


def default_setup() -> Setup:
    """Setup from the synthetic data and its dictionary in the repository's data/ folder."""
    import pandas as pd

    data = ROOT / "data"
    return Setup(pd.read_csv(data / "icu_synthetic_patient_days.csv"), pd.read_csv(data / "data_dictionary.csv"))


@contextlib.contextmanager
def env(**values: str):
    """Context manager: set environment variables for a block and restore them afterwards."""
    old = {key: os.environ.get(key) for key in values}
    os.environ.update({key: str(value) for key, value in values.items()})
    try:
        yield
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _schema_json(model: Any) -> str:
    """The response format as it is sent: langchain-openai's default `json_schema` method hands the pydantic class to
    the OpenAI SDK, which sends its STRICT json schema (every field required, `additionalProperties: false`, `$defs`
    kept as references). Falls back to the plain pydantic schema if the SDK helper is unavailable."""
    try:
        from openai.lib._pydantic import to_strict_json_schema

        schema = to_strict_json_schema(model)
    except Exception:
        schema = model.model_json_schema()
    return compact({"type": "json_schema", "json_schema": {"name": model.__name__, "strict": True, "schema": schema}})


# ------------------------------------------------------------------------------------------------ request builders
def writer_request(question: str, history: list[dict[str, str]] | None = None, retry_body: str | None = None) -> Request:
    """The SQL agent's free-SQL writer: system prompt + `build_generator_user_message` + the SQLResponse schema."""
    from sql_agent.agent import build_system_prompt
    from sql_agent.prefetched_context import build_generator_user_message
    from sql_agent.state import SQLResponse

    system = build_system_prompt()
    user = build_generator_user_message(question=question, conversation_history=history, retry_body=retry_body)
    schema = _schema_json(SQLResponse)
    parts: list[tuple[str, str]] = [("schema.SQLResponse", schema)]
    parts += _heading_parts("system", system)
    opening = "<prefetched_context>\n"
    closing = "\n</prefetched_context>"
    start = user.find(opening)
    end = user.find(closing)
    if start >= 0 and end > start:
        parts.append(("user.header", user[:start]))
        context_json = user[start + len(opening): end]
        parts.append(("user.ctx_open", opening))
        parts += [(name.replace("system.", "user.").replace("ctx", "ctx"), text) for name, text in _json_parts("user.ctx", context_json)]
        parts.append(("user.ctx_close", closing))
        tail = user[end + len(closing):]
        marker = "Latest user message:"
        cut = tail.rfind(marker)
        before, last = (tail[:cut], tail[cut:]) if cut >= 0 else (tail, "")
        prior_start = before.find("<prior_conversation>")
        prior_end = before.find("</prior_conversation>")
        if prior_start >= 0 and prior_end > prior_start:
            prior_end += len("</prior_conversation>")
            parts.append(("user.scope_or_pre", before[:prior_start]))
            parts.append(("user.history", before[prior_start:prior_end]))
            before = before[prior_end:]
        try:
            from question.recipes import writer_text

            recipe_text = writer_text(question)
        except Exception:
            recipe_text = ""
        try:
            from core.shared_context import answer_contract

            contract_text = answer_contract(question)
        except Exception:
            contract_text = ""
        rest = before
        if recipe_text and recipe_text in rest:
            a, b = rest.split(recipe_text, 1)
            parts += [("user.format_rules", a), ("user.recipes", recipe_text)]
            rest = b
        if contract_text and contract_text in rest:
            a, b = rest.split(contract_text, 1)
            parts += [("user.format_rules", a), ("user.answer_contract", contract_text)]
            rest = b
        parts.append(("user.format_rules", rest))
        parts.append(("user.question", last))
    else:
        parts.append(("user.all", user))
    return Request("writer_free_sql", question, schema, system, user, parts)


def form_request(question: str, trim: bool = True, setup: Setup | None = None, checker: bool = False) -> Request:
    """The structured-form call: spec_prompt + the (enum, per-question) Spec schema + the question."""
    from question.query_spec import spec_model_for, spec_prompt

    setup = setup or default_setup()
    with env(SECUREQUERY_SPEC_TRIM="on" if trim else "off"):
        system = spec_prompt(setup.frame, question)
        if checker:
            from verification.llm_checker_side import SPEC_MARK

            system = system + "\n" + SPEC_MARK + "Read the question on your own, as a second reader."
        schema = _schema_json(spec_model_for(setup.frame.columns, question))
    parts = [("schema.Spec", schema)] + _heading_parts("system", system) + [("user.question", question)]
    if len(parts) == 2:  # the prompt has no headings: keep it whole
        parts = [("schema.Spec", schema), ("system.form_prompt", system), ("user.question", question)]
    name = "form_checker" if checker else "form_writer"
    return Request(name + ("" if trim else "_untrimmed"), question, schema, system, question, parts)


class _Stop(Exception):
    """Raised by the recording model call after it has captured the request."""


def checker_generate_request(question: str, history: list[dict[str, str]] | None = None, understand: bool = False) -> tuple[Request, list[tuple[str, str]]]:
    """The checker's GENERATE request, captured from `check_question` itself with a recording model call that stops the
    check after the first request (no model is called). Also returns every (system, user) call it made first, e.g. the
    question reading."""
    from llm_checker.agent import Candidate, GENERATE, check_question

    calls: list[tuple[str, str]] = []

    def recording(system: str, user: str) -> str:
        calls.append((system, user))
        if system == GENERATE:
            raise _Stop()
        return ""  # the question reading is optional text

    with env(SECUREQUERY_CHECKER_REVIEW="always"):
        try:
            check_question(question, recording, max_attempts=1, conversation_history=history, understand=understand)
        except Exception:
            pass
    generate = next(((s, u) for s, u in calls if s == GENERATE), None)
    if generate is None:
        raise RuntimeError("the checker did not reach its GENERATE call")
    system, user = generate
    schema = _schema_json(Candidate)
    parts = [("schema.Candidate", schema)] + _heading_parts("system", system)
    if len(parts) == 2:
        parts = [("schema.Candidate", schema), ("system.generate", system)]
    parts += _json_parts("user", user)
    return Request("checker_generate", question, schema, system, user, parts), calls


def checker_review_request(question: str, sql: str, setup: Setup | None = None) -> Request:
    """The checker's self-review request for a question and a given SQL, built from the same functions the checker uses."""
    from llm_checker.agent import REVIEW, Candidate, SelfReview, checker_context, review_context
    from core.shared_context import CHECKER_FORMATS, answer_shape

    context = checker_context(question)
    shape = CHECKER_FORMATS.get(answer_shape(question) or "")
    candidate = Candidate(analysis="Per-patient step, then a grouped average.", status="candidate", sql=sql,
                          grain="patients", unit="value", key_columns=[], assumptions=[])
    payload = {"question": question, "dataset_context": review_context(context, sql), "candidate": candidate.model_dump(),
               **({"answer_format": shape} if shape else {})}
    user = compact(payload)
    schema = _schema_json(SelfReview)
    parts = [("schema.SelfReview", schema)] + _heading_parts("system", REVIEW)
    if len(parts) == 1 + 0:
        parts.append(("system.review", REVIEW))
    parts += _json_parts("user", user)
    return Request("checker_review", question, schema, REVIEW, user, parts)


def understand_request(question: str) -> Request | None:
    """The question-understanding request, or None when `wants_reading` says the question gets no reading call."""
    from question.understanding import UNDERSTAND_SYSTEM, wants_reading

    if not wants_reading(question):
        return None
    return Request("understand", question, "", UNDERSTAND_SYSTEM, question,
                   [("system.understand", UNDERSTAND_SYSTEM), ("user.question", question)])


def viz_request(question: str, rows: int, numeric_columns: int, category: bool = True) -> Request:
    """The chart-choice call for a verified result with `rows` rows."""
    from sql_agent.result_builder import build_success_final_result
    from viz_agent.agent import _system_prompt, _user_message
    from viz_agent.state import VisualizationResponse

    columns = (["group"] if category else []) + [f"measure_{i + 1}" for i in range(numeric_columns)]
    data_rows = []
    for r in range(rows):
        row: dict[str, Any] = {}
        if category:
            row["group"] = f"Category {r + 1}"
        for i in range(numeric_columns):
            row[f"measure_{i + 1}"] = round(10.0 * (i + 1) + 1.37 * r, 2)
        data_rows.append(row)
    result = build_success_final_result(
        question=question, sql="SELECT 1", tables_used=["patients"],
        execution={"status": "success", "columns": columns, "rows": data_rows, "row_count": len(data_rows), "truncated": False},
        generation={"answer_title": "Result by group", "explanation": "Average per group.", "counted_by": "value"},
    )
    system = _system_prompt()
    user = _user_message(result)
    schema = _schema_json(VisualizationResponse)
    parts = [("schema.VisualizationResponse", schema), ("system.viz_prompt", system)] + _json_parts("user", user[user.find("{"):])
    return Request("viz", question, schema, system, user, parts)


def general_requests(question: str, history: list[dict[str, str]] | None, setup: Setup | None = None) -> tuple[Request, Request]:
    """The two requests of a non-data question: the classifier and the general answer."""
    from question.general_answer import CLASSIFY_SYSTEM, GENERAL_SYSTEM, dictionary_text
    from core.shared_context import format_conversation

    setup = setup or default_setup()
    classify = Request("general_classify", question, "", CLASSIFY_SYSTEM, question,
                       [("system.classify", CLASSIFY_SYSTEM), ("user.question", question)])
    dictionary = dictionary_text(setup.dictionary)
    conversation = format_conversation(history)
    context = f"<data_dictionary>\n{dictionary}\n</data_dictionary>\n\n{conversation}" if dictionary or conversation else ""
    user = f"{context}Question: {question}"
    answer = Request("general_answer", question, "", GENERAL_SYSTEM, user,
                     [("system.general", GENERAL_SYSTEM), ("user.dictionary", f"<data_dictionary>\n{dictionary}\n</data_dictionary>\n\n"),
                      ("user.history", conversation), ("user.question", f"Question: {question}")])
    return classify, answer


def retry_requests(question: str, previous_sql: str) -> dict[str, Request]:
    """The writer's retry messages: the regeneration body after a failed verification and the cross-check feedback."""
    from sql_agent.workflow import _build_regeneration_message

    state = {
        "question": question, "task_type": "both", "sql": previous_sql,
        "validation": {"valid": False, "stage": "semantic", "error": (
            "Semantic validation failed: Column 'mechanical_ventilation' could not be resolved. The step "
            "`patient_ventilation_summary` does not select `mechanical_ventilation` (it only has: patient_id, "
            "total_ventilated_days, received_ventilation). Add it to the SELECT list of that step or read it from `patients`.")},
        "error": "Semantic validation failed.",
    }
    body = _build_regeneration_message(state)
    feedback = ("An independent check rejected your previous answer: the two methods returned different groups; one "
                "included groups the other left out, which usually means a filter was applied by only one of them.")
    cross_body = f"User question:\n{question}\n\n{feedback}"
    return {
        "writer_retry_after_validation": writer_request(question, retry_body=body),
        "writer_retry_after_cross_check": writer_request(question, retry_body=cross_body),
    }


# -------------------------------------------------------------------------------------------------------- output side
SAMPLE_SQL = {
    "simple": ("SELECT sex, AVG(age_years) AS avg_age FROM (SELECT DISTINCT patient_id, sex, age_years FROM patients) "
               "GROUP BY sex ORDER BY sex"),
    "medium": ("WITH p AS (SELECT patient_id, primary_diagnosis_category, in_hospital_death, icu_length_of_stay_days, "
               "MAX(CASE WHEN age_years >= 65 THEN 1 ELSE 0 END) AS qualifies FROM patients GROUP BY ALL) "
               "SELECT primary_diagnosis_category, COUNT(*) AS patients, 100.0 * AVG(in_hospital_death) AS mortality_rate, "
               "AVG(icu_length_of_stay_days) AS avg_los FROM p WHERE qualifies = 1 GROUP BY ALL HAVING COUNT(*) >= 5 "
               "ORDER BY mortality_rate DESC"),
    "hard": ("WITH p AS (SELECT patient_id, age_years, in_hospital_death, icu_length_of_stay_days, admission_sofa_score, "
             "MAX(mechanical_ventilation) AS ever_vent, MAX(CASE WHEN icu_day = 1 THEN lowest_map_mmhg END) AS map1, "
             "MAX(CASE WHEN icu_day = 3 THEN lowest_map_mmhg END) AS map3, MAX(CASE WHEN icu_day = 1 THEN "
             "highest_creatinine_mg_dl END) AS cr1, MAX(CASE WHEN icu_day = 3 THEN highest_creatinine_mg_dl END) AS cr3 "
             "FROM patients GROUP BY ALL), f AS (SELECT *, CASE WHEN map1 - map3 >= 10 AND cr3 - cr1 >= 0.3 THEN 'Met both' "
             "ELSE 'Did not meet both' END AS grp, CASE WHEN age_years < 40 THEN 'under 40' WHEN age_years < 65 THEN '40-64' "
             "ELSE '65+' END AS band FROM p WHERE icu_length_of_stay_days >= 3) SELECT grp, band, COUNT(*) AS patients, "
             "100.0 * AVG(in_hospital_death) AS mortality_rate, AVG(admission_sofa_score) AS avg_sofa, "
             "AVG(icu_length_of_stay_days) AS avg_los, 100.0 * AVG(ever_vent) AS pct_ventilated FROM f GROUP BY ALL "
             "ORDER BY band, grp"),
}


def sql_response_samples() -> dict[str, dict[str, Any]]:
    """Sample structured replies of the SQL writer (one per SQL shape), for sizing the output side."""
    out = {}
    for shape, sql in SAMPLE_SQL.items():
        out[shape] = {
            "status": "success", "sql": sql, "error": None, "clarification_question": None,
            "explanation": "Computes the mortality rate and average ICU stay per diagnosis category among the cohort.",
            "answer_title": "Mortality and ICU stay by diagnosis",
            "assumptions": ["Cohort limit applies to the per-patient step"],
            "counted_by": "percent" if shape != "simple" else "value", "denominator": "patients" if shape != "simple" else None,
            "key_columns": ["primary_diagnosis_category"] if shape != "simple" else ["sex"],
            "n_column": "patients" if shape != "simple" else None,
        }
    return out


def candidate_samples() -> dict[str, dict[str, Any]]:
    """Sample structured drafts of the checker (one per SQL shape), for sizing the output side."""
    out = {}
    for shape, sql in SAMPLE_SQL.items():
        out[shape] = {
            "analysis": ("Per patient, restrict to the cohort, then average the patient-level outcome by the requested "
                         "category; percentages on a 0 to 100 scale."),
            "status": "candidate", "sql": sql, "grain": "patients", "unit": "percent", "assumptions": [],
            "clarification_question": None, "key_columns": ["primary_diagnosis_category"], "n_column": "patients",
        }
    return out


def per_field_tokens(sample: dict[str, Any]) -> dict[str, int]:
    """Tokens of each field of a sample reply, to see which fields cost the most."""
    return {key: tokens(json.dumps({key: value}, separators=(",", ":"), ensure_ascii=False)) - 2 for key, value in sample.items()}


def spec_reply_tokens() -> dict[str, Any]:
    """Recorded form replies the model wrote in the live held-out run (backend/question_bank/heldout_baseline_forms.json): the compact
    JSON without defaults (a lower bound) and with every field (an upper bound)."""
    path = ROOT / "backend" / "question_bank" / "heldout_baseline_forms.json"
    out: dict[str, Any] = {"n": 0}
    try:
        data = json.loads(path.read_text())
        from question.query_spec import Spec

        lows, highs = [], []
        for items in data.values():
            for item in items:
                form = item.get("form") if isinstance(item, dict) else None
                if not form:
                    continue
                lows.append(tokens(compact(form)))
                try:
                    highs.append(tokens(Spec.model_validate(form).model_dump_json()))
                except Exception:
                    pass
        if lows:
            out = {"n": len(lows), "median_without_defaults": int(statistics.median(lows)), "max_without_defaults": max(lows),
                   "median_all_fields": int(statistics.median(highs)) if highs else None, "max_all_fields": max(highs) if highs else None}
    except Exception as exc:  # pragma: no cover - the file is a fixture of the live run
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


# --------------------------------------------------------------------------------------------------------- the run
def measure_all(setup: Setup | None = None) -> dict[str, Any]:
    """Build every request for every sample question, count tokens, find stable (cacheable) prefixes, and return the results and per-call summary. A builder that fails is recorded under `errors`, not raised."""
    _quiet_imports()
    setup = setup or default_setup()
    questions = load_questions()
    results: dict[str, Any] = {"questions": list(questions), "errors": {}}

    def guard(name: str, builder: Callable[[], Any]) -> Any:
        try:
            return builder()
        except Exception as exc:
            results["errors"][name] = f"{type(exc).__name__}: {exc}"
            return None

    by_call: dict[str, list[Request]] = {}
    by_family: dict[str, list[Request]] = {}

    def add(request: Request | None, family: str | None = None) -> None:
        if request is not None:
            request.family = family or request.call
            by_call.setdefault(request.call, []).append(request)
            by_family.setdefault(request.family, []).append(request)

    for label, question in questions.items():
        add(guard(f"writer:{label}", lambda q=question: writer_request(q)))
        add(guard(f"form_writer:{label}", lambda q=question: form_request(q, True, setup)))
        add(guard(f"form_writer_untrimmed:{label}", lambda q=question: form_request(q, False, setup)))
        add(guard(f"form_checker:{label}", lambda q=question: form_request(q, True, setup, checker=True)))
        generate = guard(f"checker:{label}", lambda q=question: checker_generate_request(q, None, understand=True))
        if generate is not None:
            add(generate[0])
        add(guard(f"understand:{label}", lambda q=question: understand_request(q)))
    # a follow-up with history, a general question, retries and the review/viz calls on representative shapes
    follow_writer = guard("writer:follow_up", lambda: writer_request(FOLLOW_UP_QUESTION, FOLLOW_UP_HISTORY))
    if follow_writer is not None:
        follow_writer.call = "writer_free_sql_follow_up"
        add(follow_writer, "writer_free_sql_follow_up")
    follow = guard("checker:follow_up", lambda: checker_generate_request(FOLLOW_UP_QUESTION, FOLLOW_UP_HISTORY))
    if follow is not None:
        follow[0].call = "checker_generate_follow_up"
        add(follow[0], "checker_generate_follow_up")
    classify = guard("general", lambda: general_requests(GENERAL_QUESTION, FOLLOW_UP_HISTORY, setup))
    if classify is not None:
        add(classify[0])
        add(classify[1])
    for shape, sql in SAMPLE_SQL.items():
        review = guard(f"review:{shape}", lambda s=sql: checker_review_request("What is the average ICU length of stay by primary diagnosis category?", s))
        if review is not None:
            review.call = f"checker_review_{shape}"
            add(review, "checker_review")
    for rows, cols, label in ((1, 1, "single_value"), (4, 5, "four_rows_five_measures"), (12, 3, "twelve_rows")):
        request = guard(f"viz:{label}", lambda r=rows, c=cols, l=label: viz_request("Average by group", r, c, category=r > 1))
        if request is not None:
            request.call = f"viz_{label}"
            add(request, "viz")
    retries = guard("retries", lambda: retry_requests("What is the average ICU length of stay by primary diagnosis category?", SAMPLE_SQL["medium"]))
    for name, request in (retries or {}).items():
        request.call = name
        add(request)

    summary: dict[str, Any] = {}
    for call, requests in by_call.items():
        totals = [r.total for r in requests]
        section_tokens: dict[str, list[int]] = {}
        for request in requests:
            for name, value in request.sections().items():
                section_tokens.setdefault(name, []).append(value)
        summary[call] = {
            "n": len(requests), "total_median": int(statistics.median(totals)), "total_min": min(totals), "total_max": max(totals),
            "schema_tokens": tokens(requests[0].schema), "system_tokens_median": int(statistics.median(tokens(r.system) for r in requests)),
            "user_tokens_median": int(statistics.median(tokens(r.user) for r in requests)),
            "sections_median": {name: int(statistics.median(values)) for name, values in section_tokens.items()},
            "family": requests[0].family,
        }
    # The stable prefix: how much of a request is identical to the same call for a DIFFERENT question on the same dataset.
    for family, requests in by_family.items():
        if len(requests) < 2:
            continue
        ids = [token_ids(r.text()) for r in requests]
        ids_alt = [token_ids(r.text("schema_after_system")) for r in requests]
        n = len(ids)
        alt_pairs = [common_prefix(ids_alt[i], ids_alt[j]) for i in range(n) for j in range(i + 1, n)]
        pairs = [common_prefix(ids[i], ids[j]) for i in range(n) for j in range(i + 1, n)]
        shares = [common_prefix(ids[i], ids[j]) / max(1, min(len(ids[i]), len(ids[j]))) for i in range(n) for j in range(i + 1, n)]
        where = [diverges_in(requests[0], requests[j])[1] for j in range(1, min(n, 16))]
        info = {
            "stable_prefix_min": min(pairs), "stable_prefix_median": int(statistics.median(pairs)),
            "stable_share_median": round(statistics.median(shares), 3), "stable_share_min": round(min(shares), 3),
            "cacheable_median": cacheable(int(statistics.median(pairs))), "cacheable_min": cacheable(min(pairs)),
            "stable_prefix_median_schema_after_system": int(statistics.median(alt_pairs)),
            "cacheable_median_schema_after_system": cacheable(int(statistics.median(alt_pairs))),
            "first_difference_in": {name: where.count(name) for name in sorted(set(where))},
        }
        for call, entry in summary.items():
            if entry["family"] == family:
                entry.update(info)
    # A retry sends the same context again: how much of it a cache can reuse from the first attempt of the same question.
    retry_prefix = {}
    try:
        base = writer_request("What is the average ICU length of stay by primary diagnosis category?")
        for name, request in (retries or {}).items():
            retry_prefix[name] = {"shared_with_first_attempt": common_prefix(token_ids(base.text()), token_ids(request.text())),
                                  "of": request.total}
    except Exception as exc:
        results["errors"]["retry_prefix"] = f"{type(exc).__name__}: {exc}"
    results["retry_prefix"] = retry_prefix
    results["summary"] = summary
    results["requests_per_call"] = {call: len(items) for call, items in by_call.items()}
    results["sql_response_fields"] = {shape: per_field_tokens(sample) for shape, sample in sql_response_samples().items()}
    results["sql_response_reply_tokens"] = {shape: tokens(compact(sample)) for shape, sample in sql_response_samples().items()}
    results["candidate_fields"] = {shape: per_field_tokens(sample) for shape, sample in candidate_samples().items()}
    results["candidate_reply_tokens"] = {shape: tokens(compact(sample)) for shape, sample in candidate_samples().items()}
    results["selfreview_reply_tokens"] = tokens(compact({"approved": True, "feedback": ""}))
    results["spec_reply_tokens"] = spec_reply_tokens()
    # routing facts per question: which calls the pipeline makes before any model answers
    routing = {}
    try:
        from question.query_spec import unsupported_question
        from question.understanding import needs_understanding, wants_reading
        from sql_agent.workflow import _agent_loop_gave_up  # noqa: F401  (import check only)

        for label, question in questions.items():
            routing[label] = {
                "form_attempted": bool(needs_understanding(question) and not unsupported_question(question)),
                "reading_called": bool(wants_reading(question)),
            }
    except Exception as exc:
        results["errors"]["routing"] = f"{type(exc).__name__}: {exc}"
    results["routing"] = routing
    return results


# ---------------------------------------------------------------------------------------------------- cost model
def effective(entry: dict[str, Any], cached_price: float | None) -> float:
    """Input tokens in full-price equivalents. `cached_price` is the price of a cached token relative to a normal one
    (None = a cold cache: everything at full price). Assumes the shared prefix is warm."""
    total = entry.get("total_median", 0)
    if cached_price is None:
        return float(total)
    return total - entry.get("cacheable_median", 0) * (1.0 - cached_price)


def route_costs(summary: dict[str, Any], reasoning_per_call: int = 0, cached_price: float | None = None,
                spec_reply: int = 340) -> dict[str, dict[str, float]]:
    """Expected tokens of one question per route, built from the measured request sizes and the call counts seen in the
    live runs. Output = the visible reply of each call plus `reasoning_per_call` hidden reasoning tokens (not measurable
    offline). `cached_price` None: cold cache; 0.1 / 0.5: a warm cache with cached input at 10% / 50% of the normal price."""

    def eff(call: str) -> float:
        return effective(summary.get(call, {}), cached_price)

    form_in = eff("form_writer") + eff("form_checker")
    form_in_untrimmed = 2 * eff("form_writer_untrimmed")
    form_out = 2 * (reasoning_per_call + spec_reply)
    reading = eff("understand")
    free_clean_in = reading * 2 + eff("writer_free_sql") + eff("checker_generate")
    free_clean_out = 2 * (reasoning_per_call + 260) + 2 * 60
    one_retry_in = free_clean_in + eff("writer_retry_after_validation") + eff("checker_generate")
    one_retry_out = free_clean_out + 2 * (reasoning_per_call + 260)
    viz_in = eff("viz_four_rows_five_measures")
    viz_out = reasoning_per_call + 250
    return {
        "form_route_clean": {"input": form_in + viz_in, "output": form_out + viz_out, "calls": 3},
        "form_route_clean_untrimmed_form": {"input": form_in_untrimmed + viz_in, "output": form_out + viz_out, "calls": 3},
        "free_sql_clean": {"input": free_clean_in + viz_in, "output": free_clean_out + viz_out, "calls": 5},
        "free_sql_one_retry_each": {"input": one_retry_in + viz_in, "output": one_retry_out + viz_out, "calls": 7},
        "form_refused_then_free_sql": {"input": form_in + free_clean_in + viz_in, "output": form_out + free_clean_out + viz_out, "calls": 7},
        "split_two_parts_form_route": {"input": 2 * form_in + viz_in, "output": 2 * form_out + viz_out, "calls": 5},
    }


def main(argv: list[str]) -> int:
    """CLI entry point: runs `measure_all`, adds the route cost estimates, prints a table and, with --json PATH, writes the full results."""
    import logging

    logging.disable(logging.WARNING)  # the stand-in model call that stops the checker logs a warning per question
    results = measure_all()
    for reasoning in (0, 500):
        for label, price in (("cold", None), ("warm_cached_at_10pct", 0.1), ("warm_cached_at_50pct", 0.5)):
            results[f"route_costs_reasoning_{reasoning}_{label}"] = route_costs(results["summary"], reasoning, price)
    if "--json" in argv:
        out = Path(argv[argv.index("--json") + 1])
        out.write_text(json.dumps(results, indent=2, default=str))
    summary = results["summary"]
    print(f"{'call':36s} {'n':>3s} {'total':>7s} {'schema':>7s} {'system':>7s} {'user':>7s} {'stable':>7s} {'share':>6s} {'cache':>6s}")
    for call, entry in sorted(summary.items()):
        print(f"{call:36s} {entry['n']:3d} {entry['total_median']:7d} {entry['schema_tokens']:7d} {entry['system_tokens_median']:7d} "
              f"{entry['user_tokens_median']:7d} {entry.get('stable_prefix_median', 0):7d} {entry.get('stable_share_median', 0):6.2f} {entry.get('cacheable_median', 0):6d}")
    if results["errors"]:
        print("\nerrors:")
        for name, message in results["errors"].items():
            print(f"  {name}: {message}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

"""The separate SQL checker (`backend/llm_checker`) as the second method in the cross-check.

It writes its own SQL from the question and dataset metadata (own counting rules, a deterministic grain
check and a self-review), runs it read-only on the mounted cohort, and this module turns its result into the
same `Attempt` shape the referee already compares, so nothing downstream changes.

Choose it with SECUREQUERY_CHECKER=llm. By default it uses the model provider selected in the app. Set
CHECKER_PROVIDER (ollama or azure, see llm_checker/provider.py and .env.example) to use a different model for
the check, which makes the two methods more independent.
"""
import os
from dataclasses import dataclass
from typing import Callable, Iterable

import pandas as pd

from core import call_budget
from forge.agents import _tidy_units
from forge.contracts import AgentReply, Attempt, RunResult, Table
from llm_checker import CheckerResult, check_question
from sql_agent.result_builder import build_success_final_result
from sql_agent.state import QueryMetadata
from sql_agent.tools.database import use_dataset
from verification.sql_side import final_to_attempt

ModelCall = Callable[[str, str], str]
_COUNTED_BY = {"patients", "icu_stays", "patient_days", "percent", "value", "text"}
# The checker is told the expected shape (never any values), as the pandas checker is.
SHAPE_LINES = {
    "scalar": "Answer shape: a single value.",
    "table": "Answer shape: a table with one row per group.",
}


@dataclass(frozen=True)
class LlmSqlChecker:
    """Marks `cross_check`'s checker as the SQL checker instead of a pandas agent."""

    model: ModelCall


# Marks a model call that asks for the structured form (query_spec.Spec) instead of SQL.
SPEC_MARK = "[structured reading] "


def _json_safe(value):
    if value is None or isinstance(value, (str, bool, int)):
        return value
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    return None if number != number else (int(number) if number.is_integer() and abs(number) < 1e15 and isinstance(value, int) else number)


def spec_check_result(question: str, frame: pd.DataFrame, model: ModelCall, *, feedback=None,
                      conversation_history=None, scope_note=None):
    """The checker's first route for a long cohort question: read it as the structured form and compute it in pandas.

    Independent of the SQL agent twice over: the form is read again from the question with different wording, and the
    numbers come from pandas, not from the SQL compiler. Returns None whenever the question does not fit, so the free
    SQL checker runs as before. A retry round, a follow-up and a patient scope never use this route."""
    if os.getenv("SECUREQUERY_CHECKER_SPEC", "on").strip().lower() in {"off", "0", "false", "no"}:
        return None
    if feedback or conversation_history or scope_note:
        return None
    from llm_checker.agent import Candidate, CheckerResult
    from question.query_spec import (
        DoesNotFit, Spec, apply_question_hints, compile_spec, model_gave_up, spec_prompt, unsupported_question, use_spec_columns,
    )
    from question.query_spec_pandas import run_spec_pandas
    from question.understanding import needs_understanding

    if not needs_understanding(question) or unsupported_question(question):
        return None
    from sql_agent.config import logger
    from sql_agent.pydantic_warm import retry_after_build_race

    spec = None
    try:
        # The marker goes LAST so everything before it is identical to the SQL agent's request and shares its cache.
        system = spec_prompt(frame, question) + "\n" + SPEC_MARK + "Read the question on your own, as a second reader."
        memo = call_budget.memo()
        asked = ("checker_form", system, question)
        with use_spec_columns(frame.columns, question):  # the model call pins the form's column names to this dataset
            # The same request twice in one question (a rerun for the answer's shape) is answered from the first reply.
            reply = memo.get(asked) or retry_after_build_race(lambda: model(system, question))
        memo[asked] = reply
        spec = Spec.model_validate_json(reply)
        if model_gave_up(spec, question):
            logger.info("SPEC | checker: the model said the form cannot express this question")
            return None
        spec = apply_question_hints(spec, question, frame)
        compiled = compile_spec(spec, frame)
        table = run_spec_pandas(spec, frame)
        from sql_agent.agent import compiled_form_line

        logger.info("%s", compiled_form_line(spec).replace("SPEC | compiled", "SPEC | checker compiled", 1))
    except (DoesNotFit, ValueError, KeyError, TypeError) as exc:
        # The form holds only column names, operators and numbers from the question: safe to log, and the only way to
        # trace a refusal to the condition that caused it.
        form = "<none>"
        if spec is not None:
            try:
                form = spec.model_dump_json(exclude_defaults=True)
            except Exception:
                form = "<unavailable>"
        logger.info("SPEC | checker form does not fit: %s: %s | form=%s", type(exc).__name__, exc, form)
        return None
    records = [{name: _json_safe(value) for name, value in row.items()} for row in table.to_dict("records")]
    candidate = Candidate(
        analysis="Read the question as a structured form and computed it with pandas.",
        status="candidate", sql="-- computed with pandas from the structured reading of the question",
        grain="patient", unit=compiled.counted_by, key_columns=compiled.key_columns, n_column=compiled.n_column,
        assumptions=compiled.assumptions,
    )
    execution = {"status": "success", "columns": list(table.columns), "rows": records, "row_count": len(records),
                 "truncated": False}
    return CheckerResult(status="completed", attempts=1, candidate=candidate, execution=execution, diagnostics=[])


def app_model_call(model_provider: str) -> ModelCall:
    """A (system, user) -> JSON text call on the model provider selected in the app."""
    from llm_checker.agent import Candidate, GENERATE, SelfReview
    from sql_agent.agent import capped_model, create_chat_model
    from question.understanding import UNDERSTAND_SYSTEM

    def call(system: str, user: str) -> str:
        if SPEC_MARK in system:  # the question read as the small structured form
            from question.query_spec import Spec, spec_schema

            reply = capped_model(model_provider).with_structured_output(spec_schema()).invoke([("system", system), ("user", user)])
            return (reply if isinstance(reply, Spec) else Spec.model_validate(reply)).model_dump_json()
        if system == UNDERSTAND_SYSTEM:  # a plain-text reading of the question, not a structured reply
            reply = create_chat_model(model_provider).invoke([("system", system), ("user", user)])
            return str(getattr(reply, "content", reply) or "")
        schema = Candidate if system == GENERATE else SelfReview
        reply = capped_model(model_provider).with_structured_output(schema).invoke(
            [("system", system), ("user", user)]
        )
        return (reply if isinstance(reply, schema) else schema.model_validate(reply)).model_dump_json()

    return call


def make_llm_sql_checker(model_provider: str) -> LlmSqlChecker:
    """Builds the SQL checker. With CHECKER_PROVIDER set it uses that separately configured model (own endpoint and key); otherwise the app's own model."""
    if os.getenv("CHECKER_PROVIDER", "").strip():
        # A separately configured checker model (its own provider, endpoint and key).
        from llm_checker.provider import configure_model

        return LlmSqlChecker(configure_model()[2])
    return LlmSqlChecker(app_model_call(model_provider))


def _attempts() -> int:
    """Tries the SQL checker gets per round: the same number as the SQL writer (`MAX_GENERATION_ATTEMPTS`), so a query
    error, a failed check or an unusable reply costs the checker the same retries it costs the writer. Each try can cost
    a candidate call and a self-review call. SECUREQUERY_CHECKER_ATTEMPTS (1 to 5) overrides it."""
    try:
        from sql_agent.config import MAX_GENERATION_ATTEMPTS as same_as_the_writer
    except ImportError:  # pragma: no cover - run without backend/ on the path
        from backend.sql_agent.config import MAX_GENERATION_ATTEMPTS as same_as_the_writer
    try:
        return min(5, max(1, int(os.getenv("SECUREQUERY_CHECKER_ATTEMPTS", "") or same_as_the_writer)))
    except ValueError:
        return same_as_the_writer


def _counted_by(unit: str | None) -> str:
    word = _tidy_units({"unit": (unit or "").strip()})["unit"]
    word = {"days": "patient_days"}.get(word, word)
    return word if word in _COUNTED_BY else "value"


def _key_columns(columns: list[str], rows: list[dict]) -> list[str]:
    """Group labels are the text columns; the numbers are the values."""
    if len(rows) < 2 and len(columns) < 2:
        return []
    return [
        name for name in columns
        if rows and all(row.get(name) is None or isinstance(row.get(name), str) for row in rows)
    ]


def _failed(reason: str, code: str = "") -> Attempt:
    return Attempt(
        agent="checker", reply=AgentReply(code=code, unit="value"),
        run=RunResult(ok=False, error=f"SQL checker: {reason}"[:300]), columns_in_code=[],
    )


def result_to_attempt(result: CheckerResult, question: str, known_columns: Iterable[str]) -> Attempt:
    """Maps the SQL checker's outcome onto what the referee compares. Never raises."""
    candidate = result.candidate
    if result.status == "clarification_required":
        meaning = (candidate.clarification_question or "").strip() if candidate else ""
        return Attempt(
            agent="checker",
            reply=AgentReply(code="", unit="value", question_is_ambiguous=True, interpretations=[meaning] if meaning else []),
            run=RunResult(ok=True), columns_in_code=[],
        )
    if result.status != "completed" or candidate is None or not result.execution:
        return _failed(result.reason or "it could not produce a result.", candidate.sql if candidate and candidate.sql else "")
    execution = result.execution
    columns, rows = list(execution.get("columns") or []), list(execution.get("rows") or [])
    final = build_success_final_result(
        question=question, sql=candidate.sql, tables_used=["patients"],
        execution=execution, generation={"answer_title": question},
    )
    # Use the columns the checker declared; infer the group labels only when it declared none.
    declared = [name for name in candidate.key_columns if name in columns]
    n_column = candidate.n_column if candidate.n_column in columns else None
    final.metadata = QueryMetadata(
        sql=candidate.sql, verified=True, counted_by=_counted_by(candidate.unit),
        key_columns=declared or _key_columns(columns, rows), n_column=n_column,
        assumptions=[a[:300] for a in candidate.assumptions][:6],
    )
    return final_to_attempt(final, known_columns).model_copy(update={"agent": "checker"})


def drop_unmatched_count(writer: Attempt, checker: Attempt) -> Attempt:
    """The mirror of match_to_checker: when the checker returned a per-group count column and the writer did not,
    drop it from the checker's table so the two are compared on the same terms."""
    reply = checker.reply
    if not (reply.n_column and not writer.reply.n_column and isinstance(checker.run.answer, Table)):
        return checker
    keep = [name for name in checker.run.answer.columns if name != reply.n_column]
    table = Table(columns=keep, rows=[{k: row.get(k) for k in keep} for row in checker.run.answer.rows])
    return checker.model_copy(update={
        "run": checker.run.model_copy(update={"answer": table}),
        "reply": reply.model_copy(update={"n_column": None}),
    })


def match_to_checker(writer: Attempt, checker: Attempt) -> Attempt:
    """The SQL checker declares no per-group count column or percent denominator. When the writer does, drop them
    from the comparison so the two sides are compared on the same terms (groups and values still must agree)."""
    reply = writer.reply
    update: dict = {}
    if reply.n_column and not checker.reply.n_column and isinstance(writer.run.answer, Table):
        keep = [name for name in writer.run.answer.columns if name != reply.n_column]
        table = Table(columns=keep, rows=[{k: row.get(k) for k in keep} for row in writer.run.answer.rows])
        update["run"] = writer.run.model_copy(update={"answer": table})
        reply = reply.model_copy(update={"n_column": None})
    if reply.denominator != checker.reply.denominator and reply.unit == "percent" == checker.reply.unit:
        reply = reply.model_copy(update={"denominator": checker.reply.denominator})
    return writer.model_copy(update={"reply": reply, **update}) if update or reply is not writer.reply else writer


def checker_attempt(
    checker: LlmSqlChecker, question: str, frame: pd.DataFrame, dictionary: pd.DataFrame, feedback: str | None,
    shape: str | None = None,
    *,
    conversation_history: list[dict[str, str]] | None = None,
    scope_note: str | None = None,
) -> Attempt:
    """Run the independent checker and return its Attempt. A broken checker or an exhausted call budget gives a failed Attempt (a failed round), never an exception. `shape` asks for the writer's answer shape (scalar/table) when known."""
    try:
        asked = f"{question}\n\n{SHAPE_LINES[shape]}" if shape in SHAPE_LINES else question
        with use_dataset(frame, dictionary):
            result = spec_check_result(
                question, frame, checker.model, feedback=feedback,
                conversation_history=conversation_history, scope_note=scope_note,
            ) if shape is None or shape in SHAPE_LINES else None
            result = result or check_question(
                asked, checker.model, max_attempts=_attempts(), feedback=feedback,
                conversation_history=conversation_history, scope_note=scope_note,
                review_first=os.getenv("SECUREQUERY_CHECKER_REVIEW", "retry").strip().lower() == "always",
                understand=True,
            )
        return result_to_attempt(result, question, frame.columns)
    except call_budget.BudgetExceeded:
        return _failed(call_budget.BUDGET_MESSAGE)
    except Exception as exc:  # a broken checker is a failed round, never a crash
        return _failed(getattr(exc, "user_message", None) or f"it failed ({type(exc).__name__}).")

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


def app_model_call(model_provider: str) -> ModelCall:
    """A (system, user) -> JSON text call on the model provider selected in the app."""
    from llm_checker.agent import Candidate, GENERATE, SelfReview
    from sql_agent.agent import create_chat_model

    def call(system: str, user: str) -> str:
        schema = Candidate if system == GENERATE else SelfReview
        reply = create_chat_model(model_provider).with_structured_output(schema).invoke(
            [("system", system), ("user", user)]
        )
        return (reply if isinstance(reply, schema) else schema.model_validate(reply)).model_dump_json()

    return call


def make_llm_sql_checker(model_provider: str) -> LlmSqlChecker:
    if os.getenv("CHECKER_PROVIDER", "").strip():
        # A separately configured checker model (its own provider, endpoint and key).
        from llm_checker.provider import configure_model

        return LlmSqlChecker(configure_model()[2])
    return LlmSqlChecker(app_model_call(model_provider))


def _attempts() -> int:
    """Tries the SQL checker gets per round: its own grain check can reject a first draft and ask for a rewrite.
    SECUREQUERY_CHECKER_ATTEMPTS (1 to 3, default 2); each try costs a candidate call and a self-review call."""
    try:
        return min(3, max(1, int(os.getenv("SECUREQUERY_CHECKER_ATTEMPTS", "2"))))
    except ValueError:
        return 2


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
    try:
        asked = f"{question}\n\n{SHAPE_LINES[shape]}" if shape in SHAPE_LINES else question
        with use_dataset(frame, dictionary):
            result = check_question(
                asked, checker.model, max_attempts=_attempts(), feedback=feedback,
                conversation_history=conversation_history, scope_note=scope_note,
                review_first=os.getenv("SECUREQUERY_CHECKER_REVIEW", "retry").strip().lower() == "always",
            )
        return result_to_attempt(result, question, frame.columns)
    except Exception as exc:  # a broken checker is a failed round, never a crash
        return _failed(f"it failed ({type(exc).__name__}).")

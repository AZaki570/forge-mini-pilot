"""Experimental engine: answer a question with the forge pipeline instead of the LangGraph SQL agent.

Select it with SECUREQUERY_ENGINE=forge in the backend environment (default: sql_agent). The forge writer and
checker are both pandas code written by the model provider you selected; the plain-code referee compares them.
The result is mapped to the same `FinalResult` the web app already shows, including the cannot-verify
diagnostics. Not complete yet: see ENGINE_LIMITS.
"""
import os

import pandas as pd

from forge.agents import make_checker, make_writer
from forge.contracts import Answer, Table
from forge.pipeline import ask
from forge.prep import parse_dictionary
from sql_agent.result_builder import (
    build_clarification_final_result,
    build_error_final_result,
    build_success_final_result,
)
from sql_agent.state import CrossCheck, FinalResult, QueryMetadata
from verification.checker_llm import checker_llm
from verification.explain import EXPLANATIONS, SUGGESTIONS, method_report

ENGINE_ENV = "SECUREQUERY_ENGINE"
CANNOT_VERIFY = "I couldn't verify this answer."
# Shown on a failed check, so nobody assumes this is the usual SQL agent.
FORGE_NOTE = (
    "This answer came from the forge pipeline (experimental): a pandas writer and an independent pandas checker, "
    "both written by the model provider you selected, compared by plain code. It has no SQL agent, so a "
    "disagreement means the two pandas calculations read your question differently or one of them failed."
)
ENGINE_LIMITS = (
    "Not complete: follow-up questions do not see the earlier conversation, answers cannot be rated or saved as "
    "examples, and the code tab shows pandas code (as comments) instead of SQL."
)


def forge_enabled() -> bool:
    """True when SECUREQUERY_ENGINE=forge: questions go through the forge engine instead of the SQL agent."""
    return os.getenv(ENGINE_ENV, "sql_agent").strip().lower() == "forge"


def _commented(code: str) -> str:
    """The pandas code as SQL-tab text: every line commented, so nothing tries to format it as SQL."""
    lines = ["-- Written in pandas by the forge pipeline (not SQL):"] + [f"-- {line}" for line in code.splitlines()]
    return "\n".join(lines)


def _success(question: str, answer: Answer) -> FinalResult:
    value = answer.answer
    if isinstance(value, Table):
        columns, rows = value.columns, [dict(row) for row in value.rows]
    else:
        columns, rows = ["answer"], [{"answer": value}]
    result = build_success_final_result(
        question=question,
        sql=_commented(answer.code or ""),
        tables_used=["patients"],
        execution={"status": "success", "columns": columns, "rows": rows, "row_count": len(rows), "truncated": False},
        generation={"answer_title": question, "assumptions": ["Answered by the forge pipeline (pandas). Experimental."]},
    )
    result.metadata.cross_check = CrossCheck(status="agreed", rounds=answer.attempts)
    return result


def _cannot_verify(question: str, answer: Answer) -> FinalResult:
    category = answer.category if answer.category in EXPLANATIONS else "values"
    methods = []
    if answer.writer is not None:
        methods.append(method_report(answer.writer, "pandas_writer"))
    if answer.checker is not None:
        methods.append(method_report(answer.checker, "pandas_check"))
    result = build_error_final_result(question=question, error=CANNOT_VERIFY)
    result.metadata = QueryMetadata(
        cross_check=CrossCheck(
            status="disagreed",
            reason=EXPLANATIONS[category],
            rounds=answer.attempts,
            category=category,
            explanation=EXPLANATIONS[category],
            methods=methods,
            suggestions=SUGGESTIONS.get(category, SUGGESTIONS["values"]),
            note=FORGE_NOTE,
        )
    )
    return result


def run_forge_pipeline(question: str, frame: pd.DataFrame, dictionary: pd.DataFrame, model_provider: str) -> FinalResult:
    """Never raises: a failure becomes an error result like every other path."""
    try:
        llm = checker_llm(model_provider)
        answer = ask(question, frame, parse_dictionary(dictionary), make_writer(llm), make_checker(llm))
    except Exception as exc:
        return build_error_final_result(
            question=question, error=f"The request could not be completed ({type(exc).__name__})."
        )
    if answer.status == "pass":
        return _success(question, answer)
    if answer.status == "unclear":
        return build_clarification_final_result(
            question=question, clarification_question=answer.message, generation={}
        )
    return _cannot_verify(question, answer)

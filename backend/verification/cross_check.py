"""Independent second check between the SQL agent and the clinician.

Each round: the SQL agent answers, the pandas checker answers the same question from the
dataset brief, and the forge referee compares them. Agreement returns the SQL agent's
result marked "agreed". Disagreement retries with value-free feedback; after the last
round the clinician gets "I couldn't verify this answer" and no numbers.
"""
from typing import Callable

import pandas as pd

from forge.agents import shaped
from forge.brief import build_brief, dataset_facts
from forge.contracts import Agent
from forge.pipeline import CLARIFY_MESSAGE, _attempt as checker_attempt
from forge.prep import parse_dictionary
from forge.referee import referee
from forge.sandbox import Sandbox
from sql_agent.config import logger
from sql_agent.result_builder import build_clarification_final_result, build_error_final_result
from sql_agent.state import CrossCheck, FinalResult, QueryMetadata
from verification.sql_side import final_to_attempt, shape_of

CANNOT_VERIFY = "I couldn't verify this answer."
CLINICIAN_REASONS = {
    "unit": "Two independent checks counted different things (for example patients vs. ICU days).",
    "denominator": "Two independent checks used different denominators for the percentage.",
    "shape": "Two independent checks gave different kinds of answer.",
    "groups": "Two independent checks found different groups.",
    "counts": "Two independent checks counted different numbers of patients in a group.",
    "values": "Two independent checks got different results.",
    "columns": "Two independent checks used different data.",
    "sanity": "The result is outside what is possible for this data.",
    "failed_run": "One of the checks could not run.",
}


def _mark(result: FinalResult, cross: CrossCheck) -> FinalResult:
    if result.metadata is None:
        result.metadata = QueryMetadata()
    result.metadata.cross_check = cross
    logger.info("CROSS CHECK | status=%s rounds=%s", cross.status, cross.rounds)
    return result


def cross_check(
    question: str,
    *,
    frame: pd.DataFrame,
    dictionary: pd.DataFrame,
    run_sql_agent: Callable[[str | None], FinalResult],
    checker: Agent,
    max_rounds: int = 3,
) -> FinalResult:
    columns = parse_dictionary(dictionary)
    brief = build_brief(frame, columns)
    facts = dataset_facts(frame, columns)
    sandbox = Sandbox(frame)
    feedback: str | None = None
    final = verdict = None

    for round_number in range(1, max_rounds + 1):
        try:
            final = run_sql_agent(feedback)
        except Exception as exc:  # the SQL agent normally handles its own errors; never crash here
            error = build_error_final_result(question=question, error=f"The request could not be completed ({type(exc).__name__}).")
            return _mark(error, CrossCheck(status="not_checked", rounds=round_number))
        if final.status in ("clarification_required", "error"):
            return _mark(final, CrossCheck(status="not_checked", rounds=round_number))

        writer = final_to_attempt(final, frame.columns)
        checker_side = checker_attempt("checker", shaped(checker, shape_of(final)), question, brief, feedback,
                                       sandbox, frame)
        verdict = referee(writer, checker_side, facts)

        if verdict.status == "pass":
            return _mark(final, CrossCheck(status="agreed", rounds=round_number))
        if verdict.status == "unclear":
            lines = "\n".join(f"- {meaning}" for meaning in verdict.interpretations)
            clarify = build_clarification_final_result(
                question=question, clarification_question=f"{CLARIFY_MESSAGE}\n{lines}",
                generation={}, task_type=final.task_type or "sql_only")
            return _mark(clarify, CrossCheck(status="not_checked", rounds=round_number,
                                             interpretations=verdict.interpretations))
        feedback = verdict.feedback

    result = build_error_final_result(
        question=question, error=CANNOT_VERIFY, sql=final.metadata.sql if final.metadata else None,
        task_type=final.task_type or "sql_only")
    reason = CLINICIAN_REASONS.get(verdict.category, CLINICIAN_REASONS["values"])
    return _mark(result, CrossCheck(status="disagreed", reason=reason, rounds=max_rounds))

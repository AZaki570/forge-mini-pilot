"""Independent second check between the SQL agent and the clinician.

Each round: the SQL agent answers, the pandas checker answers the same question from the
dataset brief, and the forge referee compares them. Agreement returns the SQL agent's
result marked "agreed". Disagreement retries with value-free feedback; after the last
round the clinician gets "I couldn't verify this answer" and no numbers.
"""
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

import pandas as pd

from forge.agents import shaped
from forge.brief import build_brief, dataset_facts
from forge.contracts import Agent, Attempt, Table
from forge.pipeline import CLARIFY_MESSAGE, _attempt as checker_attempt
from forge.prep import parse_dictionary
from forge.referee import referee
from forge.sandbox import Sandbox
from sql_agent.config import logger
from sql_agent.result_builder import build_clarification_final_result, build_error_final_result
from sql_agent.state import CrossCheck, FinalResult, QueryMetadata
from verification.explain import (
    ARCHITECTURE_NOTE, EXPLANATIONS, SQL_CHECKER_NOTE, SUGGESTIONS, method_report, round_report,
)
from verification.settings import debug_output_enabled
from verification.llm_checker_side import LlmSqlChecker, checker_attempt as llm_checker_attempt, match_to_checker
from verification.sql_side import final_to_attempt, shape_of

CANNOT_VERIFY = "I couldn't verify this answer."
CANNOT_ANSWER = "I can't answer this question right now. Try rephrasing it or asking something more specific."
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


def _describe(attempt) -> str:
    """What one side produced, in structure only: kind of answer, unit, grouping and number of rows. Never values,
    labels, SQL or column names."""
    answer, reply = attempt.run.answer, attempt.reply
    unit = reply.unit
    if hasattr(answer, "rows"):
        return (f"a table of {len(answer.rows)} rows grouped by {len(reply.key_columns)} column(s), "
                f"{'with' if reply.n_column else 'without'} a per-group count, in {unit}")
    out = f"a single value in {unit}"
    if unit == "percent" and reply.denominator:
        out += f", out of {reply.denominator}"
    return out


def _number(attempt):
    answer = attempt.run.answer
    return answer if isinstance(answer, (int, float)) and not isinstance(answer, bool) else None


def _relation(mine, theirs) -> str:
    """For two single numbers: which is larger and by how much, in coarse words. No digits from either answer."""
    a, b = _number(mine), _number(theirs)
    if a is None or b is None or a == b:
        return ""
    larger, smaller = max(abs(a), abs(b)), min(abs(a), abs(b))
    gap = "by a wide margin (more than double)" if smaller == 0 or larger / smaller > 2 else (
        "slightly (under 10%)" if (larger - smaller) / larger < 0.1 else "moderately")
    side = "larger" if a > b else "smaller"
    advice = (
        "A larger result than the other check usually means rows were counted where distinct patients were needed, "
        "a filter was missed, or a patient was counted on every day. "
        if a > b else
        "A smaller result than the other check usually means an extra filter, an inner join or a deduplication "
        "that dropped rows, or counting only one kind of day. "
    )
    if gap.startswith("slightly"):
        advice = "A small gap usually means a different rounding, a boundary such as >= versus >, or how blanks were treated. "
    return f"Your number is {side} than the other check's {gap}. {advice}"


def _assumptions(attempt) -> str:
    items = [a.strip()[:160] for a in attempt.reply.assumptions if a and a.strip()][:3]
    return "; ".join(items)


GUIDE = {
    "values": "Re-derive the answer step by step: the population, the counting grain (one row is one ICU day, a person is a distinct patient), the filters, and the denominator.",
    "unit": "Decide what the question counts: patients (distinct people), ICU stays, or ICU days (rows), and state it as the unit.",
    "groups": "Check how the groups are formed: the band edges and labels, how blanks are grouped, and whether every group that exists is listed.",
    "counts": "Check the per-group count: it must be the number of units in the answer's unit that have a recorded value for the measure in that group.",
    "denominator": "Decide what the percent is out of (patients, ICU stays or days) and use the same grain in the numerator and the denominator.",
    "shape": "Return the shape the question asks for: a single value, or a table with the grouping columns and a per-group count declared.",
    "sanity": "A value is outside what is possible for this data. Re-check the grain and the filters.",
}


def side_feedback(verdict, mine, theirs) -> str:
    """What to reconsider, for one side. It describes how the two answers differ in kind (what each produced, which is
    larger and roughly by how much, and the stated assumptions of each) without the numbers, the SQL, the group labels
    or the column names, so the two agents stay independent."""
    parts = [
        verdict.feedback,
        f"Your last answer was {_describe(mine)}. The other check's last answer was {_describe(theirs)}.",
    ]
    if verdict.category in ("values", "counts"):
        parts.append(_relation(mine, theirs))
    theirs_says, mine_says = _assumptions(theirs), _assumptions(mine)
    if theirs_says:
        parts.append(f"The other check assumed: {theirs_says}.")
    if mine_says:
        parts.append(f"You assumed: {mine_says}.")
    parts.append(GUIDE.get(verdict.category, ""))
    return " ".join(p.strip() for p in parts if p and p.strip())


def cross_check(
    question: str,
    *,
    frame: pd.DataFrame,
    dictionary: pd.DataFrame,
    run_sql_agent: Callable[[str | None], FinalResult],
    checker: Agent | LlmSqlChecker,
    max_rounds: int = 3,
    conversation_history: list[dict[str, str]] | None = None,
    scope_note: str | None = None,
    on_status: Callable[[str], None] | None = None,
) -> FinalResult:
    def say(text: str) -> None:
        if on_status:
            try:
                on_status(text)
            except Exception:  # status text is cosmetic; never break the check over it
                pass

    columns = parse_dictionary(dictionary)
    brief = build_brief(frame, columns)
    facts = dataset_facts(frame, columns)
    sandbox = Sandbox(frame)
    feedback: str | None = None  # for the SQL agent
    checker_feedback: str | None = None
    final = verdict = writer = checker_side = None
    rounds_log = []
    sql_checker = isinstance(checker, LlmSqlChecker)
    checker_kind, checker_label = ("sql_check", "SQL checker") if sql_checker else ("pandas_check", "pandas check")

    def run_checker(feedback_for_checker: str | None, shape: str | None) -> Attempt:
        if sql_checker:
            return llm_checker_attempt(checker, question, frame, dictionary, feedback_for_checker, shape,
                                       conversation_history=conversation_history, scope_note=scope_note)
        shaped_checker = shaped(checker, shape) if shape else checker
        return checker_attempt("checker", shaped_checker, question, brief, feedback_for_checker, sandbox, frame)

    previous_shape: str | None = None
    # After a round where only one side's code failed to run, the other side's answer is still good: only the failed
    # side is run again (saving a full model call), and the two are compared again.
    rerun_writer = rerun_checker = True
    for round_number in range(1, max_rounds + 1):
        say("Writing the SQL and running an independent check…" if round_number == 1 else
            f"The two methods disagreed. Retrying with feedback (round {round_number} of {max_rounds})…"
            if rerun_writer and rerun_checker else
            f"One check could not run. Retrying only that one (round {round_number} of {max_rounds})…")
        # The SQL agent and the checker never read each other's output, so they run at the same time. The checker
        # is told the answer shape the SQL agent produced on the last round (none on the first), and is re-run once
        # with the right shape if its answer came back in the other one.
        with ThreadPoolExecutor(max_workers=2) as pool:
            checker_future = pool.submit(run_checker, checker_feedback, previous_shape) if rerun_checker else None
            writer_future = pool.submit(run_sql_agent, feedback) if rerun_writer else None
            if writer_future is not None:
                try:
                    final = writer_future.result()
                except Exception as exc:  # the SQL agent normally handles its own errors; never crash here
                    error = build_error_final_result(question=question, error=f"The request could not be completed ({type(exc).__name__}).")
                    return _mark(error, CrossCheck(status="not_checked", rounds=round_number))
                if final.status in ("clarification_required", "error"):
                    return _mark(final, CrossCheck(status="not_checked", rounds=round_number))
            if checker_future is not None:
                checker_side = checker_future.result()

        say("Comparing the two answers…")
        writer = final_to_attempt(final, frame.columns)
        shape = shape_of(final)
        previous_shape = shape
        if checker_side.run.ok and (isinstance(checker_side.run.answer, Table) != (shape == "table")):
            checker_side = run_checker(checker_feedback, shape)
        if sql_checker:
            verdict = referee(match_to_checker(writer, checker_side), checker_side, facts)
        else:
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
        rounds_log.append(round_report(round_number, verdict.category, writer, checker_side, checker_label,
                                       verdict.reason if verdict.category == "shape" else None))
        feedback = side_feedback(verdict, writer, checker_side) if verdict.feedback else verdict.feedback
        checker_feedback = side_feedback(verdict, checker_side, writer) if verdict.feedback else verdict.feedback
        rerun_writer = rerun_checker = True
        if verdict.category == "failed_run" and writer.run.ok != checker_side.run.ok:
            rerun_writer, rerun_checker = not writer.run.ok, not checker_side.run.ok

    # No more rounds and the two methods still disagree: the answer is withheld. With SECUREQUERY_DEBUG on the
    # clinician sees what happened; otherwise only a short, generic message (no SQL, no method details).
    if not debug_output_enabled():
        result = build_error_final_result(question=question, error=CANNOT_ANSWER, task_type=final.task_type or "sql_only")
        return _mark(result, CrossCheck(status="disagreed", reason=CANNOT_ANSWER, rounds=max_rounds))
    result = build_error_final_result(
        question=question, error=CANNOT_VERIFY, sql=final.metadata.sql if final.metadata else None,
        task_type=final.task_type or "sql_only")
    reason = CLINICIAN_REASONS.get(verdict.category, CLINICIAN_REASONS["values"])
    category = verdict.category if verdict.category in EXPLANATIONS else "values"
    cross = CrossCheck(
        status="disagreed",
        reason=reason,
        rounds=max_rounds,
        category=category,
        explanation=EXPLANATIONS[category] + (f" Detail: {verdict.reason}" if category == "shape" else ""),
        # What each method did on the last round: names, counts and code, never result values.
        methods=[method_report(writer, "sql_agent"), method_report(checker_side, checker_kind)],
        attempts=rounds_log,
        suggestions=[
            tip.replace("Show pandas code", "Show the checker's code") if sql_checker else tip
            for tip in SUGGESTIONS.get(category, SUGGESTIONS["values"])
        ],
        note=SQL_CHECKER_NOTE if sql_checker else ARCHITECTURE_NOTE,
    )
    return _mark(result, cross)

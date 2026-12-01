"""Independent second check between the SQL agent and the clinician.

Each round: the SQL agent answers, the pandas checker answers the same question from the
dataset brief, and the forge referee compares them. Agreement returns the SQL agent's
result marked "agreed". Disagreement retries with value-free feedback; after the last
round the clinician gets "I couldn't verify this answer" and no numbers.
"""
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

import pandas as pd

from core import call_budget
from forge.agents import shaped
from forge.brief import build_brief, dataset_facts
from forge.contracts import Agent, Attempt, Table
from forge.pipeline import _attempt as checker_attempt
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
from verification.llm_checker_side import LlmSqlChecker, checker_attempt as llm_checker_attempt, drop_unmatched_count, match_to_checker
from verification.sql_side import final_to_attempt, shape_of

CANNOT_VERIFY = "I couldn't verify this answer."
CANNOT_ANSWER = "I can't answer this question right now. Try rephrasing it or asking something more specific."
CLINICIAN_REASONS = {
    "unit": "Two independent checks counted different things (for example patients vs. ICU days).",
    "denominator": "Two independent checks used different denominators for the percentage.",
    "shape": "Two independent checks gave different kinds of answer.",
    "groups": "The two methods returned different groups: one included groups the other left out.",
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


def _table_shape(attempt):
    answer = attempt.run.answer
    if not hasattr(answer, "rows"):
        return None
    reply = attempt.reply
    names = [c for c in answer.columns if c not in reply.key_columns and c != reply.n_column]
    return len(answer.rows), len(answer.columns), len(names)


def _scale(attempt):
    """Largest absolute measure in an answer (never reported), to tell a 0-1 fraction from a 0-100 percent."""
    answer, reply = attempt.run.answer, attempt.reply
    if hasattr(answer, "rows"):
        cells = [row.get(c) for row in answer.rows for c in answer.columns
                 if c not in reply.key_columns and c != reply.n_column]
    else:
        cells = [answer]
    nums = [abs(v) for v in cells if isinstance(v, (int, float)) and not isinstance(v, bool)]
    return max(nums) if nums else None


def _kinds_of_difference(mine, theirs) -> str:
    """What KIND of difference there is between two answers, in words: group set, row count, scale, a measure or a
    column one side has and the other lacks. Never a value, a label, a column name or SQL."""
    out = []
    a, b = _table_shape(mine), _table_shape(theirs)
    if a and b:
        if a[0] != b[0]:
            out.append(f"Your table has {'more' if a[0] > b[0] else 'fewer'} rows (groups) than the other check's: "
                       "a filter or cohort condition was probably applied by only one of you, or a group was lost in a join.")
        if a[2] != b[2]:
            out.append(f"Your table has {'more' if a[2] > b[2] else 'fewer'} measure columns than the other check's"
                       + (": one measure the other result reports is missing from yours." if a[2] < b[2]
                          else ": your result has a measure the other does not; make sure every measure the question asks for is present and no extra one is needed."))
        elif a[1] != b[1]:
            out.append("One result has a column (such as a per-group count) that the other result does not.")
    sa, sb = _scale(mine), _scale(theirs)
    if sa is not None and sb is not None and min(sa, sb) > 0 and 50 <= max(sa, sb) / min(sa, sb) <= 200 and min(sa, sb) <= 1.0:
        out.append("One result looks like a 0 to 100 percent while the other looks like a 0 to 1 fraction: "
                   + ("yours is the fraction; multiply by 100 for a percent." if sa < sb else "yours is on the 0 to 100 scale; check the other is not a fraction by definition of the question."))
    return " ".join(out)


GUIDE = {
    "values": "Re-derive the answer step by step: the population, the counting grain (one row is one ICU day, a person is a distinct patient), the filters, and the denominator.",
    "unit": "Decide what the question counts: patients (distinct people), ICU stays, or ICU days (rows), and state it as the unit.",
    "groups": "Compare which patients or days each group is built from: apply every cohort condition in the question exactly once, before grouping, to every measure; also check band edges, how blanks are grouped, and that every group that exists is listed.",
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
    if verdict.category in ("groups", "counts", "values", "shape", "unit", "sanity"):
        parts.append(_kinds_of_difference(mine, theirs))
    theirs_says, mine_says = _assumptions(theirs), _assumptions(mine)
    if theirs_says:
        parts.append(f"The other check assumed: {theirs_says}.")
    if mine_says:
        parts.append(f"You assumed: {mine_says}.")
    parts.append(GUIDE.get(verdict.category, ""))
    return " ".join(p.strip() for p in parts if p and p.strip())


BUDGET_SUGGESTIONS = [
    "Ask a simpler question, or one group or measure at a time.",
    "Split a long question into separate questions; each one gets its own checked answer.",
]


def _stop_on_repeats() -> bool:
    """SECUREQUERY_CROSS_CHECK_STOP_REPEATS (default on): a round that fails the same way as the one before it ends the
    check instead of spending another round. off, 0, false or no runs every round up to the maximum."""
    return os.getenv("SECUREQUERY_CROSS_CHECK_STOP_REPEATS", "on").strip().lower() not in {"off", "0", "false", "no"}


def _shared_groups_answer(final, writer, checker_side, facts, sql_checker, rounds_run):
    """The writer's answer cut down to the groups both methods produced, when those agree; None otherwise."""
    from forge.tables import agreed_on_shared_groups

    if final.status != "success" or final.data is None or not (writer.run.ok and checker_side.run.ok):
        return None
    try:
        if sql_checker:
            matched = match_to_checker(writer, checker_side)
            found = agreed_on_shared_groups(matched, drop_unmatched_count(matched, checker_side), facts)
        else:
            found = agreed_on_shared_groups(writer, checker_side, facts)
    except Exception:  # noqa: BLE001 - a partial answer is a bonus; the normal outcome follows
        return None
    if found is None:
        return None
    kept, only_writer, only_checker = found
    final.data.rows = [final.data.rows[index] for index in kept]
    final.data.row_count = len(final.data.rows)
    left_out = only_writer + only_checker
    note = (f"The two methods agreed on {len(kept)} {'group' if len(kept) == 1 else 'groups'} but not on which groups "
            f"exist ({left_out} only one method produced), so only the groups both produced are shown.")
    if final.metadata is not None:
        final.metadata.assumptions = [note, *final.metadata.assumptions]
        if final.metadata.how_computed is not None:
            final.metadata.how_computed.assumptions = [note, *final.metadata.how_computed.assumptions]
    return _mark(final, CrossCheck(status="agreed", rounds=rounds_run, reason=note))


def _out_of_budget(question: str, rounds: int, task_type: str | None) -> FinalResult:
    """The question used up its model-call budget: no checked answer, and no further rounds."""
    result = build_error_final_result(question=question, error=call_budget.BUDGET_MESSAGE, task_type=task_type or "both")
    return _mark(result, CrossCheck(
        status="disagreed", reason=call_budget.BUDGET_MESSAGE, rounds=rounds, category="failed_run",
        explanation=call_budget.BUDGET_MESSAGE, suggestions=list(BUDGET_SUGGESTIONS),
    ))


def _code_of(attempt) -> str:
    """An attempt's code with spacing and case ignored, to tell whether a side changed its answer between rounds."""
    return " ".join(str(getattr(attempt.reply, "code", "") or "").lower().split())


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
    """Answer a question with two independent methods and only return an answer both agree on.

    Each round runs the writer (`run_sql_agent`, taking value-free feedback) and the checker at the same time, converts both
    to forge Attempts, and lets the referee compare them. Returns the writer's FinalResult marked `agreed`; a clarification
    (from either side or an `unclear` verdict) or error passed through as `not_checked`; or, after `max_rounds` (or an early
    stop when feedback changed nothing or the same failure repeated), an error result marked `disagreed` with the answer
    withheld. A spent call budget gives an error result too. Feedback to each side never contains result values.
    `on_status` receives short progress lines and may raise; errors in it are ignored.
    """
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
    last_fingerprint: tuple[str, str] | None = None
    last_signature: tuple | None = None
    rounds_run = 0
    for round_number in range(1, max_rounds + 1):
        rounds_run = round_number
        say("Writing the SQL and running an independent check…" if round_number == 1 else
            f"The two methods disagreed. Retrying with feedback (round {round_number} of {max_rounds})…"
            if rerun_writer and rerun_checker else
            f"One check could not run. Retrying only that one (round {round_number} of {max_rounds})…")
        # The SQL agent and the checker never read each other's output, so they run at the same time. The checker
        # is told the answer shape the SQL agent produced on the last round (none on the first), and is re-run once
        # with the right shape if its answer came back in the other one.
        # When the SQL agent fails for good, the checker's answer is worthless: `stop` makes its next model call refuse,
        # and the pool is left without waiting, so the failed question neither waits for nor pays for the other side.
        stop = threading.Event()
        pool = ThreadPoolExecutor(max_workers=2)

        def stoppable_checker(feedback_for_checker, shape_asked):
            with call_budget.stoppable(stop):
                return run_checker(feedback_for_checker, shape_asked)

        try:
            # call_budget.bind runs each side in a copy of this context, so both count against the same question budget
            checker_future = pool.submit(call_budget.bind(stoppable_checker), checker_feedback, previous_shape) if rerun_checker else None
            writer_future = pool.submit(call_budget.bind(run_sql_agent), feedback) if rerun_writer else None
            if writer_future is not None:
                try:
                    final = writer_future.result()
                except call_budget.BudgetExceeded:
                    return _out_of_budget(question, round_number, None)
                except Exception as exc:  # the SQL agent normally handles its own errors; never crash here
                    error = build_error_final_result(question=question, error=f"The request could not be completed ({type(exc).__name__}).")
                    return _mark(error, CrossCheck(status="not_checked", rounds=round_number))
                if call_budget.exhausted():
                    return _out_of_budget(question, round_number, final.task_type)
                if final.status in ("clarification_required", "error"):
                    return _mark(final, CrossCheck(status="not_checked", rounds=round_number))
            if checker_future is not None:
                try:
                    checker_side = checker_future.result()
                except call_budget.BudgetExceeded:
                    return _out_of_budget(question, round_number, final.task_type if final else None)
        finally:
            stop.set()  # a no-op once both sides are done
            pool.shutdown(wait=False, cancel_futures=True)

        if call_budget.exhausted():  # either side ran out of model calls: the answer cannot be checked
            return _out_of_budget(question, round_number, final.task_type if final else None)

        say("Comparing the two answers…")
        writer = final_to_attempt(final, frame.columns)
        shape = shape_of(final)
        previous_shape = shape
        if checker_side.run.ok and (isinstance(checker_side.run.answer, Table) != (shape == "table")):
            checker_side = run_checker(checker_feedback, shape)
            if call_budget.exhausted():
                return _out_of_budget(question, round_number, final.task_type)
        if sql_checker:
            matched_writer = match_to_checker(writer, checker_side)
            verdict = referee(matched_writer, drop_unmatched_count(matched_writer, checker_side), facts)
        else:
            verdict = referee(writer, checker_side, facts)

        if verdict.status == "pass":
            return _mark(final, CrossCheck(status="agreed", rounds=round_number))
        if verdict.status == "unclear":
            clarify = build_clarification_final_result(
                question=question, clarification_question=verdict.interpretations,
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
        # If feedback changed nothing (both sides wrote exactly the same code as the round before), another round
        # would only repeat itself: stop now instead of spending a full round of model calls.
        fingerprint = (_code_of(writer), _code_of(checker_side))
        if round_number >= 2 and fingerprint == last_fingerprint and all(fingerprint):
            break
        last_fingerprint = fingerprint
        # The same kind of failure twice in a row (same category, and for a failed run the same side failing) means the
        # feedback is not helping: stop here instead of spending the last round on it.
        signature = (verdict.category, writer.run.ok, checker_side.run.ok)
        if _stop_on_repeats() and round_number >= 2 and signature == last_signature:
            logger.info("CROSS CHECK | round %s failed the same way as the one before (%s); stopping", round_number, verdict.category)
            break
        last_signature = signature

    # The methods disagree only about which groups exist: the groups both produced agree in every value, so those rows are
    # verified and shown; the rest are said to be left out.
    if verdict.category == "groups":
        shared = _shared_groups_answer(final, writer, checker_side, facts, sql_checker, rounds_run)
        if shared is not None:
            return shared

    # No more rounds and the two methods still disagree: the answer is withheld. With SECUREQUERY_DEBUG on the
    # clinician sees what happened; otherwise only a short, generic message (no SQL, no method details).
    if not debug_output_enabled():
        result = build_error_final_result(question=question, error=CANNOT_ANSWER, task_type=final.task_type or "sql_only")
        return _mark(result, CrossCheck(status="disagreed", reason=CANNOT_ANSWER, rounds=rounds_run))
    result = build_error_final_result(
        question=question, error=CANNOT_VERIFY, sql=final.metadata.sql if final.metadata else None,
        task_type=final.task_type or "sql_only")
    reason = CLINICIAN_REASONS.get(verdict.category, CLINICIAN_REASONS["values"])
    category = verdict.category if verdict.category in EXPLANATIONS else "values"
    cross = CrossCheck(
        status="disagreed",
        reason=reason,
        rounds=rounds_run,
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

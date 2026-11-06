"""Plain-code referee: decides whether the writer and checker results can be trusted. No LLM.

Every retry verdict carries two texts: `reason` (full detail, for the clinician) and `feedback`
(for the agents). Feedback never contains answers or error messages, because those can quote
patient values, and never tells the checker what the writer got.
"""
import math

from forge.contracts import Attempt, Scalar, Table, Verdict
from forge.tables import FEEDBACK as TABLE_FEEDBACK, compare_tables

REL_TOL = 1e-3
ABS_TOL = 0.051  # allows rounding to 1 decimal place
ABS_TOL_SHARE = 0.05  # but never more than 5% of the answer, so small values must really agree
COUNT_UNITS = {"patients", "icu_stays", "days"}

# Sandbox and pipeline messages that are written by our code, not copied from the data.
SAFE_ERROR_PREFIXES = ("Unsafe code", "answer is", "answer must be", "code timed out",
                       "code did not set", "code crashed", "Agent error")


def _is_number(value: Scalar | None) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _answers_agree(a: Scalar | None, b: Scalar | None, unit: str) -> bool:
    if _is_number(a) and _is_number(b):
        if unit in COUNT_UNITS:
            return a == b
        abs_tol = min(ABS_TOL, ABS_TOL_SHARE * max(abs(a), abs(b)))
        return math.isclose(a, b, rel_tol=REL_TOL, abs_tol=abs_tol)
    if isinstance(a, str) and isinstance(b, str):
        return a.strip().lower() == b.strip().lower()
    return type(a) is type(b) and a == b


def _safe_error(error: str | None) -> str:
    error = error or "unknown error"
    if error.startswith(SAFE_ERROR_PREFIXES):
        return error[:300]
    return f"{error.split(':')[0]} (details withheld so no patient values are shared)"


def _is_count(value: Scalar | None, limit: int) -> bool:
    return _is_number(value) and float(value).is_integer() and 0 <= value <= limit


def _sanity_problem(attempt: Attempt, facts: dict) -> str | None:
    """Returns a problem description that never includes the answer itself."""
    answer, unit = attempt.run.answer, attempt.reply.unit
    blank = sorted(set(attempt.columns_in_code) & facts.get("blank_columns", set()))
    if blank:
        return f"column {', '.join(blank)} has no recorded values"
    if unit == "patients" and not _is_count(answer, facts["n_patients"]):
        return f"a patient count must be a whole number from 0 to {facts['n_patients']}"
    if unit == "icu_stays" and not _is_count(answer, facts["n_stays"]):
        return f"an ICU stay count must be a whole number from 0 to {facts['n_stays']}"
    if unit == "days" and not _is_count(answer, facts["n_rows"]):
        return f"a day count must be a whole number from 0 to {facts['n_rows']}"
    if unit == "percent" and not (_is_number(answer) and 0 <= answer <= 100):
        return "a percent must be from 0 to 100"
    if unit == "text" and not isinstance(answer, str):
        return "expected a text answer"
    if unit == "value":
        if not _is_number(answer):
            return "expected a number"
        ranged = [c for c in attempt.columns_in_code
                  if c not in facts["id_columns"] and c in facts["ranges"]]
        if len(ranged) == 1:
            low, high = facts["ranges"][ranged[0]]
            if not low <= answer <= high:
                return f"the answer is outside the valid range of {ranged[0]} ({low:g} to {high:g})"
    return None


def referee(writer: Attempt, checker: Attempt, facts: dict) -> Verdict:
    for attempt in (writer, checker):
        if not attempt.run.ok:
            return Verdict(status="retry", category="failed_run", reason=f"The {attempt.agent}'s code failed: {attempt.run.error}",
                           feedback=f"The {attempt.agent}'s code failed: {_safe_error(attempt.run.error)}")

    if writer.reply.question_is_ambiguous or checker.reply.question_is_ambiguous:
        meanings = list(dict.fromkeys(writer.reply.interpretations + checker.reply.interpretations))
        return Verdict(status="unclear", category="ambiguous", reason="The question can mean more than one thing.",
                       interpretations=meanings)

    if writer.reply.unit != checker.reply.unit:
        return Verdict(status="retry", category="unit", reason=f"The checks counted different things: the writer's unit is "
                                              f"{writer.reply.unit} and the checker's unit is {checker.reply.unit}.",
                       feedback="The two independent checks disagreed about the unit of the answer. Re-read the "
                                "question and the COUNTING RULES: is it counting patients, days, or something else?")

    if writer.reply.unit == "percent" and writer.reply.denominator != checker.reply.denominator:
        return Verdict(status="retry", category="denominator",
                       reason=f"The percentages are out of different things: the writer's is out of "
                              f"{writer.reply.denominator} and the checker's is out of {checker.reply.denominator}.",
                       feedback="The two independent checks used different denominators for the percentage. "
                                "Re-read the question: is it a percent of patients, ICU stays or days?")

    writer_table = isinstance(writer.run.answer, Table)
    if writer_table != isinstance(checker.run.answer, Table):
        return Verdict(status="retry", category="shape",
                       reason="One check returned a single value and the other a table.",
                       feedback=TABLE_FEEDBACK["shape"])
    if writer_table:
        verdict = compare_tables(writer, checker, facts)
        if verdict:
            return verdict
    elif not _answers_agree(writer.run.answer, checker.run.answer, writer.reply.unit):
        return Verdict(status="retry", category="values", reason=f"The answers differ: writer got {writer.run.answer}, "
                                              f"checker got {checker.run.answer}.",
                       feedback="The two independent checks got different answers. Re-read the question and "
                                "the COUNTING RULES, and check your filters and deduplication.")

    writer_columns = set(writer.columns_in_code) - facts["id_columns"]
    checker_columns = set(checker.columns_in_code) - facts["id_columns"]
    if writer_columns != checker_columns:
        only_writer = ", ".join(sorted(writer_columns - checker_columns)) or "none"
        only_checker = ", ".join(sorted(checker_columns - writer_columns)) or "none"
        message = (f"The checks used different columns: only the writer used "
                   f"{only_writer}; only the checker used {only_checker}.")
        return Verdict(status="retry", category="columns", reason=message, feedback=message)

    problem = None if writer_table else _sanity_problem(writer, facts)  # tables were checked per cell
    if problem:
        return Verdict(status="retry", category="sanity", reason=f"Sanity check failed: {problem} (got {writer.run.answer}).",
                       feedback=f"Sanity check failed: {problem}.")

    return Verdict(status="pass", reason="Both checks agree.", answer=writer.run.answer)

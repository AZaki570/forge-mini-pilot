"""Plain-code referee: decides whether the writer and checker results can be trusted. No LLM."""
import math

from forge.contracts import Attempt, Scalar, Verdict

REL_TOL = 1e-3
ABS_TOL = 0.051


def _is_number(value: Scalar | None) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _answers_agree(a: Scalar | None, b: Scalar | None) -> bool:
    if _is_number(a) and _is_number(b):
        return math.isclose(a, b, rel_tol=REL_TOL, abs_tol=ABS_TOL)
    if isinstance(a, str) and isinstance(b, str):
        return a.strip().lower() == b.strip().lower()
    return type(a) is type(b) and a == b


def _is_count(value: Scalar | None, limit: int) -> bool:
    return _is_number(value) and float(value).is_integer() and 0 <= value <= limit


def _sanity_problem(attempt: Attempt, facts: dict) -> str | None:
    answer, unit = attempt.run.answer, attempt.reply.unit
    if unit == "patients" and not _is_count(answer, facts["n_patients"]):
        return f"a patient count must be a whole number from 0 to {facts['n_patients']}, got {answer}"
    if unit == "days" and not _is_count(answer, facts["n_rows"]):
        return f"a day count must be a whole number from 0 to {facts['n_rows']}, got {answer}"
    if unit == "percent" and not (_is_number(answer) and 0 <= answer <= 100):
        return f"a percent must be from 0 to 100, got {answer}"
    if unit == "text" and not isinstance(answer, str):
        return f"expected a text answer, got {answer}"
    if unit == "value":
        if not _is_number(answer):
            return f"expected a number, got {answer}"
        ranged = [c for c in attempt.columns_in_code
                  if c not in facts["id_columns"] and c in facts["ranges"]]
        if len(ranged) == 1:
            low, high = facts["ranges"][ranged[0]]
            if not low <= answer <= high:
                return f"{answer} is outside the valid range of {ranged[0]} ({low:g} to {high:g})"
    return None


def referee(writer: Attempt, checker: Attempt, facts: dict) -> Verdict:
    for attempt in (writer, checker):
        if not attempt.run.ok:
            return Verdict(status="retry", reason=f"The {attempt.agent}'s code failed: {attempt.run.error}")

    if writer.reply.question_is_ambiguous or checker.reply.question_is_ambiguous:
        meanings = list(dict.fromkeys(writer.reply.interpretations + checker.reply.interpretations))
        return Verdict(status="unclear", reason="The question can mean more than one thing.",
                       interpretations=meanings)

    if writer.reply.unit != checker.reply.unit:
        return Verdict(status="retry", reason=f"The checks counted different things: the writer's unit is "
                                              f"{writer.reply.unit} and the checker's unit is {checker.reply.unit}.")

    if not _answers_agree(writer.run.answer, checker.run.answer):
        return Verdict(status="retry", reason=f"The answers differ: writer got {writer.run.answer}, "
                                              f"checker got {checker.run.answer}.")

    writer_columns = set(writer.columns_in_code) - facts["id_columns"]
    checker_columns = set(checker.columns_in_code) - facts["id_columns"]
    if writer_columns != checker_columns:
        only_writer = ", ".join(sorted(writer_columns - checker_columns)) or "none"
        only_checker = ", ".join(sorted(checker_columns - writer_columns)) or "none"
        return Verdict(status="retry", reason=f"The checks used different columns: only the writer used "
                                              f"{only_writer}; only the checker used {only_checker}.")

    problem = _sanity_problem(writer, facts)
    if problem:
        return Verdict(status="retry", reason=f"Sanity check failed: {problem}.")

    return Verdict(status="pass", reason="Both checks agree.", answer=writer.run.answer)

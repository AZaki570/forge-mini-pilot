"""Cross-check rounds: agreement, disagreement (answer hidden, generic value-free reason), recovery on a later round, clarification/error pass-through, a crashing agent or checker, and that feedback to both agents never contains values."""

import re
from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd
import pytest

from forge.contracts import AgentReply
from sql_agent.agent import ask_agent
from sql_agent.state import FinalResult, SQLResponse
from sql_agent.workflow import build_sql_workflow
from verification.cross_check import CANNOT_ANSWER, CANNOT_VERIFY, CLINICIAN_REASONS, cross_check
from verification.test.test_sql_side import VENT_SQL, make_final

DATA_DIR = Path(__file__).resolve().parents[3] / "data"
QUESTION = "How many patients were on mechanical ventilation at any point during their ICU stay?"
GOLD_CODE = "answer = df.loc[df.mechanical_ventilation == 1, 'patient_id'].nunique()"
DOUBLE_COUNT = "answer = int((df.mechanical_ventilation == 1).sum())"


@pytest.fixture(scope="module")
def frame():
    return pd.read_csv(DATA_DIR / "icu_synthetic_patient_days.csv")


@pytest.fixture(scope="module")
def dictionary():
    return pd.read_csv(DATA_DIR / "data_dictionary.csv")


def sql_agent_returning(*finals, seen=None):
    queue = list(finals)

    def run(feedback):
        if seen is not None:
            seen.append(feedback)
        return queue.pop(0) if len(queue) > 1 else queue[0]
    return run


def sql_agent_changing(final, seen=None):
    """A SQL agent whose SQL differs every call, as it would when feedback changes its answer (so rounds do not stall)."""
    calls = []

    def run(feedback):
        if seen is not None:
            seen.append(feedback)
        calls.append(1)
        copy = final.model_copy(deep=True)
        copy.metadata.sql = f"{final.metadata.sql} /* try {len(calls)} */"
        return copy
    return run


def checker_returning(*replies, seen=None):
    queue = list(replies)

    def agent(question, brief, feedback):
        if seen is not None:
            seen.append((question, feedback))
        reply = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(reply, Exception):
            raise reply
        return reply
    return agent


VENT_40 = make_final(["n"], [{"n": 40}], sql=VENT_SQL)
GOLD = AgentReply(code=GOLD_CODE, unit="patients")
WRONG = AgentReply(code=DOUBLE_COUNT, unit="patients")


def run(frame, dictionary, sql_agent, checker, question=QUESTION):
    return cross_check(question, frame=frame, dictionary=dictionary, run_sql_agent=sql_agent, checker=checker)


def test_agreement_returns_sql_result_marked_agreed(frame, dictionary):
    result = run(frame, dictionary, sql_agent_returning(VENT_40), checker_returning(GOLD))
    assert result.status == "success"
    assert result.data.rows == [{"n": 40}]
    assert result.metadata.cross_check.status == "agreed"
    assert result.metadata.cross_check.rounds == 1
    assert result.metadata.verified is True


def test_disagreement_hides_the_answer_and_gives_a_generic_message_by_default(frame, dictionary, monkeypatch):
    monkeypatch.setenv("SECUREQUERY_DEBUG", "off")
    result = run(frame, dictionary, sql_agent_changing(VENT_40), checker_returning(WRONG))
    assert result.status == "error" and result.error == CANNOT_ANSWER
    assert result.answer is None and result.data is None and result.presentation is None
    cross = result.metadata.cross_check
    assert cross.status == "disagreed" and cross.rounds == 3
    # No SQL, no method details, no explanation: nothing that shows what the agents did.
    assert result.metadata.sql is None
    assert not cross.methods and not cross.attempts and not cross.suggestions and not cross.explanation


def test_disagreement_three_rounds_then_cannot_verify(frame, dictionary, monkeypatch):
    monkeypatch.setenv("SECUREQUERY_DEBUG", "on")
    result = run(frame, dictionary, sql_agent_changing(VENT_40), checker_returning(WRONG))
    assert result.status == "error"
    assert result.error == CANNOT_VERIFY
    assert result.answer is None and result.data is None and result.presentation is None
    assert result.metadata.cross_check.status == "disagreed"
    assert result.metadata.cross_check.rounds == 3
    assert result.metadata.cross_check.reason == CLINICIAN_REASONS["values"]
    assert result.metadata.sql.startswith(VENT_SQL)
    assert not re.search(r"\d", result.metadata.cross_check.reason)


def test_no_clinician_reason_contains_a_number():
    assert all(not re.search(r"\d", reason) for reason in CLINICIAN_REASONS.values())


def test_feedback_reaches_both_agents_without_values(frame, dictionary):
    sql_seen, checker_seen = [], []
    run(frame, dictionary, sql_agent_changing(VENT_40, seen=sql_seen), checker_returning(WRONG, seen=checker_seen))
    assert sql_seen[0] is None and checker_seen[0][1] is None
    later = sql_seen[1:] + [feedback for _, feedback in checker_seen[1:]]
    assert len(later) == 4 and all(later)
    assert not any(re.search(r"\b(40|110)\b", text) for text in later)


def test_checker_does_not_wait_for_the_sql_agent(frame, dictionary):
    # Both run at once, so on the first round the checker gets the plain question.
    seen = []
    run(frame, dictionary, sql_agent_returning(VENT_40), checker_returning(GOLD, seen=seen))
    assert seen[0][0] == QUESTION


def test_recovers_on_second_round(frame, dictionary):
    result = run(frame, dictionary, sql_agent_returning(VENT_40), checker_returning(WRONG, GOLD))
    assert result.metadata.cross_check.status == "agreed"
    assert result.metadata.cross_check.rounds == 2


def test_sql_clarification_passes_through(frame, dictionary):
    clarify = FinalResult(status="clarification_required", question=QUESTION, clarification_question="Which stay?")
    checker = MagicMock()
    result = run(frame, dictionary, sql_agent_returning(clarify), checker)
    assert result.status == "clarification_required"
    assert result.clarification_question == "Which stay?"
    assert result.metadata.cross_check.status == "not_checked"


def test_sql_error_passes_through(frame, dictionary):
    error = FinalResult(status="error", question=QUESTION, error="The request could not be completed.")
    result = run(frame, dictionary, sql_agent_returning(error), MagicMock())
    assert result.status == "error"
    assert result.error == "The request could not be completed."
    assert result.metadata.cross_check.status == "not_checked"


def test_sql_agent_crash_is_not_checked_error(frame, dictionary):
    def broken(feedback):
        raise RuntimeError("boom")
    result = run(frame, dictionary, broken, MagicMock())
    assert result.status == "error"
    assert "boom" not in (result.error or "")
    assert result.metadata.cross_check.status == "not_checked"


def test_checker_ambiguity_becomes_clarification(frame, dictionary):
    ambiguous = AgentReply(code=GOLD_CODE, unit="patients", question_is_ambiguous=True,
                           interpretations=["ventilated on any day", "ventilated on day 1"])
    result = run(frame, dictionary, sql_agent_returning(VENT_40), checker_returning(ambiguous))
    assert result.status == "clarification_required"
    assert "ventilated on any day" in result.clarification_question
    assert "ventilated on day 1" in result.clarification_question
    assert result.metadata.cross_check.interpretations == ["ventilated on any day", "ventilated on day 1"]


def test_checker_exception_is_failed_round(frame, dictionary):
    result = run(frame, dictionary, sql_agent_returning(VENT_40), checker_returning(ValueError("bad json"), GOLD))
    assert result.metadata.cross_check.status == "agreed"
    assert result.metadata.cross_check.rounds == 2


def test_stops_early_when_feedback_changes_nothing(frame, dictionary, monkeypatch):
    monkeypatch.setenv("SECUREQUERY_DEBUG", "on")
    sql_seen = []
    result = run(frame, dictionary, sql_agent_returning(VENT_40, seen=sql_seen), checker_returning(WRONG))
    assert result.metadata.cross_check.status == "disagreed"
    assert result.metadata.cross_check.rounds == 2  # round 3 would only repeat round 2
    assert len(sql_seen) == 2


def test_only_the_failed_side_runs_again(frame, dictionary):
    sql_seen, statuses = [], []
    result = cross_check(
        QUESTION, frame=frame, dictionary=dictionary,
        run_sql_agent=sql_agent_returning(VENT_40, seen=sql_seen),
        checker=checker_returning(ValueError("bad json"), GOLD), on_status=statuses.append)
    assert result.metadata.cross_check.status == "agreed"
    assert len(sql_seen) == 1  # the SQL agent's good answer was kept, not recomputed
    assert any("Retrying only that one" in text for text in statuses)


TABLE_SQL = ("SELECT sex, COUNT(DISTINCT patient_id) AS n, AVG(highest_lactate_mmol_l) AS avg_lactate "
             "FROM patients WHERE highest_lactate_mmol_l IS NOT NULL GROUP BY sex")
TABLE_CODE = ("sub = df[df.highest_lactate_mmol_l.notna()]\n"
              "answer = sub.groupby('sex', as_index=False).agg("
              "n=('patient_id', 'nunique'), mean_lactate=('highest_lactate_mmol_l', 'mean'))")


def test_table_agreement_end_to_end(frame, dictionary):
    generator = MagicMock()
    generator.invoke.return_value = {"structured_response": SQLResponse(
        status="success", sql=TABLE_SQL, tables_used=["patients"], counted_by="value",
        key_columns=["sex"], n_column="n")}

    def sql_agent(feedback):
        return ask_agent(build_sql_workflow(generator), "Average lactate by sex?", dataset=frame,
                         data_dictionary=dictionary, feedback=feedback).result

    checker = checker_returning(AgentReply(code=TABLE_CODE, unit="value", key_columns=["sex"], n_column="n"))
    result = run(frame, dictionary, sql_agent, checker, question="Average lactate by sex?")
    assert result.status == "success", result.error
    assert result.metadata.cross_check.status == "agreed"
    assert len(result.data.rows) == 2


# ---- What the clinician is told when an answer could not be verified ----


def _all_text(cross) -> str:
    parts = [cross.reason or "", cross.explanation or "", cross.note or "", *cross.suggestions]
    parts += [a.summary for a in cross.attempts]
    for m in cross.methods:
        parts += [m.name, m.detail or "", m.unit or "", *m.columns_used, *m.assumptions]
    return "\n".join(parts)


def test_disagreement_explains_what_each_method_did_without_values(frame, dictionary):
    result = run(frame, dictionary, sql_agent_changing(VENT_40), checker_returning(WRONG))
    cross = result.metadata.cross_check
    assert cross.status == "disagreed" and cross.category == "values"
    assert cross.explanation and cross.suggestions and cross.note
    assert [m.kind for m in cross.methods] == ["sql_agent", "pandas_check"]
    assert all(m.outcome == "answered" for m in cross.methods)
    assert cross.methods[0].code.startswith(VENT_40.metadata.sql)
    assert cross.methods[1].code == DOUBLE_COUNT
    assert len(cross.attempts) == 3
    # Neither the SQL agent's answer (40) nor the checker's may appear in any explanation text.
    wrong_answer = str(int((frame.mechanical_ventilation == 1).sum()))
    text = _all_text(cross)
    for number in ("40", wrong_answer):
        assert not re.search(rf"\b{number}\b", text)


def test_a_failing_checker_is_reported_as_the_method_that_failed(frame, dictionary):
    broken = AgentReply(code="answer = df.not_a_column.sum()", unit="patients")
    result = run(frame, dictionary, sql_agent_returning(VENT_40), checker_returning(broken))
    cross = result.metadata.cross_check
    assert cross.status == "disagreed" and cross.category == "failed_run"
    sql_side, pandas_side = cross.methods
    assert sql_side.outcome == "answered"
    assert pandas_side.outcome == "failed" and pandas_side.detail
    assert "pandas check" in cross.attempts[0].summary
    assert "details withheld" in pandas_side.detail or pandas_side.detail.startswith(("Unsafe code", "code "))


def test_the_note_says_there_is_no_second_sql_agent(frame, dictionary):
    cross = run(frame, dictionary, sql_agent_returning(VENT_40), checker_returning(WRONG)).metadata.cross_check
    assert "no second SQL agent" in cross.note


def test_debug_flag_parsing(monkeypatch):
    from verification.settings import debug_output_enabled

    for value, expected in [("on", True), ("1", True), ("true", True), ("off", False), ("", False), ("nope", False)]:
        monkeypatch.setenv("SECUREQUERY_DEBUG", value)
        assert debug_output_enabled() is expected
    monkeypatch.delenv("SECUREQUERY_DEBUG")
    assert debug_output_enabled() is False

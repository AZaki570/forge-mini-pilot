import re
from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd
import pytest

from forge.contracts import AgentReply
from sql_agent.agent import ask_agent
from sql_agent.state import FinalResult, SQLResponse
from sql_agent.workflow import build_sql_workflow
from verification.cross_check import CANNOT_VERIFY, CLINICIAN_REASONS, cross_check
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


def test_disagreement_three_rounds_then_cannot_verify(frame, dictionary):
    result = run(frame, dictionary, sql_agent_returning(VENT_40), checker_returning(WRONG))
    assert result.status == "error"
    assert result.error == CANNOT_VERIFY
    assert result.answer is None and result.data is None and result.presentation is None
    assert result.metadata.cross_check.status == "disagreed"
    assert result.metadata.cross_check.rounds == 3
    assert result.metadata.cross_check.reason == CLINICIAN_REASONS["values"]
    assert result.metadata.sql == VENT_SQL
    assert not re.search(r"\d", result.metadata.cross_check.reason)


def test_no_clinician_reason_contains_a_number():
    assert all(not re.search(r"\d", reason) for reason in CLINICIAN_REASONS.values())


def test_feedback_reaches_both_agents_without_values(frame, dictionary):
    sql_seen, checker_seen = [], []
    run(frame, dictionary, sql_agent_returning(VENT_40, seen=sql_seen), checker_returning(WRONG, seen=checker_seen))
    assert sql_seen[0] is None and checker_seen[0][1] is None
    later = sql_seen[1:] + [feedback for _, feedback in checker_seen[1:]]
    assert len(later) == 4 and all(later)
    assert not any(re.search(r"\b(40|110)\b", text) for text in later)


def test_checker_is_told_the_shape(frame, dictionary):
    seen = []
    run(frame, dictionary, sql_agent_returning(VENT_40), checker_returning(GOLD, seen=seen))
    assert seen[0][0].endswith("Answer shape: a single value.")


def test_recovers_on_second_round(frame, dictionary):
    result = run(frame, dictionary, sql_agent_returning(VENT_40), checker_returning(WRONG, GOLD))
    assert result.metadata.cross_check.status == "agreed"
    assert result.metadata.cross_check.rounds == 2


def test_sql_clarification_passes_through(frame, dictionary):
    clarify = FinalResult(status="clarification_required", question=QUESTION, clarification_question="Which stay?")
    checker = MagicMock()
    result = run(frame, dictionary, sql_agent_returning(clarify), checker)
    checker.assert_not_called()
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

import pytest
from pydantic import ValidationError

from forge.contracts import AgentReply, Answer, RunResult, Table


def test_reply_rejects_unknown_unit():
    with pytest.raises(ValidationError):
        AgentReply(code="answer = 1", unit="furlongs")


def test_reply_defaults():
    reply = AgentReply(code="answer = 1", unit="patients")
    assert reply.columns_used == []
    assert reply.assumptions == []
    assert reply.interpretations == []
    assert reply.question_is_ambiguous is False


def test_answer_requires_status_and_attempts():
    with pytest.raises(ValidationError):
        Answer(message="x", attempts=1)
    with pytest.raises(ValidationError):
        Answer(status="pass", message="x")
    assert Answer(status="pass", message="x", attempts=1).answer is None


def test_reply_accepts_icu_stays_and_denominator():
    reply = AgentReply(code="answer = 1", unit="icu_stays", denominator="patients",
                       key_columns=["sex"], n_column="n")
    assert reply.unit == "icu_stays"
    assert reply.denominator == "patients"
    assert reply.key_columns == ["sex"]
    assert reply.n_column == "n"


def test_reply_rejects_unknown_denominator():
    with pytest.raises(ValidationError):
        AgentReply(code="answer = 1", unit="percent", denominator="beds")


def test_run_result_accepts_table():
    table = {"columns": ["sex", "n"], "rows": [{"sex": "Female", "n": 50}, {"sex": None, "n": 3}]}
    result = RunResult(ok=True, answer=table)
    assert isinstance(result.answer, Table)
    assert result.answer.rows[1] == {"sex": None, "n": 3}


def test_run_result_keeps_scalars_scalar():
    assert RunResult(ok=True, answer=40).answer == 40
    assert RunResult(ok=True, answer="Cardiac").answer == "Cardiac"

import pytest
from pydantic import ValidationError

from forge.contracts import AgentReply, Answer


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

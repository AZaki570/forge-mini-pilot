from pathlib import Path

import pandas as pd
import pytest

from forge.contracts import AgentReply
from forge.fakes import BENCHMARK_UNITS, gold_agent, scripted_agent
from forge.pipeline import ask

BENCHMARK = pd.read_csv(Path(__file__).resolve().parent.parent / "benchmark.csv")
Q01 = BENCHMARK.set_index("id").loc["Q01"]
GOLD_Q01 = AgentReply(code=Q01.gold_code, unit="patients")
DOUBLE_COUNT = AgentReply(code="answer = int((df.mechanical_ventilation == 1).sum())", unit="patients")


def matches_gold(answer, gold: str) -> bool:
    try:
        return abs(float(answer) - float(gold)) <= 0.06
    except ValueError:
        return str(answer) == gold


@pytest.mark.parametrize("row", BENCHMARK.to_dict("records"), ids=BENCHMARK["id"].tolist())
def test_all_benchmark_questions_pass_with_gold_agents(row, df, columns):
    result = ask(row["question"], df, columns, gold_agent(), gold_agent())
    assert result.status == "pass", result.message
    assert matches_gold(result.answer, row["gold_answer"])


def test_every_benchmark_question_has_a_unit():
    assert set(BENCHMARK_UNITS) == set(BENCHMARK["id"])


def test_double_counting_ends_in_cannot_verify(df, columns):
    writer = scripted_agent({Q01.question: GOLD_Q01})
    checker = scripted_agent({Q01.question: DOUBLE_COUNT})
    result = ask(Q01.question, df, columns, writer, checker)
    assert result.status == "cannot_verify"
    assert result.answer is None
    assert result.attempts == 3
    assert result.message.startswith("I couldn't verify this answer.")


def test_retry_feedback_reaches_agents(df, columns):
    seen = []

    def recording_writer(question, brief, feedback):
        seen.append(feedback)
        return GOLD_Q01

    ask(Q01.question, df, columns, recording_writer, scripted_agent({Q01.question: DOUBLE_COUNT}))
    assert seen[0] is None
    assert len(seen) == 3
    assert all(isinstance(f, str) and f for f in seen[1:])


def test_recovers_on_retry(df, columns):
    calls = []

    def checker(question, brief, feedback):
        calls.append(feedback)
        return DOUBLE_COUNT if len(calls) == 1 else GOLD_Q01

    result = ask(Q01.question, df, columns, scripted_agent({Q01.question: GOLD_Q01}), checker)
    assert result.status == "pass"
    assert result.answer == 40
    assert result.attempts == 2


def test_ambiguous_question_asks_to_clarify(df, columns):
    ambiguous = AgentReply(code=Q01.gold_code, unit="patients", question_is_ambiguous=True,
                           interpretations=["ventilated on any day", "ventilated on day 1"])
    result = ask(Q01.question, df, columns, scripted_agent({Q01.question: GOLD_Q01}),
                 scripted_agent({Q01.question: ambiguous}))
    assert result.status == "unclear"
    assert "ventilated on any day" in result.message
    assert "ventilated on day 1" in result.message
    assert result.attempts == 1
    assert result.answer is None


def test_unsafe_code_is_retried_not_raised(df, columns):
    unsafe = AgentReply(code="import os\nanswer = 40", unit="patients")
    result = ask(Q01.question, df, columns, scripted_agent({Q01.question: unsafe}), gold_agent())
    assert result.status == "cannot_verify"
    assert result.attempts == 3


def test_agent_exception_is_failed_attempt(df, columns):
    def broken(question, brief, feedback):
        raise ValueError("bad json")

    result = ask(Q01.question, df, columns, broken, gold_agent())
    assert result.status == "cannot_verify"
    assert "bad json" in result.message


def test_unknown_question_with_gold_agents_cannot_verify(df, columns):
    result = ask("How many giraffes?", df, columns, gold_agent(), gold_agent())
    assert result.status == "cannot_verify"

"""Two ways the SQL agent saves model calls: a retry that repeats a failed query stops early, and a short simple question
skips the "read the question first" step."""
from unittest.mock import MagicMock

import pytest

from sql_agent.agent import ask_agent
from sql_agent.state import SQLResponse
from sql_agent.tools.database import read_data, read_data_dictionary
from sql_agent.workflow import build_sql_workflow, normalise_sql

BAD = "SELECT nonexistent_column FROM patients"
GOOD = "SELECT COUNT(DISTINCT patient_id) AS patient_count FROM patients"


def generator(*sqls):
    """A fake writer that returns the given SQL texts in order (the last one repeats) and counts its calls."""
    agent = MagicMock()
    queue = list(sqls)

    def invoke(_input, config=None):
        sql = queue.pop(0) if len(queue) > 1 else queue[0]
        return {"structured_response": SQLResponse(status="success", sql=sql, counted_by="patients")}

    agent.invoke.side_effect = invoke
    return agent


def run(agent, question="How many patients are there?"):
    return ask_agent(build_sql_workflow(agent), question, dataset=read_data(), data_dictionary=read_data_dictionary())


def test_normalise_sql_ignores_layout_case_and_comments():
    a = "SELECT COUNT(*) AS n -- comment\nFROM patients"
    b = "select   count(*) as N\n  from PATIENTS"
    assert normalise_sql(a) == normalise_sql(b)
    assert normalise_sql(a) != normalise_sql("SELECT COUNT(*) AS n FROM patients WHERE age_years > 1")
    assert normalise_sql("not sql at all (") == "not sql at all ("


def test_the_same_failing_sql_twice_is_stopped_after_one_stricter_retry():
    agent = generator(BAD, BAD, BAD, BAD)
    out = run(agent)
    assert out.result.status == "error"
    # attempt 1 fails verification, attempt 2 repeats it (stricter retry asked), attempt 3 repeats it again: stop
    assert agent.invoke.call_count == 3
    assert "nonexistent_column" in (out.result.error or "")


def test_the_stricter_retry_message_names_the_repeat():
    agent = generator(BAD, BAD, GOOD)
    out = run(agent)
    assert out.result.status == "success" and agent.invoke.call_count == 3
    third = agent.invoke.call_args_list[2].args[0]["messages"][0]["content"]
    assert "returned the same SQL" in third and "nonexistent_column" in third


def test_a_changed_retry_continues_as_before():
    agent = generator(BAD, "SELECT also_missing FROM patients", GOOD)
    out = run(agent)
    assert out.result.status == "success" and agent.invoke.call_count == 3
    third = agent.invoke.call_args_list[2].args[0]["messages"][0]["content"]
    assert "returned the same SQL" not in third


def test_a_repeat_that_only_the_grain_heuristic_objected_to_is_run_without_another_model_call():
    # "death" is in the question but the SQL never reads the outcome: the heuristic objects once, the model repeats it.
    question = "What is the in-hospital death rate across all patients?"
    agent = generator(GOOD, GOOD, GOOD)
    out = ask_agent(build_sql_workflow(agent), question, dataset=read_data(), data_dictionary=read_data_dictionary())
    assert out.result.status == "success" and agent.invoke.call_count == 2


class Reader:
    def __init__(self):
        self.calls = 0

    def __call__(self, system, user):
        self.calls += 1
        return "Population: patients"


@pytest.fixture(autouse=True)
def fresh_readings(monkeypatch):
    from question import understanding

    understanding._READINGS.clear()
    monkeypatch.delenv("SECUREQUERY_UNDERSTAND", raising=False)
    yield
    understanding._READINGS.clear()


LONG = ("Among patients aged 65 or older with an admission SOFA score of at least 8 who had ventilation and vasopressors "
        "on the same day, compare the mortality rate by diagnosis category")


def test_a_short_simple_question_skips_the_reading_step():
    from question.understanding import understand_question

    reader = Reader()
    assert understand_question("How many patients are there?", reader, owner="s1") is None
    assert understand_question("What is the average age for each sex?", reader, owner="s1") is None
    assert reader.calls == 0


def test_a_cohort_or_long_question_still_gets_the_reading():
    from question.understanding import understand_question

    reader = Reader()
    assert understand_question(LONG, reader, owner="s2") == "Population: patients"
    assert understand_question("Among patients over 60 what is mortality?", reader, owner="s3") is not None
    assert understand_question("Mean MAP between day 1 and day 3?", reader, owner="s4") is not None
    assert reader.calls == 3


def test_always_forces_the_reading_and_off_never_runs_it(monkeypatch):
    from question.understanding import understand_question

    reader = Reader()
    monkeypatch.setenv("SECUREQUERY_UNDERSTAND", "always")
    assert understand_question("How many patients are there?", reader, owner="s5") is not None
    assert reader.calls == 1
    monkeypatch.setenv("SECUREQUERY_UNDERSTAND", "off")
    assert understand_question(LONG, reader, owner="s6") is None
    assert reader.calls == 1


def test_always_does_not_send_short_questions_to_the_structured_form(monkeypatch):
    from question.understanding import needs_understanding

    monkeypatch.setenv("SECUREQUERY_UNDERSTAND", "always")
    assert needs_understanding("How many patients are there?") is False
    assert needs_understanding(LONG) is True

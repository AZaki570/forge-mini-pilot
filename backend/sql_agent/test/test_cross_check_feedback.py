"""Tests that value-free cross-check feedback reaches the writer's first message and survives its own retries."""
from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd

from sql_agent.agent import ask_agent
from sql_agent.state import SQLResponse
from sql_agent.workflow import build_sql_workflow

DATA_DIR = Path(__file__).resolve().parents[3] / "data"
QUESTION = "How many patients were on mechanical ventilation at any point during their ICU stay?"
FEEDBACK = "The two independent checks got different answers."
SQL = "SELECT COUNT(DISTINCT patient_id) AS n FROM patients WHERE mechanical_ventilation = 1"


def _recording_generator(messages: list[str]):
    agent = MagicMock()

    def invoke(payload, config=None):
        messages.append(payload["messages"][0]["content"])
        return {"structured_response": SQLResponse(status="success", sql=SQL, counted_by="patients")}

    agent.invoke.side_effect = invoke
    return agent


def _ask(feedback):
    messages: list[str] = []
    ask_agent(
        build_sql_workflow(_recording_generator(messages)),
        QUESTION,
        dataset=pd.read_csv(DATA_DIR / "icu_synthetic_patient_days.csv"),
        data_dictionary=pd.read_csv(DATA_DIR / "data_dictionary.csv"),
        feedback=feedback,
    )
    return messages


def test_feedback_is_in_first_generator_message():
    messages = _ask(FEEDBACK)
    assert f"An independent check rejected your previous answer: {FEEDBACK}" in messages[0]
    assert QUESTION in messages[0]


def test_no_feedback_keeps_original_message():
    messages = _ask(None)
    assert "independent check" not in messages[0]
    assert QUESTION in messages[0]


def test_feedback_survives_the_agents_own_retry():
    messages: list[str] = []
    agent = MagicMock()
    replies = [SQLResponse(status="success", sql="DROP TABLE patients", counted_by="patients"),
               SQLResponse(status="success", sql=SQL, counted_by="patients")]

    def invoke(payload, config=None):
        messages.append(payload["messages"][0]["content"])
        return {"structured_response": replies.pop(0) if len(replies) > 1 else replies[0]}

    agent.invoke.side_effect = invoke
    ask_agent(build_sql_workflow(agent), QUESTION,
              dataset=pd.read_csv(DATA_DIR / "icu_synthetic_patient_days.csv"),
              data_dictionary=pd.read_csv(DATA_DIR / "data_dictionary.csv"), feedback=FEEDBACK)
    assert len(messages) == 2
    assert FEEDBACK in messages[1]

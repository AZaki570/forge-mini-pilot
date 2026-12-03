"""Demo mode: show the app's checked answers without calling any AI service.

Switch on with FORGE_FAKE_AI=1 (never on by default). The 15 benchmark questions are answered by
scripted, known-correct SQL and pandas code, which still go through the real SQL safety check, DuckDB,
sandbox and referee. One extra question shows the "can't verify" card. Anything else is declined.
"""
import os
from typing import Callable
from unittest.mock import MagicMock

import pandas as pd

from forge.contracts import Agent
from sql_agent.agent import ask_agent
from sql_agent.state import FinalResult
from sql_agent.workflow import build_sql_workflow
from verification.benchmark_runner import gold_checker, load_benchmark
from verification.gold_sql import GOLD_SQL, WRONG_Q01

DEMO_ENV = "FORGE_FAKE_AI"
DEMO_WRONG_QUESTION = "Demo: count ventilated patients the wrong way"
DEMO_NOTE = "Demo mode: scripted answers through the real checks, not AI."
DEMO_DECLINE = ("Demo mode only answers the 15 benchmark questions, plus "
                f"\"{DEMO_WRONG_QUESTION}\" to show a can't-verify result.")


def is_demo() -> bool:
    """True when FORGE_FAKE_AI=1: the app answers from canned replies instead of calling a model."""
    return os.getenv(DEMO_ENV) == "1"


def _key(text: str) -> str:
    return " ".join(text.split()).lower()


def demo_agents(question: str, frame: pd.DataFrame, dictionary: pd.DataFrame
                ) -> tuple[Callable[[str | None], FinalResult], Agent] | None:
    """The scripted SQL agent and checker for a demo question, or None for any other question."""
    rows = {_key(row["question"]): row for row in load_benchmark()}
    if _key(question) == _key(DEMO_WRONG_QUESTION):
        row, sql_response = rows[_key(next(r["question"] for r in rows.values() if r["id"] == "Q01"))], WRONG_Q01
    elif _key(question) in rows:
        row = rows[_key(question)]
        sql_response = GOLD_SQL[row["id"]]
    else:
        return None

    generator = MagicMock()
    generator.invoke.return_value = {"structured_response": sql_response}
    workflow = build_sql_workflow(generator)

    def run_sql_agent(feedback: str | None) -> FinalResult:
        return ask_agent(workflow, question, dataset=frame, data_dictionary=dictionary, feedback=feedback).result

    return run_sql_agent, gold_checker(row)

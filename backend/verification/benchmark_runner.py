"""Runs benchmark questions through the backend cross-check (SQL workflow, DuckDB, sandbox, referee).

`fake_run_question` scripts both LLMs with known-correct answers, so the whole path can be scored
without any API call.
"""
from pathlib import Path
from typing import Callable
from unittest.mock import MagicMock

import pandas as pd

from forge.contracts import Agent, AgentReply
from forge.fakes import BENCHMARK_UNITS
from sql_agent.agent import ask_agent
from sql_agent.state import FinalResult, SQLResponse
from sql_agent.workflow import build_sql_workflow
from verification.cross_check import cross_check
from verification.gold_sql import GOLD_SQL

ROOT = Path(__file__).resolve().parents[2]
BENCHMARK_PATH = ROOT / "benchmark.csv"
DATA_PATH = ROOT / "data" / "icu_synthetic_patient_days.csv"
DICTIONARY_PATH = ROOT / "data" / "data_dictionary.csv"


def load_benchmark(path: Path = BENCHMARK_PATH) -> list[dict]:
    return pd.read_csv(path).to_dict("records")


def gold_checker(row: dict) -> Agent:
    """A checker that always answers this row's question with its gold pandas code."""
    unit = BENCHMARK_UNITS[row["id"]]
    reply = AgentReply(code=row["gold_code"], unit=unit, denominator="patients" if unit == "percent" else None)

    def agent(question: str, brief: str, feedback: str | None) -> AgentReply:
        return reply
    return agent


def run_question(row: dict, frame: pd.DataFrame, dictionary: pd.DataFrame, sql_response: SQLResponse,
                 checker: Agent | None = None) -> FinalResult:
    generator = MagicMock()
    generator.invoke.return_value = {"structured_response": sql_response}
    workflow = build_sql_workflow(generator)

    def sql_agent(feedback: str | None) -> FinalResult:
        return ask_agent(workflow, row["question"], dataset=frame, data_dictionary=dictionary,
                         feedback=feedback).result

    return cross_check(row["question"], frame=frame, dictionary=dictionary, run_sql_agent=sql_agent,
                       checker=checker or gold_checker(row))


def fake_run_question() -> Callable[[dict], FinalResult]:
    frame, dictionary = pd.read_csv(DATA_PATH), pd.read_csv(DICTIONARY_PATH)
    return lambda row: run_question(row, frame, dictionary, GOLD_SQL[row["id"]])


def answer_of(result: FinalResult):
    return next(iter(result.data.rows[0].values()))


def matches_gold(answer, gold) -> bool:
    try:
        return abs(float(answer) - float(gold)) <= 0.06
    except (TypeError, ValueError):
        return str(answer).strip().lower() == str(gold).strip().lower()

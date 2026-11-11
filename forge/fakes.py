"""Scripted agents for tests and the --fake mode. No LLM calls."""
from pathlib import Path

import pandas as pd

from forge.contracts import Agent, AgentReply, Unit

BENCHMARK_PATH = str(Path(__file__).resolve().parent.parent / "benchmark.csv")

BENCHMARK_UNITS: dict[str, Unit] = {
    "Q01": "patients", "Q02": "value", "Q03": "patients", "Q04": "percent",
    "Q05": "text", "Q06": "value", "Q07": "value", "Q08": "patients",
    "Q09": "value", "Q10": "patients", "Q11": "days", "Q12": "percent",
    "Q13": "value", "Q14": "value", "Q15": "value",
}


def scripted_agent(replies: dict[str, AgentReply]) -> Agent:
    """Answers each known question with a fixed reply. Unknown questions raise KeyError."""
    def agent(question: str, brief: str, feedback: str | None) -> AgentReply:
        return replies[question]
    return agent


def gold_agent(path: str = BENCHMARK_PATH) -> Agent:
    """Answers benchmark questions with their known-correct gold code."""
    benchmark = pd.read_csv(path)
    return scripted_agent({
        row["question"]: AgentReply(code=row["gold_code"], unit=BENCHMARK_UNITS[row["id"]])
        for _, row in benchmark.iterrows()
    })

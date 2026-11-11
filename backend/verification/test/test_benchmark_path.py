"""The 12 benchmark questions through the real backend path (SQL workflow, DuckDB, sandbox,
referee), with scripted LLMs on both sides. No API calls."""
from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd
import pytest

from forge.contracts import AgentReply
from forge.fakes import BENCHMARK_UNITS
from sql_agent.agent import ask_agent
from sql_agent.workflow import build_sql_workflow
from verification.cross_check import cross_check
from verification.test.gold_sql import GOLD_SQL, WRONG_Q01

ROOT = Path(__file__).resolve().parents[3]
BENCHMARK = pd.read_csv(ROOT / "benchmark.csv")


@pytest.fixture(scope="module")
def frame():
    return pd.read_csv(ROOT / "data" / "icu_synthetic_patient_days.csv")


@pytest.fixture(scope="module")
def dictionary():
    return pd.read_csv(ROOT / "data" / "data_dictionary.csv")


def gold_checker(row):
    reply = AgentReply(code=row["gold_code"], unit=BENCHMARK_UNITS[row["id"]],
                       denominator="patients" if BENCHMARK_UNITS[row["id"]] == "percent" else None)

    def agent(question, brief, feedback):
        assert question.split("\n\nAnswer shape:")[0] == row["question"]
        return reply
    return agent


def run_question(row, frame, dictionary, sql_response):
    generator = MagicMock()
    generator.invoke.return_value = {"structured_response": sql_response}
    workflow = build_sql_workflow(generator)

    def sql_agent(feedback):
        return ask_agent(workflow, row["question"], dataset=frame, data_dictionary=dictionary,
                         feedback=feedback).result

    return cross_check(row["question"], frame=frame, dictionary=dictionary, run_sql_agent=sql_agent,
                       checker=gold_checker(row))


def answer_of(result):
    return next(iter(result.data.rows[0].values()))


def matches_gold(answer, gold):
    try:
        return abs(float(answer) - float(gold)) <= 0.06
    except ValueError:
        return str(answer) == gold


@pytest.mark.parametrize("row", BENCHMARK.to_dict("records"), ids=BENCHMARK["id"].tolist())
def test_all_benchmark_questions_agree(row, frame, dictionary):
    result = run_question(row, frame, dictionary, GOLD_SQL[row["id"]])
    assert result.status == "success", result.error
    assert result.metadata.cross_check.status == "agreed", result.metadata.cross_check
    assert result.metadata.cross_check.rounds == 1
    assert matches_gold(answer_of(result), row["gold_answer"])


def test_one_wrong_sql_ends_in_cannot_verify(frame, dictionary):
    row = BENCHMARK.set_index("id").loc["Q01"].to_dict() | {"id": "Q01"}
    result = run_question(row, frame, dictionary, WRONG_Q01)
    assert result.metadata.cross_check.status == "disagreed"
    assert result.data is None and result.answer is None


def test_weighted_mean_age_is_not_verified(frame, dictionary):
    """Cathy's trap: averaging a patient-level column over patient-day rows weights long stays."""
    from sql_agent.state import SQLResponse
    row = BENCHMARK.set_index("id").loc["Q02"].to_dict() | {"id": "Q02"}
    weighted = SQLResponse(status="success", sql="SELECT ROUND(AVG(age_years), 1) AS mean_age FROM patients",
                           tables_used=["patients"], counted_by="value")
    result = run_question(row, frame, dictionary, weighted)
    assert result.metadata.cross_check.status == "disagreed"


def test_benchmark_has_the_weighting_trap_questions():
    assert {"Q13", "Q14", "Q15"} <= set(BENCHMARK["id"])

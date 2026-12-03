"""The benchmark questions through the real backend path (SQL workflow, DuckDB, sandbox,
referee), with scripted LLMs on both sides. No API calls."""
import pandas as pd
import pytest

from verification import benchmark_runner
from verification.benchmark_runner import BENCHMARK_PATH, DATA_PATH, DICTIONARY_PATH, answer_of, matches_gold
from verification.gold_sql import GOLD_SQL, WRONG_Q01

BENCHMARK = pd.read_csv(BENCHMARK_PATH)


@pytest.fixture(scope="module")
def frame():
    return pd.read_csv(DATA_PATH)


@pytest.fixture(scope="module")
def dictionary():
    return pd.read_csv(DICTIONARY_PATH)


def run_question(row, frame, dictionary, sql_response):
    gold = benchmark_runner.gold_checker(row)

    def checker(question, brief, feedback):
        assert question.split("\n\nAnswer shape:")[0] == row["question"]  # the checker gets the real question
        return gold(question, brief, feedback)

    return benchmark_runner.run_question(row, frame, dictionary, sql_response, checker=checker)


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


def test_weighted_mean_age_is_corrected_not_trusted(frame, dictionary):
    """Cathy's trap: averaging a patient-level column over patient-day rows weights long stays. The validator now
    rewrites it to one row per patient, so the answer that reaches the referee is the right one."""
    from sql_agent.state import SQLResponse
    row = BENCHMARK.set_index("id").loc["Q02"].to_dict() | {"id": "Q02"}
    weighted = SQLResponse(status="success", sql="SELECT ROUND(AVG(age_years), 1) AS mean_age FROM patients",
                           tables_used=["patients"], counted_by="value")
    result = run_question(row, frame, dictionary, weighted)
    truth = round(float(frame.drop_duplicates("patient_id").age_years.mean()), 1)
    assert result.metadata.cross_check.status == "agreed"
    assert result.data.rows[0]["mean_age"] == truth
    assert "DISTINCT" in result.metadata.sql.upper()


def test_benchmark_has_the_weighting_trap_questions():
    assert {"Q13", "Q14", "Q15"} <= set(BENCHMARK["id"])

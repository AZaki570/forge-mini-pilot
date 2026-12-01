"""The separate SQL checker (backend/llm_checker) as the cross-check's second method."""
import json
import re
from pathlib import Path

import duckdb
import pandas as pd
import pytest

import api.main as main
from api.main import MountedDataset, QueryRequest
from llm_checker.agent import GENERATE
from sql_agent.result_builder import build_success_final_result
from sql_agent.state import QueryMetadata
from verification.cross_check import cross_check
from verification.llm_checker_side import LlmSqlChecker, make_llm_sql_checker, result_to_attempt
from verification.settings import CHECKER_ENV, checker_kind
from verification.test.test_sql_side import VENT_SQL, make_final

DATA_DIR = Path(__file__).resolve().parents[3] / "data"
QUESTION = "How many patients were on mechanical ventilation at any point during their ICU stay?"
GOOD_SQL = "SELECT COUNT(DISTINCT patient_id) AS n FROM patients WHERE mechanical_ventilation = 1"
WRONG_SQL = "SELECT COUNT(DISTINCT patient_id) AS n FROM patients WHERE mechanical_ventilation = 0"


@pytest.fixture(scope="module")
def frame():
    return pd.read_csv(DATA_DIR / "icu_synthetic_patient_days.csv")


@pytest.fixture(scope="module")
def dictionary():
    return pd.read_csv(DATA_DIR / "data_dictionary.csv")


def model_returning(candidate: dict, approved=True):
    """A fake model: the first call writes the candidate, the second approves it."""
    def call(system, user):
        if system == GENERATE:
            return json.dumps(candidate)
        return json.dumps({"approved": approved, "feedback": "" if approved else "no"})
    return call


def candidate(sql, unit="patients", status="candidate", **extra):
    return {"analysis": "Count patients.", "status": status, "sql": sql, "grain": "patient", "unit": unit, **extra}


def writer_returning(final):
    return lambda feedback: final


VENT_40 = make_final(["n"], [{"n": 40}], sql=VENT_SQL)


def test_settings(monkeypatch):
    monkeypatch.delenv(CHECKER_ENV, raising=False)
    assert checker_kind() == "pandas"
    monkeypatch.setenv(CHECKER_ENV, "LLM")
    assert checker_kind() == "llm"
    monkeypatch.setenv(CHECKER_ENV, "anything else")
    assert checker_kind() == "pandas"


def test_agreement_with_the_sql_checker(frame, dictionary):
    result = cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=writer_returning(VENT_40),
                         checker=LlmSqlChecker(model_returning(candidate(GOOD_SQL))))
    assert result.status == "success" and result.metadata.cross_check.status == "agreed"
    assert result.data.rows == [{"n": 40}]


def test_disagreement_names_the_sql_checker_and_leaks_no_numbers(frame, dictionary):
    result = cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=writer_returning(VENT_40),
                         checker=LlmSqlChecker(model_returning(candidate(WRONG_SQL))))
    cross = result.metadata.cross_check
    assert cross.status == "disagreed" and cross.category == "values"
    assert [m.kind for m in cross.methods] == ["sql_agent", "sql_check"]
    assert cross.methods[1].name == "Independent SQL checker" and cross.methods[1].code == WRONG_SQL
    assert "separate SQL checker" in cross.note
    text = " ".join([cross.explanation, cross.note, *cross.suggestions, *(a.summary for a in cross.attempts)])
    assert not re.search(r"\b40\b", text)
    wrong = duckdb.connect().execute("SELECT COUNT(DISTINCT patient_id) FROM frame WHERE mechanical_ventilation = 0").fetchone()[0]
    assert not re.search(rf"\b{wrong}\b", text)


def test_a_checker_that_cannot_answer_is_a_failed_run(frame, dictionary):
    # The checker's own grain check rejects a row count for a patient question, and it has one attempt.
    bad = candidate("SELECT COUNT(*) AS n FROM patients WHERE mechanical_ventilation = 1")
    result = cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=writer_returning(VENT_40),
                         checker=LlmSqlChecker(model_returning(bad)))
    cross = result.metadata.cross_check
    assert cross.category == "failed_run"
    assert cross.methods[1].outcome == "failed" and cross.methods[1].detail.startswith("SQL checker:")
    assert "SQL checker" in cross.attempts[0].summary


def test_a_broken_model_is_a_failed_round_not_a_crash(frame, dictionary):
    def boom(system, user):
        raise RuntimeError("down")
    result = cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=writer_returning(VENT_40),
                         checker=LlmSqlChecker(boom))
    assert result.metadata.cross_check.status == "disagreed"
    assert result.metadata.cross_check.methods[1].outcome == "failed"


def test_clarification_from_the_checker_asks_the_clinician(frame, dictionary):
    ask = {"analysis": "unclear", "status": "clarification_required", "clarification_question": "Which unit?"}
    result = cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=writer_returning(VENT_40),
                         checker=LlmSqlChecker(model_returning(ask)))
    assert result.status == "clarification_required"


def test_a_grouped_table_agrees_even_though_the_checker_has_no_count_column(frame, dictionary):
    sql = ("SELECT sex, AVG(age_years) AS avg_age FROM (SELECT DISTINCT patient_id, sex, age_years FROM frame) GROUP BY sex")
    rows = duckdb.connect().execute(sql).fetchall()
    n_rows = duckdb.connect().execute(
        "SELECT sex, COUNT(DISTINCT patient_id) FROM frame GROUP BY sex").fetchall()
    counts = dict(n_rows)
    final = make_final(
        ["sex", "avg_age", "n"],
        [{"sex": s, "avg_age": float(v), "n": counts[s]} for s, v in rows],
        sql="SELECT sex, AVG(age_years) AS avg_age, COUNT(DISTINCT patient_id) AS n FROM patients GROUP BY sex",
        counted_by="value", key_columns=["sex"], n_column="n",
    )
    checker_sql = sql.replace("FROM frame", "FROM patients")
    result = cross_check("Average age by sex", frame=frame, dictionary=dictionary, run_sql_agent=writer_returning(final),
                         checker=LlmSqlChecker(model_returning(candidate(checker_sql, unit="years"))))
    assert result.metadata.cross_check.status == "agreed", result.metadata.cross_check


def test_the_api_passes_the_sql_checker_when_selected(monkeypatch, frame, dictionary, tmp_path):
    seen = {}
    monkeypatch.setenv(CHECKER_ENV, "llm")
    monkeypatch.setitem(main._datasets, "lc", MountedDataset(frame, dictionary, {}))
    monkeypatch.setattr(main, "get_active_model_provider", lambda: "azure")
    monkeypatch.setattr(main, "get_model_selection_status", lambda provider=None: {"configured": True, "missing": []})
    monkeypatch.setattr(main, "create_sql_workflow", lambda **_: object())
    monkeypatch.setattr(main, "make_llm_sql_checker", lambda provider: LlmSqlChecker(lambda s, u: ""))
    monkeypatch.setattr(main, "cross_check", lambda question, *, frame, dictionary, run_sql_agent, checker, **_:
                        seen.setdefault("checker", checker) and main.build_error_final_result(question=question, error="x"))
    main.query(QueryRequest(dataset_id="lc", question=QUESTION))
    assert isinstance(seen["checker"], LlmSqlChecker)


def test_result_to_attempt_for_a_checker_that_gave_up():
    from llm_checker.agent import CheckerResult
    attempt = result_to_attempt(CheckerResult(status="cannot_verify", attempts=1, reason="The result was truncated."), "q", [])
    assert attempt.run.ok is False and attempt.run.error == "SQL checker: The result was truncated."


def test_make_llm_sql_checker_uses_a_separate_model_only_when_configured(monkeypatch):
    monkeypatch.delenv("CHECKER_PROVIDER", raising=False)
    checker = make_llm_sql_checker("azure")
    assert callable(checker.model)


def test_the_checker_is_told_the_expected_shape_and_never_a_value(frame, dictionary):
    seen = []

    def spy(system, user):
        if system == GENERATE:
            seen.append(json.loads(user)["question"])
        return model_returning(candidate(GOOD_SQL))(system, user)

    # The checker runs alongside the SQL agent, so its first question is plain. When its answer comes back in a
    # different shape from the SQL agent's, it is run once more and told the shape (never a value).
    table = make_final(["sex", "n"], [{"sex": "Female", "n": 5}, {"sex": "Male", "n": 7}],
                       sql="SELECT 1", counted_by="patients", key_columns=["sex"])
    cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=writer_returning(table),
                checker=LlmSqlChecker(spy), max_rounds=1)
    assert seen[0] == QUESTION
    assert seen[-1].endswith("Answer shape: a table with one row per group.")
    assert "40" not in seen[-1] and "12" not in seen[-1]


def test_a_declared_count_column_is_compared_and_a_mismatch_is_reported(frame, dictionary):
    base = "SELECT sex, AVG(age_years) AS avg_age, COUNT(DISTINCT patient_id) AS n FROM (SELECT DISTINCT patient_id, sex, age_years FROM patients) GROUP BY sex"
    rows = duckdb.connect().execute(base.replace("FROM (SELECT DISTINCT patient_id, sex, age_years FROM patients)", "FROM (SELECT DISTINCT patient_id, sex, age_years FROM frame)")).fetchall()
    final = make_final(
        ["sex", "avg_age", "n"], [{"sex": s, "avg_age": float(a), "n": n + 1} for s, a, n in rows],  # counts differ by one
        sql="SELECT 1", counted_by="value", key_columns=["sex"], n_column="n",
    )
    reply = candidate(base, unit="value", key_columns=["sex"], n_column="n")
    result = cross_check("Average age by sex", frame=frame, dictionary=dictionary, run_sql_agent=writer_returning(final),
                         checker=LlmSqlChecker(model_returning(reply)))
    assert result.metadata.cross_check.category == "counts"


def test_an_undeclared_average_table_agrees_with_the_checker(frame, dictionary):
    """The SQL agent often leaves out counted_by and key_columns; that must not look like a disagreement."""
    sql = ("SELECT sex, AVG(age_years) AS avg_age FROM (SELECT DISTINCT patient_id, sex, age_years FROM patients) GROUP BY sex")
    rows = duckdb.connect().execute(sql.replace("FROM patients", "FROM frame")).fetchall()
    final = make_final(["sex", "avg_age"], [{"sex": s, "avg_age": float(a)} for s, a in rows], sql=sql, counted_by=None)
    reply = candidate(sql, unit="years", key_columns=["sex"])
    result = cross_check("Average age by sex", frame=frame, dictionary=dictionary, run_sql_agent=writer_returning(final),
                         checker=LlmSqlChecker(model_returning(reply)))
    assert result.metadata.cross_check.status == "agreed", result.metadata.cross_check


def test_the_checker_gets_more_than_one_try_per_round(monkeypatch, frame, dictionary):
    seen = []
    import verification.llm_checker_side as side
    real = side.check_question
    monkeypatch.setattr(side, "check_question", lambda *a, **k: seen.append(k["max_attempts"]) or real(*a, **k))
    cross_check(QUESTION, frame=frame, dictionary=dictionary, run_sql_agent=writer_returning(VENT_40),
                checker=LlmSqlChecker(model_returning(candidate(GOOD_SQL))))
    from sql_agent.config import MAX_GENERATION_ATTEMPTS

    assert seen == [MAX_GENERATION_ATTEMPTS]  # the checker retries as often as the writer
    monkeypatch.setenv("SECUREQUERY_CHECKER_ATTEMPTS", "9")
    assert side._attempts() == 5
    monkeypatch.setenv("SECUREQUERY_CHECKER_ATTEMPTS", "x")
    assert side._attempts() == MAX_GENERATION_ATTEMPTS


def test_feedback_describes_each_side_without_values():
    from forge.contracts import AgentReply, Attempt, RunResult, Verdict
    from verification.cross_check import side_feedback

    def attempt(agent, answer, unit, assumptions=()):
        return Attempt(agent=agent, reply=AgentReply(code="", unit=unit, assumptions=list(assumptions)),
                       run=RunResult(ok=True, answer=answer), columns_in_code=[])

    mine = attempt("writer", 1234, "patients", ["counted rows"])
    theirs = attempt("checker", 56, "patients", ["counted distinct patients"])
    text = side_feedback(Verdict(status="retry", category="values", reason="r", feedback="Different answers."), mine, theirs)
    assert "single value in patients" in text
    assert "larger than the other check's by a wide margin" in text and "distinct patients were needed" in text
    assert "counted distinct patients" in text and "counted rows" in text
    assert "1234" not in text and "56" not in text
    flipped = side_feedback(Verdict(status="retry", category="values", reason="r", feedback="d"), theirs, mine)
    assert "smaller than the other check's" in flipped


def test_checker_count_column_is_dropped_when_the_writer_has_none():
    from forge.contracts import AgentReply, Attempt, RunResult
    from verification.llm_checker_side import drop_unmatched_count

    def attempt(agent, n_column):
        return Attempt(agent=agent, reply=AgentReply(code="x", unit="value", key_columns=["g"], n_column=n_column),
                       run=RunResult(ok=True, answer={"columns": ["g", "n", "v"], "rows": [{"g": "a", "n": 3, "v": 1.5}]}),
                       columns_in_code=[])

    out = drop_unmatched_count(attempt("writer", None), attempt("checker", "n"))
    assert out.reply.n_column is None and out.run.answer.columns == ["g", "v"]
    same = attempt("checker", "n")
    assert drop_unmatched_count(attempt("writer", "n"), same) is same

import pytest

from forge.contracts import AgentReply
from forge.pipeline import ask
from forge.sql import SQLRunner, UnsafeSQL, validate_sql


Q01 = "How many patients were on mechanical ventilation at any point during their ICU stay?"
Q01_SQL = """SELECT COUNT(DISTINCT patient_id)
FROM icu_patient_days
WHERE mechanical_ventilation = 1"""
Q01_PYTHON = AgentReply(
    code="answer = df.loc[df.mechanical_ventilation == 1, 'patient_id'].nunique()",
    unit="patients",
)


@pytest.mark.parametrize("sql", [
    "DROP TABLE icu_patient_days",
    "SELECT 1 FROM icu_patient_days; DROP TABLE icu_patient_days",
    "SELECT 1 INTO scratch FROM icu_patient_days",
    "SELECT icu_day FROM icu_patient_days FOR UPDATE",
    "SELECT COUNT(*) FROM another_table",
    "WITH icu_patient_days AS (SELECT 1 AS x) SELECT COUNT(*) FROM icu_patient_days",
    "SELECT unknown_column FROM icu_patient_days",
    "SELECT * FROM icu_patient_days",
    "SELECT COUNT(*) FROM read_csv('/etc/passwd')",
    "SELECT getenv('API_KEY') FROM icu_patient_days LIMIT 1",
    "SELECT patient_id FROM icu_patient_days LIMIT 1",
    "SELECT 40",
])
def test_validate_sql_rejects_unsafe_or_unscoped_queries(sql, df):
    with pytest.raises(UnsafeSQL):
        validate_sql(sql, df.columns)


def test_validate_sql_accepts_cte_and_finds_source_columns(df):
    sql = """WITH ventilated AS (
        SELECT patient_id FROM icu_patient_days WHERE mechanical_ventilation = 1
    )
    SELECT COUNT(DISTINCT patient_id) FROM ventilated"""
    _, used = validate_sql(sql, df.columns)
    assert set(used) == {"patient_id", "mechanical_ventilation"}


def test_sql_runner_returns_one_scalar_and_used_columns(df):
    result, used = SQLRunner(df).run(Q01_SQL)
    assert result.ok, result.error
    assert result.answer == 40
    assert set(used) == {"patient_id", "mechanical_ventilation"}
    assert "mechanical_ventilation" in result.column_summary


@pytest.mark.parametrize("sql, error", [
    ("SELECT icu_day, mechanical_ventilation FROM icu_patient_days LIMIT 1", "one column"),
    ("SELECT icu_discharge_location FROM icu_patient_days", "one row"),
])
def test_sql_runner_rejects_non_scalar_results(df, sql, error):
    result, used = SQLRunner(df).run(sql)
    assert not result.ok
    assert error in result.error
    assert used == []


def test_pipeline_runs_sql_writer_against_python_checker(df, columns):
    writer = lambda question, brief, feedback: AgentReply(code=Q01_SQL, language="sql", unit="patients")
    checker = lambda question, brief, feedback: Q01_PYTHON

    result = ask(Q01, df, columns, writer, checker)

    assert result.status == "pass", result.message
    assert result.answer == 40


def test_sql_syntax_and_execution_errors_fail_as_attempts(df):
    result, used = SQLRunner(df).run("SELECT COUNT(*) FROM icu_patient_days WHERE")
    assert not result.ok
    assert result.error.startswith("Unsafe SQL:")
    assert used == []


def test_sql_runner_interrupts_long_queries(df):
    sql = """SELECT SUM(hash(a.icu_day, b.icu_day, c.icu_day, d.icu_day))
    FROM icu_patient_days a
    CROSS JOIN icu_patient_days b
    CROSS JOIN icu_patient_days c
    CROSS JOIN icu_patient_days d"""
    result, _ = SQLRunner(df).run(sql, timeout=0.01)
    assert not result.ok
    assert result.error.startswith("SQL query timed out")

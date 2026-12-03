"""Tests for SQL validation: what is accepted, and the unsafe functions and statements that are rejected."""
from sql_agent.tools.execution import run_sql
from sql_agent.validator import validate_sql

VALID_SQL = (
    "SELECT sex, AVG(age_years) AS avg_age FROM "
    "(SELECT DISTINCT patient_id, sex, age_years FROM patients) GROUP BY sex"
)

SQL_WITH_CASE_FOR_AGE_BUCKETS = (
    "SELECT age_bucket, AVG(bmi) AS avg_bmi FROM ("
    "SELECT DISTINCT patient_id, age_years, bmi, "
    "CASE WHEN age_years < 30 THEN '18-29' "
    "WHEN age_years < 50 THEN '30-49' ELSE '50+' END AS age_bucket "
    "FROM patients) t GROUP BY age_bucket"
)


def test_validate_sql_accepts_valid_query():
    result = validate_sql(VALID_SQL)
    assert result["valid"] is True


def test_validate_sql_accepts_case_expression():
    result = validate_sql(SQL_WITH_CASE_FOR_AGE_BUCKETS)
    assert result["valid"] is True


def test_validate_sql_accepts_if_function():
    sql = (
        "SELECT sex, AVG(IF(bmi >= 30, bmi, NULL)) AS avg_obese_bmi "
        "FROM (SELECT DISTINCT patient_id, sex, bmi FROM patients) s "
        "GROUP BY sex"
    )
    result = validate_sql(sql)
    assert result["valid"] is True


def test_validate_sql_rejects_read_csv_function():
    result = validate_sql("SELECT * FROM read_csv('x.csv')")
    assert result["valid"] is False
    err = result["error"] or ""
    assert "READ_CSV" in err or "table function" in err.lower()


def test_validate_sql_accepts_single_branch_case():
    result = validate_sql(
        "SELECT COUNT(DISTINCT CASE WHEN mechanical_ventilation = 1 "
        "THEN patient_id END) AS n FROM patients"
    )
    assert result["valid"] is True


def test_validate_sql_still_rejects_unlisted_function_inside_case():
    result = validate_sql(
        "SELECT CASE WHEN age_years < 30 THEN read_csv('x') ELSE 'b' END FROM patients"
    )
    assert result["valid"] is False


def test_validate_sql_accepts_and_or_conditions():
    for sql in [
        "SELECT COUNT(*) FROM patients WHERE age_years > 50 AND sex = 'Male'",
        "SELECT COUNT(*) FROM patients WHERE age_years > 50 OR sex = 'Male'",
    ]:
        assert validate_sql(sql)["valid"] is True, sql


def test_validate_sql_accepts_cast():
    result = validate_sql("SELECT CAST(SUM(vasopressor_use) AS INTEGER) AS n FROM patients")
    assert result["valid"] is True


def test_validate_sql_still_rejects_unlisted_function_inside_and():
    result = validate_sql("SELECT COUNT(*) FROM patients WHERE age_years > 50 AND read_csv('x') IS NULL")
    assert result["valid"] is False


def test_validate_sql_rejects_unsafe_query():
    result = validate_sql("DROP TABLE patients")
    assert result["valid"] is False


def test_run_sql_executes_valid_query():
    result = run_sql(VALID_SQL, max_rows=10)
    assert result["status"] == "success"
    assert result["row_count"] >= 1


def test_run_sql_blocks_unsafe_query():
    result = run_sql("DROP TABLE patients")
    assert result["status"] == "error"


def test_build_success_final_result_metric_shape():
    from sql_agent.result_builder import build_success_final_result

    final = build_success_final_result(
        question="How many patients are obese?",
        sql="SELECT COUNT(DISTINCT patient_id) FROM patients WHERE bmi >= 30",
        tables_used=["patients"],
        execution={
            "status": "success",
            "columns": ["obese_patient_count"],
            "rows": [{"obese_patient_count": 42}],
            "row_count": 1,
            "truncated": False,
        },
        generation={
            "answer_title": "Patients with obesity",
            "explanation": "Counts distinct patients with BMI >= 30.",
            "assumptions": ["Obesity is defined as BMI >= 30."],
        },
    )

    assert final.status == "success"
    assert final.answer is not None
    assert final.answer.type == "metric"
    assert final.answer.value == 42
    assert final.metadata is not None
    assert final.metadata.verified is True
    assert final.data is not None
    assert final.data.row_count == 1


def test_azure_endpoint_keeps_only_scheme_and_host():
    from sql_agent.agent import _azure_base_endpoint

    assert _azure_base_endpoint("https://r.openai.azure.com/") == "https://r.openai.azure.com/"
    assert _azure_base_endpoint("https://r.services.ai.azure.com/openai/v1") == "https://r.services.ai.azure.com/"
    assert _azure_base_endpoint("https://r.openai.azure.com/openai/v1/responses") == "https://r.openai.azure.com/"
    assert _azure_base_endpoint("https://r.services.ai.azure.com/api/projects/p") == "https://r.services.ai.azure.com/"
    assert _azure_base_endpoint(None) is None


def test_counting_an_identifier_is_always_distinct_because_a_row_is_an_icu_day():
    from sql_agent.validator.repair import fix_distinct_identifier_count as fix

    out = fix("SELECT COUNT(patient_id) AS n FROM patients WHERE age > 60")
    assert "COUNT(DISTINCT patient_id)" in out
    assert fix("SELECT COUNT(DISTINCT patient_id) FROM patients") == "SELECT COUNT(DISTINCT patient_id) FROM patients"
    assert fix("SELECT COUNT(*) FROM patients") == "SELECT COUNT(*) FROM patients"
    assert fix("SELECT COUNT(age) FROM patients") == "SELECT COUNT(age) FROM patients"
    assert fix("SELECT COUNT(patient_id) OVER () FROM patients") == "SELECT COUNT(patient_id) OVER () FROM patients"

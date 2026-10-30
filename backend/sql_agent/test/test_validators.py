from sql_agent.tools.execution import run_sql
from sql_agent.validator import validate_sql

VALID_SQL = (
    "SELECT sex, AVG(age_years) AS avg_age FROM "
    "(SELECT DISTINCT patient_id, sex, age_years FROM patients) GROUP BY sex"
)


def test_validate_sql_accepts_valid_query():
    result = validate_sql(VALID_SQL)
    assert result["valid"] is True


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

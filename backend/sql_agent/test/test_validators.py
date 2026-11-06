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


def test_visualization_result_contains_chart_ready_rows_and_safe_presentation():
    from sql_agent.result_builder import build_success_final_result

    final = build_success_final_result(
        question="Show counts by sex and unit",
        sql="SELECT sex, COUNT(*) AS count, unit FROM patients GROUP BY sex, unit",
        tables_used=["patients"],
        execution={
            "status": "success",
            "columns": ["sex", "count", "unit"],
            "rows": [
                {"sex": "Female", "count": 8, "unit": "A"},
                {"sex": "Male", "count": 6, "unit": "A"},
            ],
            "row_count": 2,
            "truncated": False,
        },
        generation={
            "answer_title": "Counts by sex",
            "presentation": {
                "type": "pie",
                "x_axis": "sex",
                "y_axis": "count",
                "color_series": "unit",
            },
        },
        task_type="visualization_only",
    )

    assert final.status == "success"
    assert final.task_type == "visualization_only"
    assert final.data is not None and final.data.row_count == 2
    assert final.presentation is not None
    assert final.presentation.type == "bar"
    assert final.presentation.x_axis == "sex"
    assert final.presentation.y_axis == "count"
    assert final.presentation.color_series == "unit"


def test_visualization_with_duplicate_category_rows_falls_back_to_table():
    from sql_agent.result_builder import build_success_final_result

    final = build_success_final_result(
        question="Show counts by sex",
        sql="SELECT ...",
        tables_used=["patients"],
        execution={
            "status": "success",
            "columns": ["sex", "count"],
            "rows": [
                {"sex": "Female", "count": 8},
                {"sex": "Female", "count": 3},
                {"sex": "Male", "count": 6},
            ],
            "row_count": 3,
            "truncated": False,
        },
        generation={
            "presentation": {"type": "bar", "x_axis": "sex", "y_axis": "count"}
        },
        task_type="visualization_only",
    )

    assert final.presentation is not None
    assert final.presentation.type == "table"


def test_truncated_visualization_data_falls_back_to_table():
    from sql_agent.result_builder import build_success_final_result

    final = build_success_final_result(
        question="Show counts by sex",
        sql="SELECT ...",
        tables_used=["patients"],
        execution={
            "status": "success",
            "columns": ["sex", "count"],
            "rows": [{"sex": "Female", "count": 8}, {"sex": "Male", "count": 6}],
            "row_count": 2,
            "truncated": True,
        },
        generation={
            "presentation": {"type": "bar", "x_axis": "sex", "y_axis": "count"}
        },
        task_type="visualization_only",
    )

    assert final.presentation is not None
    assert final.presentation.type == "table"

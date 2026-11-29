"""Tests for the agent's tools (schema, dictionary, column info, SQL check and execution): no raw values are returned.
"""
from sql_agent.tools.database import TABLE_NAME
from sql_agent.tools.execution import execute_sql
from sql_agent.tools.schema import get_column_info, get_data_dictionary, get_schema
from sql_agent.tools.validation import check_sql

VALID_SQL = (
    "SELECT sex, AVG(age_years) AS avg_age FROM "
    "(SELECT DISTINCT patient_id, sex, age_years FROM patients) GROUP BY sex"
)


def test_get_schema_returns_table_and_columns():
    schema = get_schema.invoke({})

    assert schema["table_name"] == TABLE_NAME
    assert schema["row_count"] > 0
    assert schema["column_count"] > 0
    column_names = {column["name"] for column in schema["columns"]}
    assert "patient_id" in column_names
    assert "age_years" in column_names


def test_get_data_dictionary_returns_documented_columns():
    dictionary = get_data_dictionary.invoke({})

    assert dictionary["table_name"] == TABLE_NAME
    assert dictionary["columns"]
    documented = {entry["name"] for entry in dictionary["columns"]}
    assert "patient_id" in documented
    assert all(entry["description"] for entry in dictionary["columns"])


def test_get_data_dictionary_scopes_filtered_metadata_to_requested_columns():
    dictionary = get_data_dictionary.invoke({"column_names": "sex,age_years"})

    entries = {entry["name"]: entry for entry in dictionary["columns"]}
    assert set(entries) == {"sex", "age_years"}
    assert entries["sex"]["units_or_values"] == "Female; Male"
    assert entries["age_years"]["type"] == "integer"
    assert "patient_id" not in dictionary["undocumented_columns"]
    assert "patient_id" not in dictionary["unknown_dictionary_columns"]


def test_get_column_info_profiles_identifier_without_raw_values():
    profile = get_column_info.invoke({"column_name": "patient_id"})

    assert profile["column"] == "patient_id"
    assert profile["profile_type"] == "identifier"
    assert "value_counts" not in profile


def test_get_column_info_unknown_column_returns_error():
    profile = get_column_info.invoke({"column_name": "not_a_real_column"})

    assert "error" in profile


def test_get_column_info_does_not_return_raw_category_values():
    profile = get_column_info.invoke({"column_name": "sex"})

    assert "value_counts" not in profile
    assert "top_values" not in profile


def test_check_sql_tool_delegates_to_validator():
    valid = check_sql.invoke({"sql": VALID_SQL})
    invalid = check_sql.invoke({"sql": "DROP TABLE patients"})

    assert valid["valid"] is True
    assert invalid["valid"] is False


def test_execute_sql_tool_runs_valid_query():
    result = execute_sql.invoke({"sql": VALID_SQL, "max_rows": 5})

    assert result["status"] == "success"
    assert result["row_count"] >= 1
    assert result["columns"]


def test_execute_sql_tool_rejects_invalid_max_rows():
    result = execute_sql.invoke({"sql": VALID_SQL, "max_rows": 0})

    assert result["status"] == "error"

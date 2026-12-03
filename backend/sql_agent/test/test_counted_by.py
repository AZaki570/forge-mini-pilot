"""Tests that the model's declared counted_by and n fields are accepted, validated and carried into the final result.
"""
import pytest
from pydantic import ValidationError

from sql_agent.config import PROMPT_PATH
from sql_agent.result_builder import build_success_final_result
from sql_agent.state import SQLResponse

DECLARED = {
    "counted_by": "percent",
    "denominator": "patients",
    "key_columns": ["sex"],
    "n_column": "n",
}


def test_sql_response_accepts_declared_fields():
    response = SQLResponse(status="success", sql="SELECT 1", **DECLARED)
    dumped = response.model_dump()
    for name, value in DECLARED.items():
        assert dumped[name] == value


def test_sql_response_rejects_unknown_counted_by():
    with pytest.raises(ValidationError):
        SQLResponse(status="success", sql="SELECT 1", counted_by="furlongs")


def test_sql_response_declared_fields_default_to_empty():
    response = SQLResponse(status="success", sql="SELECT 1")
    assert response.counted_by is None
    assert response.denominator is None
    assert response.key_columns == []
    assert response.n_column is None


def test_success_result_carries_declared_fields():
    execution = {
        "status": "success",
        "columns": ["sex", "n", "pct_died"],
        "rows": [{"sex": "Female", "n": 50, "pct_died": 8.0}, {"sex": "Male", "n": 50, "pct_died": 10.0}],
        "row_count": 2,
        "truncated": False,
    }
    result = build_success_final_result(
        question="Mortality by sex?",
        sql="SELECT sex, COUNT(*) AS n, 0 AS pct_died FROM patients GROUP BY sex",
        tables_used=["patients"],
        execution=execution,
        generation={"status": "success", **DECLARED},
    )
    for name, value in DECLARED.items():
        assert getattr(result.metadata, name) == value
    assert result.metadata.cross_check is None


def test_prompt_requires_counted_by_and_n():
    prompt = PROMPT_PATH.read_text()
    for needed in ["counted_by", "denominator", "key_columns", "n_column", "18-29", "65+", "icu_stays"]:
        assert needed in prompt

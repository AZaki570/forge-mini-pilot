"""Edge cases for analytical_problem: correct per-patient SQL must pass, the join-back fan-out must be caught."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from llm_checker.agent import analytical_problem  # noqa: E402

COUNT_Q = "How many patients had mechanical ventilation on day 3?"
AVG_Q = "What is the average age of patients who had mechanical ventilation?"

ACCEPT = [
    (COUNT_Q, "SELECT COUNT(*) FROM (SELECT patient_id FROM patients WHERE icu_day=3 AND mechanical_ventilation=1 "
              "QUALIFY ROW_NUMBER() OVER (PARTITION BY patient_id ORDER BY icu_day)=1)"),
    (COUNT_Q, "SELECT COUNT(*) FROM (SELECT patient_id FROM patients WHERE icu_day=3 UNION "
              "SELECT patient_id FROM patients WHERE mechanical_ventilation=1)"),
    (COUNT_Q, "WITH a AS (SELECT patient_id FROM patients GROUP BY patient_id), b AS (SELECT patient_id FROM a) "
              "SELECT COUNT(patient_id) FROM b"),
    (COUNT_Q, "SELECT APPROX_COUNT_DISTINCT(patient_id) FROM patients WHERE icu_day=3"),
    (AVG_Q, "SELECT AVG(age_years) FROM (SELECT patient_id, age_years FROM patients WHERE mechanical_ventilation=1 "
            "QUALIFY ROW_NUMBER() OVER (PARTITION BY patient_id ORDER BY icu_day)=1)"),
    (AVG_Q, "WITH c AS (SELECT DISTINCT patient_id FROM patients WHERE mechanical_ventilation=1), "
            "d AS (SELECT DISTINCT patient_id, age_years FROM patients) "
            "SELECT AVG(d.age_years) FROM c JOIN d USING(patient_id)"),
    ("What is the average age of patients?", "SELECT AVG(age_years) FROM patients WHERE icu_day=1"),
    ("What percent of patients died?", "SELECT 100.0*AVG(in_hospital_death) FROM (SELECT patient_id, in_hospital_death "
     "FROM patients QUALIFY ROW_NUMBER() OVER (PARTITION BY patient_id ORDER BY icu_day)=1)"),
]

REJECT = [
    (AVG_Q, "WITH c AS (SELECT DISTINCT patient_id FROM patients WHERE mechanical_ventilation=1) "
            "SELECT AVG(p.age_years) FROM c JOIN patients p ON p.patient_id=c.patient_id"),
    (AVG_Q, "SELECT AVG(p.age_years) FROM patients p WHERE p.patient_id IN "
            "(SELECT patient_id FROM patients WHERE mechanical_ventilation=1)"),
    (AVG_Q, "WITH c AS (SELECT DISTINCT patient_id FROM patients WHERE mechanical_ventilation=1) "
            "SELECT SUM(p.age_years)/COUNT(*) FROM c JOIN patients p USING(patient_id)"),
]


@pytest.mark.parametrize("question,sql", ACCEPT)
def test_correct_per_patient_sql_is_not_flagged(question, sql):
    assert analytical_problem(question, sql) is None


@pytest.mark.parametrize("question,sql", REJECT)
def test_join_back_fan_out_is_flagged(question, sql):
    assert analytical_problem(question, sql) is not None

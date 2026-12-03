"""A step left at one row per ICU day is collapsed in code; COUNT(*) stays legal wherever it counts the right thing."""
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from llm_checker.agent import analytical_problem, apply_daily_step_collapse

DATA = Path(__file__).resolve().parents[3] / "data" / "icu_synthetic_patient_days.csv"
QUESTION = ("Among patients who received mechanical ventilation at least once during their ICU stay, calculate the "
            "percentage of surviving patients discharged to each discharge location.")

PASTED = """
WITH vent_patients AS (SELECT DISTINCT patient_id FROM patients WHERE mechanical_ventilation > 0),
survivors_in_vent_cohort AS (
  SELECT t1.icu_discharge_location FROM patients AS t1
  INNER JOIN vent_patients AS t2 ON t1.patient_id = t2.patient_id WHERE t1.in_hospital_death = 0),
location_counts AS (SELECT icu_discharge_location, COUNT(*) AS patients FROM survivors_in_vent_cohort GROUP BY icu_discharge_location)
SELECT t1.icu_discharge_location, t1.patients, 100.0 * t1.patients / SUM(t1.patients) OVER () AS share_pct
FROM location_counts AS t1 ORDER BY share_pct DESC"""


@pytest.fixture(scope="module")
def frame():
    return pd.read_csv(DATA)


def run(frame, sql):
    con = duckdb.connect()
    con.register("patients", frame)
    return con.execute(sql).df()


def test_the_pasted_writer_sql_is_collapsed_and_then_counts_patients(frame):
    assert "one row per ICU day" in (analytical_problem(QUESTION, PASTED) or "")
    fixed, changed = apply_daily_step_collapse(QUESTION, PASTED)
    assert changed and "DISTINCT" in fixed and "patient_id" in fixed
    assert analytical_problem(QUESTION, fixed) is None
    got = run(frame, fixed).set_index("icu_discharge_location")["patients"].to_dict()
    ventilated = frame[frame.mechanical_ventilation > 0].patient_id.unique()
    people = frame[frame.patient_id.isin(ventilated)].groupby("patient_id").agg(
        dead=("in_hospital_death", "max"), loc=("icu_discharge_location", "first"))
    expected = people[people.dead == 0]["loc"].value_counts().to_dict()
    assert got == expected
    assert abs(run(frame, fixed)["share_pct"].sum() - 100) < 1e-9


def test_a_step_that_selects_a_day_level_column_is_left_for_the_guard():
    sql = PASTED.replace("SELECT t1.icu_discharge_location FROM", "SELECT t1.icu_discharge_location, t1.lowest_spo2_pct FROM")
    fixed, changed = apply_daily_step_collapse(QUESTION, sql)
    assert not changed and fixed == sql
    assert "one row per ICU day" in (analytical_problem(QUESTION, sql) or "")


def test_a_patient_days_question_is_never_collapsed():
    question = "How many patient-days of ventilation were there for survivors by discharge location?"
    fixed, changed = apply_daily_step_collapse(question, PASTED)
    assert not changed and fixed == PASTED


def test_sql_that_is_already_fine_is_not_touched():
    good = """WITH p AS (SELECT patient_id, icu_discharge_location, MAX(in_hospital_death) AS died FROM patients
    GROUP BY patient_id, icu_discharge_location HAVING SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) > 0)
    SELECT icu_discharge_location, COUNT(*) AS n FROM p WHERE died = 0 GROUP BY 1"""
    assert apply_daily_step_collapse(QUESTION, good) == (good, False)


def test_a_step_that_already_has_distinct_or_group_is_not_wrapped_again():
    sql = PASTED.replace("SELECT t1.icu_discharge_location FROM patients AS t1",
                         "SELECT DISTINCT t1.patient_id, t1.icu_discharge_location FROM patients AS t1")
    assert apply_daily_step_collapse(QUESTION, sql) == (sql, False)


@pytest.mark.parametrize("question,sql", [
    # (a) a question about ICU days: the rows are the thing counted
    ("How many patient-days of mechanical ventilation were there per diagnosis category?",
     "SELECT primary_diagnosis_category, COUNT(*) AS days FROM patients WHERE mechanical_ventilation = 1 GROUP BY 1"),
    # (b) over a step that already has one row per patient
    ("How many patients are there per diagnosis category?",
     "WITH p AS (SELECT patient_id, primary_diagnosis_category FROM patients GROUP BY patient_id, primary_diagnosis_category) "
     "SELECT primary_diagnosis_category, COUNT(*) AS n FROM p GROUP BY 1"),
    # (b) one row per stay, for a stay question
    ("How many ICU stays are there per diagnosis category?",
     "WITH s AS (SELECT icu_visit_id, primary_diagnosis_category FROM patients GROUP BY icu_visit_id, primary_diagnosis_category) "
     "SELECT primary_diagnosis_category, COUNT(*) AS n FROM s GROUP BY 1"),
    # (c) counting the groups of an aggregated step
    ("How many diagnosis categories have more than five patients?",
     "WITH g AS (SELECT primary_diagnosis_category, COUNT(DISTINCT patient_id) AS n FROM patients GROUP BY 1) "
     "SELECT COUNT(*) AS categories FROM g WHERE n > 5"),
    # (d) COUNT(*) FILTER over a per-patient step
    ("How many patients died in hospital?",
     "WITH p AS (SELECT patient_id, MAX(in_hospital_death) AS died FROM patients GROUP BY patient_id) "
     "SELECT COUNT(*) FILTER (WHERE died = 1) AS deaths FROM p"),
])
def test_count_star_is_not_flagged_where_it_counts_the_right_thing(question, sql):
    assert analytical_problem(question, sql) is None
    assert apply_daily_step_collapse(question, sql) == (sql, False)


def test_count_star_over_a_daily_step_is_flagged_for_people_but_not_for_days():
    sql = ("WITH d AS (SELECT t1.icu_discharge_location FROM patients AS t1 WHERE t1.mechanical_ventilation = 1) "
           "SELECT icu_discharge_location, COUNT(*) AS n FROM d GROUP BY 1")
    people = "How many patients were ventilated by discharge location?"
    assert analytical_problem(people, sql) is not None
    fixed, changed = apply_daily_step_collapse(people, sql)
    assert changed and "DISTINCT" in fixed and analytical_problem(people, fixed) is None
    assert analytical_problem("How many patient-days of ventilation by discharge location?", sql) is None

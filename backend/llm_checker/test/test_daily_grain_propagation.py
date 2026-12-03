"""A join that brings the daily rows back must not be counted later as if each row were a patient."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from llm_checker.agent import analytical_problem  # noqa: E402

QUESTION = ("Among patients who received mechanical ventilation at least once during their ICU stay, calculate the "
            "percentage of surviving patients discharged to each discharge location.")

PASTED_WRITER_SQL = """
WITH vent_patients AS (
  SELECT DISTINCT patient_id FROM patients WHERE mechanical_ventilation > 0
),
survivors_in_vent_cohort AS (
  SELECT t1.icu_discharge_location
  FROM patients AS t1
  INNER JOIN vent_patients AS t2 ON t1.patient_id = t2.patient_id
  WHERE t1.in_hospital_death = 0
),
location_counts AS (
  SELECT icu_discharge_location, COUNT(*) AS patients FROM survivors_in_vent_cohort GROUP BY icu_discharge_location
)
SELECT t1.icu_discharge_location, t1.patients, 100.0 * t1.patients / SUM(t1.patients) OVER () AS share_pct
FROM location_counts AS t1
ORDER BY share_pct DESC
"""

CORRECTED_SQL = """
WITH per_patient AS (
  SELECT patient_id, icu_discharge_location, in_hospital_death
  FROM patients
  GROUP BY patient_id, icu_discharge_location, in_hospital_death
  HAVING SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) > 0
),
survivors AS (SELECT icu_discharge_location FROM per_patient WHERE in_hospital_death = 0),
location_counts AS (SELECT icu_discharge_location, COUNT(*) AS patients FROM survivors GROUP BY icu_discharge_location)
SELECT icu_discharge_location, patients, 100.0 * patients / SUM(patients) OVER () AS share_pct
FROM location_counts ORDER BY share_pct DESC
"""


def test_pasted_writer_sql_is_flagged_for_counting_the_rows_a_join_brought_back():
    problem = analytical_problem(QUESTION, PASTED_WRITER_SQL)
    assert problem is not None and "one row per ICU day" in problem and "COUNT(DISTINCT patient_id)" in problem


def test_a_per_patient_step_counted_with_count_star_is_fine():
    assert analytical_problem(QUESTION, CORRECTED_SQL) is None


def test_count_distinct_patient_over_a_daily_step_is_fine():
    sql = """
WITH ventilated_days AS (SELECT patient_id, icu_discharge_location, in_hospital_death FROM patients
                         WHERE mechanical_ventilation > 0 AND in_hospital_death = 0)
SELECT icu_discharge_location, COUNT(DISTINCT patient_id) AS patients FROM ventilated_days GROUP BY 1
"""
    assert analytical_problem(QUESTION, sql) is None


def test_a_max_over_a_daily_step_is_safe():
    sql = """
WITH vent AS (SELECT DISTINCT patient_id FROM patients WHERE mechanical_ventilation > 0),
days AS (SELECT t1.icu_discharge_location, t1.hospital_length_of_stay_days FROM patients AS t1
         JOIN vent AS t2 ON t1.patient_id = t2.patient_id)
SELECT icu_discharge_location, MAX(hospital_length_of_stay_days) AS longest FROM days GROUP BY 1
"""
    assert analytical_problem("Which patients on ventilation stayed longest in each discharge location?", sql) is None


def test_a_patient_days_question_may_count_daily_rows():
    sql = """
WITH vent AS (SELECT DISTINCT patient_id FROM patients WHERE mechanical_ventilation > 0),
days AS (SELECT t1.icu_discharge_location FROM patients AS t1 JOIN vent AS t2 ON t1.patient_id = t2.patient_id)
SELECT icu_discharge_location, COUNT(*) AS patient_days FROM days GROUP BY 1
"""
    assert analytical_problem("How many patient-days of care did ventilated patients get, by discharge location?",
                              sql) is None


def test_a_day_pinned_join_keeps_one_row_per_patient():
    sql = """
WITH vent AS (SELECT DISTINCT patient_id FROM patients WHERE mechanical_ventilation > 0),
first_day AS (SELECT t1.icu_discharge_location FROM patients AS t1 JOIN vent AS t2 ON t1.patient_id = t2.patient_id
              WHERE t1.icu_day = 1)
SELECT icu_discharge_location, COUNT(*) AS patients FROM first_day GROUP BY 1
"""
    assert analytical_problem("How many ventilated patients were discharged to each location?", sql) is None


@pytest.mark.parametrize("side", ["writer_sql", "checker_sql"])
def test_recipe_skeletons_are_not_flagged_by_the_new_guard(side):
    from backend.tests import test_recipes as t

    for question, name in t.QUESTION_TO_RECIPE:
        assert analytical_problem(question, t.filled(name, side)) is None, (name, side)

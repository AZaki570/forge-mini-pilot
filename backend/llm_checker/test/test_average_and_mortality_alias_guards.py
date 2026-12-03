"""Two guards: an average of daily values must not be MAX/MIN, and a mortality column must not count survivors."""
import pytest

from llm_checker.agent import analytical_problem

Q3 = ("Identify all patients who received mechanical ventilation at least once during their ICU stay. Calculate the total "
      "number of ventilated days for each patient and categorize them into three groups: 1-2 days, 3-5 days, and 6 or "
      "more days. For each group, calculate the number of unique patients, in-hospital mortality rate, average hospital "
      "length of stay, average daily lowest oxygen saturation during ventilated days, and percentage of patients who "
      "also received vasopressors on at least one ventilated day.")
Q3_WITH_SURVIVORS = Q3 + " Additionally, calculate the percentage of surviving patients discharged to each discharge location."

MAX_SPO2 = """
WITH p AS (SELECT patient_id, SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS vent_days,
  MAX(CASE WHEN mechanical_ventilation = 1 THEN lowest_spo2_pct END) AS spo2_on_vent,
  MAX(in_hospital_death) AS died, MAX(hospital_length_of_stay_days) AS hospital_los,
  MAX(CASE WHEN mechanical_ventilation = 1 AND vasopressor_use = 1 THEN 1 ELSE 0 END) AS also_pressors
  FROM patients GROUP BY patient_id HAVING SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) > 0)
SELECT CASE WHEN vent_days <= 2 THEN '1-2 days' WHEN vent_days <= 5 THEN '3-5 days' ELSE '6+ days' END AS grp,
  COUNT(*) AS patients, 100.0 * AVG(died) AS mortality_rate, AVG(hospital_los) AS avg_hospital_los,
  AVG(spo2_on_vent) AS avg_spo2, 100.0 * AVG(also_pressors) AS pct_vasopressors
FROM p GROUP BY 1 ORDER BY MIN(vent_days)"""

AVG_SPO2 = MAX_SPO2.replace("MAX(CASE WHEN mechanical_ventilation = 1 THEN lowest_spo2_pct END)",
                            "AVG(CASE WHEN mechanical_ventilation = 1 THEN lowest_spo2_pct END)")

SURVIVOR_ALIAS = """
WITH p AS (SELECT patient_id, SUM(mechanical_ventilation) AS vent_days,
  MAX(CASE WHEN in_hospital_death = 0 THEN 1 ELSE 0 END) AS is_survivor
  FROM patients GROUP BY patient_id HAVING SUM(mechanical_ventilation) > 0)
SELECT CASE WHEN vent_days <= 2 THEN '1-2 days' ELSE '3+ days' END AS grp, COUNT(*) AS patients,
  AVG(CASE WHEN is_survivor = 1 THEN 1.0 ELSE 0.0 END) * 100.0 AS mortality_rate
FROM p GROUP BY 1"""


def test_max_of_the_daily_values_is_flagged_for_an_average_daily_question():
    for question in (Q3, Q3_WITH_SURVIVORS):
        problem = analytical_problem(question, MAX_SPO2) or ""
        assert "lowest_spo2_pct" in problem and "MAX/MIN" in problem and "AVG(CASE WHEN" in problem


def test_the_checker_pattern_with_a_max_over_the_daily_column_is_flagged_too():
    sql = """
WITH s AS (SELECT patient_id, SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS ventilated_days,
  MAX(CASE WHEN mechanical_ventilation = 1 THEN lowest_spo2_pct END) AS max_lowest_spo2_pct, MAX(in_hospital_death) AS died
  FROM patients GROUP BY patient_id HAVING SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) > 0)
SELECT CASE WHEN ventilated_days BETWEEN 1 AND 2 THEN '1-2 days' ELSE '3+ days' END AS grp, COUNT(DISTINCT patient_id) AS n,
  100.0 * AVG(died) AS mortality_rate, AVG(max_lowest_spo2_pct) AS avg_lowest_spo2
FROM s GROUP BY 1"""
    assert "MAX/MIN" in (analytical_problem(Q3, sql) or "")


def test_an_average_inside_the_per_patient_step_is_not_flagged():
    assert analytical_problem(Q3, AVG_SPO2) is None
    pooled = "SELECT AVG(lowest_spo2_pct) AS avg_spo2 FROM patients WHERE mechanical_ventilation = 1"
    assert "MAX/MIN" not in (analytical_problem(Q3, pooled) or "")


def test_a_question_without_the_word_daily_keeps_the_per_patient_minimum_reading():
    question = "What is the average lowest oxygen saturation among ventilated patients?"
    sql = ("SELECT AVG(m) AS avg_lowest_spo2 FROM (SELECT patient_id, MIN(lowest_spo2_pct) AS m FROM patients "
           "WHERE mechanical_ventilation = 1 GROUP BY patient_id)")
    assert "MAX/MIN" not in (analytical_problem(question, sql) or "")


def test_a_survivors_flag_alias_averaged_into_a_mortality_column_is_flagged():
    for question in (Q3, Q3_WITH_SURVIVORS):
        problem = analytical_problem(question, SURVIVOR_ALIAS) or ""
        assert "counts survivors" in problem and "in_hospital_death = 1" in problem


def test_a_death_flag_or_a_complement_is_not_flagged():
    deaths = SURVIVOR_ALIAS.replace("in_hospital_death = 0", "in_hospital_death = 1")
    assert "counts survivors" not in (analytical_problem(Q3, deaths) or "")
    complement = SURVIVOR_ALIAS.replace("AVG(CASE WHEN is_survivor = 1 THEN 1.0 ELSE 0.0 END) * 100.0",
                                        "100.0 - 100.0 * AVG(is_survivor)")
    assert "counts survivors" not in (analytical_problem(Q3, complement) or "")
    inverted = SURVIVOR_ALIAS.replace("is_survivor = 1", "is_survivor = 0")
    assert "counts survivors" not in (analytical_problem(Q3, inverted) or "")


def test_a_survival_column_named_for_survival_is_not_flagged():
    sql = SURVIVOR_ALIAS.replace("AS mortality_rate", "AS survival_rate")
    assert "counts survivors" not in (analytical_problem(Q3_WITH_SURVIVORS, sql) or "")


@pytest.mark.parametrize("side", ["writer_sql", "checker_sql"])
def test_the_days_count_recipe_skeletons_pass_both_guards(side):
    from backend.tests import test_recipes

    sql = test_recipes.filled("days_count_groups", side)
    problem = analytical_problem(test_recipes.Q3, sql) or ""
    assert "MAX/MIN" not in problem and "counts survivors" not in problem
    assert analytical_problem(test_recipes.Q3, sql) is None

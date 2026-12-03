"""A column named for one day must read that day: its CASE has to test icu_day."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.tests import test_recipes as recipes_test  # noqa: E402
from llm_checker.agent import analytical_problem  # noqa: E402

BAD = """
WITH per_patient AS (
  SELECT patient_id, age_years,
    MAX(CASE WHEN lowest_map_mmhg IS NOT NULL THEN lowest_map_mmhg END) AS map_day1,
    MAX(CASE WHEN icu_day = 3 THEN lowest_map_mmhg END) AS map_day3,
    MAX(CASE WHEN highest_creatinine_mg_dl IS NOT NULL THEN highest_creatinine_mg_dl END) AS creatinine_day1,
    MAX(CASE WHEN icu_day = 3 THEN highest_creatinine_mg_dl END) AS creatinine_day3
  FROM patients GROUP BY patient_id, age_years)
SELECT 100.0 * AVG(CASE WHEN map_day1 - map_day3 >= 10 THEN 1 ELSE 0 END) AS pct FROM per_patient"""

QUESTION = "Among patients, find those whose lowest MAP decreased by at least 10 mmHg between ICU day 1 and day 3."


def test_a_day_named_column_without_an_icu_day_test_is_flagged():
    problem = analytical_problem(QUESTION, BAD) or ""
    assert "map_day1" in problem and "icu_day" in problem


def test_two_day_columns_with_the_same_expression_are_flagged():
    sql = BAD.replace("MAX(CASE WHEN lowest_map_mmhg IS NOT NULL THEN lowest_map_mmhg END) AS map_day1",
                      "MAX(CASE WHEN icu_day = 3 THEN lowest_map_mmhg END) AS map_day1")
    problem = analytical_problem(QUESTION, sql) or ""
    assert "same expression" in problem and "map_day3" in problem


def test_the_recipe_patterns_are_not_flagged():
    for side in ("writer_sql", "checker_sql"):
        sql = recipes_test.filled("change_between_days", side)
        assert analytical_problem(recipes_test.Q2, sql) is None


def test_plain_queries_and_flags_without_day_pivot_names_are_not_flagged():
    plain = "SELECT sex, AVG(age_years) AS mean_age FROM (SELECT DISTINCT patient_id, sex, age_years FROM patients) GROUP BY sex"
    assert analytical_problem("What is the average age for each sex?", plain) is None
    flag = ("SELECT patient_id, MAX(CASE WHEN lowest_map_mmhg < 65 THEN 1 ELSE 0 END) AS low_map_day1 FROM patients "
            "GROUP BY patient_id")
    assert "low_map_day1" not in (analytical_problem("Which patients had a low MAP?", flag) or "")
    first = "SELECT patient_id, MIN(icu_day) AS first_day FROM patients GROUP BY patient_id"
    assert analytical_problem("When was the first day?", first) is None

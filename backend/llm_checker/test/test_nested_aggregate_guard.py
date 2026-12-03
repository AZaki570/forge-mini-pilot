"""A nested aggregate is refused before execution; legal window and recipe patterns are not."""
import pytest

from question import recipes
from backend.tests import test_recipes as tr
from llm_checker.agent import analytical_problem

QUESTION = "For each diagnosis category, what is the average length of stay?"

NESTED = """
SELECT patient_id,
  MAX(CASE WHEN (MAX(CASE WHEN icu_day = 1 THEN lowest_map_mmhg END)
               - MAX(CASE WHEN icu_day = 3 THEN lowest_map_mmhg END)) >= 10 THEN 1 ELSE 0 END) AS dropped
FROM patients GROUP BY patient_id"""


def test_the_pasted_nested_aggregate_is_flagged_with_the_fix():
    problem = analytical_problem(QUESTION, NESTED) or ""
    assert "nested inside another aggregate" in problem
    assert "NEXT step" in problem and "icu_day = N" in problem


def test_the_plain_nested_forms_are_flagged():
    assert analytical_problem(QUESTION, "SELECT AVG(MAX(icu_length_of_stay_days)) FROM patients")
    assert analytical_problem(QUESTION, "SELECT SUM(COUNT(*)) FROM patients GROUP BY sex")


@pytest.mark.parametrize("sql", [
    # window over an aggregate is legal
    "SELECT sex, SUM(COUNT(*)) OVER () AS total FROM patients GROUP BY sex",
    "SELECT sex, 100.0 * COUNT(*) / SUM(COUNT(*)) OVER () AS share FROM patients GROUP BY sex",
    "SELECT sex, AVG(SUM(icu_length_of_stay_days)) OVER (ORDER BY sex) FROM patients GROUP BY sex",
    # aggregate over a window function
    "SELECT MAX(r) FROM (SELECT ROW_NUMBER() OVER (PARTITION BY patient_id ORDER BY icu_day) AS r FROM patients)",
    # scalar subquery with its own aggregate inside an aggregate
    "SELECT SUM(CASE WHEN icu_length_of_stay_days > (SELECT AVG(icu_length_of_stay_days) FROM patients) THEN 1 ELSE 0 END) FROM patients",
])
def test_legal_window_and_subquery_patterns_are_not_flagged(sql):
    problem = analytical_problem(QUESTION, sql) or ""
    assert "nested inside another aggregate" not in problem


@pytest.mark.parametrize("name,side", tr.CASES)
def test_recipe_skeletons_are_not_flagged_as_nested(name, side):
    question = next(q for q, recipe_name in tr.QUESTION_TO_RECIPE if recipe_name == name)
    problem = analytical_problem(question, tr.filled(name, side)) or ""
    assert "nested inside another aggregate" not in problem

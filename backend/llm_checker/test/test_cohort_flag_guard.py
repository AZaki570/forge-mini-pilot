"""'Among patients who received mechanical ventilation ...' must filter the patients, not just be mentioned."""
import pytest

from llm_checker.agent import _leading_flag_cohorts, analytical_problem

PART_2 = ("Among patients who received mechanical ventilation at least once during their ICU stay, calculate the "
          "percentage of surviving patients discharged to each discharge location.")

EVERYONE = """
WITH p AS (SELECT patient_id, in_hospital_death, icu_discharge_location FROM patients GROUP BY ALL),
s AS (SELECT * FROM p WHERE in_hospital_death = 0),
c AS (SELECT icu_discharge_location, COUNT(*) AS patients FROM s GROUP BY ALL)
SELECT icu_discharge_location, 100.0 * patients / SUM(patients) OVER () AS share_pct FROM c"""

WITH_HAVING = EVERYONE.replace(
    "FROM patients GROUP BY ALL)", "FROM patients GROUP BY ALL HAVING SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) > 0)", 1)

WITH_WHERE = """
WITH v AS (SELECT DISTINCT patient_id FROM patients WHERE mechanical_ventilation = 1),
p AS (SELECT patient_id, in_hospital_death, icu_discharge_location FROM patients WHERE patient_id IN (SELECT patient_id FROM v) GROUP BY ALL),
s AS (SELECT * FROM p WHERE in_hospital_death = 0),
c AS (SELECT icu_discharge_location, COUNT(*) AS patients FROM s GROUP BY ALL)
SELECT icu_discharge_location, 100.0 * patients / SUM(patients) OVER () AS share_pct FROM c"""

WITH_ALIAS = """
WITH p AS (SELECT patient_id, in_hospital_death, icu_discharge_location,
    SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS vent_days FROM patients GROUP BY ALL),
s AS (SELECT * FROM p WHERE vent_days > 0 AND in_hospital_death = 0),
c AS (SELECT icu_discharge_location, COUNT(*) AS patients FROM s GROUP BY ALL)
SELECT icu_discharge_location, 100.0 * patients / SUM(patients) OVER () AS share_pct FROM c"""


def test_the_leading_clause_names_the_flag():
    assert [c for c, _ in _leading_flag_cohorts(PART_2)] == ["mechanical_ventilation"]
    assert [c for c, _ in _leading_flag_cohorts(
        "Among ICU patients who required vasopressors, report mortality by sex")] == ["vasopressor_use"]
    assert [c for c, _ in _leading_flag_cohorts("Among patients who were ventilated, count by sex")] == ["mechanical_ventilation"]


def test_everyone_counted_is_flagged_with_the_fix():
    problem = analytical_problem(PART_2, EVERYONE)
    assert problem and "restricts the population" in problem and "WHERE/HAVING" in problem


@pytest.mark.parametrize("sql", [WITH_HAVING, WITH_WHERE, WITH_ALIAS])
def test_a_filter_on_the_flag_is_accepted(sql):
    assert analytical_problem(PART_2, sql) is None


@pytest.mark.parametrize("question", [
    "Calculate the percentage of surviving patients discharged to each discharge location.",
    "What percentage of patients died?",
    "Identify all patients who received mechanical ventilation at least once, then count them by sex.",
    "Among patients who stayed in the ICU for at least three days, calculate mortality by sex.",
    "Among patients with sepsis, report the percentage who also received vasopressors on at least one ventilated day.",
])
def test_questions_without_a_leading_flag_clause_are_left_alone(question):
    assert _leading_flag_cohorts(question) == []
    assert analytical_problem(question, EVERYONE) is None or "restricts the population" not in analytical_problem(question, EVERYONE)


def test_the_share_recipe_skeletons_are_not_flagged_for_the_part_2_question():
    from question import recipes
    from backend.tests.test_recipes import filled

    for side in ("writer_sql", "checker_sql"):
        assert analytical_problem(PART_2, filled("share_among_subset", side)) is None

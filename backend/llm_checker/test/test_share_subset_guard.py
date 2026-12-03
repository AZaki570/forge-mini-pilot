"""Share-among-a-subset questions: the subset must be kept with a filter, and the denominator is the subset total."""
import pytest

from question import recipes
from llm_checker.agent import analytical_problem

PART_2 = ("Among patients who received mechanical ventilation at least once during their ICU stay, calculate the "
          "percentage of surviving patients discharged to each discharge location.")

# What the writer produced for part 2 in the live run: survivors kept in a WHERE, scalar-subquery denominator.
WRITER_SQL = """
WITH patient_status AS (
  SELECT patient_id,
    MAX(CASE WHEN mechanical_ventilation >= 1 THEN 1 ELSE 0 END) AS ventilated_flag,
    MAX(CASE WHEN in_hospital_death = 1 THEN 1 ELSE 0 END) AS died_flag,
    icu_discharge_location
  FROM patients
  GROUP BY patient_id, icu_discharge_location
),
surviving_ventilated AS (
  SELECT icu_discharge_location FROM patient_status WHERE ventilated_flag = 1 AND died_flag = 0
)
SELECT icu_discharge_location, COUNT(icu_discharge_location) AS patients,
  100.0 * COUNT(icu_discharge_location) / (SELECT COUNT(*) FROM surviving_ventilated) AS share_pct
FROM surviving_ventilated
GROUP BY icu_discharge_location
ORDER BY share_pct DESC
"""

# What the checker produced: survivors only inside a CASE, each location divided by its own patient count.
CHECKER_SQL = """
WITH patient_ventilation AS (
  SELECT DISTINCT patient_id,
    MAX(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS received_ventilation,
    patients.icu_discharge_location, patients.in_hospital_death
  FROM patients
  GROUP BY patient_id, patients.icu_discharge_location, patients.in_hospital_death
)
SELECT icu_discharge_location AS discharge_location,
  COUNT(CASE WHEN in_hospital_death = 0 THEN 1 END) AS surviving_patients_count,
  100.0 * COUNT(CASE WHEN in_hospital_death = 0 THEN 1 END) / COUNT(*) AS survival_rate_pct
FROM patient_ventilation
WHERE received_ventilation = 1
GROUP BY icu_discharge_location
ORDER BY survival_rate_pct DESC
"""


def test_the_recipe_cues_still_match_the_part_two_wording():
    assert "share_among_subset" in [r.name for r in recipes.matching(PART_2)]


def test_the_writers_sql_is_not_flagged():
    assert analytical_problem(PART_2, WRITER_SQL) is None


def test_the_checkers_sql_is_flagged_for_the_missing_survivor_filter_first():
    problem = analytical_problem(PART_2, CHECKER_SQL) or ""
    assert "share among surviving patients" in problem and "WHERE in_hospital_death = 0" in problem


def test_with_survivors_kept_the_own_total_denominator_is_flagged():
    fixed_filter = CHECKER_SQL.replace("WHERE received_ventilation = 1", "WHERE received_ventilation = 1 AND in_hospital_death = 0")
    problem = analytical_problem(PART_2, fixed_filter) or ""
    assert "each group's own total" in problem and "OVER ()" in problem


def test_a_window_a_scalar_subquery_or_a_cross_joined_total_is_not_flagged():
    base = """
WITH p AS (SELECT patient_id, icu_discharge_location, in_hospital_death,
    MAX(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS vent
  FROM patients GROUP BY patient_id, icu_discharge_location, in_hospital_death),
s AS (SELECT icu_discharge_location, COUNT(*) AS n FROM p WHERE vent = 1 AND in_hospital_death = 0
  GROUP BY icu_discharge_location)
"""
    window = base + "SELECT icu_discharge_location, 100.0 * n / SUM(n) OVER () AS share_pct FROM s"
    scalar = base + "SELECT icu_discharge_location, 100.0 * n / (SELECT SUM(n) FROM s) AS share_pct FROM s"
    cross = base + ", t AS (SELECT SUM(n) AS total FROM s) SELECT s.icu_discharge_location, 100.0 * s.n / t.total AS share_pct FROM s CROSS JOIN t"
    for sql in (window, scalar, cross):
        assert analytical_problem(PART_2, sql) is None, sql


@pytest.mark.parametrize("filter_text", [
    "WHERE in_hospital_death = 0", "WHERE in_hospital_death <> 1", "WHERE in_hospital_death < 1",
    "WHERE NOT in_hospital_death = 1",
])
def test_equivalent_survivor_filters_are_accepted(filter_text):
    sql = f"""
WITH p AS (SELECT patient_id, icu_discharge_location, in_hospital_death,
    MAX(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS vent
  FROM patients GROUP BY patient_id, icu_discharge_location, in_hospital_death),
s AS (SELECT icu_discharge_location, COUNT(*) AS n FROM p {filter_text} AND vent = 1 GROUP BY icu_discharge_location)
SELECT icu_discharge_location, 100.0 * n / SUM(n) OVER () AS share_pct FROM s"""
    assert analytical_problem(PART_2, sql) is None


def test_a_survivor_flag_alias_read_in_a_filter_is_accepted():
    sql = """
WITH p AS (SELECT patient_id, icu_discharge_location,
    MAX(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS vent,
    MAX(CASE WHEN in_hospital_death = 0 THEN 1 ELSE 0 END) AS survived
  FROM patients GROUP BY patient_id, icu_discharge_location)
SELECT icu_discharge_location, 100.0 * COUNT(*) / SUM(COUNT(*)) OVER () AS share_pct
FROM p WHERE vent = 1 AND survived = 1 GROUP BY icu_discharge_location"""
    # the nested aggregate guard objects to SUM(COUNT(*)) OVER (), which is a different message
    assert "share among surviving patients" not in (analytical_problem(PART_2, sql) or "")


@pytest.mark.parametrize("name,side", [
    (r.name, side) for r in recipes.RECIPES if r.name == "share_among_subset" for side in ("writer_sql", "checker_sql")
])
def test_the_recipe_skeletons_pass_for_the_part_two_question(name, side):
    from backend.tests.test_recipes import filled

    assert analytical_problem(PART_2, filled(name, side)) is None


@pytest.mark.parametrize("question", [
    "What percentage of patients died?",
    "Compare the mortality rate by primary diagnosis category.",
    "What is the average age for each sex?",
])
def test_questions_that_do_not_match_the_recipe_are_never_flagged_by_these_guards(question):
    sql = ("SELECT icu_discharge_location, COUNT(CASE WHEN in_hospital_death = 0 THEN 1 END) AS survivors, "
           "100.0 * COUNT(CASE WHEN in_hospital_death = 0 THEN 1 END) / COUNT(*) AS survival_rate_pct "
           "FROM (SELECT DISTINCT patient_id, icu_discharge_location, in_hospital_death FROM patients) "
           "GROUP BY icu_discharge_location")
    problem = analytical_problem(question, sql) or ""
    assert "share among surviving" not in problem and "own total" not in problem

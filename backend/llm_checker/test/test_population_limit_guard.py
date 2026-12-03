"""A limit on who is analysed ("Among patients who stayed at least three days") has to filter, not only label."""
import pytest

from llm_checker.agent import _leading_population_limits, analytical_problem

Q2 = ("Among patients who stayed in the ICU for at least three days, identify those whose lowest mean arterial pressure "
      "decreased by at least 10 mmHg and whose highest creatinine increased by at least 0.3 mg/dL between ICU day 1 and "
      "day 3. Compare these patients against patients who did not meet both deterioration criteria. For each group, "
      "calculate the in-hospital mortality rate and average ICU length of stay. Further stratify the results by age "
      "groups: under 40, 40-64, and 65 or older.")

PER_PATIENT = """patient_daily_metrics AS (
  SELECT patient_id, age_years, icu_length_of_stay_days, in_hospital_death,
    MAX(CASE WHEN icu_day = 1 THEN lowest_map_mmhg END) AS map_d1,
    MAX(CASE WHEN icu_day = 3 THEN lowest_map_mmhg END) AS map_d3,
    MAX(CASE WHEN icu_day = 1 THEN highest_creatinine_mg_dl END) AS cr_d1,
    MAX(CASE WHEN icu_day = 3 THEN highest_creatinine_mg_dl END) AS cr_d3
  FROM patients GROUP BY patient_id, age_years, icu_length_of_stay_days, in_hospital_death
)"""

FLAG_ONLY = f"""WITH {PER_PATIENT}, patient_cohort AS (
  SELECT *,
    CASE WHEN icu_length_of_stay_days >= 3 AND (map_d1 - map_d3) >= 10 AND (cr_d3 - cr_d1) >= 0.3 THEN 'Met both' ELSE 'Did not meet both' END AS grp,
    CASE WHEN age_years < 40 THEN 'under 40' WHEN age_years < 65 THEN '40-64' ELSE '65+' END AS band
  FROM patient_daily_metrics
)
SELECT band, grp, COUNT(*) AS patients, 100.0 * AVG(in_hospital_death) AS mortality_rate,
  AVG(icu_length_of_stay_days) AS avg_los
FROM patient_cohort GROUP BY band, grp ORDER BY band, grp"""

IN_WHERE = FLAG_ONLY.replace("FROM patient_daily_metrics\n)", "FROM patient_daily_metrics WHERE icu_length_of_stay_days >= 3\n)")


def test_the_leading_clause_is_read_into_limits():
    assert _leading_population_limits(Q2) == [
        ("icu_length_of_stay_days", "ge", 3.0, "stayed in the icu for at least three days")]
    q1 = ("Among ICU patients aged 65 or older with an admission SOFA score of at least 8, identify patients who received "
          "mechanical ventilation.")
    assert [(c, o, n) for c, o, n, _ in _leading_population_limits(q1)] == [
        ("age_years", "ge", 65.0), ("admission_sofa_score", "ge", 8.0)]
    assert _leading_population_limits("What is the average age for each sex?") == []
    assert _leading_population_limits("Identify patients whose creatinine rose by at least 0.3 mg/dL.") == []


def test_a_stay_limit_used_only_inside_a_case_flag_is_flagged():
    problem = analytical_problem(Q2, FLAG_ONLY)
    assert problem and "limits the population" in problem and "WHERE" in problem


def test_the_same_limit_in_a_where_is_accepted():
    assert "limits the population" not in (analytical_problem(Q2, IN_WHERE) or "")


def test_a_limit_applied_through_a_flag_that_a_later_step_filters_on_is_accepted():
    filtered = f"""WITH {PER_PATIENT}, flagged AS (
  SELECT *, CASE WHEN icu_length_of_stay_days >= 3 THEN 1 ELSE 0 END AS long_stay FROM patient_daily_metrics
)
SELECT CASE WHEN age_years < 65 THEN 'under 65' ELSE '65+' END AS band, COUNT(*) AS patients,
  100.0 * AVG(in_hospital_death) AS mortality_rate FROM flagged WHERE long_stay = 1 GROUP BY 1"""
    assert "limits the population" not in (analytical_problem(Q2, filtered) or "")


def test_age_and_sofa_limits_in_where_are_accepted_and_missing_ones_are_left_to_the_other_guards():
    question = ("Among ICU patients aged 65 or older with an admission SOFA score of at least 8, compare in-hospital "
                "mortality by primary diagnosis category.")
    good = """SELECT primary_diagnosis_category, 100.0 * AVG(in_hospital_death) AS mortality_rate
FROM (SELECT patient_id, primary_diagnosis_category, in_hospital_death FROM patients
      WHERE age_years >= 65 AND admission_sofa_score >= 8 GROUP BY ALL) GROUP BY 1"""
    assert "limits the population" not in (analytical_problem(question, good) or "")
    flag_only = """SELECT primary_diagnosis_category, 100.0 * AVG(in_hospital_death) AS mortality_rate
FROM (SELECT patient_id, primary_diagnosis_category, in_hospital_death,
        CASE WHEN age_years >= 65 AND admission_sofa_score >= 8 THEN 1 ELSE 0 END AS eligible
      FROM patients GROUP BY ALL) GROUP BY 1"""
    assert "limits the population" in (analytical_problem(question, flag_only) or "")


def test_a_question_without_a_leading_population_clause_is_not_checked():
    question = "What is the average ICU length of stay for each diagnosis category?"
    sql = ("SELECT primary_diagnosis_category, AVG(icu_length_of_stay_days) AS avg_los FROM "
           "(SELECT DISTINCT patient_id, primary_diagnosis_category, icu_length_of_stay_days FROM patients) GROUP BY 1")
    assert "limits the population" not in (analytical_problem(question, sql) or "")


@pytest.mark.parametrize("side", ["writer_sql", "checker_sql"])
def test_the_change_recipe_for_this_question_is_not_flagged(side):
    from backend.tests import test_recipes as recipes_tests

    sql = recipes_tests.filled("change_between_days", side)
    assert "limits the population" not in (analytical_problem(recipes_tests.Q2, sql) or "")

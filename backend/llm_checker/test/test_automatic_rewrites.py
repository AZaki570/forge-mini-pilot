"""Repairs that need no model call, and the guards behind them: share denominators, percent scale, coverage, nested
aggregates and the patient_summary relation. Everything that is rewritten is executed on the synthetic data."""
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from question import recipes
from llm_checker.agent import (
    analytical_problem,
    apply_daily_step_collapse,
    apply_percent_scale,
    apply_query_rewrites,
    apply_share_denominator_fix,
    apply_summary_join_cleanup,
    hoist_nested_aggregates,
)

DATA = Path(__file__).resolve().parents[3] / "data"
FRAME = pd.read_csv(DATA / "icu_synthetic_patient_days.csv")
DICTIONARY = pd.read_csv(DATA / "data_dictionary.csv")

SHARE_QUESTION = ("Among patients who received mechanical ventilation at least once during their ICU stay, calculate the "
                  "percentage of surviving patients discharged to each discharge location.")


def run(sql: str, summary: bool = False) -> pd.DataFrame:
    con = duckdb.connect()
    con.register("patients", FRAME)
    if summary:
        from core.patient_summary import build_patient_summary

        con.register("patient_summary", build_patient_summary(FRAME, DICTIONARY).frame)
    return con.execute(sql).df()


def reference_shares() -> dict[str, float]:
    grouped = FRAME.groupby("patient_id")
    ventilated = grouped.mechanical_ventilation.max() == 1
    survived = grouped.in_hospital_death.max() == 0
    location = grouped.icu_discharge_location.first()
    counts = location[ventilated & survived].value_counts()
    return (100.0 * counts / counts.sum()).to_dict()


# ---------------------------------------------------------------------------------------------- share denominator

WRONG_TOTAL = """
WITH ventilated_patients AS (SELECT DISTINCT patient_id FROM patients WHERE mechanical_ventilation > 0),
survivors AS (
  SELECT DISTINCT t1.patient_id, t1.icu_discharge_location FROM patients AS t1
  INNER JOIN ventilated_patients AS t2 ON t1.patient_id = t2.patient_id WHERE t1.in_hospital_death = 0
),
location_counts AS (SELECT icu_discharge_location, COUNT(*) AS patients FROM survivors GROUP BY icu_discharge_location)
SELECT t1.icu_discharge_location, t1.patients,
       100.0 * t1.patients / (SELECT COUNT(*) FROM ventilated_patients) AS share_pct
FROM location_counts AS t1 ORDER BY share_pct DESC"""

# the pasted writer SQL: the join step also re-expands every patient to their ICU days
WRITER_AS_PASTED = """
WITH vent_patients AS (SELECT DISTINCT patient_id FROM patients WHERE mechanical_ventilation > 0),
survivors_in_vent_cohort AS (
  SELECT t1.icu_discharge_location FROM patients AS t1
  INNER JOIN vent_patients AS t2 ON t1.patient_id = t2.patient_id WHERE t1.in_hospital_death = 0
),
location_counts AS (SELECT icu_discharge_location, COUNT(*) AS patients FROM survivors_in_vent_cohort GROUP BY icu_discharge_location)
SELECT t1.icu_discharge_location, t1.patients,
       100.0 * t1.patients / (SELECT COUNT(*) FROM vent_patients) AS share_pct
FROM location_counts AS t1 ORDER BY share_pct DESC"""


def test_a_total_over_everyone_ventilated_is_flagged_when_the_numerator_counts_survivors_only():
    message = analytical_problem(SHARE_QUESTION, WRONG_TOTAL)
    assert message and "do not add up to 100" in message and "SUM(n) OVER ()" in message


def test_the_share_denominator_is_rewritten_and_the_shares_add_up_to_100():
    fixed, changed = apply_share_denominator_fix(SHARE_QUESTION, WRONG_TOTAL)
    assert changed and "OVER ()" in fixed and "SELECT COUNT(*)" not in fixed
    assert analytical_problem(SHARE_QUESTION, fixed) is None
    result = run(fixed).set_index("icu_discharge_location")["share_pct"].to_dict()
    expected = reference_shares()
    assert result.keys() == expected.keys() and "Death" not in result
    assert result == pytest.approx(expected)
    assert sum(result.values()) == pytest.approx(100.0)


def test_the_pasted_writer_sql_is_fully_repaired_by_the_chain_of_rewrites():
    sql, stages = apply_query_rewrites(SHARE_QUESTION, WRITER_AS_PASTED)
    assert "daily_collapse" in stages and "share_denominator" in stages
    assert analytical_problem(SHARE_QUESTION, sql) is None
    assert run(sql).set_index("icu_discharge_location")["share_pct"].to_dict() == pytest.approx(reference_shares())
    # the name both agents already call runs the same chain
    again, changed = apply_daily_step_collapse(SHARE_QUESTION, WRITER_AS_PASTED)
    assert changed and again == sql


def test_a_total_over_the_same_survivors_is_not_touched():
    good = WRONG_TOTAL.replace("(SELECT COUNT(*) FROM ventilated_patients)", "(SELECT SUM(patients) FROM location_counts)")
    assert analytical_problem(SHARE_QUESTION, good) is None
    assert apply_share_denominator_fix(SHARE_QUESTION, good) == (good, False)
    windowed = WRONG_TOTAL.replace("(SELECT COUNT(*) FROM ventilated_patients)", "SUM(t1.patients) OVER ()")
    assert analytical_problem(SHARE_QUESTION, windowed) is None


def test_other_questions_never_get_the_share_denominator_treatment():
    question = "What percentage of patients died?"
    assert apply_share_denominator_fix(question, WRONG_TOTAL) == (WRONG_TOTAL, False)
    assert "do not add up to 100" not in (analytical_problem(question, WRONG_TOTAL) or "")


def test_a_denominator_in_a_cross_joined_total_step_is_checked_like_a_subquery():
    cross = """
WITH vent AS (SELECT patient_id, icu_discharge_location, MAX(in_hospital_death) AS died FROM patients
              GROUP BY patient_id, icu_discharge_location HAVING SUM(mechanical_ventilation) > 0),
survivors AS (SELECT icu_discharge_location, patient_id FROM vent WHERE died = 0),
totals AS (SELECT COUNT(*) AS total FROM vent),
counts AS (SELECT icu_discharge_location, COUNT(*) AS n FROM survivors GROUP BY icu_discharge_location)
SELECT c.icu_discharge_location, 100.0 * c.n / t.total AS share_pct FROM counts AS c CROSS JOIN totals AS t"""
    message = analytical_problem(SHARE_QUESTION, cross)
    assert message and "do not add up to 100" in message
    fixed = cross.replace("totals AS (SELECT COUNT(*) AS total FROM vent)", "totals AS (SELECT COUNT(*) AS total FROM survivors)")
    assert "do not add up to 100" not in (analytical_problem(SHARE_QUESTION, fixed) or "")


# ---------------------------------------------------------------------------------------------- percent scale

RATE_QUESTION = "What is the mortality rate and the percentage of patients ventilated by age group?"
RATE_SQL = """
WITH pm AS (SELECT patient_id, age_years, MAX(CASE WHEN in_hospital_death = 1 THEN 1 ELSE 0 END) AS died,
                   MAX(mechanical_ventilation) AS vent FROM patients GROUP BY patient_id, age_years)
SELECT CASE WHEN age_years < 65 THEN 'under 65' ELSE '65+' END AS grp,
       AVG(died) AS mortality_rate, 100.0 * AVG(vent) AS pct_ventilated, AVG(age_years) AS avg_age
FROM pm GROUP BY 1"""


def test_a_rate_column_on_a_0_to_1_scale_is_flagged_and_multiplied_by_100():
    assert "0 to 1 scale" in analytical_problem(RATE_QUESTION, RATE_SQL)
    fixed, changed = apply_percent_scale(RATE_QUESTION, RATE_SQL)
    assert changed and "100.0 * AVG(died) AS mortality_rate" in fixed
    assert analytical_problem(RATE_QUESTION, fixed) is None
    values = run(fixed)
    assert values.mortality_rate.max() > 1  # 0 to 100, no longer 0 to 1
    assert (values.mortality_rate.between(0, 100) & values.pct_ventilated.between(0, 100)).all()
    # only the unscaled column changed: the already-scaled column and the average age keep their values
    assert values.avg_age.max() > 40


def test_the_writer_mortality_on_the_0_to_1_scale_from_the_ventilated_days_question_is_scaled():
    sql = """
SELECT 'x' AS grp, AVG(in_hospital_death) AS mortality_rate, 100.0 * AVG(mechanical_ventilation) AS pct_vent
FROM (SELECT patient_id, MAX(in_hospital_death) AS in_hospital_death, MAX(mechanical_ventilation) AS mechanical_ventilation
      FROM patients GROUP BY patient_id)"""
    fixed, changed = apply_percent_scale("mortality by group", sql)
    assert changed
    row = run(fixed).iloc[0]
    assert 1 < row.mortality_rate < 100 and row.mortality_rate == pytest.approx(
        100.0 * FRAME.groupby("patient_id").in_hospital_death.max().mean())


def test_a_ratio_of_counts_is_scaled_and_an_expression_already_times_100_is_not_scaled_twice():
    ratio = "SELECT CAST(SUM(CASE WHEN in_hospital_death = 1 THEN 1 ELSE 0 END) AS DOUBLE) / COUNT(DISTINCT patient_id) AS mortality_rate FROM patients"
    fixed, changed = apply_percent_scale("mortality", ratio)
    assert changed and run(fixed).mortality_rate[0] > 1
    scaled = "SELECT 100.0 * AVG(in_hospital_death) AS mortality_rate FROM patients"
    assert apply_percent_scale("mortality", scaled) == (scaled, False)
    complement = "SELECT 100.0 - 100.0 * AVG(in_hospital_death) AS survival_pct FROM patients"
    assert apply_percent_scale("survival", complement) == (complement, False)


def test_columns_with_other_names_and_means_are_never_scaled():
    sql = "SELECT AVG(in_hospital_death) AS avg_flag, AVG(age_years) AS mean_age, COUNT(*) AS n FROM patients"
    assert apply_percent_scale("anything", sql) == (sql, False)
    assert "0 to 1 scale" not in (analytical_problem("anything", sql) or "")


# ---------------------------------------------------------------------------------------------- coverage

LAB_QUESTION = "Report measurement coverage for each laboratory variable separately."


def test_coverage_computed_from_a_cut_off_is_flagged():
    bad = """SELECT COUNT(CASE WHEN highest_lactate_mmol_l > 4 THEN 1 END) AS lactate_coverage FROM patients"""
    message = analytical_problem(LAB_QUESTION, bad)
    assert message and message.startswith("coverage means how many patients have a recorded value")
    bad_pct = "SELECT 100.0 * AVG(CASE WHEN lowest_platelets_k_per_ul < 100 THEN 1 ELSE 0 END) AS platelets_measured_pct FROM patients"
    assert "coverage means" in analytical_problem(LAB_QUESTION, bad_pct)


def test_coverage_from_recorded_values_and_the_day_window_is_fine():
    good = """SELECT 100.0 * AVG(CASE WHEN m_lactate > 0 THEN 1 ELSE 0 END) AS lactate_coverage_pct
FROM (SELECT patient_id, COUNT(CASE WHEN icu_day <= 3 THEN highest_lactate_mmol_l END) AS m_lactate
      FROM patients GROUP BY patient_id)"""
    assert "coverage means" not in (analytical_problem(LAB_QUESTION, good) or "")
    windowed = "SELECT COUNT(CASE WHEN icu_day <= 3 THEN highest_lactate_mmol_l END) AS lactate_measured FROM patients"
    assert "coverage means" not in (analytical_problem(LAB_QUESTION, windowed) or "")


def test_the_abnormality_recipe_texts_say_what_coverage_means():
    recipe = next(r for r in recipes.RECIPES if r.name == "abnormality_count")
    assert "never how many crossed the cut-off" in recipe.writer_rule
    assert "never how many crossed the cut-off" in recipe.checker_rule


# ---------------------------------------------------------------------------------------------- nested aggregates

NESTED = """
SELECT patient_id,
  SUM(CASE WHEN MAX(CASE WHEN icu_day <= 3 AND highest_lactate_mmol_l > 4 THEN 1 ELSE 0 END) = 1 THEN 1 ELSE 0 END) AS lactate_abnormal,
  SUM(CASE WHEN MAX(CASE WHEN icu_day <= 3 AND highest_creatinine_mg_dl > 2 THEN 1 ELSE 0 END) = 1 THEN 1 ELSE 0 END) AS creatinine_abnormal,
  MAX(in_hospital_death) AS died
FROM patients WHERE admission_sofa_score >= 6 GROUP BY patient_id"""

HAND_WRITTEN = """
SELECT patient_id,
  MAX(CASE WHEN icu_day <= 3 AND highest_lactate_mmol_l > 4 THEN 1 ELSE 0 END) AS lactate_abnormal,
  MAX(CASE WHEN icu_day <= 3 AND highest_creatinine_mg_dl > 2 THEN 1 ELSE 0 END) AS creatinine_abnormal,
  MAX(in_hospital_death) AS died
FROM patients WHERE admission_sofa_score >= 6 GROUP BY patient_id"""


def test_nested_aggregates_are_hoisted_into_a_step_and_give_the_per_patient_values():
    with pytest.raises(duckdb.BinderException):
        run(NESTED)
    fixed, changed = hoist_nested_aggregates(NESTED)
    assert changed and "result_inner" in fixed
    assert "nested inside another aggregate" not in (analytical_problem("how many patients", fixed) or "")
    got = run(fixed).sort_values("patient_id").reset_index(drop=True)
    want = run(HAND_WRITTEN).sort_values("patient_id").reset_index(drop=True)
    pd.testing.assert_frame_equal(got.astype("int64", errors="ignore"), want.astype("int64", errors="ignore"),
                                  check_dtype=False)


def test_a_nested_aggregate_inside_a_with_step_gets_its_step_placed_before_it():
    sql = f"WITH p AS ({NESTED}) SELECT SUM(lactate_abnormal) AS n FROM p"
    fixed, changed = hoist_nested_aggregates(sql)
    assert changed and fixed.index("p_inner AS") < fixed.index(" p AS (")
    assert run(fixed).n[0] == run(f"WITH p AS ({HAND_WRITTEN}) SELECT SUM(lactate_abnormal) AS n FROM p").n[0]


@pytest.mark.parametrize("sql", [
    "SELECT patient_id, MAX(in_hospital_death) AS died FROM patients GROUP BY patient_id",  # nothing nested
    "SELECT SUM(COUNT(*)) OVER () AS n FROM patients GROUP BY icu_day",  # a window over an aggregate is legal
    "SELECT a.patient_id, SUM(CASE WHEN MAX(a.icu_day) > 1 THEN 1 ELSE 0 END) FROM patients a JOIN patients b ON a.patient_id = b.patient_id GROUP BY a.patient_id",  # two sources
    "SELECT patient_id, SUM(CASE WHEN MAX(icu_day) > 1 THEN 1 ELSE 0 END) AS n FROM patients GROUP BY patient_id HAVING MAX(icu_day) > 2",  # HAVING
    "SELECT age_years, SUM(CASE WHEN MAX(icu_day) > 1 THEN lowest_map_mmhg ELSE 0 END) AS n FROM patients GROUP BY age_years",  # a column that is not a key, outside the inner aggregate
])
def test_nested_aggregates_that_cannot_be_hoisted_safely_are_left_alone(sql):
    assert hoist_nested_aggregates(sql) == (sql, False)


# ---------------------------------------------------------------------------------------------- patient_summary

WHOLE_QUESTION = "How many patients were discharged to each location among those who survived?"
SUMMARY_COUNT = """SELECT icu_discharge_location, COUNT(patient_id) AS n FROM patient_summary
WHERE in_hospital_death = 0 GROUP BY icu_discharge_location"""


def test_patient_summary_is_one_row_per_patient_for_the_grain_guards():
    assert analytical_problem(WHOLE_QUESTION, SUMMARY_COUNT) is None
    assert analytical_problem(WHOLE_QUESTION, SUMMARY_COUNT.replace("patient_summary", "patients")) is not None
    assert run(SUMMARY_COUNT, summary=True).n.sum() == FRAME[FRAME.in_hospital_death == 0].patient_id.nunique()


WINDOW_QUESTION = ("Among patients who stayed at least three days, what is the average lowest mean arterial pressure during "
                   "the first three ICU days?")


def test_whole_stay_summary_columns_cannot_answer_a_windowed_question():
    sql = "SELECT AVG(stay_min_lowest_map_mmhg) AS avg_lowest_map FROM patient_summary WHERE n_icu_days >= 3"
    message = analytical_problem(WINDOW_QUESTION, sql)
    assert message and message.startswith("stay_*/first_/last_ values cover the whole stay")
    assert "first_" in analytical_problem(WINDOW_QUESTION, "SELECT AVG(first_lowest_map_mmhg) FROM patient_summary")
    # the same columns answer a whole-stay question, and a query that also reads the daily table is trusted
    assert analytical_problem("What is the average lowest mean arterial pressure over the whole stay?", sql) is None
    both = """SELECT AVG(d.m) FROM (SELECT patient_id, MIN(CASE WHEN icu_day <= 3 THEN lowest_map_mmhg END) AS m
FROM patients GROUP BY patient_id) AS d JOIN patient_summary AS s ON d.patient_id = s.patient_id WHERE s.n_icu_days >= 3"""
    assert "cover the whole stay" not in (analytical_problem(WINDOW_QUESTION, both) or "")


def test_ever_flags_cannot_answer_a_first_days_question_either():
    question = "What percentage of patients were ventilated within the first three ICU days?"
    sql = "SELECT 100.0 * AVG(ever_mechanical_ventilation) AS pct FROM patient_summary"
    assert "cover the whole stay" in analytical_problem(question, sql)
    assert analytical_problem("What percentage of patients were ever ventilated?", sql) is None


JOINED = """SELECT s.icu_discharge_location, COUNT(*) AS n FROM patients AS p
JOIN patient_summary AS s ON p.patient_id = s.patient_id WHERE s.in_hospital_death = 0 GROUP BY s.icu_discharge_location"""


def test_a_join_to_patient_summary_that_reads_nothing_from_one_side_is_removed():
    fixed, changed = apply_summary_join_cleanup(JOINED)
    assert changed and "JOIN" not in fixed and "patient_summary" in fixed and "patients" not in fixed.replace("patient_summary", "")
    assert run(fixed, summary=True).n.sum() == FRAME[FRAME.in_hospital_death == 0].patient_id.nunique()
    reverse = """SELECT p.lowest_map_mmhg FROM patient_summary AS s JOIN patients AS p ON p.patient_id = s.patient_id"""
    fixed_reverse, changed = apply_summary_join_cleanup(reverse)
    assert changed and "JOIN" not in fixed_reverse and "patient_summary" not in fixed_reverse
    # the same cleanup runs inside the chain
    assert apply_query_rewrites("How many patients by location?", JOINED)[1] == ["summary_join"]


def test_a_join_that_reads_both_sides_or_an_ambiguous_column_is_kept():
    both = """SELECT p.lowest_map_mmhg, s.ever_mechanical_ventilation FROM patients AS p JOIN patient_summary AS s ON p.patient_id = s.patient_id"""
    assert apply_summary_join_cleanup(both) == (both, False)
    ambiguous = """SELECT age_years FROM patients AS p JOIN patient_summary AS s ON p.patient_id = s.patient_id"""
    assert apply_summary_join_cleanup(ambiguous) == (ambiguous, False)
    assert apply_summary_join_cleanup("SELECT 1 FROM patients") == ("SELECT 1 FROM patients", False)


def test_the_flag_cohort_guard_accepts_the_patient_summary_form_of_the_flag():
    question = "Among patients who received mechanical ventilation at least once, what is the average hospital length of stay?"
    with_summary = "SELECT AVG(hospital_length_of_stay_days) FROM patient_summary WHERE ever_mechanical_ventilation = 1"
    assert analytical_problem(question, with_summary) is None
    unfiltered = "SELECT AVG(hospital_length_of_stay_days) FROM patient_summary"
    assert "restricts the population" in analytical_problem(question, unfiltered)


# ---------------------------------------------------------------------------------------------- recipes stay clean

def test_every_recipe_skeleton_still_passes_all_the_guards_and_no_rewrite_touches_it():
    from backend.tests import test_recipes as skeletons

    cases = [(skeletons.Q1, "first_to_last_change"), (skeletons.Q2, "change_between_days"), (skeletons.Q3, "days_count_groups"),
             (skeletons.Q4, "abnormality_count"), (skeletons.Q5, "consecutive_days")]
    for question, name in cases:
        for side in ("writer_sql", "checker_sql"):
            sql = skeletons.filled(name, side)
            assert analytical_problem(question, sql) is None, (name, side)
            assert apply_query_rewrites(question, sql) == (sql, []), (name, side)

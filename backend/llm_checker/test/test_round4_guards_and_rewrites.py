"""Guards and rewrites found by the third rerun of the hard questions on a small model: the average of the daily values
during treatment days (MIN/MAX written instead), a numbered GROUP BY that names an aggregate, a comparison with no group
column that separates the two sides, coverage built from a COUNT alias, a filter on all the criteria at once, and a
population limit applied only inside a CASE flag. Every rewrite is executed on the synthetic data and compared with pandas."""
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from question import recipes
from llm_checker.agent import (
    analytical_problem,
    apply_daily_average_fix,
    apply_population_limit_filter,
    apply_query_rewrites,
    drop_aggregate_group_ordinals,
)

DATA = Path(__file__).resolve().parents[3] / "data"
FRAME = pd.read_csv(DATA / "icu_synthetic_patient_days.csv")

Q2 = ("Among patients who stayed in the ICU for at least three days, identify those whose lowest mean arterial pressure "
      "decreased by at least 10 mmHg and whose highest creatinine increased by at least 0.3 mg/dL between ICU day 1 and day "
      "3. Compare these patients against patients who did not meet both deterioration criteria. For each group, calculate "
      "the in-hospital mortality rate, average admission SOFA score, average ICU length of stay, and percentage of patients "
      "who required mechanical ventilation at any point during their stay. Further stratify the results by age groups: "
      "under 40, 40–64, and 65 or older.")
Q3 = ("Identify all patients who received mechanical ventilation at least once during their ICU stay. Calculate the total "
      "number of ventilated days for each patient and categorize them into three groups: 1–2 days, 3–5 days, and 6 or more "
      "days. For each group, calculate the number of unique patients, in-hospital mortality rate, average hospital length of "
      "stay, average daily lowest oxygen saturation during ventilated days, and percentage of patients who also received "
      "vasopressors on at least one ventilated day.")
Q4 = ("Among patients with an admission SOFA score of at least 6, identify whether each patient experienced any of the "
      "following laboratory abnormalities during their first three ICU days:\n- Lactate greater than 4 mmol/L.\n- Creatinine "
      "greater than 2 mg/dL.\n- Platelet count below 100 K/µL.\n- Total bilirubin greater than 2 mg/dL.\n- Bicarbonate below "
      "18 mmol/L.\nGroup patients by the number of distinct abnormalities they experienced, from zero to five. For each group, "
      "calculate the patient count, mortality rate, average Charlson Comorbidity Index, average ICU length of stay, and "
      "percentage requiring vasopressors. Report measurement coverage for each laboratory variable separately, and do not "
      "classify missing measurements as normal results.")


def run(sql: str) -> pd.DataFrame:
    con = duckdb.connect()
    con.register("patients", FRAME)
    return con.execute(sql).df()


# ------------------------------------------------------------------------------------- (1) the daily average on its days

BANDS = ("CASE WHEN ventilated_days <= 2 THEN '1-2 days' WHEN ventilated_days <= 5 THEN '3-5 days' "
         "ELSE '6 or more days' END")


def q3_checker(spo2_expression: str) -> str:
    return f"""
WITH patient_ventilation_summary AS (
  SELECT patient_id,
         SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS ventilated_days,
         MAX(CASE WHEN mechanical_ventilation = 1 AND vasopressor_use = 1 THEN 1 ELSE 0 END) AS received_vasopressors,
         {spo2_expression} AS spo2,
         MAX(in_hospital_death) AS died,
         MAX(hospital_length_of_stay_days) AS hospital_los
  FROM patients
  GROUP BY patient_id
  HAVING SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) > 0
)
SELECT {BANDS} AS grp, COUNT(*) AS n, 100.0 * AVG(died) AS mortality_pct, AVG(hospital_los) AS avg_hospital_los, AVG(spo2) AS avg_spo2,
       100.0 * AVG(received_vasopressors) AS vasopressor_pct
FROM patient_ventilation_summary
GROUP BY 1
ORDER BY MIN(ventilated_days)"""


def reference_spo2() -> dict[str, float]:
    on = FRAME[FRAME.mechanical_ventilation == 1]
    per_patient = on.groupby("patient_id").agg(days=("mechanical_ventilation", "sum"), spo2=("lowest_spo2_pct", "mean"))
    per_patient["grp"] = pd.cut(per_patient.days, [0, 2, 5, 10**6], labels=["1-2 days", "3-5 days", "6 or more days"])
    return per_patient.groupby("grp", observed=True).spo2.mean().round(2).to_dict()


@pytest.mark.parametrize("expression", ["MIN(lowest_spo2_pct)", "MAX(lowest_spo2_pct)",
                                         "MAX(CASE WHEN mechanical_ventilation = 1 THEN lowest_spo2_pct END)"])
def test_the_extreme_of_the_daily_column_becomes_the_average_over_the_treatment_days(expression):
    sql = q3_checker(expression)
    assert analytical_problem(Q3, sql) is not None  # the guard names it ...
    fixed, changed = apply_daily_average_fix(Q3, sql)  # ... and the rewrite repairs it with no model call
    assert changed and "AVG(CASE WHEN mechanical_ventilation = 1 THEN lowest_spo2_pct END)" in fixed.replace("\n", " ")
    table = run(fixed)
    assert table.avg_spo2.round(2).tolist() == [95.41, 94.17, 96.32]
    assert dict(zip(table.grp, table.avg_spo2.round(2))) == reference_spo2()
    assert analytical_problem(Q3, fixed) is None


def test_the_rewrite_chain_runs_the_daily_average_fix_and_names_it():
    fixed, stages = apply_query_rewrites(Q3, q3_checker("MIN(lowest_spo2_pct)"))
    assert "daily_average" in stages
    assert run(fixed).avg_spo2.round(2).tolist() == [95.41, 94.17, 96.32]


def test_the_daily_average_fix_leaves_other_questions_and_day_pivots_alone():
    sql = q3_checker("MIN(lowest_spo2_pct)")
    assert apply_daily_average_fix("What is the lowest SpO2 per patient who was ventilated?", sql) == (sql, False)
    pivot = q3_checker("MAX(CASE WHEN icu_day = 1 THEN lowest_spo2_pct END)")
    assert apply_daily_average_fix(Q3, pivot) == (pivot, False)
    already = q3_checker("AVG(CASE WHEN mechanical_ventilation = 1 THEN lowest_spo2_pct END)")
    assert apply_daily_average_fix(Q3, already) == (already, False)


# ----------------------------------------------------------------------------------- (2) an aggregate in a GROUP BY

def test_an_aggregate_ordinal_is_dropped_from_the_group_by():
    sql = ("SELECT CASE WHEN age_years < 65 THEN 'under 65' ELSE '65+' END AS band, COUNT(DISTINCT patient_id) AS n "
           "FROM patients GROUP BY 1, 2 ORDER BY 1")
    with pytest.raises(duckdb.BinderException):
        run(sql)
    fixed, changed = drop_aggregate_group_ordinals(sql)
    assert changed
    expected = (FRAME.assign(band=lambda f: f.age_years.map(lambda a: "under 65" if a < 65 else "65+"))
                .groupby("band").patient_id.nunique().sort_index())
    table = run(fixed)
    assert table.n.tolist() == expected.tolist()
    result, stages = apply_query_rewrites("How many patients by age band?", sql)
    assert "group_ordinals" in stages and run(result).n.tolist() == expected.tolist()


def test_group_by_ordinals_that_are_not_aggregates_are_left_alone():
    for sql in ("SELECT sex, COUNT(*) AS n FROM patients GROUP BY 1",
                "SELECT sex, race, COUNT(*) AS n FROM patients GROUP BY 1, 2",
                "SELECT sex, COUNT(*) AS n FROM patients GROUP BY ALL",
                "SELECT sex, race, COUNT(*) AS n FROM patients GROUP BY ROLLUP (1, 2)"):
        assert drop_aggregate_group_ordinals(sql) == (sql, False)


# --------------------------------------------------------------------------------------- (3) comparing two groups

NO_SEPARATOR = """
WITH p AS (
  SELECT patient_id, age_years, in_hospital_death, admission_sofa_score, icu_length_of_stay_days,
         MAX(CASE WHEN icu_day = 1 THEN lowest_map_mmhg END) AS map1, MAX(CASE WHEN icu_day = 3 THEN lowest_map_mmhg END) AS map3
  FROM patients GROUP BY patient_id, age_years, in_hospital_death, admission_sofa_score, icu_length_of_stay_days
)
SELECT CASE WHEN age_years < 40 THEN 'under 40' WHEN age_years < 65 THEN '40-64' ELSE '65+' END AS age_group,
       COUNT(*) AS n, 100.0 * AVG(in_hospital_death) AS mortality_rate
FROM p WHERE icu_length_of_stay_days >= 3 AND map1 - map3 >= 10 GROUP BY 1"""

WITH_SEPARATOR = NO_SEPARATOR.replace(
    "SELECT CASE WHEN age_years < 40",
    "SELECT CASE WHEN map1 - map3 >= 10 THEN 'Met' ELSE 'Did not meet' END AS criteria, CASE WHEN age_years < 40",
).replace("WHERE icu_length_of_stay_days >= 3 AND map1 - map3 >= 10 GROUP BY 1",
          "WHERE icu_length_of_stay_days >= 3 GROUP BY 1, 2")


def test_a_comparison_with_no_separating_group_column_is_rejected():
    problem = analytical_problem(Q2, NO_SEPARATOR) or ""
    assert "no output column separates the two groups" in problem and "'Did not meet'" in problem


def test_a_comparison_with_a_met_or_not_met_column_is_accepted():
    problem = analytical_problem(Q2, WITH_SEPARATOR) or ""
    assert "separates the two groups" not in problem


def test_the_compare_guard_stays_quiet_for_questions_that_do_not_compare_two_sides():
    assert "separates the two groups" not in (analytical_problem(Q3, q3_checker("AVG(CASE WHEN mechanical_ventilation = 1 THEN lowest_spo2_pct END)")) or "")
    assert "separates the two groups" not in (analytical_problem(
        "What is the average age for each sex?", "SELECT sex, AVG(age_years) FROM (SELECT DISTINCT patient_id, sex, age_years FROM patients) GROUP BY sex") or "")


# --------------------------------------------------------------------------------- (4) coverage through a COUNT alias

COVERAGE_BY_COUNT = """
WITH per_patient AS (
  SELECT patient_id,
         COUNT(CASE WHEN icu_day <= 3 AND highest_lactate_mmol_l > 4 THEN 1 END) AS count_abnormal_lactate_window
  FROM patients WHERE admission_sofa_score >= 6 GROUP BY patient_id
)
SELECT 100.0 * AVG(CASE WHEN count_abnormal_lactate_window > 0 THEN 1 ELSE 0 END) AS lactate_coverage_pct FROM per_patient"""


def test_coverage_built_from_a_count_alias_of_a_cutoff_is_rejected():
    assert "recorded value" in (analytical_problem(Q4, COVERAGE_BY_COUNT) or "")


def test_coverage_that_counts_recorded_values_through_a_count_alias_is_accepted():
    ok = COVERAGE_BY_COUNT.replace("COUNT(CASE WHEN icu_day <= 3 AND highest_lactate_mmol_l > 4 THEN 1 END)",
                                   "COUNT(CASE WHEN icu_day <= 3 THEN highest_lactate_mmol_l END)")
    assert "recorded value" not in (analytical_problem(Q4, ok) or "")


# ---------------------------------------------------------------------------------- (5) filtering on the criteria

ALL_FLAGS_REQUIRED = """
WITH p AS (
  SELECT patient_id, in_hospital_death,
         MAX(CASE WHEN icu_day <= 3 AND highest_lactate_mmol_l > 4 THEN 1 ELSE 0 END) AS has_abnormal_lactate,
         MAX(CASE WHEN icu_day <= 3 AND highest_creatinine_mg_dl > 2 THEN 1 ELSE 0 END) AS has_abnormal_creatinine
  FROM patients WHERE admission_sofa_score >= 6 GROUP BY patient_id, in_hospital_death
)
SELECT has_abnormal_lactate + has_abnormal_creatinine AS n_abnormal, COUNT(*) AS n
FROM p WHERE has_abnormal_lactate = 1 AND has_abnormal_creatinine = 1 GROUP BY 1"""


def test_a_filter_that_requires_every_criterion_is_rejected():
    assert "do not filter on the criteria" in (analytical_problem(Q4, ALL_FLAGS_REQUIRED) or "")
    direct = """SELECT COUNT(DISTINCT patient_id) AS n FROM patients
                WHERE icu_day <= 3 AND highest_lactate_mmol_l > 4 AND highest_creatinine_mg_dl > 2"""
    assert "do not filter on the criteria" in (analytical_problem(Q4, direct) or "")
    having = """SELECT patient_id FROM patients GROUP BY patient_id
                HAVING MAX(CASE WHEN highest_lactate_mmol_l > 4 THEN 1 ELSE 0 END) = 1
                   AND MAX(CASE WHEN highest_creatinine_mg_dl > 2 THEN 1 ELSE 0 END) = 1"""
    assert "do not filter on the criteria" in (analytical_problem(Q4, having) or "")


def test_filters_that_do_not_require_all_the_criteria_are_accepted():
    counted = ALL_FLAGS_REQUIRED.replace("WHERE has_abnormal_lactate = 1 AND has_abnormal_creatinine = 1", "")
    one_lab = """SELECT COUNT(DISTINCT patient_id) AS n FROM patients WHERE icu_day <= 3 AND highest_lactate_mmol_l > 4"""
    either = """SELECT COUNT(DISTINCT patient_id) AS n FROM patients
                WHERE icu_day <= 3 AND (highest_lactate_mmol_l > 4 OR highest_creatinine_mg_dl > 2)"""
    for sql in (counted, one_lab, either):
        assert "do not filter on the criteria" not in (analytical_problem(Q4, sql) or "")
    # a question that is not about the number of criteria is never judged by this rule
    assert "do not filter on the criteria" not in (analytical_problem("How many patients had lactate above 4 and creatinine above 2?", ALL_FLAGS_REQUIRED) or "")


# ------------------------------------------------------------------------------------- (6) the population limit

Q2_WRITER = """
WITH patient_daily_metrics AS (
  SELECT patient_id, age_years, icu_length_of_stay_days, in_hospital_death, admission_sofa_score,
         MAX(mechanical_ventilation) AS ever_vent,
         MAX(CASE WHEN icu_day = 1 THEN lowest_map_mmhg END) AS map_d1,
         MAX(CASE WHEN icu_day = 3 THEN lowest_map_mmhg END) AS map_d3,
         MAX(CASE WHEN icu_day = 1 THEN highest_creatinine_mg_dl END) AS cr_d1,
         MAX(CASE WHEN icu_day = 3 THEN highest_creatinine_mg_dl END) AS cr_d3
  FROM patients
  GROUP BY patient_id, age_years, icu_length_of_stay_days, in_hospital_death, admission_sofa_score
), patient_cohort AS (
  SELECT *,
         CASE WHEN icu_length_of_stay_days >= 3 AND (map_d1 - map_d3) >= 10 AND (cr_d3 - cr_d1) >= 0.3
              THEN 'Met both' ELSE 'Did not meet both' END AS grp,
         CASE WHEN age_years < 40 THEN 'under 40' WHEN age_years < 65 THEN '40-64' ELSE '65+' END AS band
  FROM patient_daily_metrics
)
SELECT grp, band, COUNT(*) AS patients, 100.0 * AVG(in_hospital_death) AS mortality_rate,
       AVG(admission_sofa_score) AS avg_sofa, AVG(icu_length_of_stay_days) AS avg_los, 100.0 * AVG(ever_vent) AS pct_ventilated
FROM patient_cohort GROUP BY grp, band ORDER BY band, grp"""


def test_a_population_limit_held_only_in_a_case_flag_becomes_a_where_filter():
    assert "applies it only inside a CASE flag" in (analytical_problem(Q2, Q2_WRITER) or "")
    assert run(Q2_WRITER).patients.sum() == 100  # every patient is counted: the bug
    fixed, changed = apply_population_limit_filter(Q2, Q2_WRITER)
    assert changed and "applies it only inside a CASE flag" not in (analytical_problem(Q2, fixed) or "")
    table = run(fixed).sort_values(["band", "grp"]).reset_index(drop=True)
    assert table.patients.sum() == 66
    got = {(r.band, r.grp): (r.patients, round(r.mortality_rate, 2)) for r in table.itertuples()}
    assert got == {("40-64", "Did not meet both"): (33, 6.06), ("65+", "Did not meet both"): (27, 18.52),
                   ("65+", "Met both"): (1, 100.0), ("under 40", "Did not meet both"): (5, 0.0)}


def test_the_population_limit_rewrite_runs_in_the_chain_and_leaves_filtered_sql_alone():
    fixed, stages = apply_query_rewrites(Q2, Q2_WRITER)
    assert "population_limit" in stages and run(fixed).patients.sum() == 66
    filtered = Q2_WRITER.replace("FROM patient_daily_metrics\n)", "FROM patient_daily_metrics WHERE icu_length_of_stay_days >= 3\n)")
    assert apply_population_limit_filter(Q2, filtered) == (filtered, False)
    assert apply_population_limit_filter("What is the average age for each sex?", Q2_WRITER) == (Q2_WRITER, False)


def test_an_age_limit_in_a_case_is_filtered_too_and_a_daily_column_is_never_used_as_a_limit():
    question = "Among ICU patients aged 65 or older, compare mortality for those who did and did not receive ventilation."
    sql = """
WITH p AS (SELECT patient_id, age_years, in_hospital_death, MAX(mechanical_ventilation) AS vent
           FROM patients GROUP BY patient_id, age_years, in_hospital_death),
q AS (SELECT *, CASE WHEN age_years >= 65 THEN 'older' ELSE 'younger' END AS age_group FROM p)
SELECT age_group, vent, COUNT(*) AS n FROM q GROUP BY age_group, vent"""
    fixed, changed = apply_population_limit_filter(question, sql)
    assert changed and set(run(fixed).age_group) == {"older"}


# ------------------------------------------------------------------------------- the recipes stay clean

@pytest.mark.parametrize("recipe", recipes.RECIPES, ids=lambda r: r.name)
def test_no_recipe_skeleton_is_changed_by_the_new_rewrites(recipe):
    from backend.tests import test_recipes

    for side in ("writer_sql", "checker_sql"):
        sql = test_recipes.filled(recipe.name, side)
        question = next(q for q, name in test_recipes.QUESTION_TO_RECIPE if name == recipe.name)
        for rewrite in (apply_daily_average_fix, apply_population_limit_filter):
            assert rewrite(question, sql) == (sql, False), (recipe.name, side, rewrite.__name__)
        assert drop_aggregate_group_ordinals(sql) == (sql, False)
        problem = analytical_problem(question, sql) or ""
        for text in ("separates the two groups", "do not filter on the criteria"):
            assert text not in problem, (recipe.name, side, problem)

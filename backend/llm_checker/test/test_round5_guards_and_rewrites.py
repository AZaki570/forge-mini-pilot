"""Fixes from the fourth rerun of the hard questions on a small model: a rate computed in the per-patient step and averaged
in the final select (0 to 1 instead of 0 to 100), measurement coverage built from the abnormal share, and a column named for
mortality that is not computed from the outcome. Every rewrite is executed on the synthetic data and compared with pandas."""
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from question import recipes
from llm_checker.agent import (
    analytical_problem,
    apply_coverage_fix,
    apply_percent_scale,
    apply_query_rewrites,
)

DATA = Path(__file__).resolve().parents[3] / "data"
FRAME = pd.read_csv(DATA / "icu_synthetic_patient_days.csv")

Q3 = ("Identify all patients who received mechanical ventilation at least once during their ICU stay. Calculate the total "
      "number of ventilated days for each patient and categorize them into three groups. For each group, calculate the "
      "number of unique patients, in-hospital mortality rate and average hospital length of stay.")
Q4 = ("Among patients with an admission SOFA score of at least 6, identify whether each patient experienced any of the "
      "following laboratory abnormalities during their first three ICU days. Group patients by the number of distinct "
      "abnormalities they experienced. Report measurement coverage for each laboratory variable separately, and do not "
      "classify missing measurements as normal results.")
Q5 = ("Group patients by primary diagnosis category and calculate the number of qualifying patients, recovery rate, mortality "
      "rate among recovered patients, and mortality rate among non-recovered patients.")
Q2 = ("Among patients who stayed in the ICU for at least three days, identify those whose lowest mean arterial pressure "
      "decreased by at least 10 mmHg and whose highest creatinine increased by at least 0.3 mg/dL between ICU day 1 and day "
      "3. Compare these patients against patients who did not meet both deterioration criteria. For each group, calculate "
      "the in-hospital mortality rate, average admission SOFA score, average ICU length of stay, and percentage of patients "
      "who required mechanical ventilation at any point during their stay. Further stratify the results by age groups: "
      "under 40, 40-64, and 65 or older.")


def run(sql: str) -> pd.DataFrame:
    connection = duckdb.connect()
    connection.register("patients", FRAME)
    return connection.execute(sql).df()


# ----------------------------------------------------------------------------------- the scale, through the per-patient step

BANDS = """
WITH pm AS (
  SELECT patient_id,
         SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS flag_days,
         {rate} AS mortality_rate,
         MAX(hospital_length_of_stay_days) AS hosp_los
  FROM patients GROUP BY patient_id
  HAVING SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) > 0),
g AS (SELECT CASE WHEN flag_days <= 2 THEN '1-2 days' WHEN flag_days <= 5 THEN '3-5 days' ELSE '6 or more days' END AS grp,
             mortality_rate, hosp_los FROM pm)
SELECT grp, COUNT(*) AS patients, {final} AS avg_mortality_rate, AVG(hosp_los) AS avg_hospital_los
FROM g GROUP BY grp ORDER BY MIN(grp)"""
EXPECTED = {"1-2 days": 4.35, "3-5 days": 28.57, "6 or more days": 33.33}


@pytest.mark.parametrize("rate", ["AVG(in_hospital_death)", "MAX(in_hospital_death)"])
def test_a_rate_built_in_the_per_patient_step_and_averaged_later_is_put_on_a_0_to_100_scale(rate):
    sql = BANDS.format(rate=rate, final="AVG(mortality_rate)")
    scaled, changed = apply_percent_scale(Q3, sql)
    assert changed
    table = run(scaled).set_index("grp")
    for band, value in EXPECTED.items():
        assert table.loc[band, "avg_mortality_rate"] == pytest.approx(value, abs=0.01)
    assert table["patients"].tolist() == [23, 14, 3]  # nothing else moved


def test_no_double_scaling_when_the_step_or_the_final_select_already_multiplies_by_100():
    in_step = BANDS.format(rate="100.0 * AVG(in_hospital_death)", final="AVG(mortality_rate)")
    in_final = BANDS.format(rate="AVG(in_hospital_death)", final="100.0 * AVG(mortality_rate)")
    assert apply_percent_scale(Q3, in_step) == (in_step, False)
    assert apply_percent_scale(Q3, in_final) == (in_final, False)
    assert run(in_step).set_index("grp").loc["1-2 days", "avg_mortality_rate"] == pytest.approx(4.35, abs=0.01)


def test_a_column_that_is_not_a_rate_is_not_scaled():
    sql = BANDS.format(rate="AVG(in_hospital_death)", final="AVG(mortality_rate)").replace(
        "AS avg_mortality_rate", "AS mean_flag")
    assert apply_percent_scale(Q3, sql) == (sql, False)


# ------------------------------------------------------------------------------------------------------ coverage

COHORT_LABS = [("lactate", "highest_lactate_mmol_l", ">", 4), ("creatinine", "highest_creatinine_mg_dl", ">", 2),
               ("platelets", "lowest_platelets_k_per_ul", "<", 100), ("bilirubin", "highest_total_bilirubin_mg_dl", ">", 2),
               ("bicarbonate", "lowest_bicarbonate_mmol_l", "<", 18)]
COVERAGE = {"lactate": 96.36, "creatinine": 100.0, "platelets": 100.0, "bilirubin": 83.64, "bicarbonate": 100.0}


def abnormality_sql(through_step: bool) -> str:
    flags = ",\n    ".join(
        f"MAX(CASE WHEN icu_day <= 3 AND {column} {op} {limit} THEN 1 ELSE 0 END) AS {name}_abnormality"
        for name, column, op, limit in COHORT_LABS)
    coverage = ",\n  ".join(
        f"100.0 * AVG(CASE WHEN {name}_abnormality > 0 THEN 1 ELSE 0 END) AS {name}_coverage" for name, *_ in COHORT_LABS)
    middle = (",\nq AS (SELECT patient_id, " + ", ".join(f"{name}_abnormality" for name, *_ in COHORT_LABS) + " FROM pp)"
              if through_step else "")
    return (f"WITH pp AS (\n  SELECT patient_id,\n    {flags}\n  FROM patients WHERE admission_sofa_score >= 6 GROUP BY patient_id)"
            f"{middle}\nSELECT\n  {coverage},\n  COUNT(*) AS patients\nFROM {'q' if through_step else 'pp'}")


@pytest.mark.parametrize("through_step", [False, True])
def test_coverage_built_from_the_abnormal_share_becomes_the_share_with_a_recorded_value(through_step):
    sql = abnormality_sql(through_step)
    assert "coverage means" in (analytical_problem(Q4, sql) or "")  # the guard sees the mistake
    fixed, changed = apply_coverage_fix(Q4, sql)
    assert changed
    row = run(fixed).iloc[0]
    for name, value in COVERAGE.items():
        assert row[f"{name}_coverage"] == pytest.approx(value, abs=0.01), name
    assert row["patients"] == 55
    assert "coverage means" not in (analytical_problem(Q4, fixed) or "")


def test_coverage_is_left_alone_for_a_correct_column_another_question_or_a_grouped_middle_step():
    good = ("WITH pp AS (SELECT patient_id, COUNT(CASE WHEN icu_day <= 3 THEN highest_lactate_mmol_l END) AS lac_n "
            "FROM patients GROUP BY patient_id) "
            "SELECT 100.0 * AVG(CASE WHEN lac_n > 0 THEN 1 ELSE 0 END) AS lactate_coverage FROM pp")
    assert apply_coverage_fix(Q4, good) == (good, False)
    bad = abnormality_sql(False)
    assert apply_coverage_fix("What is the average age by sex?", bad) == (bad, False)
    grouped_middle = (
        "WITH pp AS (SELECT patient_id, primary_diagnosis_category, MAX(CASE WHEN icu_day <= 3 AND highest_lactate_mmol_l > 4 "
        "THEN 1 ELSE 0 END) AS lactate_abnormality FROM patients GROUP BY patient_id, primary_diagnosis_category), "
        "q AS (SELECT primary_diagnosis_category, MAX(lactate_abnormality) AS lactate_abnormality FROM pp "
        "GROUP BY primary_diagnosis_category) "
        "SELECT 100.0 * AVG(CASE WHEN lactate_abnormality > 0 THEN 1 ELSE 0 END) AS lactate_coverage FROM q")
    assert apply_coverage_fix(Q4, grouped_middle) == (grouped_middle, False)


def test_the_coverage_rewrite_runs_in_the_chain_before_the_scale_rewrite():
    fixed, stages = apply_query_rewrites(Q4, abnormality_sql(False))
    assert "coverage" in stages
    assert run(fixed).iloc[0]["lactate_coverage"] == pytest.approx(96.36, abs=0.01)


# --------------------------------------------------------------------------------- mortality named, not computed from death

RECOVERY = """
WITH pp AS (
  SELECT patient_id, primary_diagnosis_category, MAX(in_hospital_death) AS died,
         MAX(CASE WHEN lowest_map_mmhg >= 65 THEN 1 ELSE 0 END) AS recovered
  FROM patients GROUP BY patient_id, primary_diagnosis_category)
SELECT primary_diagnosis_category, COUNT(*) AS qualifying_patients, 100.0 * AVG(recovered) AS recovery_rate,
       {among_recovered} AS mortality_rate_among_recovered,
       100.0 * AVG(CASE WHEN recovered = 0 THEN died END) AS mortality_rate_among_non_recovered
FROM pp GROUP BY primary_diagnosis_category"""


def test_a_mortality_named_column_built_from_the_recovery_flags_is_rejected():
    bad = RECOVERY.format(among_recovered="100.0 * COUNT(recovered) / COUNT(recovered)")
    problem = analytical_problem(Q5, bad) or ""
    assert "mortality_rate_among_recovered is not computed from in_hospital_death" in problem


def test_the_same_columns_computed_through_the_outcome_alias_are_accepted():
    good = RECOVERY.format(among_recovered="100.0 * AVG(CASE WHEN recovered = 1 THEN died END)")
    assert "not computed from in_hospital_death" not in (analytical_problem(Q5, good) or "")


def test_a_survival_named_column_and_a_question_without_mortality_wording_are_not_judged_by_name():
    survival = RECOVERY.format(among_recovered="100.0 * COUNT(recovered) / COUNT(recovered)").replace(
        "mortality_rate_among_recovered", "survival_share_among_recovered")
    assert "not computed from in_hospital_death" not in (analytical_problem(Q5, survival) or "")
    other = "How many patients recovered per diagnosis category?"
    bad = RECOVERY.format(among_recovered="100.0 * COUNT(recovered) / COUNT(recovered)")
    assert "not computed from in_hospital_death" not in (analytical_problem(other, bad) or "")


# --------------------------------------------------------------------------- the Q2 free-SQL writer pattern, end to end

Q2_WRITER = """
WITH patient_daily_metrics AS (
  SELECT patient_id, age_years, icu_length_of_stay_days, in_hospital_death, admission_sofa_score,
    MAX(mechanical_ventilation) AS ever_vent,
    MAX(CASE WHEN icu_day = 1 THEN lowest_map_mmhg END) AS map_d1,
    MAX(CASE WHEN icu_day = 3 THEN lowest_map_mmhg END) AS map_d3,
    MAX(CASE WHEN icu_day = 1 THEN highest_creatinine_mg_dl END) AS crat_d1,
    MAX(CASE WHEN icu_day = 3 THEN highest_creatinine_mg_dl END) AS crat_d3
  FROM patients GROUP BY patient_id, age_years, icu_length_of_stay_days, in_hospital_death, admission_sofa_score
), patient_cohort AS (
  SELECT *,
    CASE WHEN icu_length_of_stay_days >= 3 AND (map_d1 - map_d3) >= 10 AND (crat_d3 - crat_d1) >= 0.3
         THEN 'Met both' ELSE 'Did not meet both' END AS deterioration_group,
    CASE WHEN age_years < 40 THEN 'under 40' WHEN age_years < 65 THEN '40-64' ELSE '65+' END AS age_band
  FROM patient_daily_metrics
)
SELECT age_band, deterioration_group, COUNT(patient_id) AS patients, AVG(in_hospital_death) AS mortality_rate,
  AVG(admission_sofa_score) AS avg_sofa_score, AVG(icu_length_of_stay_days) AS avg_los, AVG(ever_vent) AS pct_ventilation
FROM patient_cohort GROUP BY age_band, deterioration_group ORDER BY age_band, deterioration_group"""


def test_the_q2_writer_pattern_goes_through_the_chain_to_the_reference():
    fixed, stages = apply_query_rewrites(Q2, Q2_WRITER)
    assert "population_limit" in stages and "percent_scale" in stages
    table = run(fixed).set_index(["age_band", "deterioration_group"])
    assert table["patients"].to_dict() == {("40-64", "Did not meet both"): 33, ("65+", "Did not meet both"): 27,
                                           ("65+", "Met both"): 1, ("under 40", "Did not meet both"): 5}
    assert table.loc[("65+", "Met both"), "mortality_rate"] == pytest.approx(100.0)
    assert table.loc[("65+", "Did not meet both"), "mortality_rate"] == pytest.approx(18.52, abs=0.01)
    assert table.loc[("40-64", "Did not meet both"), "pct_ventilation"] == pytest.approx(45.45, abs=0.01)
    assert analytical_problem(Q2, fixed) is None


# ------------------------------------------------------------------------------------------------- the recipes stay clean

@pytest.mark.parametrize("recipe", recipes.RECIPES, ids=lambda r: r.name)
def test_no_recipe_skeleton_is_changed_or_flagged_by_the_new_rewrites_and_guards(recipe):
    from backend.tests import test_recipes

    for side in ("writer_sql", "checker_sql"):
        sql = test_recipes.filled(recipe.name, side)
        question = next(q for q, name in test_recipes.QUESTION_TO_RECIPE if name == recipe.name)
        assert apply_coverage_fix(question, sql) == (sql, False), (recipe.name, side)
        assert apply_percent_scale(question, sql) == (sql, False), (recipe.name, side)
        assert "not computed from in_hospital_death" not in (analytical_problem(question, sql) or ""), (recipe.name, side)

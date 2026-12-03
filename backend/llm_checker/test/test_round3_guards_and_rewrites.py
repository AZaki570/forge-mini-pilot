"""Guards and rewrites found by re-running the hard questions on a small model: coverage through a flag alias, the number
of criteria met, a cohort used only as a join flag, a rate scale lost inside an earlier step, a daily aggregate read after
the per-patient step, and a per-patient step joined back to the daily table. Everything rewritten is executed on the
synthetic data and compared with pandas."""
from pathlib import Path

import duckdb
import pandas as pd
import pytest
import sqlglot

from question import recipes
from llm_checker import agent as checker
from llm_checker.agent import (
    analytical_problem,
    apply_join_back_drop,
    apply_percent_scale,
    apply_query_rewrites,
    push_daily_aggregates_into_patient_step,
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


# ------------------------------------------------------------------------------------------------ (1) coverage alias

COVERAGE_BY_ALIAS = """
WITH flags AS (
  SELECT patient_id, MAX(CASE WHEN icu_day <= 3 AND highest_lactate_mmol_l > 4 THEN 1 ELSE 0 END) AS lact_abnormal
  FROM patients WHERE admission_sofa_score >= 6 GROUP BY patient_id
)
SELECT 100.0 * COUNT(DISTINCT CASE WHEN lact_abnormal = 1 THEN patient_id END) / COUNT(DISTINCT patient_id)
       AS lactate_coverage_pct
FROM flags"""

COVERAGE_BY_MEASUREMENT = """
WITH flags AS (
  SELECT patient_id, MAX(CASE WHEN icu_day <= 3 AND highest_lactate_mmol_l IS NOT NULL THEN 1 ELSE 0 END) AS lact_measured
  FROM patients WHERE admission_sofa_score >= 6 GROUP BY patient_id
)
SELECT 100.0 * COUNT(DISTINCT CASE WHEN lact_measured = 1 THEN patient_id END) / COUNT(DISTINCT patient_id)
       AS lactate_coverage_pct
FROM flags"""


def test_coverage_built_from_a_cut_off_flag_is_rejected_even_through_an_alias():
    message = analytical_problem(Q4, COVERAGE_BY_ALIAS) or ""
    assert "coverage means how many patients have a recorded value" in message


def test_coverage_built_from_a_measured_flag_is_not_rejected():
    assert "coverage means" not in (analytical_problem(Q4, COVERAGE_BY_MEASUREMENT) or "")


def test_a_binary_flag_equality_is_not_a_cut_off():
    sql = COVERAGE_BY_MEASUREMENT.replace("highest_lactate_mmol_l IS NOT NULL", "mechanical_ventilation = 1")
    assert "coverage means" not in (analytical_problem(Q4, sql) or "")


# ----------------------------------------------------------------------------------------- (2) number of criteria met

ANY_OF_KEY = """
WITH p AS (
  SELECT patient_id, MAX(in_hospital_death) AS died,
    MAX(CASE WHEN icu_day <= 3 AND highest_lactate_mmol_l > 4 THEN 1 ELSE 0 END) AS lact,
    MAX(CASE WHEN icu_day <= 3 AND highest_creatinine_mg_dl > 2 THEN 1 ELSE 0 END) AS creat,
    MAX(CASE WHEN icu_day <= 3 AND lowest_platelets_k_per_ul < 100 THEN 1 ELSE 0 END) AS plt
  FROM patients WHERE admission_sofa_score >= 6 GROUP BY patient_id
),
q AS (SELECT *, CASE WHEN lact = 1 OR creat = 1 OR plt = 1 THEN 1 ELSE 0 END AS n_abnormal FROM p)
SELECT n_abnormal, COUNT(*) AS patients, 100.0 * AVG(died) AS mortality_rate FROM q GROUP BY n_abnormal ORDER BY n_abnormal"""

SUMMED_KEY = ANY_OF_KEY.replace("CASE WHEN lact = 1 OR creat = 1 OR plt = 1 THEN 1 ELSE 0 END", "lact + creat + plt")


def test_a_group_key_that_ors_the_criteria_is_rejected():
    message = analytical_problem(Q4, ANY_OF_KEY) or ""
    assert "NUMBER of criteria met" in message and "do not OR them" in message


def test_a_group_key_that_adds_the_criteria_is_accepted():
    assert "NUMBER of criteria met" not in (analytical_problem(Q4, SUMMED_KEY) or "")


def test_the_or_rule_only_applies_to_questions_about_a_number_of_criteria():
    assert "NUMBER of criteria met" not in (analytical_problem("What is the mortality rate by age band?", ANY_OF_KEY) or "")


# ---------------------------------------------------------------------------------------- (3) cohort used as a join flag

FLAG_IN_JOIN = """
WITH p AS (
  SELECT patient_id, MAX(in_hospital_death) AS died,
         MAX(CASE WHEN admission_sofa_score >= 6 THEN 1 ELSE 0 END) AS is_high_sofa
  FROM patients GROUP BY patient_id
),
d AS (SELECT patient_id FROM patients GROUP BY patient_id)
SELECT 100.0 * AVG(p.died) AS mortality_rate FROM d JOIN p ON d.patient_id = p.patient_id AND p.is_high_sofa = 1"""

FLAG_IN_WHERE = """
WITH p AS (
  SELECT patient_id, MAX(in_hospital_death) AS died,
         MAX(CASE WHEN admission_sofa_score >= 6 THEN 1 ELSE 0 END) AS is_high_sofa
  FROM patients GROUP BY patient_id
)
SELECT 100.0 * AVG(died) AS mortality_rate FROM p WHERE is_high_sofa = 1"""


def test_a_cohort_flag_read_only_in_a_join_does_not_apply_the_population_limit():
    tree = sqlglot.parse_one(FLAG_IN_JOIN, read="duckdb")
    assert "limits the population" in (checker._population_limit_problem(Q4, tree) or "")


def test_a_cohort_flag_read_in_a_where_applies_the_population_limit():
    tree = sqlglot.parse_one(FLAG_IN_WHERE, read="duckdb")
    assert checker._population_limit_problem(Q4, tree) is None


def test_the_stay_limit_of_question_two_must_be_a_filter_too():
    flag_only = """
    WITH c AS (SELECT patient_id, MAX(in_hospital_death) AS died,
                      MAX(CASE WHEN icu_length_of_stay_days >= 3 THEN 1 ELSE 0 END) AS long_stay
                FROM patients GROUP BY patient_id)
    SELECT 100.0 * AVG(c.died) AS mortality_rate FROM patients AS t JOIN c ON t.patient_id = c.patient_id AND c.long_stay = 1"""
    tree = sqlglot.parse_one(flag_only, read="duckdb")
    assert "limits the population" in (checker._population_limit_problem(Q2, tree) or "")
    where = flag_only.replace("AND c.long_stay = 1", "WHERE c.long_stay = 1")
    assert checker._population_limit_problem(Q2, sqlglot.parse_one(where, read="duckdb")) is None


# ------------------------------------------------------------------------------------- (4) rate scale through a step

RATE_THROUGH_STEP = """
WITH p AS (
  SELECT patient_id, CASE WHEN age_years < 65 THEN 'under 65' ELSE '65+' END AS band, MAX(in_hospital_death) AS max_in_hospital_death
  FROM patients GROUP BY patient_id, age_years
),
g AS (SELECT band, COUNT(*) AS n, AVG(max_in_hospital_death) AS avg_mortality_rate FROM p GROUP BY band)
SELECT band, n, avg_mortality_rate FROM g ORDER BY band"""


def reference_mortality() -> dict[str, float]:
    per_patient = FRAME.groupby("patient_id").agg(age=("age_years", "first"), died=("in_hospital_death", "max"))
    per_patient["band"] = per_patient.age.map(lambda a: "under 65" if a < 65 else "65+")
    return (100.0 * per_patient.groupby("band").died.mean()).to_dict()


def test_a_rate_built_in_an_earlier_step_is_scaled_where_it_is_computed():
    scaled, changed = apply_percent_scale("Mortality by age band", RATE_THROUGH_STEP)
    assert changed
    result = run(scaled).set_index("band").avg_mortality_rate.to_dict()
    for band, value in reference_mortality().items():
        assert result[band] == pytest.approx(value)
    again, changed_again = apply_percent_scale("Mortality by age band", scaled)
    assert not changed_again and again == scaled


def test_a_rate_that_a_later_expression_reads_is_not_rewritten_but_is_flagged():
    read_again = RATE_THROUGH_STEP.replace(
        "SELECT band, n, avg_mortality_rate FROM g", "SELECT band, avg_mortality_rate AS mortality_rate, avg_mortality_rate / n AS per_patient FROM g")
    same, changed = apply_percent_scale("Mortality by age band", read_again)
    assert not changed and same == read_again
    assert "0 to 1 scale" in (analytical_problem("Mortality by age band", read_again) or "")


def test_a_rate_that_is_already_scaled_in_the_earlier_step_is_left_alone():
    already = RATE_THROUGH_STEP.replace("AVG(max_in_hospital_death) AS", "100.0 * AVG(max_in_hospital_death) AS")
    assert apply_percent_scale("Mortality by age band", already) == (already, False)


# ------------------------------------------------------------------- (5) a daily aggregate read after the patient step

Q3_CHECKER = """
WITH patient_ventilation_summary AS (
  SELECT patient_id,
    SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS ventilated_days,
    MAX(CASE WHEN mechanical_ventilation = 1 AND vasopressor_use = 1 THEN 1 ELSE 0 END) AS received_vasopressors
  FROM patients GROUP BY patient_id
  HAVING SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) > 0
)
SELECT CASE WHEN ventilated_days BETWEEN 1 AND 2 THEN '1-2 days' WHEN ventilated_days BETWEEN 3 AND 5 THEN '3-5 days'
            ELSE '6 or more days' END AS ventilation_group,
  COUNT(DISTINCT patient_id) AS n_patients,
  100.0 * AVG(CASE WHEN in_hospital_death = 1 THEN 1.0 ELSE 0.0 END) AS mortality_pct,
  AVG(hospital_length_of_stay_days) AS mean_hospital_los,
  AVG(CASE WHEN mechanical_ventilation = 1 THEN lowest_spo2_pct END) AS avg_lowest_spo2,
  100.0 * AVG(CASE WHEN received_vasopressors = 1 THEN 1.0 ELSE 0.0 END) AS vasopressor_pct
FROM patient_ventilation_summary GROUP BY 1 ORDER BY MIN(ventilated_days)"""

Q3_HAND_WRITTEN = """
WITH p AS (
  SELECT patient_id, SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS ventilated_days,
    MAX(CASE WHEN mechanical_ventilation = 1 AND vasopressor_use = 1 THEN 1 ELSE 0 END) AS received_vasopressors,
    MAX(in_hospital_death) AS died, MAX(hospital_length_of_stay_days) AS hospital_los,
    AVG(CASE WHEN mechanical_ventilation = 1 THEN lowest_spo2_pct END) AS spo2
  FROM patients GROUP BY patient_id HAVING SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) > 0
)
SELECT CASE WHEN ventilated_days BETWEEN 1 AND 2 THEN '1-2 days' WHEN ventilated_days BETWEEN 3 AND 5 THEN '3-5 days'
            ELSE '6 or more days' END AS ventilation_group,
  COUNT(DISTINCT patient_id) AS n_patients, 100.0 * AVG(died) AS mortality_pct, AVG(hospital_los) AS mean_hospital_los,
  AVG(spo2) AS avg_lowest_spo2, 100.0 * AVG(received_vasopressors) AS vasopressor_pct
FROM p GROUP BY 1 ORDER BY MIN(ventilated_days)"""


def test_daily_aggregates_are_pushed_into_the_per_patient_step_and_match_the_hand_written_query():
    rewritten, changed = push_daily_aggregates_into_patient_step(Q3_CHECKER)
    assert changed
    got = run(rewritten).reset_index(drop=True)
    expected = run(Q3_HAND_WRITTEN).reset_index(drop=True)
    pd.testing.assert_frame_equal(got, expected, check_dtype=False)
    assert got.avg_lowest_spo2.round(2).tolist() == [95.41, 94.17, 96.32]
    assert got.n_patients.tolist() == [23, 14, 3]


def test_the_checker_loop_chain_runs_it_before_validation():
    rewritten, stages = apply_query_rewrites(Q3, Q3_CHECKER)
    assert "daily_aggregates" in stages
    assert run(rewritten).n_patients.tolist() == [23, 14, 3]


def test_a_condition_that_reads_what_the_step_computed_is_left_alone():
    blocked = Q3_CHECKER.replace("CASE WHEN mechanical_ventilation = 1 THEN lowest_spo2_pct END",
                                 "CASE WHEN ventilated_days > 0 THEN lowest_spo2_pct END")
    assert push_daily_aggregates_into_patient_step(blocked) == (blocked, False)


def test_a_bare_daily_column_outside_an_aggregate_is_left_alone():
    bare = Q3_CHECKER.replace("AVG(CASE WHEN mechanical_ventilation = 1 THEN lowest_spo2_pct END) AS avg_lowest_spo2",
                              "lowest_spo2_pct AS avg_lowest_spo2").replace("GROUP BY 1 ORDER BY", "GROUP BY 1, lowest_spo2_pct ORDER BY")
    assert push_daily_aggregates_into_patient_step(bare) == (bare, False)


def test_a_select_that_reads_only_what_the_step_selects_is_not_touched():
    clean = """
    WITH p AS (SELECT patient_id, SUM(mechanical_ventilation) AS days FROM patients GROUP BY patient_id)
    SELECT COUNT(*) AS n, AVG(days) AS mean_days FROM p"""
    assert push_daily_aggregates_into_patient_step(clean) == (clean, False)


# ---------------------------------------------------------------------------------------- (6) join back to the daily table

Q2_WRITER = """
WITH cohort AS (
  SELECT patient_id, age_years,
    MAX(CASE WHEN icu_day = 1 THEN lowest_map_mmhg END) AS map_d1,
    MAX(CASE WHEN icu_day = 3 THEN lowest_map_mmhg END) AS map_d3,
    MAX(CASE WHEN icu_day = 1 THEN highest_creatinine_mg_dl END) AS cr_d1,
    MAX(CASE WHEN icu_day = 3 THEN highest_creatinine_mg_dl END) AS cr_d3,
    MAX(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS ever_vent
  FROM patients WHERE icu_length_of_stay_days >= 3 GROUP BY patient_id, age_years)
SELECT CASE WHEN c.age_years < 40 THEN 'under 40' WHEN c.age_years < 65 THEN '40-64' ELSE '65+' END AS band,
  CASE WHEN c.map_d1 - c.map_d3 >= 10 AND c.cr_d3 - c.cr_d1 >= 0.3 THEN 'Met both' ELSE 'Did not meet both' END AS grp,
  COUNT(DISTINCT c.patient_id) AS patients,
  100.0 * AVG(t.in_hospital_death) AS mortality_rate,
  AVG(t.admission_sofa_score) AS avg_sofa,
  AVG(t.icu_length_of_stay_days) AS avg_los,
  100.0 * AVG(t.ever_vent) AS pct_vent
FROM cohort AS c JOIN patients AS t ON c.patient_id = t.patient_id
GROUP BY 1, 2 ORDER BY 1, 2"""


def test_the_guard_names_the_join_back_before_anything_else():
    message = analytical_problem(Q2, Q2_WRITER) or ""
    assert "weights each patient by their number of ICU days" in message or "joins the daily table" in message


def test_the_join_back_is_dropped_and_the_answer_matches_pandas():
    rewritten, changed = apply_join_back_drop(Q2, Q2_WRITER)
    assert changed and "JOIN patients" not in rewritten.upper().replace("\n", " ").replace("  ", " ") \
        and " AS t" not in rewritten
    got = run(rewritten).set_index(["band", "grp"])
    expected = {
        ("under 40", "Did not meet both"): (5, 0.0, 7.40, 4.40, 20.0),
        ("40-64", "Did not meet both"): (33, 6.06, 6.21, 5.15, 45.45),
        ("65+", "Did not meet both"): (27, 18.52, 6.33, 6.07, 37.04),
        ("65+", "Met both"): (1, 100.0, 7.0, 3.0, 100.0),
    }
    assert set(got.index) == set(expected)
    for key, values in expected.items():
        row = got.loc[key]
        assert (row.patients, round(row.mortality_rate, 2), round(row.avg_sofa, 2), round(row.avg_los, 2),
                round(row.pct_vent, 2)) == values
    assert analytical_problem(Q2, rewritten) is None


def test_the_chain_applies_the_join_back_drop():
    _rewritten, stages = apply_query_rewrites(Q2, Q2_WRITER)
    assert "join_back" in stages


def test_a_daily_column_read_through_the_joined_table_keeps_the_join():
    daily = Q2_WRITER.replace("AVG(t.admission_sofa_score) AS avg_sofa", "AVG(t.lowest_map_mmhg) AS avg_sofa")
    assert apply_join_back_drop(Q2, daily) == (daily, False)


def test_a_join_on_more_than_the_patient_id_is_left_alone():
    narrowed = Q2_WRITER.replace("ON c.patient_id = t.patient_id", "ON c.patient_id = t.patient_id AND t.icu_day = 1")
    assert apply_join_back_drop(Q2, narrowed) == (narrowed, False)


def test_a_question_about_days_is_left_alone():
    assert apply_join_back_drop("What is the average daily lowest MAP per patient-day?", Q2_WRITER) == (Q2_WRITER, False)


# ------------------------------------------------------------------------- the recipes are not newly flagged or rewritten

QUESTIONS = [Q2, Q3, Q4]


@pytest.mark.parametrize("recipe", recipes.RECIPES, ids=lambda r: r.name)
def test_no_recipe_skeleton_is_rewritten_or_flagged_by_the_new_checks(recipe):
    import re
    import sys
    from pathlib import Path as P

    sys.path.insert(0, str(P(__file__).resolve().parents[2]))
    from backend.tests import test_recipes as tr  # the recipe tests own the placeholder fill and the question each recipe is for

    question = next(q for q, name in tr.QUESTION_TO_RECIPE if name == recipe.name)
    for side in ("writer_sql", "checker_sql"):
        sql = tr.filled(recipe.name, side)
        _, stages = apply_query_rewrites(question, sql)
        assert not (set(stages) & {"join_back", "daily_aggregates"}), (recipe.name, side, stages)
        problem = analytical_problem(question, sql) or ""
        assert "NUMBER of criteria met" not in problem and "limits the population" not in problem \
            and "coverage means" not in problem and "0 to 1 scale" not in problem, (recipe.name, side, problem)
        assert re.search(r"\S", sql)

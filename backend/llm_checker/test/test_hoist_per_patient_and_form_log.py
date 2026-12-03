"""A nested MAX read from a one-row-per-patient step is the patient's own value, not a per-group hoist; and the compiled
form is logged. Everything that is rewritten is executed on the synthetic data."""
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from llm_checker.agent import analytical_problem, apply_query_rewrites, hoist_nested_aggregates

DATA = Path(__file__).resolve().parents[3] / "data"
FRAME = pd.read_csv(DATA / "icu_synthetic_patient_days.csv")

QUESTION = ("Among patients who stayed in the ICU for at least three days, identify those whose lowest mean arterial "
            "pressure decreased by at least 10 mmHg and whose highest creatinine increased by at least 0.3 mg/dL between "
            "ICU day 1 and day 3. Compare these patients against patients who did not meet both deterioration criteria. "
            "For each group, calculate the in-hospital mortality rate, average admission SOFA score, average ICU length "
            "of stay, and percentage of patients who required mechanical ventilation at any point during their stay. "
            "Further stratify the results by age groups: under 40, 40-64, and 65 or older.")


def run(sql: str) -> pd.DataFrame:
    con = duckdb.connect()
    con.register("patients", FRAME)
    return con.execute(sql).df()


PER_PATIENT = """
WITH pm AS (
  SELECT patient_id, age_years, icu_length_of_stay_days, in_hospital_death, admission_sofa_score{extra},
    MAX(CASE WHEN icu_day = 1 THEN lowest_map_mmhg END) AS m1, MAX(CASE WHEN icu_day = 3 THEN lowest_map_mmhg END) AS m3,
    MAX(CASE WHEN icu_day = 1 THEN highest_creatinine_mg_dl END) AS c1,
    MAX(CASE WHEN icu_day = 3 THEN highest_creatinine_mg_dl END) AS c3
  FROM patients
  GROUP BY patient_id, age_years, icu_length_of_stay_days, in_hospital_death, admission_sofa_score),
cohort AS (
  SELECT *, CASE WHEN m1 - m3 >= 10 AND c3 - c1 >= 0.3 THEN 'Met both' ELSE 'Did not meet both' END AS grp,
    CASE WHEN age_years < 40 THEN 'under 40' WHEN age_years < 65 THEN '40-64' ELSE '65+' END AS age_band
  FROM pm WHERE icu_length_of_stay_days >= 3)
SELECT age_band, grp, COUNT(*) AS patients, 100.0 * AVG(in_hospital_death) AS mortality,
  AVG(admission_sofa_score) AS sofa, AVG(icu_length_of_stay_days) AS los,
  100.0 * AVG(CASE WHEN MAX(mechanical_ventilation) = 1 THEN 1 ELSE 0 END) AS pct_vent
FROM cohort GROUP BY age_band, grp ORDER BY age_band, grp"""

# patients, ventilated % (the pandas reference for the 66 patients who stayed three days or more)
REFERENCE = {
    ("under 40", "Did not meet both"): (5, 20.00),
    ("40-64", "Did not meet both"): (33, 45.45),
    ("65+", "Did not meet both"): (27, 37.04),
    ("65+", "Met both"): (1, 100.0),
}


def by_group(frame: pd.DataFrame) -> dict:
    return {(row.age_band, row.grp): (int(row.patients), round(float(row.pct_vent), 2)) for row in frame.itertuples()}


def test_the_nested_max_is_the_patients_own_value_not_a_per_group_hoist():
    sql = PER_PATIENT.format(extra="")  # the per-patient step does not carry mechanical_ventilation yet
    fixed, changed = hoist_nested_aggregates(sql)
    assert changed and "_inner" not in fixed  # nothing was hoisted per group
    assert "MAX(mechanical_ventilation) AS mechanical_ventilation" in fixed.replace("\n", " ").replace("  ", " ") \
        or "MAX(mechanical_ventilation)" in fixed
    assert by_group(run(fixed)) == REFERENCE


def test_the_per_patient_column_that_is_already_there_is_used_as_it_is():
    sql = PER_PATIENT.format(extra=", MAX(mechanical_ventilation) AS mechanical_ventilation")
    fixed, changed = hoist_nested_aggregates(sql)
    assert changed and "_inner" not in fixed
    assert by_group(run(fixed)) == REFERENCE


def test_the_whole_rewrite_chain_gives_the_reference_and_no_nested_problem():
    fixed, stages = apply_query_rewrites(QUESTION, PER_PATIENT.format(extra=""))
    assert "hoist" in " ".join(stages) or stages
    assert "nested inside another aggregate" not in (analytical_problem(QUESTION, fixed) or "")
    assert by_group(run(fixed)) == REFERENCE


def test_a_per_patient_step_with_an_inner_expression_is_left_to_the_guard_not_hoisted_per_group():
    sql = PER_PATIENT.format(extra="").replace(
        "AVG(CASE WHEN MAX(mechanical_ventilation) = 1 THEN 1 ELSE 0 END)",
        "AVG(CASE WHEN MAX(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) = 1 THEN 1 ELSE 0 END)")
    assert hoist_nested_aggregates(sql) == (sql, False)
    assert "nested inside another aggregate" in (analytical_problem(QUESTION, sql) or "") \
        or "aggregate is nested" in (analytical_problem(QUESTION, sql) or "")


def test_the_group_level_hoist_still_works_for_a_select_that_reads_the_raw_table():
    sql = """
SELECT patient_id,
  SUM(CASE WHEN MAX(CASE WHEN icu_day <= 3 AND highest_lactate_mmol_l > 4 THEN 1 ELSE 0 END) = 1 THEN 1 ELSE 0 END) AS n,
  MAX(in_hospital_death) AS died
FROM patients GROUP BY patient_id"""
    fixed, changed = hoist_nested_aggregates(sql)
    assert changed and "result_inner" in fixed


def test_the_compiled_form_line_holds_the_form_and_stays_short():
    from question.query_spec import Measure, Spec
    from sql_agent.agent import COMPILED_FORM_LOG_LIMIT, compiled_form_line

    spec = Spec(measures=[Measure(kind="mean_patient", column="age_years")], group_by=["sex"])
    line = compiled_form_line(spec)
    assert line.startswith("SPEC | compiled | form=") and "age_years" in line and "sex" in line
    long = Spec(title="x" * 5000)
    assert len(compiled_form_line(long)) <= len("SPEC | compiled | form=") + COMPILED_FORM_LOG_LIMIT + len("...(cut)")

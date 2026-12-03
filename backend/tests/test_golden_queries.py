"""Golden corpus: long, multi-measure cohort questions over the ICU patient-day table.

Every case has a hand-written CORRECT DuckDB query (one pass per patient) and realistic WRONG variants. The
correct queries must run through run_sql and match an independent pandas computation. For each wrong variant the
suite records whether the deterministic grain guard (llm_checker.agent.analytical_problem) flags it; guard misses
never fail the suite, they are printed by test_guard_report (run with -s) so they can be routed to the guard owner.
"""
from __future__ import annotations

import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from llm_checker.agent import analytical_problem  # noqa: E402
from sql_agent.tools.database import read_data  # noqa: E402
from sql_agent.tools.execution import run_sql  # noqa: E402


@dataclass
class Wrong:
    label: str
    sql: str
    runs: bool = True  # False when DuckDB or the validator is expected to reject it
    repaired: bool = False  # True when the validator rewrites it (for example adds a missing GROUP BY)


@dataclass
class Case:
    id: str
    question: str
    sql: str
    expected: Callable[[pd.DataFrame], pd.DataFrame]
    wrong: list[Wrong] = field(default_factory=list)


def _patients(df: pd.DataFrame) -> pd.DataFrame:
    """One row per patient (patient and visit attributes are constant per patient)."""
    return df.drop_duplicates("patient_id").set_index("patient_id")


def _flag(df: pd.DataFrame, mask: pd.Series) -> pd.Series:
    """Per patient 0/1: any daily row where mask holds."""
    return mask.groupby(df["patient_id"]).any()


# --------------------------------------------------------------------------------------------------- expectations
def _e1(df):
    p = _patients(df)
    p = p[(p.age_years >= 65) & (p.admission_sofa_score >= 6) & _flag(df, df.mechanical_ventilation == 1).reindex(p.index)]
    g = p.groupby("primary_diagnosis_category")
    return pd.DataFrame({"dx": g.size().index, "mort": 100.0 * g.in_hospital_death.mean().values,
                         "los": g.icu_length_of_stay_days.mean().values,
                         "cci": g.charlson_comorbidity_index.mean().values})


def _e2(df):
    p = _patients(df)
    q = _flag(df, (df.mechanical_ventilation == 1) & (df.vasopressor_use == 1) & (df.icu_day <= 3))
    p = p[q.reindex(p.index)]
    g = p.groupby("sex")
    return pd.DataFrame({"sex": g.size().index, "mort": 100.0 * g.in_hospital_death.mean().values,
                         "los": g.icu_length_of_stay_days.mean().values, "n": g.size().values})


def _e3(df):
    p = _patients(df)
    low = _flag(df, df.lowest_pao2_fio2_ratio < 200).reindex(p.index)
    p = p[p.age_years >= 50].assign(low=low.astype(int))
    g = p.groupby("icu_admission_source")
    return pd.DataFrame({"src": g.size().index, "pct": 100.0 * g.low.mean().values, "n": g.size().values})


def _e4(df):
    vaso = df[df.vasopressor_use == 1].patient_id.nunique()
    vent = df[df.mechanical_ventilation == 1].patient_id.nunique()
    return pd.DataFrame({"ratio": [vaso / vent]})


def _e5(df):
    p = _patients(df)
    p = p[p.charlson_comorbidity_index >= 3]
    g = p.groupby("primary_diagnosis_category").icu_length_of_stay_days
    return pd.DataFrame({"dx": g.median().index, "med": g.median().values, "n": g.size().values})


def _e6(df):
    p = _patients(df)
    p = p[_flag(df, df.mechanical_ventilation == 1).reindex(p.index)]
    m = (100.0 * p.groupby("primary_diagnosis_category").in_hospital_death.mean()).sort_values(ascending=False).head(3)
    return pd.DataFrame({"dx": m.index, "mort": m.values})


def _e7(df):
    d = df[df.icu_day <= 7]
    g = d.groupby("icu_day").vasopressor_use.mean() * 100.0
    return pd.DataFrame({"day": g.index, "pct": g.values})


def _e8(df):
    p = _patients(df)
    p = p[p.admission_sofa_score >= 8]
    return pd.DataFrame({"pct": [100.0 * p.in_hospital_death.mean()]})


def _e9(df):
    hit = df[(df.lowest_gcs <= 10) & (df.vasopressor_use == 1)]
    return pd.DataFrame({"n": [hit.patient_id.nunique()]})


def _e10(df):
    p = _patients(df)
    p = p[_flag(df, df.highest_lactate_mmol_l > 2).reindex(p.index)]
    g = p.groupby("sex")
    return pd.DataFrame({"sex": g.size().index, "age": g.age_years.mean().values,
                         "cci": g.charlson_comorbidity_index.mean().values,
                         "mort": 100.0 * g.in_hospital_death.mean().values})


def _e11(df):
    d = df[(df.age_years >= 65) & (df.mechanical_ventilation == 1)]
    g = d.groupby("primary_diagnosis_category").size()
    return pd.DataFrame({"dx": g.index, "days": g.values})


def _e12(df):
    p = _patients(df)
    peak = df[df.icu_day <= 3].groupby("patient_id").highest_lactate_mmol_l.max().reindex(p.index)
    p = p.assign(peak=peak)
    g = p.groupby("primary_diagnosis_category")
    return pd.DataFrame({"dx": g.size().index, "peak": g.peak.mean().values,
                         "mort": 100.0 * g.in_hospital_death.mean().values})


def _e13(df):
    p = _patients(df)
    q = _flag(df, (df.lowest_pao2_fio2_ratio < 250) & (df.mechanical_ventilation == 1) & (df.icu_day <= 5))
    p = p.assign(q=q.reindex(p.index).astype(int))
    g = p.groupby(["sex", "icu_admission_source"])
    return pd.DataFrame({"sex": [k[0] for k in g.size().index], "src": [k[1] for k in g.size().index],
                         "pct": 100.0 * g.q.mean().values, "n": g.size().values})


def _e14(df):
    p = _patients(df)
    g = p.groupby("primary_diagnosis_category")
    return pd.DataFrame({"dx": g.size().index, "pct": 100.0 * g.apply(lambda x: (x.charlson_comorbidity_index >= 3).mean()).values,
                         "age": g.age_years.mean().values})


def _e15(df):
    p = _patients(df)
    low = df.groupby("patient_id").lowest_spo2_pct.min().reindex(p.index)
    p = p.assign(low=low)
    p = p[p.icu_length_of_stay_days > 3]
    g = p.groupby("icu_admission_source")
    return pd.DataFrame({"src": g.size().index, "spo2": g.low.mean().values,
                         "mort": 100.0 * g.in_hospital_death.mean().values})


# --------------------------------------------------------------------------------------------------------- cases
CASES: list[Case] = [
    Case(
        "c01_any_point_vent_by_dx",
        "Among patients aged 65 or older with an admission SOFA score of at least 6 who were mechanically ventilated at "
        "any point during the stay, what are the mortality rate, the mean ICU length of stay and the mean Charlson "
        "index by primary diagnosis category?",
        """WITH per_patient AS (
  SELECT patient_id, primary_diagnosis_category, in_hospital_death, icu_length_of_stay_days,
         charlson_comorbidity_index, MAX(mechanical_ventilation) AS ever_vent
  FROM patients
  WHERE age_years >= 65 AND admission_sofa_score >= 6
  GROUP BY ALL)
SELECT primary_diagnosis_category, 100.0 * AVG(in_hospital_death) AS mortality_pct,
       AVG(icu_length_of_stay_days) AS mean_icu_los, AVG(charlson_comorbidity_index) AS mean_charlson
FROM per_patient
WHERE ever_vent = 1
GROUP BY primary_diagnosis_category""",
        _e1,
        [
            Wrong("fan-out: cohort of ids joined back to daily rows, AVG over rows", """WITH vent AS (
  SELECT DISTINCT patient_id FROM patients WHERE mechanical_ventilation = 1)
SELECT p.primary_diagnosis_category, 100.0 * AVG(p.in_hospital_death) AS mortality_pct,
       AVG(p.icu_length_of_stay_days) AS mean_icu_los, AVG(p.charlson_comorbidity_index) AS mean_charlson
FROM patients p JOIN vent v ON p.patient_id = v.patient_id
WHERE p.age_years >= 65 AND p.admission_sofa_score >= 6
GROUP BY p.primary_diagnosis_category"""),
            Wrong("computed flag never applied", """WITH per_patient AS (
  SELECT patient_id, primary_diagnosis_category, in_hospital_death, icu_length_of_stay_days,
         charlson_comorbidity_index, MAX(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS ever_vent
  FROM patients
  WHERE age_years >= 65 AND admission_sofa_score >= 6
  GROUP BY ALL)
SELECT primary_diagnosis_category, 100.0 * AVG(in_hospital_death) AS mortality_pct,
       AVG(icu_length_of_stay_days) AS mean_icu_los, AVG(charlson_comorbidity_index) AS mean_charlson
FROM per_patient
GROUP BY primary_diagnosis_category"""),
            Wrong("0-1 scale mortality, wrong SOFA threshold (> 6)", """WITH per_patient AS (
  SELECT patient_id, primary_diagnosis_category, in_hospital_death, icu_length_of_stay_days,
         charlson_comorbidity_index, MAX(mechanical_ventilation) AS ever_vent
  FROM patients
  WHERE age_years >= 65 AND admission_sofa_score > 6
  GROUP BY ALL)
SELECT primary_diagnosis_category, AVG(in_hospital_death) AS mortality_rate,
       AVG(icu_length_of_stay_days) AS mean_icu_los, AVG(charlson_comorbidity_index) AS mean_charlson
FROM per_patient
WHERE ever_vent = 1
GROUP BY primary_diagnosis_category"""),
            Wrong("measure missing (no Charlson column)", """WITH per_patient AS (
  SELECT patient_id, primary_diagnosis_category, in_hospital_death, icu_length_of_stay_days,
         MAX(mechanical_ventilation) AS ever_vent
  FROM patients
  WHERE age_years >= 65 AND admission_sofa_score >= 6
  GROUP BY ALL)
SELECT primary_diagnosis_category, 100.0 * AVG(in_hospital_death) AS mortality_pct,
       AVG(icu_length_of_stay_days) AS mean_icu_los
FROM per_patient
WHERE ever_vent = 1
GROUP BY primary_diagnosis_category"""),
        ],
    ),
    Case(
        "c02_same_day_vent_vaso_first3_by_sex",
        "Among patients who had mechanical ventilation and vasopressor use on the same day within their first 3 ICU "
        "days, what are the mortality rate, the mean ICU length of stay and the number of patients by sex?",
        """WITH per_patient AS (
  SELECT patient_id, sex, in_hospital_death, icu_length_of_stay_days,
         MAX(CASE WHEN mechanical_ventilation = 1 AND vasopressor_use = 1 AND icu_day <= 3 THEN 1 ELSE 0 END) AS qualifies
  FROM patients
  GROUP BY ALL)
SELECT sex, 100.0 * AVG(in_hospital_death) AS mortality_pct, AVG(icu_length_of_stay_days) AS mean_icu_los,
       COUNT(*) AS n_patients
FROM per_patient
WHERE qualifies = 1
GROUP BY sex""",
        _e2,
        [
            Wrong("OR instead of same-day AND", """WITH per_patient AS (
  SELECT patient_id, sex, in_hospital_death, icu_length_of_stay_days,
         MAX(CASE WHEN (mechanical_ventilation = 1 OR vasopressor_use = 1) AND icu_day <= 3 THEN 1 ELSE 0 END) AS qualifies
  FROM patients
  GROUP BY ALL)
SELECT sex, 100.0 * AVG(in_hospital_death) AS mortality_pct, AVG(icu_length_of_stay_days) AS mean_icu_los,
       COUNT(*) AS n_patients
FROM per_patient
WHERE qualifies = 1
GROUP BY sex"""),
            Wrong("COUNT(patient_id) over daily rows, AVG over rows", """SELECT sex, 100.0 * AVG(in_hospital_death) AS mortality_pct, AVG(icu_length_of_stay_days) AS mean_icu_los,
       COUNT(patient_id) AS n_patients
FROM patients
WHERE mechanical_ventilation = 1 AND vasopressor_use = 1 AND icu_day <= 3
GROUP BY sex"""),
            Wrong("same-day condition right but first-3-days window dropped", """WITH per_patient AS (
  SELECT patient_id, sex, in_hospital_death, icu_length_of_stay_days,
         MAX(CASE WHEN mechanical_ventilation = 1 AND vasopressor_use = 1 THEN 1 ELSE 0 END) AS qualifies
  FROM patients
  GROUP BY ALL)
SELECT sex, 100.0 * AVG(in_hospital_death) AS mortality_pct, AVG(icu_length_of_stay_days) AS mean_icu_los,
       COUNT(*) AS n_patients
FROM per_patient
WHERE qualifies = 1
GROUP BY sex"""),
            Wrong("flag computed in a step but the final select ignores it", """WITH per_patient AS (
  SELECT patient_id, sex, in_hospital_death, icu_length_of_stay_days,
         MAX(CASE WHEN mechanical_ventilation = 1 AND vasopressor_use = 1 AND icu_day <= 3 THEN 1 ELSE 0 END) AS qualifies
  FROM patients
  GROUP BY ALL)
SELECT sex, 100.0 * AVG(in_hospital_death) AS mortality_pct, AVG(icu_length_of_stay_days) AS mean_icu_los,
       COUNT(*) AS n_patients
FROM per_patient
GROUP BY sex"""),
        ],
    ),
    Case(
        "c03_pct_low_pf_any_point_by_source",
        "Among patients aged 50 or older, what percent had a PaO2/FiO2 ratio below 200 at any point during the stay, "
        "by ICU admission source?",
        """WITH per_patient AS (
  SELECT patient_id, icu_admission_source,
         MAX(CASE WHEN lowest_pao2_fio2_ratio < 200 THEN 1 ELSE 0 END) AS low_pf
  FROM patients
  WHERE age_years >= 50
  GROUP BY ALL)
SELECT icu_admission_source, 100.0 * AVG(low_pf) AS pct_low_pf, COUNT(*) AS n_patients
FROM per_patient
GROUP BY icu_admission_source""",
        _e3,
        [
            Wrong("percent of daily rows, not patients", """SELECT icu_admission_source,
       100.0 * AVG(CASE WHEN lowest_pao2_fio2_ratio < 200 THEN 1 ELSE 0 END) AS pct_low_pf,
       COUNT(DISTINCT patient_id) AS n_patients
FROM patients
WHERE age_years >= 50
GROUP BY icu_admission_source"""),
            Wrong("wrong threshold (<= 100) and 0-1 scale", """WITH per_patient AS (
  SELECT patient_id, icu_admission_source,
         MAX(CASE WHEN lowest_pao2_fio2_ratio <= 100 THEN 1 ELSE 0 END) AS low_pf
  FROM patients
  WHERE age_years >= 50
  GROUP BY ALL)
SELECT icu_admission_source, AVG(low_pf) AS share_low_pf, COUNT(*) AS n_patients
FROM per_patient
GROUP BY icu_admission_source"""),
            Wrong("SUM of daily rows over distinct patients (can pass 100)", """SELECT icu_admission_source,
       100.0 * SUM(CASE WHEN lowest_pao2_fio2_ratio < 200 THEN 1 ELSE 0 END) / COUNT(DISTINCT patient_id) AS pct_low_pf,
       COUNT(DISTINCT patient_id) AS n_patients
FROM patients
WHERE age_years >= 50
GROUP BY icu_admission_source"""),
        ],
    ),
    Case(
        "c04_ratio_vaso_to_vent_patients",
        "What is the ratio of patients who ever received vasopressors to patients who were ever mechanically ventilated?",
        """SELECT 1.0 * COUNT(DISTINCT CASE WHEN vasopressor_use = 1 THEN patient_id END)
       / COUNT(DISTINCT CASE WHEN mechanical_ventilation = 1 THEN patient_id END) AS vaso_to_vent_ratio
FROM patients""",
        _e4,
        [
            Wrong("ratio of patient-days (SUM of flags)", """SELECT 1.0 * SUM(vasopressor_use) / SUM(mechanical_ventilation) AS vaso_to_vent_ratio
FROM patients"""),
            Wrong("COUNT without DISTINCT counts rows", """SELECT 1.0 * COUNT(CASE WHEN vasopressor_use = 1 THEN patient_id END)
       / COUNT(CASE WHEN mechanical_ventilation = 1 THEN patient_id END) AS vaso_to_vent_ratio
FROM patients"""),
            Wrong("integer division", """SELECT COUNT(DISTINCT CASE WHEN vasopressor_use = 1 THEN patient_id END)
       // COUNT(DISTINCT CASE WHEN mechanical_ventilation = 1 THEN patient_id END) AS vaso_to_vent_ratio
FROM patients"""),
        ],
    ),
    Case(
        "c05_median_los_by_dx_high_charlson",
        "For patients with a Charlson comorbidity index of 3 or more, what is the median ICU length of stay and the "
        "number of patients by primary diagnosis category?",
        """WITH per_patient AS (
  SELECT DISTINCT patient_id, primary_diagnosis_category, icu_length_of_stay_days
  FROM patients
  WHERE charlson_comorbidity_index >= 3)
SELECT primary_diagnosis_category, MEDIAN(icu_length_of_stay_days) AS median_icu_los, COUNT(*) AS n_patients
FROM per_patient
GROUP BY primary_diagnosis_category""",
        _e5,
        [
            Wrong("median over daily rows", """SELECT primary_diagnosis_category, MEDIAN(icu_length_of_stay_days) AS median_icu_los,
       COUNT(DISTINCT patient_id) AS n_patients
FROM patients
WHERE charlson_comorbidity_index >= 3
GROUP BY primary_diagnosis_category""", repaired=True),  # a distinct patient count beside the median: one row per patient
            Wrong("MEDIAN(DISTINCT x) collapses equal stays", """SELECT primary_diagnosis_category, MEDIAN(DISTINCT icu_length_of_stay_days) AS median_icu_los,
       COUNT(DISTINCT patient_id) AS n_patients
FROM patients
WHERE charlson_comorbidity_index >= 3
GROUP BY primary_diagnosis_category"""),
            Wrong("nested aggregates", """SELECT primary_diagnosis_category, MEDIAN(AVG(icu_length_of_stay_days)) AS median_icu_los
FROM patients
WHERE charlson_comorbidity_index >= 3
GROUP BY primary_diagnosis_category""", runs=False),
        ],
    ),
    Case(
        "c06_top3_dx_mortality_ventilated",
        "Among patients who were ever ventilated, which 3 primary diagnosis categories have the highest mortality rate?",
        """WITH per_patient AS (
  SELECT patient_id, primary_diagnosis_category, in_hospital_death, MAX(mechanical_ventilation) AS ever_vent
  FROM patients
  GROUP BY ALL)
SELECT primary_diagnosis_category, 100.0 * AVG(in_hospital_death) AS mortality_pct
FROM per_patient
WHERE ever_vent = 1
GROUP BY primary_diagnosis_category
ORDER BY mortality_pct DESC
LIMIT 3""",
        _e6,
        [
            Wrong("mortality over daily rows of ventilated days", """SELECT primary_diagnosis_category, 100.0 * AVG(in_hospital_death) AS mortality_pct
FROM patients
WHERE mechanical_ventilation = 1
GROUP BY primary_diagnosis_category
ORDER BY mortality_pct DESC
LIMIT 3"""),
            Wrong("ascending order returns the lowest", """WITH per_patient AS (
  SELECT patient_id, primary_diagnosis_category, in_hospital_death, MAX(mechanical_ventilation) AS ever_vent
  FROM patients
  GROUP BY ALL)
SELECT primary_diagnosis_category, 100.0 * AVG(in_hospital_death) AS mortality_pct
FROM per_patient
WHERE ever_vent = 1
GROUP BY primary_diagnosis_category
ORDER BY mortality_pct ASC
LIMIT 3"""),
            Wrong("flag computed, never applied", """WITH per_patient AS (
  SELECT patient_id, primary_diagnosis_category, in_hospital_death,
         MAX(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS ever_vent
  FROM patients
  GROUP BY ALL)
SELECT primary_diagnosis_category, 100.0 * AVG(in_hospital_death) AS mortality_pct
FROM per_patient
GROUP BY primary_diagnosis_category
ORDER BY mortality_pct DESC
LIMIT 3"""),
        ],
    ),
    Case(
        "c07_trend_vaso_pct_by_icu_day",
        "What percent of patients are on vasopressors on each ICU day, for the first 7 ICU days?",
        """SELECT icu_day, 100.0 * COUNT(DISTINCT CASE WHEN vasopressor_use = 1 THEN patient_id END)
                  / COUNT(DISTINCT patient_id) AS pct_on_vasopressors
FROM patients
WHERE icu_day <= 7
GROUP BY icu_day
ORDER BY icu_day""",
        _e7,
        [
            Wrong("denominator is all patients ever, not patients present that day", """SELECT icu_day, 100.0 * COUNT(DISTINCT CASE WHEN vasopressor_use = 1 THEN patient_id END)
                  / (SELECT COUNT(DISTINCT patient_id) FROM patients) AS pct_on_vasopressors
FROM patients
WHERE icu_day <= 7
GROUP BY icu_day
ORDER BY icu_day"""),
            Wrong("no day limit and 0-1 scale", """SELECT icu_day, AVG(vasopressor_use) AS share_on_vasopressors
FROM patients
GROUP BY icu_day
ORDER BY icu_day"""),
            Wrong("filters to vasopressor rows, so every denominator row is a case", """SELECT icu_day, 100.0 * COUNT(DISTINCT patient_id) / COUNT(DISTINCT patient_id) AS pct_on_vasopressors
FROM patients
WHERE icu_day <= 7 AND vasopressor_use = 1
GROUP BY icu_day
ORDER BY icu_day"""),
        ],
    ),
    Case(
        "c08_single_pct_died_sofa8",
        "What percent of patients with an admission SOFA score of 8 or higher died in hospital?",
        """WITH per_patient AS (
  SELECT DISTINCT patient_id, in_hospital_death FROM patients WHERE admission_sofa_score >= 8)
SELECT 100.0 * AVG(in_hospital_death) AS pct_died FROM per_patient""",
        _e8,
        [
            Wrong("SUM of repeated flag over distinct patients (can pass 100)", """SELECT 100.0 * SUM(in_hospital_death) / COUNT(DISTINCT patient_id) AS pct_died
FROM patients WHERE admission_sofa_score >= 8""", repaired=True),  # one row per patient first: the patient count is unchanged
            Wrong("AVG over daily rows", """SELECT 100.0 * AVG(in_hospital_death) AS pct_died FROM patients WHERE admission_sofa_score >= 8""",
                  repaired=True),  # the validator rewrites it to one row per patient
            Wrong("wrong threshold (> 8)", """WITH per_patient AS (
  SELECT DISTINCT patient_id, in_hospital_death FROM patients WHERE admission_sofa_score > 8)
SELECT 100.0 * AVG(in_hospital_death) AS pct_died FROM per_patient"""),
        ],
    ),
    Case(
        "c09_count_patients_low_gcs_and_vaso_same_day",
        "How many patients had a lowest GCS of 10 or less and were on vasopressors on the same day?",
        """SELECT COUNT(DISTINCT patient_id) AS n_patients FROM patients
WHERE lowest_gcs <= 10 AND vasopressor_use = 1""",
        _e9,
        [
            Wrong("counts patient-days", """SELECT COUNT(*) AS n_patients FROM patients WHERE lowest_gcs <= 10 AND vasopressor_use = 1"""),
            Wrong("OR instead of same-day AND", """SELECT COUNT(DISTINCT patient_id) AS n_patients FROM patients
WHERE lowest_gcs <= 10 OR vasopressor_use = 1"""),
            Wrong("COUNT(patient_id) without DISTINCT", """SELECT COUNT(patient_id) AS n_patients FROM patients
WHERE lowest_gcs <= 10 AND vasopressor_use = 1""", repaired=True),  # the validator makes an identifier count DISTINCT
        ],
    ),
    Case(
        "c10_ever_high_lactate_by_sex",
        "For patients whose highest lactate exceeded 2 mmol/L on any day, what are the mean age, the mean Charlson "
        "index and the mortality rate by sex?",
        """WITH per_patient AS (
  SELECT patient_id, sex, age_years, charlson_comorbidity_index, in_hospital_death,
         MAX(CASE WHEN highest_lactate_mmol_l > 2 THEN 1 ELSE 0 END) AS high_lactate
  FROM patients
  GROUP BY ALL)
SELECT sex, AVG(age_years) AS mean_age, AVG(charlson_comorbidity_index) AS mean_charlson,
       100.0 * AVG(in_hospital_death) AS mortality_pct
FROM per_patient
WHERE high_lactate = 1
GROUP BY sex""",
        _e10,
        [
            Wrong("ungrouped select item", """WITH per_patient AS (
  SELECT patient_id, sex, age_years, charlson_comorbidity_index, in_hospital_death,
         MAX(CASE WHEN highest_lactate_mmol_l > 2 THEN 1 ELSE 0 END) AS high_lactate
  FROM patients
  GROUP BY ALL)
SELECT sex, AVG(age_years) AS mean_age, AVG(charlson_comorbidity_index) AS mean_charlson,
       100.0 * AVG(in_hospital_death) AS mortality_pct
FROM per_patient
WHERE high_lactate = 1""", repaired=True),
            Wrong("ungrouped select item beside a different grouping", """SELECT sex, primary_diagnosis_category, AVG(age_years) AS mean_age
FROM patients
WHERE highest_lactate_mmol_l > 2
GROUP BY sex""", runs=False),
            Wrong("AVG(DISTINCT age) over daily rows", """SELECT sex, AVG(DISTINCT age_years) AS mean_age, AVG(charlson_comorbidity_index) AS mean_charlson,
       100.0 * AVG(in_hospital_death) AS mortality_pct
FROM patients
WHERE highest_lactate_mmol_l > 2
GROUP BY sex"""),
            Wrong("fan-out through a joined-back cohort", """WITH cohort AS (SELECT DISTINCT patient_id FROM patients WHERE highest_lactate_mmol_l > 2)
SELECT p.sex, AVG(p.age_years) AS mean_age, AVG(p.charlson_comorbidity_index) AS mean_charlson,
       100.0 * AVG(p.in_hospital_death) AS mortality_pct
FROM patients p JOIN cohort c ON p.patient_id = c.patient_id
GROUP BY p.sex"""),
        ],
    ),
    Case(
        "c11_patient_days_vent_age65_by_dx",
        "How many ventilated patient-days were there among patients aged 65 or older, by primary diagnosis category?",
        """SELECT primary_diagnosis_category, COUNT(*) AS ventilated_patient_days
FROM patients
WHERE age_years >= 65 AND mechanical_ventilation = 1
GROUP BY primary_diagnosis_category""",
        _e11,
        [
            Wrong("counts distinct patients", """SELECT primary_diagnosis_category, COUNT(DISTINCT patient_id) AS ventilated_patient_days
FROM patients
WHERE age_years >= 65 AND mechanical_ventilation = 1
GROUP BY primary_diagnosis_category"""),
            Wrong("COUNT(DISTINCT icu_day) collapses days", """SELECT primary_diagnosis_category, COUNT(DISTINCT icu_day) AS ventilated_patient_days
FROM patients
WHERE age_years >= 65 AND mechanical_ventilation = 1
GROUP BY primary_diagnosis_category"""),
        ],
    ),
    Case(
        "c12_peak_lactate_first3_and_mortality_by_dx",
        "By primary diagnosis category, what is the mean of each patient's peak lactate during their first 3 ICU days "
        "and the mortality rate?",
        """WITH per_patient AS (
  SELECT patient_id, primary_diagnosis_category, in_hospital_death,
         MAX(CASE WHEN icu_day <= 3 THEN highest_lactate_mmol_l END) AS peak_lactate
  FROM patients
  GROUP BY ALL)
SELECT primary_diagnosis_category, AVG(peak_lactate) AS mean_peak_lactate, 100.0 * AVG(in_hospital_death) AS mortality_pct
FROM per_patient
GROUP BY primary_diagnosis_category""",
        _e12,
        [
            Wrong("average of daily maxima over daily rows", """SELECT primary_diagnosis_category, AVG(highest_lactate_mmol_l) AS mean_peak_lactate,
       100.0 * AVG(in_hospital_death) AS mortality_pct
FROM patients
WHERE icu_day <= 3
GROUP BY primary_diagnosis_category"""),
            Wrong("nested aggregates", """SELECT primary_diagnosis_category, AVG(MAX(highest_lactate_mmol_l)) AS mean_peak_lactate,
       100.0 * AVG(in_hospital_death) AS mortality_pct
FROM patients
WHERE icu_day <= 3
GROUP BY primary_diagnosis_category""", runs=False),
            Wrong("day window ignored (whole stay peak)", """WITH per_patient AS (
  SELECT patient_id, primary_diagnosis_category, in_hospital_death, MAX(highest_lactate_mmol_l) AS peak_lactate
  FROM patients
  GROUP BY ALL)
SELECT primary_diagnosis_category, AVG(peak_lactate) AS mean_peak_lactate, 100.0 * AVG(in_hospital_death) AS mortality_pct
FROM per_patient
GROUP BY primary_diagnosis_category"""),
        ],
    ),
    Case(
        "c13_two_level_same_day_pf_vent_first5",
        "What percent of patients had a PaO2/FiO2 ratio below 250 while ventilated on the same day within the first 5 "
        "ICU days, by sex and ICU admission source, with the number of patients in each group?",
        """WITH per_patient AS (
  SELECT patient_id, sex, icu_admission_source,
         MAX(CASE WHEN lowest_pao2_fio2_ratio < 250 AND mechanical_ventilation = 1 AND icu_day <= 5 THEN 1 ELSE 0 END) AS qualifies
  FROM patients
  GROUP BY ALL)
SELECT sex, icu_admission_source, 100.0 * AVG(qualifies) AS pct_qualifying, COUNT(*) AS n_patients
FROM per_patient
GROUP BY sex, icu_admission_source""",
        _e13,
        [
            Wrong("percent of rows within the window, not patients", """SELECT sex, icu_admission_source,
       100.0 * AVG(CASE WHEN lowest_pao2_fio2_ratio < 250 AND mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS pct_qualifying,
       COUNT(DISTINCT patient_id) AS n_patients
FROM patients
WHERE icu_day <= 5
GROUP BY sex, icu_admission_source"""),
            Wrong("GROUP BY misses a select item", """WITH per_patient AS (
  SELECT patient_id, sex, icu_admission_source,
         MAX(CASE WHEN lowest_pao2_fio2_ratio < 250 AND mechanical_ventilation = 1 AND icu_day <= 5 THEN 1 ELSE 0 END) AS qualifies
  FROM patients
  GROUP BY ALL)
SELECT sex, icu_admission_source, 100.0 * AVG(qualifies) AS pct_qualifying, COUNT(*) AS n_patients
FROM per_patient
GROUP BY sex""", runs=False),
            Wrong("only the first grouping (breakdown missing)", """WITH per_patient AS (
  SELECT patient_id, sex,
         MAX(CASE WHEN lowest_pao2_fio2_ratio < 250 AND mechanical_ventilation = 1 AND icu_day <= 5 THEN 1 ELSE 0 END) AS qualifies
  FROM patients
  GROUP BY ALL)
SELECT sex, 100.0 * AVG(qualifies) AS pct_qualifying, COUNT(*) AS n_patients
FROM per_patient
GROUP BY sex"""),
        ],
    ),
    Case(
        "c14_pct_high_charlson_and_mean_age_by_dx",
        "By primary diagnosis category, what percent of patients have a Charlson comorbidity index of 3 or more, and "
        "what is their mean age?",
        """WITH per_patient AS (
  SELECT DISTINCT patient_id, primary_diagnosis_category, charlson_comorbidity_index, age_years FROM patients)
SELECT primary_diagnosis_category,
       100.0 * AVG(CASE WHEN charlson_comorbidity_index >= 3 THEN 1 ELSE 0 END) AS pct_high_charlson,
       AVG(age_years) AS mean_age
FROM per_patient
GROUP BY primary_diagnosis_category""",
        _e14,
        [
            Wrong("percent and mean over daily rows", """SELECT primary_diagnosis_category,
       100.0 * AVG(CASE WHEN charlson_comorbidity_index >= 3 THEN 1 ELSE 0 END) AS pct_high_charlson,
       AVG(age_years) AS mean_age
FROM patients
GROUP BY primary_diagnosis_category""", repaired=True),
            Wrong("wrong direction (> 3)", """WITH per_patient AS (
  SELECT DISTINCT patient_id, primary_diagnosis_category, charlson_comorbidity_index, age_years FROM patients)
SELECT primary_diagnosis_category,
       100.0 * AVG(CASE WHEN charlson_comorbidity_index > 3 THEN 1 ELSE 0 END) AS pct_high_charlson,
       AVG(age_years) AS mean_age
FROM per_patient
GROUP BY primary_diagnosis_category"""),
            Wrong("AVG(DISTINCT age) over daily rows", """SELECT primary_diagnosis_category,
       100.0 * COUNT(DISTINCT CASE WHEN charlson_comorbidity_index >= 3 THEN patient_id END) / COUNT(DISTINCT patient_id) AS pct_high_charlson,
       AVG(DISTINCT age_years) AS mean_age
FROM patients
GROUP BY primary_diagnosis_category"""),
        ],
    ),
    Case(
        "c15_mean_min_spo2_long_stay_by_source",
        "Among patients with an ICU stay longer than 3 days, what is the mean of each patient's lowest SpO2 over the "
        "stay and the mortality rate by ICU admission source?",
        """WITH per_patient AS (
  SELECT patient_id, icu_admission_source, in_hospital_death, MIN(lowest_spo2_pct) AS min_spo2
  FROM patients
  WHERE icu_length_of_stay_days > 3
  GROUP BY ALL)
SELECT icu_admission_source, AVG(min_spo2) AS mean_min_spo2, 100.0 * AVG(in_hospital_death) AS mortality_pct
FROM per_patient
GROUP BY icu_admission_source""",
        _e15,
        [
            Wrong("average of daily values over daily rows", """SELECT icu_admission_source, AVG(lowest_spo2_pct) AS mean_min_spo2,
       100.0 * AVG(in_hospital_death) AS mortality_pct
FROM patients
WHERE icu_length_of_stay_days > 3
GROUP BY icu_admission_source"""),
            Wrong("nested aggregates", """SELECT icu_admission_source, AVG(MIN(lowest_spo2_pct)) AS mean_min_spo2,
       100.0 * AVG(in_hospital_death) AS mortality_pct
FROM patients
WHERE icu_length_of_stay_days > 3
GROUP BY icu_admission_source""", runs=False),
            Wrong("stay filter dropped", """WITH per_patient AS (
  SELECT patient_id, icu_admission_source, in_hospital_death, MIN(lowest_spo2_pct) AS min_spo2
  FROM patients
  GROUP BY ALL)
SELECT icu_admission_source, AVG(min_spo2) AS mean_min_spo2, 100.0 * AVG(in_hospital_death) AS mortality_pct
FROM per_patient
GROUP BY icu_admission_source"""),
        ],
    ),
]

assert len(CASES) >= 12


# ------------------------------------------------------------------------------------------------------ helpers
def _rows(result: dict) -> list[tuple]:
    cols = result["columns"]
    return [tuple(row[c] for c in cols) for row in result["rows"]]


def _same(a, b) -> bool:
    if isinstance(a, str) or isinstance(b, str):
        return a == b
    if a is None or b is None or (isinstance(a, float) and math.isnan(a)) or (isinstance(b, float) and math.isnan(b)):
        return (a is None or (isinstance(a, float) and math.isnan(a))) and (
            b is None or (isinstance(b, float) and math.isnan(b)))
    return math.isclose(float(a), float(b), rel_tol=1e-6, abs_tol=1e-6)


def _matches(rows: list[tuple], expected: pd.DataFrame, ordered: bool) -> bool:
    exp_rows = [tuple(v for v in r) for r in expected.itertuples(index=False, name=None)]
    if len(rows) != len(exp_rows) or (rows and len(rows[0]) != len(exp_rows[0])):
        return False
    if not ordered:
        key = lambda r: tuple(str(v) for v in r[:1]) if isinstance(r[0], str) else (str(r[0]),)  # noqa: E731
        if isinstance(rows[0][0], str) and isinstance(rows[0][1] if len(rows[0]) > 1 else 0, str):
            key = lambda r: (str(r[0]), str(r[1]))  # noqa: E731
        rows, exp_rows = sorted(rows, key=key), sorted(exp_rows, key=key)
    return all(_same(x, y) for r, e in zip(rows, exp_rows) for x, y in zip(r, e))


@pytest.fixture(scope="module")
def frame() -> pd.DataFrame:
    return read_data()


# --------------------------------------------------------------------------------------------------------- tests
@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_correct_query_runs_and_matches_pandas(case: Case, frame):
    result = run_sql(case.sql)
    assert result["status"] == "success", result
    expected = case.expected(frame)
    assert len(expected) > 0, "golden cohort is empty; pick a different cut-off"
    ordered = "ORDER BY" in case.sql.upper()
    assert _matches(_rows(result), expected, ordered), (_rows(result), expected.values.tolist())


@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_wrong_variants_run_or_fail_as_declared_and_differ(case: Case, frame):
    expected = case.expected(frame)
    ordered = "ORDER BY" in case.sql.upper()
    for wrong in case.wrong:
        result = run_sql(wrong.sql)
        if not wrong.runs:
            assert result["status"] != "success", f"{case.id}/{wrong.label} should be rejected"
            continue
        assert result["status"] == "success", (case.id, wrong.label, result)
        if wrong.repaired:
            assert result.get("sql"), f"{case.id}/{wrong.label} should have been repaired by the validator"
            continue
        assert not _matches(_rows(result), expected, ordered), f"{case.id}/{wrong.label} unexpectedly matches the truth"


def guard_report() -> dict[str, list[str]]:
    """Which wrong variants the grain guard misses (false negatives) and which correct ones it flags."""
    misses, false_positives = [], []
    for case in CASES:
        if analytical_problem(case.question, case.sql):
            false_positives.append(f"{case.id}: {analytical_problem(case.question, case.sql)}")
        for wrong in case.wrong:
            if analytical_problem(case.question, wrong.sql) is None:
                misses.append(f"{case.id} | {wrong.label}")
    return {"false_negatives": misses, "false_positives": false_positives}


def test_guard_report(capsys):
    report = guard_report()
    total = sum(len(c.wrong) for c in CASES)
    with capsys.disabled():
        print(f"\nGUARD REPORT: {len(report['false_negatives'])} of {total} wrong variants not flagged; "
              f"{len(report['false_positives'])} of {len(CASES)} correct queries flagged")
        for line in report["false_negatives"]:
            print("  MISS", line)
        for line in report["false_positives"]:
            print("  FALSE POSITIVE", line)


if __name__ == "__main__":
    out = guard_report()
    for key, lines in out.items():
        print(key)
        for line in lines:
            print("  ", line)

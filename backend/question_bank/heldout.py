"""Held-out questions for the live end-to-end evaluation (written AFTER the dev questions were tuned on, in other words).

Every entry has plain-pandas truth that does NOT use query_spec. Conventions (same as the rest of the bank):
  * the data has one row per patient per ICU day; "per patient" means reduced to one row first;
  * patient-level columns (age, sex, outcome, scores, stay lengths ...) are read once per patient;
  * "between ICU day A and day B" = the value on day B minus the value on day A (a fall is A - B), a patient with
    no row for either day does not meet it, and only patients whose stay reaches day B are eligible;
  * "consecutive" = consecutive icu_day integers;
  * "ever" / "at least once" = any recorded day; a missing value never meets a cut-off.

Categories: a simple/medium, b change between two days, c consecutive days, d number of criteria met,
e share among a subset, f near-miss wording that must NOT trigger a special shape.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd

DATA = Path(__file__).resolve().parents[2] / "data" / "icu_synthetic_patient_days.csv"


@dataclass
class Held:
    """One held-out question: id, category (a to f), wording, plain-pandas `truth`, group columns, whether order matters, and a note for near-miss cases."""
    id: str
    category: str  # a b c d e f
    question: str
    truth: Callable[[pd.DataFrame], pd.DataFrame]
    group_cols: tuple[str, ...] = ()
    ordered: bool = False
    note: str = ""


# ----------------------------------------------------------------------------------------------- helpers
def pat(df: pd.DataFrame) -> pd.DataFrame:
    """One row per patient, indexed by patient id (patient-level columns never change across a patient's days)."""
    return df.drop_duplicates("patient_id").set_index("patient_id")


def stay_days(df: pd.DataFrame) -> pd.Series:
    """Per patient: the number of ICU days (the highest day index)."""
    return df.groupby("patient_id").icu_day.max()


def value_on(df: pd.DataFrame, col: str, day: int) -> pd.Series:
    """Per patient: a column's value on one given ICU day (patients without that day are absent)."""
    return df[df.icu_day == day].set_index("patient_id")[col]


def ever(df: pd.DataFrame, mask: pd.Series) -> pd.Series:
    """Per patient: True when the mask holds on at least one day (missing counts as False)."""
    return (mask & mask.notna()).groupby(df["patient_id"]).any()


def pct(x: pd.Series) -> float:
    """The mean of a flag as a percentage (0 to 100)."""
    return float(100.0 * x.astype(float).mean())


def runs_by_patient(df: pd.DataFrame, mask: pd.Series) -> dict[int | str, list[tuple[int, int]]]:
    """For every patient the (start_day, length) of each maximal run of consecutive icu_day rows where mask holds."""
    out: dict = {}
    frame = df.assign(_m=(mask & mask.notna())).sort_values(["patient_id", "icu_day"])
    for pid, g in frame.groupby("patient_id"):
        runs, start, length, prev = [], None, 0, None
        for day, m in zip(g.icu_day, g._m):
            if m and prev is not None and day == prev + 1 and length > 0:
                length += 1
            elif m:
                if length > 0:
                    runs.append((start, length))
                start, length = day, 1
            else:
                if length > 0:
                    runs.append((start, length))
                start, length = None, 0
            prev = day
        if length > 0:
            runs.append((start, length))
        out[pid] = runs
    return out


def change_table(df: pd.DataFrame, conds: list[tuple[str, int, int, str, float]], min_stay: int) -> pd.DataFrame:
    """Eligible patients (stay >= min_stay) with a boolean `met` = ALL change conditions hold. A condition is
    (column, day_a, day_b, 'fall'|'rise', size)."""
    p = pat(df)
    eligible = stay_days(df)
    eligible = eligible[eligible >= min_stay].index
    met = pd.Series(True, index=eligible)
    for col, a, b, direction, size in conds:
        x, y = value_on(df, col, a), value_on(df, col, b)
        delta = (x - y) if direction == "fall" else (y - x)
        ok = (delta.reindex(eligible) >= size) & delta.reindex(eligible).notna()
        met = met & ok
    out = p.loc[eligible].copy()
    out["met"] = met
    out["ever_vent"] = ever(df, df.mechanical_ventilation == 1).reindex(eligible)
    out["ever_pressor"] = ever(df, df.vasopressor_use == 1).reindex(eligible)
    return out


def labelled(met: pd.Series, yes: str, no: str) -> pd.Series:
    """Map a boolean per-patient series to two group labels."""
    return met.map({True: yes, False: no})


def consecutive_cohort(df: pd.DataFrame, mask: pd.Series, min_run: int) -> dict:
    """patient -> start day of the first run of >= min_run consecutive days where mask holds (only qualifying)."""
    result = {}
    for pid, runs in runs_by_patient(df, mask).items():
        good = [r for r in runs if r[1] >= min_run]
        if good:
            result[pid] = min(r[0] for r in good)
    return result


def recovery_day(df: pd.DataFrame, pid, first_day: int, calm_mask: pd.Series, min_run: int):
    """The first day after `first_day` that starts a run of at least `min_run` calm days for the patient, or None when there is none."""
    g = df[df.patient_id == pid]
    runs = runs_by_patient(g, calm_mask.loc[g.index])[pid]
    starts = [s for s, n in runs if n >= min_run and s > first_day]
    return min(starts) if starts else None


# ----------------------------------------------------------------------------------------------- a: simple / medium
def t_a1(df):
    """Gold answer, in plain pandas, for held-out question a1.

    Asks: What is the average body mass index of patients in each ICU admission source?
    """
    p = pat(df)
    return p.groupby("icu_admission_source").bmi.mean().reset_index()


def t_a2(df):
    """Gold answer, in plain pandas, for held-out question a2.

    Asks: Which three primary diagnosis categories have the highest average Charlson comorbidity index?
    """
    p = pat(df)
    r = p.groupby("primary_diagnosis_category").charlson_comorbidity_index.mean().sort_values(ascending=False).head(3)
    return r.reset_index()


def t_a3(df):
    """Gold answer, in plain pandas, for held-out question a3.

    Asks: What percentage of patients were on a vasopressor on at least one ICU day?
    """
    flag = ever(df, df.vasopressor_use == 1)
    return pd.DataFrame({"pct_on_vasopressor": [pct(flag)]})


def t_a4(df):
    """Gold answer, in plain pandas, for held-out question a4.

    Asks: For each sex, what is the in-hospital mortality rate and the average hospital length of stay?
    """
    p = pat(df)
    return p.groupby("sex").agg(mortality=("in_hospital_death", lambda s: 100 * s.mean()),
                                avg_hospital_los=("hospital_length_of_stay_days", "mean")).reset_index()


def t_a5(df):
    """Gold answer, in plain pandas, for held-out question a5.

    Asks: How does the average lowest mean arterial pressure change from one ICU day to the next?
    """
    return df.groupby("icu_day").lowest_map_mmhg.mean().reset_index()


def t_a6(df):
    """Gold answer, in plain pandas, for held-out question a6.

    Asks: What is the median age of patients for each race?
    """
    p = pat(df)
    return p.groupby("race").age_years.median().reset_index()


# ----------------------------------------------------------------------------------------------- b: change between days
def t_b1(df):
    """Gold answer, in plain pandas, for held-out question b1.

    Asks: Among patients with an ICU stay of at least 3 days, find those whose highest heart rate dropped by 12 bpm or more between ICU day 1 and day 3. Compare them with the other patients on in-hospital mortality, average age and average hospital length of stay.
    """
    t = change_table(df, [("highest_heart_rate_bpm", 1, 3, "fall", 12)], 3)
    t["g"] = labelled(t.met, "Met", "Did not meet")
    return t.groupby("g").agg(mortality=("in_hospital_death", lambda s: 100 * s.mean()),
                              avg_age=("age_years", "mean"),
                              avg_hospital_los=("hospital_length_of_stay_days", "mean")).reset_index()


def t_b2(df):
    """Gold answer, in plain pandas, for held-out question b2.

    Asks: Among patients who stayed in the ICU for at least three days, identify those whose lowest oxygen saturation fell by at least 2 percentage points between ICU day 1 and day 3, and compare them with patients who did not, for each sex. Report the in-hospital mortality rate and the average admission SOFA score.
    """
    t = change_table(df, [("lowest_spo2_pct", 1, 3, "fall", 2)], 3)
    t["g"] = labelled(t.met, "Met", "Did not meet")
    return t.groupby(["g", "sex"]).agg(mortality=("in_hospital_death", lambda s: 100 * s.mean()),
                                       avg_sofa=("admission_sofa_score", "mean")).reset_index()


def t_b3(df):
    """Gold answer, in plain pandas, for held-out question b3.

    Asks: For patients who stayed at least three days in the ICU, which ones had their lowest Glasgow Coma Scale score improve by 2 points or more from ICU day 1 to day 3? Compare these patients against the rest, split by sex, on the in-hospital mortality rate and the percentage who were on mechanical ventilation at any point.
    """
    t = change_table(df, [("lowest_gcs", 1, 3, "rise", 2)], 3)
    t["g"] = labelled(t.met, "Met", "Did not meet")
    return t.groupby(["g", "sex"]).agg(mortality=("in_hospital_death", lambda s: 100 * s.mean()),
                                       pct_vent=("ever_vent", lambda s: 100 * s.mean())).reset_index()


def t_b4(df):
    """Gold answer, in plain pandas, for held-out question b4.

    Asks: Among patients who stayed in the ICU at least 3 days, identify those whose total urine output increased by at least 500 mL between ICU day 1 and day 3 and compare them with those who did not, by BMI group (under 25, 25 to 29.9, 30 or higher). Report the in-hospital mortality rate and the average ICU length of stay.
    """
    t = change_table(df, [("total_urine_output_ml", 1, 3, "rise", 500)], 3)
    t["g"] = labelled(t.met, "Met", "Did not meet")
    t["band"] = pd.cut(t.bmi, [-np.inf, 25, 30, np.inf], right=False, labels=["under 25", "25-29.9", "30 or higher"])
    return (t.groupby(["g", "band"], observed=True)
            .agg(mortality=("in_hospital_death", lambda s: 100 * s.mean()),
                 avg_icu_los=("icu_length_of_stay_days", "mean")).reset_index())


def t_b5(df):
    """Gold answer, in plain pandas, for held-out question b5.

    Asks: Among patients who stayed at least two days in the ICU, find those whose lowest platelet count fell by at least 15 K/uL and whose highest BUN rose by at least 4 mg/dL between ICU day 1 and day 2. Compare them with patients who did not meet both criteria on the in-hospital mortality rate, the average admission SOFA score and the percentage who received vasopressors on at least one day.
    """
    t = change_table(df, [("lowest_platelets_k_per_ul", 1, 2, "fall", 15), ("highest_bun_mg_dl", 1, 2, "rise", 4)], 2)
    t["g"] = labelled(t.met, "Met both", "Did not meet both")
    return t.groupby("g").agg(mortality=("in_hospital_death", lambda s: 100 * s.mean()),
                              avg_sofa=("admission_sofa_score", "mean"),
                              pct_pressor=("ever_pressor", lambda s: 100 * s.mean())).reset_index()


# ----------------------------------------------------------------------------------------------- c: consecutive days
def t_c1(df):
    """Gold answer, in plain pandas, for held-out question c1.

    Asks: Identify patients who had at least two consecutive ICU days with a lowest Glasgow Coma Scale score below 12. Group them by sex, keep only sexes with at least 3 such patients, and report the number of patients, the in-hospital mortality rate and the average ICU length of stay.
    """
    p = pat(df)
    q = consecutive_cohort(df, df.lowest_gcs < 12, 2)
    s = p.loc[list(q)]
    g = s.groupby("sex").agg(n=("age_years", "size"), mortality=("in_hospital_death", lambda x: 100 * x.mean()),
                             avg_icu_los=("icu_length_of_stay_days", "mean"))
    return g[g.n >= 3].reset_index()[["sex", "n", "mortality", "avg_icu_los"]]


def t_c2(df):
    """Gold answer, in plain pandas, for held-out question c2.

    Asks: Find the patients who were on mechanical ventilation with a lowest oxygen saturation under 94% for at least two consecutive ICU days. For each primary diagnosis category give the number of such patients and their in-hospital mortality rate, ordered by the number of patients from most to fewest.
    """
    p = pat(df)
    q = consecutive_cohort(df, (df.lowest_spo2_pct < 94) & (df.mechanical_ventilation == 1), 2)
    s = p.loc[list(q)]
    g = s.groupby("primary_diagnosis_category").agg(n=("age_years", "size"),
                                                    mortality=("in_hospital_death", lambda x: 100 * x.mean()))
    return g.sort_values("n", ascending=False).reset_index()


def t_c3(df):
    """Gold answer, in plain pandas, for held-out question c3.

    Asks: Identify patients with at least two consecutive ICU days of lowest Glasgow Coma Scale below 12. For those patients, work out whether they later recovered, meaning a lowest GCS of at least 13 on two consecutive ICU days after the first such low day. By primary diagnosis category (only categories with at least 3 such patients), report the number of patients, the recovery rate and the in-hospital mortality rate among those who did not recover, ranked by recovery rate from highest to lowest.
    """
    p = pat(df)
    q = consecutive_cohort(df, df.lowest_gcs < 12, 2)
    calm = df.lowest_gcs >= 13
    rows = []
    for pid, first in q.items():
        rec = recovery_day(df, pid, first, calm, 2)
        rows.append({"pid": pid, "dx": p.loc[pid, "primary_diagnosis_category"], "rec": rec is not None,
                     "death": p.loc[pid, "in_hospital_death"]})
    t = pd.DataFrame(rows)
    g = t.groupby("dx").agg(n=("pid", "size"), recovery_rate=("rec", lambda s: 100 * s.mean()))
    nonrec = t[~t.rec].groupby("dx").death.apply(lambda s: 100 * s.mean())
    g["mortality_non_recovered"] = nonrec
    g = g[g.n >= 3].sort_values("recovery_rate", ascending=False, kind="stable")
    return g.reset_index()


# ----------------------------------------------------------------------------------------------- d: criteria counts
def criteria_table(df, base_mask_patients, crit, window, outcome_cols):
    """Gold table for 'group patients by the number of criteria met': one row per count of criteria met with the outcome columns, plus the percentage of patients who had each criterion's column measured at all."""
    p = pat(df)
    ids = p[base_mask_patients(p)].index
    w = df[df.icu_day <= window]
    flags = {}
    cover = {}
    for col, op, v in crit:
        m = (w[col] > v) if op == ">" else (w[col] < v)
        flags[col] = (m & m.notna()).groupby(w.patient_id).any().reindex(ids).fillna(False)
        cover[col] = w[col].notna().groupby(w.patient_id).any().reindex(ids).fillna(False).mean() * 100
    n = pd.DataFrame(flags).sum(axis=1)
    t = p.loc[ids].copy()
    t["n_crit"] = n
    t["ever_vent"] = ever(df, df.mechanical_ventilation == 1).reindex(ids)
    t["ever_pressor"] = ever(df, df.vasopressor_use == 1).reindex(ids)
    g = t.groupby("n_crit").agg(**outcome_cols).reset_index()
    cov = pd.DataFrame([cover] * len(g))
    return pd.concat([g, cov], axis=1)


def t_d1(df):
    """Gold answer, in plain pandas, for held-out question d1.

    Asks: Among patients with an admission SOFA score of at least 4, check which of these abnormalities each patient had during the first two ICU days: - White blood cell count above 12 K/uL - Glucose above 180 mg/dL - Sodium below 135 mmol/L - Potassium above 5.0 mmol/L - Temperature above 38.0 C Group the patients by how many different abnormalities they had. For each group report the number of patients, the in-hospital mortality rate, the average hospital length of stay and the percentage who were ever on mechanical ventilation. Also report, for each laboratory or vital sign, the share of patients that had at least one measurement in those two days.
    """
    return criteria_table(
        df, lambda p: p.admission_sofa_score >= 4,
        [("highest_wbc_k_per_ul", ">", 12), ("highest_glucose_mg_dl", ">", 180), ("lowest_sodium_mmol_l", "<", 135),
         ("highest_potassium_mmol_l", ">", 5.0), ("highest_temp_c", ">", 38.0)], 2,
        {"patients": ("age_years", "size"), "mortality": ("in_hospital_death", lambda s: 100 * s.mean()),
         "avg_hospital_los": ("hospital_length_of_stay_days", "mean"),
         "pct_vent": ("ever_vent", lambda s: 100 * s.mean())})


def t_d2(df):
    """Gold answer, in plain pandas, for held-out question d2.

    Asks: Looking only at patients aged 65 or older, count how many of these four findings each patient had in their first three ICU days: hemoglobin below 8 g/dL, platelets below 150 K/uL, bicarbonate below 22 mmol/L, and BUN above 30 mg/dL. Missing measurements are not findings. Group by that count and report patient count, in-hospital mortality rate, average Charlson comorbidity index and the percentage who received vasopressors at any point, plus the measurement coverage of each of the four tests.
    """
    return criteria_table(
        df, lambda p: p.age_years >= 65,
        [("lowest_hemoglobin_g_dl", "<", 8), ("lowest_platelets_k_per_ul", "<", 150), ("lowest_bicarbonate_mmol_l", "<", 22),
         ("highest_bun_mg_dl", ">", 30)], 3,
        {"patients": ("age_years", "size"), "mortality": ("in_hospital_death", lambda s: 100 * s.mean()),
         "avg_charlson": ("charlson_comorbidity_index", "mean"), "pct_pressor": ("ever_pressor", lambda s: 100 * s.mean())})


def t_d3(df):
    """Gold answer, in plain pandas, for held-out question d3.

    Asks: For every patient, determine which of these occurred in the first two ICU days: - Lactate above 2 mmol/L - Creatinine above 1.5 mg/dL - Total bilirubin above 1.2 mg/dL - Lowest mean arterial pressure below 65 mmHg Group patients by the number of these they met (0 to 4) and report the patient count, in-hospital mortality rate and average admission SOFA score for each group, along with how many patients had each measurement recorded (as a percentage).
    """
    return criteria_table(
        df, lambda p: p.age_years >= 0,
        [("highest_lactate_mmol_l", ">", 2), ("highest_creatinine_mg_dl", ">", 1.5), ("highest_total_bilirubin_mg_dl", ">", 1.2),
         ("lowest_map_mmhg", "<", 65)], 2,
        {"patients": ("age_years", "size"), "mortality": ("in_hospital_death", lambda s: 100 * s.mean()),
         "avg_sofa": ("admission_sofa_score", "mean")})


# ----------------------------------------------------------------------------------------------- e: share among a subset
def share(series: pd.Series, name: str) -> pd.DataFrame:
    """Percentage share of each value of a series, as a two-column frame (value, percentage named `name`)."""
    c = series.value_counts()
    return (100.0 * c / c.sum()).rename(name).reset_index()


def t_e1(df):
    """Gold answer, in plain pandas, for held-out question e1.

    Asks: Among patients who received vasopressors on at least one ICU day, what percentage of the in-hospital deaths came from each ICU admission source?
    """
    p = pat(df)
    ids = ever(df, df.vasopressor_use == 1)
    ids = ids[ids].index
    s = p.loc[ids]
    return share(s[s.in_hospital_death == 1].icu_admission_source, "share_of_deaths")


def t_e2(df):
    """Gold answer, in plain pandas, for held-out question e2.

    Asks: Among patients aged 65 or older who were on mechanical ventilation at least once, what share of them belongs to each primary diagnosis category?
    """
    p = pat(df)
    ids = ever(df, df.mechanical_ventilation == 1)
    ids = ids[ids].index
    s = p.loc[ids]
    return share(s[s.age_years >= 65].primary_diagnosis_category, "share_of_ventilated")


def t_e3(df):
    """Gold answer, in plain pandas, for held-out question e3.

    Asks: Of the sepsis patients who survived, what percentage were discharged to each location?
    """
    p = pat(df)
    s = p[(p.primary_diagnosis_category == "Sepsis") & (p.in_hospital_death == 0)]
    return share(s.icu_discharge_location, "share_of_survivors")


# ----------------------------------------------------------------------------------------------- f: near misses
def t_f1(df):
    """Gold answer, in plain pandas, for held-out question f1.

    Asks: What was the average highest lactate on ICU day 3 for patients who survived?
    """
    surv = pat(df)
    ids = surv[surv.in_hospital_death == 0].index
    x = value_on(df, "highest_lactate_mmol_l", 3).reindex(ids).dropna()
    return pd.DataFrame({"avg_lactate_day3_survivors": [float(x.mean())]})


def t_f2(df):
    """Gold answer, in plain pandas, for held-out question f2.

    Asks: What is the average age of patients who did not survive?
    """
    p = pat(df)
    return pd.DataFrame({"avg_age_non_survivors": [float(p[p.in_hospital_death == 1].age_years.mean())]})


def t_f3(df):
    """Gold answer, in plain pandas, for held-out question f3.

    Asks: How many patients were on mechanical ventilation for more than two ICU days?
    """
    days = (df.mechanical_ventilation == 1).groupby(df.patient_id).sum()
    return pd.DataFrame({"patients": [int((days > 2).sum())]})


def t_f4(df):
    """Gold answer, in plain pandas, for held-out question f4.

    Asks: Among patients older than 65, what is the rate of mechanical ventilation for each sex?
    """
    p = pat(df)
    flag = ever(df, df.mechanical_ventilation == 1)
    s = p[p.age_years > 65]
    return (100 * flag.reindex(s.index).astype(float).groupby(s.sex).mean()).rename("pct_ventilated").reset_index()


ENTRIES: list[Held] = [
    Held("a1", "a", "What is the average body mass index of patients in each ICU admission source?", t_a1, ("icu_admission_source",)),
    Held("a2", "a", "Which three primary diagnosis categories have the highest average Charlson comorbidity index?", t_a2,
         ("primary_diagnosis_category",), True),
    Held("a3", "a", "What percentage of patients were on a vasopressor on at least one ICU day?", t_a3),
    Held("a4", "a", "For each sex, what is the in-hospital mortality rate and the average hospital length of stay?", t_a4, ("sex",)),
    Held("a5", "a", "How does the average lowest mean arterial pressure change from one ICU day to the next?", t_a5, ("icu_day",), True,
         "day grain (a trend by ICU day)"),
    Held("a6", "a", "What is the median age of patients for each race?", t_a6, ("race",)),
    Held("b1", "b",
         "Among patients with an ICU stay of at least 3 days, find those whose highest heart rate dropped by 12 bpm or more "
         "between ICU day 1 and day 3. Compare them with the other patients on in-hospital mortality, average age and average "
         "hospital length of stay.", t_b1, ("g",)),
    Held("b2", "b",
         "Among patients who stayed in the ICU for at least three days, identify those whose lowest oxygen saturation fell by "
         "at least 2 percentage points between ICU day 1 and day 3, and compare them with patients who did not, for each sex. "
         "Report the in-hospital mortality rate and the average admission SOFA score.", t_b2, ("g", "sex")),
    Held("b3", "b",
         "For patients who stayed at least three days in the ICU, which ones had their lowest Glasgow Coma Scale score improve by "
         "2 points or more from ICU day 1 to day 3? Compare these patients against the rest, split by sex, on the in-hospital "
         "mortality rate and the percentage who were on mechanical ventilation at any point.", t_b3, ("g", "sex")),
    Held("b4", "b",
         "Among patients who stayed in the ICU at least 3 days, identify those whose total urine output increased by at least "
         "500 mL between ICU day 1 and day 3 and compare them with those who did not, by BMI group (under 25, 25 to 29.9, "
         "30 or higher). Report the in-hospital mortality rate and the average ICU length of stay.", t_b4, ("g", "band")),
    Held("b5", "b",
         "Among patients who stayed at least two days in the ICU, find those whose lowest platelet count fell by at least 15 "
         "K/uL and whose highest BUN rose by at least 4 mg/dL between ICU day 1 and day 2. Compare them with patients who did "
         "not meet both criteria on the in-hospital mortality rate, the average admission SOFA score and the percentage who "
         "received vasopressors on at least one day.", t_b5, ("g",)),
    Held("c1", "c",
         "Identify patients who had at least two consecutive ICU days with a lowest Glasgow Coma Scale score below 12. Group them "
         "by sex, keep only sexes with at least 3 such patients, and report the number of patients, the in-hospital mortality "
         "rate and the average ICU length of stay.", t_c1, ("sex",)),
    Held("c2", "c",
         "Find the patients who were on mechanical ventilation with a lowest oxygen saturation under 94% for at least two "
         "consecutive ICU days. For each primary diagnosis category give the number of such patients and their in-hospital "
         "mortality rate, ordered by the number of patients from most to fewest.", t_c2, ("primary_diagnosis_category",), True),
    Held("c3", "c",
         "Identify patients with at least two consecutive ICU days of lowest Glasgow Coma Scale below 12. For those patients, "
         "work out whether they later recovered, meaning a lowest GCS of at least 13 on two consecutive ICU days after the first "
         "such low day. By primary diagnosis category (only categories with at least 3 such patients), report the number of "
         "patients, the recovery rate and the in-hospital mortality rate among those who did not recover, ranked by recovery "
         "rate from highest to lowest.", t_c3, ("dx",), True),
    Held("d1", "d",
         "Among patients with an admission SOFA score of at least 4, check which of these abnormalities each patient had during "
         "the first two ICU days:\n- White blood cell count above 12 K/uL\n- Glucose above 180 mg/dL\n- Sodium below 135 mmol/L\n"
         "- Potassium above 5.0 mmol/L\n- Temperature above 38.0 C\nGroup the patients by how many different abnormalities they "
         "had. For each group report the number of patients, the in-hospital mortality rate, the average hospital length of stay "
         "and the percentage who were ever on mechanical ventilation. Also report, for each laboratory or vital sign, the share of "
         "patients that had at least one measurement in those two days.", t_d1, ("n_crit",)),
    Held("d2", "d",
         "Looking only at patients aged 65 or older, count how many of these four findings each patient had in their first three "
         "ICU days: hemoglobin below 8 g/dL, platelets below 150 K/uL, bicarbonate below 22 mmol/L, and BUN above 30 mg/dL. "
         "Missing measurements are not findings. Group by that count and report patient count, in-hospital mortality rate, "
         "average Charlson comorbidity index and the percentage who received vasopressors at any point, plus the measurement "
         "coverage of each of the four tests.", t_d2, ("n_crit",)),
    Held("d3", "d",
         "For every patient, determine which of these occurred in the first two ICU days:\n- Lactate above 2 mmol/L\n- Creatinine "
         "above 1.5 mg/dL\n- Total bilirubin above 1.2 mg/dL\n- Lowest mean arterial pressure below 65 mmHg\nGroup patients by the "
         "number of these they met (0 to 4) and report the patient count, in-hospital mortality rate and average admission SOFA "
         "score for each group, along with how many patients had each measurement recorded (as a percentage).", t_d3, ("n_crit",)),
    Held("e1", "e",
         "Among patients who received vasopressors on at least one ICU day, what percentage of the in-hospital deaths came from "
         "each ICU admission source?", t_e1, ("icu_admission_source",)),
    Held("e2", "e",
         "Among patients aged 65 or older who were on mechanical ventilation at least once, what share of them belongs to each "
         "primary diagnosis category?", t_e2, ("primary_diagnosis_category",)),
    Held("e3", "e",
         "Of the sepsis patients who survived, what percentage were discharged to each location?", t_e3, ("icu_discharge_location",)),
    Held("f1", "f", "What was the average highest lactate on ICU day 3 for patients who survived?", t_f1, (),
         note="near miss: a specific day, not a change or a window"),
    Held("f2", "f", "What is the average age of patients who did not survive?", t_f2, (),
         note="near miss: 'did not' without a comparison"),
    Held("f3", "f", "How many patients were on mechanical ventilation for more than two ICU days?", t_f3, (),
         note="near miss: 'more than two' and 'days' without consecutive"),
    Held("f4", "f", "Among patients older than 65, what is the rate of mechanical ventilation for each sex?", t_f4, ("sex",),
         note="near miss: an age limit and a flag rate, no share of a subset"),
]


def write_truths(path: Path | str) -> dict:
    """Compute every held-out truth on the synthetic data and write them as JSON (category, question, group columns, order flag, columns, rows) to `path`; returns the same dict."""
    df = pd.read_csv(DATA)
    out = {}
    for e in ENTRIES:
        t = e.truth(df)
        out[e.id] = {"category": e.category, "question": e.question, "group_cols": list(e.group_cols), "ordered": e.ordered,
                     "note": e.note, "columns": [str(c) for c in t.columns],
                     "rows": json.loads(t.to_json(orient="records"))}
    Path(path).write_text(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":  # python backend/question_bank/heldout.py <out.json>
    import sys

    result = write_truths(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).with_name("heldout_truth.json"))
    for key, value in result.items():
        print(key, value["category"], len(value["rows"]), "rows")

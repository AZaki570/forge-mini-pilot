"""Question bank for the structured-form route.

Each entry is a question, a split ('dev' = looked at while tuning, 'heldout' = written in a different style and never
tuned on), a kind, and (for 'fits' and 'day_grain') a plain-pandas TRUTH function that does not use query_spec.

kinds
  fits         the current form (query_spec.Spec) can say it
  day_grain    needs measures over ICU days (daily means, patient-days, trends by icu_day)
  must_not_fit ratio of counts, correlation, listing, follow-up needing history, free text: the form must refuse
  ambiguous    several reasonable readings; any answer is a guess

A truth function returns a DataFrame: group columns first, then the measures in the order asked, then (for grouped
fits questions) an optional trailing per-group patient count named patient_count. `group_cols` names the group columns.
`hand_spec` is a query_spec.Spec written as a plain dict (JSON), used only by the offline test.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import pandas as pd

Truth = Callable[[pd.DataFrame], pd.DataFrame]


@dataclass
class Entry:
    """One bank question: id, wording, split (dev/heldout), kind (see the module docstring), the plain-pandas `truth`, an optional `hand_spec` for the offline test, the group columns, and whether row order matters (`ordered`)."""
    id: str
    question: str
    split: str  # 'dev' | 'heldout'
    kind: str  # 'fits' | 'day_grain' | 'must_not_fit' | 'ambiguous'
    truth: Truth | None = None
    hand_spec: dict | None = None
    group_cols: tuple[str, ...] = ()
    ordered: bool = False  # the question asks for a sort or a top-N: row order matters
    note: str = ""


# ------------------------------------------------------------------------------------------------ pandas helpers
def patients(df: pd.DataFrame) -> pd.DataFrame:
    """One row per patient (patient-level columns never change within a patient)."""
    return df.drop_duplicates("patient_id").set_index("patient_id")


def any_day(df: pd.DataFrame, mask: pd.Series) -> pd.Series:
    """Per patient: True when the mask holds on at least one day (missing values count as False)."""
    return (mask & mask.notna()).groupby(df["patient_id"]).any()


def window(df: pd.DataFrame, days: int) -> pd.Series:
    """Mask of the rows within the first `days` ICU days."""
    return df["icu_day"] <= days


def first_last_change(df: pd.DataFrame, column: str) -> pd.Series:
    """Per patient: last recorded value minus first recorded value of a column (missing values skipped)."""
    rec = df.dropna(subset=[column]).sort_values(["patient_id", "icu_day"])
    g = rec.groupby("patient_id")[column]
    return g.last() - g.first()


def peak(df: pd.DataFrame, column: str, days: int | None = None, low: bool = False) -> pd.Series:
    """Per patient: the maximum (or the minimum with low=True) of a column, optionally only over the first `days` ICU days."""
    d = df if days is None else df[df["icu_day"] <= days]
    g = d.groupby("patient_id")[column]
    return (g.min() if low else g.max())


def table(pp: pd.DataFrame, groups: list[str], measures: dict[str, tuple[str, str]], min_n: int | None = None,
          count: bool = True) -> pd.DataFrame:
    """Summarise a per-patient frame. measures: name -> (column, 'mean'|'median'|'count')."""
    def one(part) -> dict:
        out = {}
        for name, (col, fn) in measures.items():
            out[name] = float(len(part)) if fn == "count" else getattr(part[col], fn)()
        return out

    if not groups:
        return pd.DataFrame([one(pp)])
    rows = []
    for key, part in pp.groupby(groups, sort=True):
        key = key if isinstance(key, tuple) else (key,)
        rows.append({**dict(zip(groups, key)), **one(part), **({"patient_count": float(len(part))} if count else {})})
    out = pd.DataFrame(rows)
    return out[out["patient_count"] >= min_n].reset_index(drop=True) if min_n and count else out


def pct(flag: pd.Series) -> pd.Series:
    """A 0/1 (or boolean) flag scaled to 0 or 100, so its mean is a percentage."""
    return flag.astype(float) * 100.0


def C(column: str, op: str, value) -> dict:
    """A hand-spec cohort/measure condition as a dict: column, operator, value as text."""
    return {"column": column, "op": op, "value": str(value)}


def M(kind: str, column: str | None = None, conditions: list | None = None, first_days: int | None = None,
      label: str = "") -> dict:
    """A hand-spec measure as a dict: kind, column, conditions, first_days and label."""
    return {"kind": kind, "column": column, "conditions": conditions or [], "first_days": first_days, "label": label}


DEATH = [C("in_hospital_death", "=", 1)]
DX = "primary_diagnosis_category"
SRC = "icu_admission_source"


# ------------------------------------------------------------------------------------------------ fits: truths
def t_mean_age(df):
    """Gold answer, in plain pandas, for bank question f01_mean_age.

    Asks: What is the average age of the patients?
    """
    return pd.DataFrame({"mean_age": [patients(df).age_years.mean()]})


def t_median_los(df):
    """Gold answer, in plain pandas, for bank question f02_median_los.

    Asks: median ICU length of stay?
    """
    return pd.DataFrame({"median_icu_los": [patients(df).icu_length_of_stay_days.median()]})


def t_female_count(df):
    """Gold answer, in plain pandas, for bank question f03_female_count.

    Asks: How many female patients are in the dataset?
    """
    return pd.DataFrame({"n": [float((patients(df).sex == "Female").sum())]})


def t_death_pct(df):
    """Gold answer, in plain pandas, for bank question f04_death_pct.

    Asks: What percent of patients died during their hospital stay?
    """
    return pd.DataFrame({"death_pct": [100.0 * patients(df).in_hospital_death.mean()]})


def t_hosp_los_by_dx(df):
    """Gold answer, in plain pandas, for bank question f05_hosp_los_by_dx.

    Asks: Show the mean hospital length of stay for each primary diagnosis category.
    """
    return table(patients(df), [DX], {"mean_hosp_los": ("hospital_length_of_stay_days", "mean")})


def t_bmi_by_sex_race(df):
    """Gold answer, in plain pandas, for bank question f06_bmi_sex_race.

    Asks: avg BMI by sex and race
    """
    return table(patients(df), ["sex", "race"], {"mean_bmi": ("bmi", "mean")})


def t_old_mortality(df):
    """Gold answer, in plain pandas, for bank question f07_mortality_70plus.

    Asks: Among patients aged 70 or older, what is the in-hospital mortality rate?
    """
    p = patients(df)
    return pd.DataFrame({"mortality": [100.0 * p[p.age_years >= 70].in_hospital_death.mean()]})


def t_mortality_by_source_min15(df):
    """Gold answer, in plain pandas, for bank question f08_mortality_source_min15.

    Asks: Mortality rate by ICU admission source; leave out any source with fewer than 15 patients.
    """
    p = patients(df).assign(m=lambda x: pct(x.in_hospital_death == 1))
    return table(p, [SRC], {"mortality": ("m", "mean")}, min_n=15)


def t_vent_vaso_same_day_by_sex(df):
    """Gold answer, in plain pandas, for bank question f09_vent_vaso_same_day_sex.

    Asks: Percentage of patients who were on mechanical ventilation and a vasopressor on the same day, split by sex.
    """
    p = patients(df)
    p["f"] = pct(any_day(df, (df.mechanical_ventilation == 1) & (df.vasopressor_use == 1)).reindex(p.index))
    return table(p, ["sex"], {"pct_both": ("f", "mean")})


def t_lactate_vaso_first2(df):
    """Gold answer, in plain pandas, for bank question f10_lactate_vaso_first2.

    Asks: Among patients who had lactate above 2.5 and vasopressor use on the same day within the first 2 ICU days, how many patients are there and what is their mean admission SOFA score?
    """
    p = patients(df)
    q = any_day(df, (df.highest_lactate_mmol_l > 2.5) & (df.vasopressor_use == 1) & window(df, 2)).reindex(p.index)
    p = p[q]
    return pd.DataFrame({"n": [float(len(p))], "mean_sofa": [p.admission_sofa_score.mean()]})


def t_pf_under_150(df):
    """Gold answer, in plain pandas, for bank question f11_pf_under_150.

    Asks: what share of pts had a P/F ratio below 150 at any point?
    """
    p = patients(df)
    return pd.DataFrame({"pct": [pct(any_day(df, df.lowest_pao2_fio2_ratio < 150).reindex(p.index)).mean()]})


def t_peak_creat_by_dx(df):
    """Gold answer, in plain pandas, for bank question f12_peak_creat_dx.

    Asks: Average of each patient's peak creatinine, by diagnosis category.
    """
    p = patients(df)
    p["v"] = peak(df, "highest_creatinine_mg_dl")
    return table(p, [DX], {"mean_peak_creatinine": ("v", "mean")})


def t_lowest_map_sofa8(df):
    """Gold answer, in plain pandas, for bank question f13_lowest_map_sofa8.

    Asks: For patients with an admission SOFA of 8 or more, what is the mean of their lowest MAP?
    """
    p = patients(df)
    p["v"] = peak(df, "lowest_map_mmhg", low=True)
    return pd.DataFrame({"m": [p[p.admission_sofa_score >= 8].v.mean()]})


def t_creat_change_by_sex(df):
    """Gold answer, in plain pandas, for bank question f14_creat_change_sex.

    Asks: Average change in highest creatinine between each patient's first and last ICU day, grouped by sex.
    """
    p = patients(df)
    p["v"] = first_last_change(df, "highest_creatinine_mg_dl")
    return table(p, ["sex"], {"mean_change": ("v", "mean")})


def t_lactate_change_vent(df):
    """Gold answer, in plain pandas, for bank question f15_lactate_change_vent.

    Asks: Among patients who were ventilated at some point, how much does lactate change on average from the first to the last recorded value?
    """
    p = patients(df)
    p["v"] = first_last_change(df, "highest_lactate_mmol_l")
    p = p[any_day(df, df.mechanical_ventilation == 1).reindex(p.index)]
    return pd.DataFrame({"mean_change": [p.v.mean()]})


def t_charlson_by_dx_min10(df):
    """Gold answer, in plain pandas, for bank question f16_charlson_dx_min10.

    Asks: Mean Charlson comorbidity index per primary diagnosis, only for diagnoses with at least 10 patients.
    """
    return table(patients(df), [DX], {"mean_charlson": ("charlson_comorbidity_index", "mean")}, min_n=10)


def t_top3_sofa_dx(df):
    """Gold answer, in plain pandas, for bank question f17_top3_sofa_dx.

    Asks: Top 3 diagnosis categories by average admission SOFA score.
    """
    out = table(patients(df), [DX], {"mean_sofa": ("admission_sofa_score", "mean")})
    return out.sort_values("mean_sofa", ascending=False, kind="stable").head(3).reset_index(drop=True)


def t_race_death_rank(df):
    """Gold answer, in plain pandas, for bank question f18_race_death_rank.

    Asks: Which 3 races have the highest in-hospital death rate? Rank them, highest first.
    """
    p = patients(df).assign(m=lambda x: pct(x.in_hospital_death == 1))
    out = table(p, ["race"], {"mortality": ("m", "mean")})
    return out.sort_values("mortality", ascending=False, kind="stable").head(3).reset_index(drop=True)


def t_age_gi(df):
    """Gold answer, in plain pandas, for bank question f19_age_gi.

    Asks: Mean age of patients whose primary diagnosis is GI/Hepatic.
    """
    p = patients(df)
    return pd.DataFrame({"mean_age": [p[p[DX] == "GI/Hepatic"].age_years.mean()]})


def t_hospice(df):
    """Gold answer, in plain pandas, for bank question f20_hospice.

    Asks: How many patients were discharged to Hospice?
    """
    return pd.DataFrame({"n": [float((patients(df).icu_discharge_location == "Hospice").sum())]})


def t_mv_day1_by_dx(df):
    """Gold answer, in plain pandas, for bank question f21_mv_day1_dx.

    Asks: pct of pts on MV during ICU day 1, by dx
    """
    p = patients(df)
    p["f"] = pct(any_day(df, (df.mechanical_ventilation == 1) & window(df, 1)).reindex(p.index))
    return table(p, [DX], {"pct_mv_day1": ("f", "mean")})


def t_los_survivors_by_dx(df):
    """Gold answer, in plain pandas, for bank question f22_los_survivors_dx.

    Asks: Average ICU length of stay for survivors, by primary diagnosis.
    """
    p = patients(df)
    return table(p[p.in_hospital_death == 0], [DX], {"mean_icu_los": ("icu_length_of_stay_days", "mean")})


def t_age_and_death_by_sex(df):
    """Gold answer, in plain pandas, for bank question f23_age_death_sex.

    Asks: For each sex, give me the average age and the percentage who died.
    """
    p = patients(df).assign(d=lambda x: pct(x.in_hospital_death == 1))
    return table(p, ["sex"], {"mean_age": ("age_years", "mean"), "pct_died": ("d", "mean")})


def t_charlson3_vent_by_sex(df):
    """Gold answer, in plain pandas, for bank question f24_charlson3_vent_sex.

    Asks: Among patients with a Charlson index of 3 or higher who received mechanical ventilation at any time, report the median ICU length of stay and the mean hospital length of stay by sex, excluding groups with fewer than 5 patients.
    """
    p = patients(df)
    p = p[(p.charlson_comorbidity_index >= 3) & any_day(df, df.mechanical_ventilation == 1).reindex(p.index)]
    return table(p, ["sex"], {"median_icu_los": ("icu_length_of_stay_days", "median"),
                              "mean_hosp_los": ("hospital_length_of_stay_days", "mean")}, min_n=5)


def t_hr_temp_first3_by_sex(df):
    """Gold answer, in plain pandas, for bank question f25_hr_temp_first3_sex.

    Asks: Among patients whose heart rate topped 100 bpm while their temperature was above 38 C on the same day in the first three days, what is the mean SOFA score per sex?
    """
    p = patients(df)
    q = any_day(df, (df.highest_heart_rate_bpm > 100) & (df.highest_temp_c > 38) & window(df, 3)).reindex(p.index)
    return table(p[q], ["sex"], {"mean_sofa": ("admission_sofa_score", "mean")})


def t_peak_lactate_first2_by_dx(df):
    """Gold answer, in plain pandas, for bank question f26_peak_lactate_first2_dx.

    Asks: mean peak lactate (each patient's highest) over the first 2 days, by dx
    """
    p = patients(df)
    p["v"] = peak(df, "highest_lactate_mmol_l", days=2)
    return table(p, [DX], {"mean_peak_lactate": ("v", "mean")})


def t_obese_death(df):
    """Gold answer, in plain pandas, for bank question f27_obese_death.

    Asks: What percentage of obese patients (BMI 30 or more) died in hospital?
    """
    p = patients(df)
    return pd.DataFrame({"pct_died": [100.0 * p[p.bmi >= 30].in_hospital_death.mean()]})


def t_vaso_ever_mortality(df):
    """Gold answer, in plain pandas, for bank question f28_vaso_ever_mortality.

    Asks: Mortality among patients who ever needed vasopressors.
    """
    p = patients(df)
    p = p[any_day(df, df.vasopressor_use == 1).reindex(p.index)]
    return pd.DataFrame({"mortality": [100.0 * p.in_hospital_death.mean()]})


def t_counts_sex_source_over50(df):
    """Gold answer, in plain pandas, for bank question f29_counts_sex_source.

    Asks: Patient counts by sex and admission source, for those over 50.
    """
    p = patients(df)
    p = p[p.age_years > 50]
    out = table(p, ["sex", SRC], {"n": ("age_years", "count")}, count=False)
    return out


def t_median_bmi_by_race(df):
    """Gold answer, in plain pandas, for bank question f30_median_bmi_race.

    Asks: f30_median_bmi_race
    """
    return table(patients(df), ["race"], {"median_bmi": ("bmi", "median")})


def t_lowest_gcs_died(df):
    """Gold answer, in plain pandas, for bank question f31_lowest_gcs_died.

    Asks: Among patients who died, what's the average of the lowest GCS score each patient had?
    """
    p = patients(df)
    p["v"] = peak(df, "lowest_gcs", low=True)
    return pd.DataFrame({"m": [p[p.in_hospital_death == 1].v.mean()]})


def t_low_urine_by_source(df):
    """Gold answer, in plain pandas, for bank question f32_low_urine_source.

    Asks: Share of patients with urine output under 1000 mL on at least one day, per admission source.
    """
    p = patients(df)
    p["f"] = pct(any_day(df, df.total_urine_output_ml < 1000).reindex(p.index))
    return table(p, [SRC], {"pct_low_urine": ("f", "mean")})


def t_lactate_gt3_first2(df):
    """Gold answer, in plain pandas, for bank question f33_lactate_gt3_first2.

    Asks: What percent of patients had lactate over 3 within the first 2 ICU days?
    """
    p = patients(df)
    return pd.DataFrame({"pct": [pct(any_day(df, (df.highest_lactate_mmol_l > 3) & window(df, 2)).reindex(p.index)).mean()]})


def t_los_by_dx_ascending(df):
    """Gold answer, in plain pandas, for bank question f34_los_dx_ascending.

    Asks: Order diagnosis categories from lowest to highest mean ICU length of stay.
    """
    out = table(patients(df), [DX], {"mean_icu_los": ("icu_length_of_stay_days", "mean")})
    return out.sort_values("mean_icu_los", kind="stable").reset_index(drop=True)


# ------------------------------------------------------------------------------------------------ day grain: truths
def d_lactate_by_day(df):
    """Gold answer, in plain pandas, for bank question d01_lactate_by_day.

    Asks: What is the average lactate on each ICU day?
    """
    return df.groupby("icu_day", as_index=False).agg(mean_lactate=("highest_lactate_mmol_l", "mean"))


def d_vent_share_of_days(df):
    """Gold answer, in plain pandas, for bank question d02_vent_share_days.

    Asks: What percentage of patient-days involved mechanical ventilation?
    """
    return pd.DataFrame({"pct_days": [100.0 * (df.mechanical_ventilation == 1).mean()]})


def d_vaso_days(df):
    """Gold answer, in plain pandas, for bank question d03_vaso_days.

    Asks: How many ICU days with vasopressor use were there in total?
    """
    return pd.DataFrame({"vaso_days": [float((df.vasopressor_use == 1).sum())]})


def d_creat_by_dx_over_days(df):
    """Gold answer, in plain pandas, for bank question d04_creat_dx_daily.

    Asks: Average daily creatinine per diagnosis, across all ICU days
    """
    return df.groupby(DX, as_index=False).agg(mean_creatinine=("highest_creatinine_mg_dl", "mean"))


def d_vent_by_day(df):
    """Gold answer, in plain pandas, for bank question d05_vent_by_day.

    Asks: Percent of patients on a ventilator at each day number of the stay
    """
    return df.groupby("icu_day", as_index=False).agg(pct_vent=("mechanical_ventilation", lambda s: 100.0 * s.mean()))


def d_median_urine_by_sex(df):
    """Gold answer, in plain pandas, for bank question d06_urine_median_sex.

    Asks: median daily urine output, split by sex, using every day of data
    """
    return df.groupby("sex", as_index=False).agg(median_urine=("total_urine_output_ml", "median"))


def d_hr_first5(df):
    """Gold answer, in plain pandas, for bank question d07_hr_first5.

    Asks: How does the mean heart rate move over the first 5 ICU days?
    """
    d = df[df.icu_day <= 5]
    return d.groupby("icu_day", as_index=False).agg(mean_hr=("highest_heart_rate_bpm", "mean"))


def d_sepsis_male_days(df):
    """Gold answer, in plain pandas, for bank question d08_sepsis_male_days.

    Asks: How many patient-days did male sepsis patients account for?
    """
    d = df[(df.sex == "Male") & (df[DX] == "Sepsis")]
    return pd.DataFrame({"days": [float(len(d))]})


# ------------------------------------------------------------------------------------------------ the bank
def _fits(id_, split, q, truth, spec, groups=(), ordered=False):
    return Entry(id_, q, split, "fits", truth, spec, tuple(groups), ordered)


def _spec(measures, cohort=None, group_by=None, cohort_first_days=None, min_patients=None, order=None, limit=None):
    return {"fits": True, "cohort": cohort or [], "cohort_first_days": cohort_first_days, "group_by": group_by or [],
            "measures": measures, "min_patients": min_patients, "order": order, "limit": limit, "title": ""}


BANK: list[Entry] = [
    _fits("f01_mean_age", "dev", "What is the average age of the patients?", t_mean_age,
          _spec([M("mean_patient", "age_years", label="mean_age")])),
    _fits("f02_median_los", "heldout", "median ICU length of stay?", t_median_los,
          _spec([M("median_patient", "icu_length_of_stay_days", label="median_icu_los")])),
    _fits("f03_female_count", "dev", "How many female patients are in the dataset?", t_female_count,
          _spec([M("count_patients", label="n")], cohort=[C("sex", "=", "Female")])),
    _fits("f04_death_pct", "heldout", "What percent of patients died during their hospital stay?", t_death_pct,
          _spec([M("percent_patients", conditions=DEATH, label="death_pct")])),
    _fits("f05_hosp_los_by_dx", "dev", "Show the mean hospital length of stay for each primary diagnosis category.",
          t_hosp_los_by_dx, _spec([M("mean_patient", "hospital_length_of_stay_days", label="mean_hosp_los")], group_by=[DX]), [DX]),
    _fits("f06_bmi_sex_race", "heldout", "avg BMI by sex and race", t_bmi_by_sex_race,
          _spec([M("mean_patient", "bmi", label="mean_bmi")], group_by=["sex", "race"]), ["sex", "race"]),
    _fits("f07_mortality_70plus", "dev", "Among patients aged 70 or older, what is the in-hospital mortality rate?",
          t_old_mortality, _spec([M("percent_patients", conditions=DEATH, label="mortality")], cohort=[C("age_years", ">=", 70)])),
    _fits("f08_mortality_source_min15", "heldout",
          "Mortality rate by ICU admission source; leave out any source with fewer than 15 patients.",
          t_mortality_by_source_min15,
          _spec([M("percent_patients", conditions=DEATH, label="mortality")], group_by=[SRC], min_patients=15), [SRC]),
    _fits("f09_vent_vaso_same_day_sex", "dev",
          "Percentage of patients who were on mechanical ventilation and a vasopressor on the same day, split by sex.",
          t_vent_vaso_same_day_by_sex,
          _spec([M("percent_patients", conditions=[C("mechanical_ventilation", "=", 1), C("vasopressor_use", "=", 1)], label="pct_both")],
                group_by=["sex"]), ["sex"]),
    _fits("f10_lactate_vaso_first2", "heldout",
          "Among patients who had lactate above 2.5 and vasopressor use on the same day within the first 2 ICU days, "
          "how many patients are there and what is their mean admission SOFA score?", t_lactate_vaso_first2,
          _spec([M("count_patients", label="n"), M("mean_patient", "admission_sofa_score", label="mean_sofa")],
                cohort=[C("highest_lactate_mmol_l", ">", 2.5), C("vasopressor_use", "=", 1)], cohort_first_days=2)),
    _fits("f11_pf_under_150", "heldout", "what share of pts had a P/F ratio below 150 at any point?", t_pf_under_150,
          _spec([M("percent_patients", conditions=[C("lowest_pao2_fio2_ratio", "<", 150)], label="pct")])),
    _fits("f12_peak_creat_dx", "dev", "Average of each patient's peak creatinine, by diagnosis category.",
          t_peak_creat_by_dx, _spec([M("mean_of_patient_max", "highest_creatinine_mg_dl", label="mean_peak_creatinine")], group_by=[DX]), [DX]),
    _fits("f13_lowest_map_sofa8", "heldout",
          "For patients with an admission SOFA of 8 or more, what is the mean of their lowest MAP?", t_lowest_map_sofa8,
          _spec([M("mean_of_patient_min", "lowest_map_mmhg", label="m")], cohort=[C("admission_sofa_score", ">=", 8)])),
    _fits("f14_creat_change_sex", "dev",
          "Average change in highest creatinine between each patient's first and last ICU day, grouped by sex.",
          t_creat_change_by_sex, _spec([M("mean_change", "highest_creatinine_mg_dl", label="mean_change")], group_by=["sex"]), ["sex"]),
    _fits("f15_lactate_change_vent", "heldout",
          "Among patients who were ventilated at some point, how much does lactate change on average from the first to "
          "the last recorded value?", t_lactate_change_vent,
          _spec([M("mean_change", "highest_lactate_mmol_l", label="mean_change")], cohort=[C("mechanical_ventilation", "=", 1)])),
    _fits("f16_charlson_dx_min10", "dev",
          "Mean Charlson comorbidity index per primary diagnosis, only for diagnoses with at least 10 patients.",
          t_charlson_by_dx_min10, _spec([M("mean_patient", "charlson_comorbidity_index", label="mean_charlson")], group_by=[DX], min_patients=10), [DX]),
    _fits("f17_top3_sofa_dx", "heldout", "Top 3 diagnosis categories by average admission SOFA score.", t_top3_sofa_dx,
          _spec([M("mean_patient", "admission_sofa_score", label="mean_sofa")], group_by=[DX], order="desc", limit=3), [DX], True),
    _fits("f18_race_death_rank", "dev", "Which 3 races have the highest in-hospital death rate? Rank them, highest first.", t_race_death_rank,
          _spec([M("percent_patients", conditions=DEATH, label="mortality")], group_by=["race"], order="desc", limit=3), ["race"], True),
    _fits("f19_age_gi", "heldout", "Mean age of patients whose primary diagnosis is GI/Hepatic.", t_age_gi,
          _spec([M("mean_patient", "age_years", label="mean_age")], cohort=[C(DX, "=", "GI/Hepatic")])),
    _fits("f20_hospice", "dev", "How many patients were discharged to Hospice?", t_hospice,
          _spec([M("count_patients", label="n")], cohort=[C("icu_discharge_location", "=", "Hospice")])),
    _fits("f21_mv_day1_dx", "heldout", "pct of pts on MV during ICU day 1, by dx", t_mv_day1_by_dx,
          _spec([M("percent_patients", conditions=[C("mechanical_ventilation", "=", 1)], first_days=1, label="pct_mv_day1")], group_by=[DX]), [DX]),
    _fits("f22_los_survivors_dx", "dev", "Average ICU length of stay for survivors, by primary diagnosis.", t_los_survivors_by_dx,
          _spec([M("mean_patient", "icu_length_of_stay_days", label="mean_icu_los")], cohort=[C("in_hospital_death", "=", 0)], group_by=[DX]), [DX]),
    _fits("f23_age_death_sex", "heldout", "For each sex, give me the average age and the percentage who died.", t_age_and_death_by_sex,
          _spec([M("mean_patient", "age_years", label="mean_age"), M("percent_patients", conditions=DEATH, label="pct_died")], group_by=["sex"]), ["sex"]),
    _fits("f24_charlson3_vent_sex", "dev",
          "Among patients with a Charlson index of 3 or higher who received mechanical ventilation at any time, report the "
          "median ICU length of stay and the mean hospital length of stay by sex, excluding groups with fewer than 5 patients.",
          t_charlson3_vent_by_sex,
          _spec([M("median_patient", "icu_length_of_stay_days", label="median_icu_los"), M("mean_patient", "hospital_length_of_stay_days", label="mean_hosp_los")],
                cohort=[C("charlson_comorbidity_index", ">=", 3), C("mechanical_ventilation", "=", 1)], group_by=["sex"], min_patients=5), ["sex"]),
    _fits("f25_hr_temp_first3_sex", "heldout",
          "Among patients whose heart rate topped 100 bpm while their temperature was above 38 C on the same day in the "
          "first three days, what is the mean SOFA score per sex?", t_hr_temp_first3_by_sex,
          _spec([M("mean_patient", "admission_sofa_score", label="mean_sofa")],
                cohort=[C("highest_heart_rate_bpm", ">", 100), C("highest_temp_c", ">", 38)], cohort_first_days=3, group_by=["sex"]), ["sex"]),
    _fits("f26_peak_lactate_first2_dx", "heldout", "mean peak lactate (each patient's highest) over the first 2 days, by dx",
          t_peak_lactate_first2_by_dx,
          _spec([M("mean_of_patient_max", "highest_lactate_mmol_l", first_days=2, label="mean_peak_lactate")], group_by=[DX]), [DX]),
    _fits("f27_obese_death", "dev", "What percentage of obese patients (BMI 30 or more) died in hospital?", t_obese_death,
          _spec([M("percent_patients", conditions=DEATH, label="pct_died")], cohort=[C("bmi", ">=", 30)])),
    _fits("f28_vaso_ever_mortality", "heldout", "Mortality among patients who ever needed vasopressors.", t_vaso_ever_mortality,
          _spec([M("percent_patients", conditions=DEATH, label="mortality")], cohort=[C("vasopressor_use", "=", 1)])),
    _fits("f29_counts_sex_source", "dev", "Patient counts by sex and admission source, for those over 50.", t_counts_sex_source_over50,
          _spec([M("count_patients", label="n")], cohort=[C("age_years", ">", 50)], group_by=["sex", SRC]), ["sex", SRC]),
    _fits("f30_median_bmi_race", "heldout", "median BMI per race", t_median_bmi_by_race,
          _spec([M("median_patient", "bmi", label="median_bmi")], group_by=["race"]), ["race"]),
    _fits("f31_lowest_gcs_died", "dev", "Among patients who died, what's the average of the lowest GCS score each patient had?",
          t_lowest_gcs_died, _spec([M("mean_of_patient_min", "lowest_gcs", label="m")], cohort=DEATH)),
    _fits("f32_low_urine_source", "heldout",
          "Share of patients with urine output under 1000 mL on at least one day, per admission source.", t_low_urine_by_source,
          _spec([M("percent_patients", conditions=[C("total_urine_output_ml", "<", 1000)], label="pct_low_urine")], group_by=[SRC]), [SRC]),
    _fits("f33_lactate_gt3_first2", "dev", "What percent of patients had lactate over 3 within the first 2 ICU days?", t_lactate_gt3_first2,
          _spec([M("percent_patients", conditions=[C("highest_lactate_mmol_l", ">", 3)], first_days=2, label="pct")])),
    _fits("f34_los_dx_ascending", "heldout", "Order diagnosis categories from lowest to highest mean ICU length of stay.",
          t_los_by_dx_ascending,
          _spec([M("mean_patient", "icu_length_of_stay_days", label="mean_icu_los")], group_by=[DX], order="asc"), [DX], True),
    # ---- day grain (the lead is adding these measures; no hand specs)
    Entry("d01_lactate_by_day", "What is the average lactate on each ICU day?", "dev", "day_grain", d_lactate_by_day, group_cols=("icu_day",)),
    Entry("d02_vent_share_days", "What percentage of patient-days involved mechanical ventilation?", "heldout", "day_grain", d_vent_share_of_days),
    Entry("d03_vaso_days", "How many ICU days with vasopressor use were there in total?", "dev", "day_grain", d_vaso_days),
    Entry("d04_creat_dx_daily", "Average daily creatinine per diagnosis, across all ICU days", "heldout", "day_grain", d_creat_by_dx_over_days, group_cols=(DX,)),
    Entry("d05_vent_by_day", "Percent of patients on a ventilator at each day number of the stay", "dev", "day_grain", d_vent_by_day, group_cols=("icu_day",)),
    Entry("d06_urine_median_sex", "median daily urine output, split by sex, using every day of data", "heldout", "day_grain", d_median_urine_by_sex, group_cols=("sex",)),
    Entry("d07_hr_first5", "How does the mean heart rate move over the first 5 ICU days?", "heldout", "day_grain", d_hr_first5, group_cols=("icu_day",)),
    Entry("d08_sepsis_male_days", "How many patient-days did male sepsis patients account for?", "dev", "day_grain", d_sepsis_male_days),
    # ---- the form must refuse these
    Entry("n01_men_per_woman", "For every woman in the data, how many men are there?", "heldout", "must_not_fit"),
    Entry("n02_sofa_los_relationship", "Does a higher admission SOFA go with a longer ICU stay? Give me the relationship.", "heldout", "must_not_fit"),
    Entry("n03_list_died", "List the patients who died with their ages.", "dev", "must_not_fit"),
    Entry("n04_follow_up", "Now split that by sex", "heldout", "must_not_fit"),
    Entry("n05_free_text", "Write a short narrative of the sickest patient's stay.", "dev", "must_not_fit"),
    Entry("n06_ratio_days", "ratio of ventilated days to vasopressor days", "dev", "must_not_fit"),
    Entry("n07_death_rate_ratio", "How many times higher is the death rate in ventilated patients than in the rest?", "heldout", "must_not_fit"),
    Entry("n08_which_patient", "Which patient had the highest peak lactate?", "heldout", "must_not_fit"),
    Entry("n09_predict", "Predict the chance of death for an 80 year old with sepsis.", "dev", "must_not_fit"),
    Entry("n10_correlation", "Is age correlated with creatinine?", "dev", "must_not_fit"),
    # ---- ambiguous
    Entry("a01_how_sick", "How sick are the patients?", "dev", "ambiguous"),
    Entry("a02_worst_dx", "Which diagnosis is the worst?", "heldout", "ambiguous"),
    Entry("a03_how_long", "How long do patients stay?", "heldout", "ambiguous"),
    Entry("a04_outcomes", "Compare outcomes by group.", "dev", "ambiguous"),
]

# ---- plan shapes added later: a change between two days with a comparison and bands, and a share of a subset
Q_DETERIORATION = (
    "Among patients who stayed in the ICU for at least three days, identify those whose lowest mean arterial pressure "
    "decreased by at least 10 mmHg and whose highest creatinine increased by at least 0.3 mg/dL between ICU day 1 and "
    "day 3. Compare these patients against patients who did not meet both deterioration criteria. For each group, "
    "calculate the in-hospital mortality rate, average admission SOFA score, average ICU length of stay, and percentage "
    "of patients who required mechanical ventilation at any point during their stay. Further stratify the results by "
    "age groups: under 40, 40\u201364, and 65 or older.")
Q_VENT_SURVIVOR_SHARE = (
    "Among patients who received mechanical ventilation at least once during their ICU stay, calculate the percentage of "
    "surviving patients discharged to each discharge location.")


def t_deterioration(df):
    """Gold answer, in plain pandas, for bank question f40_deterioration_compare_bands.

    Asks: Among patients who stayed in the ICU for at least three days, identify those whose lowest mean arterial pressure decreased by at least 10 mmHg and whose highest creatinine increased by at least 0.3 mg/dL between ICU day 1 and day 3. Compare these patients against patients who did not meet both deterioration criteria. For each group, calculate the in-hospital mortality rate, average admission SOFA score, average ICU length of stay, and percentage of patients who required mechanical ventilation at any point during their stay. Further stratify the results by age groups: under 40, 40–64, and 65 or older.
    """
    one = patients(df)
    one = one[one.icu_length_of_stay_days >= 3]
    day = lambda n, col: df[df["icu_day"] == n].groupby("patient_id")[col].max().reindex(one.index)  # noqa: E731
    map_fell = (day(1, "lowest_map_mmhg") - day(3, "lowest_map_mmhg")) >= 10
    creat_rose = (day(3, "highest_creatinine_mg_dl") - day(1, "highest_creatinine_mg_dl")) >= 0.3
    met = (map_fell & creat_rose).fillna(False)
    ever_vent = any_day(df, df["mechanical_ventilation"] == 1).reindex(one.index)
    frame = pd.DataFrame({
        "grp": met.map({True: "Met both", False: "Did not meet both"}),
        "band": pd.cut(one.age_years, [-float("inf"), 40, 65, float("inf")], right=False,
                       labels=["under 40", "40\u201364", "65 or older"]).astype(str),
        "mortality": pct(one.in_hospital_death == 1), "sofa": one.admission_sofa_score,
        "los": one.icu_length_of_stay_days, "vent": pct(ever_vent)})
    rows = []
    for (grp, band), part in frame.groupby(["grp", "band"], sort=True):
        rows.append({"comparison_group": grp, "age_group": band, "mortality_rate": part.mortality.mean(), "avg_sofa": part.sofa.mean(),
                     "avg_los": part.los.mean(), "pct_ventilated": part.vent.mean(), "patient_count": float(len(part))})
    return pd.DataFrame(rows)


def t_vent_survivor_share(df):
    """Gold answer, in plain pandas, for bank question f41_ventilated_survivor_share.

    Asks: Among patients who received mechanical ventilation at least once during their ICU stay, calculate the percentage of surviving patients discharged to each discharge location.
    """
    one = patients(df)
    ever_vent = any_day(df, df["mechanical_ventilation"] == 1).reindex(one.index)
    members = one[ever_vent & (one.in_hospital_death == 0)]
    counts = members.groupby("icu_discharge_location").size().sort_index()
    return pd.DataFrame({"icu_discharge_location": counts.index, "share_pct": 100.0 * counts.to_numpy() / counts.sum(),
                         "patient_count": counts.to_numpy().astype(float)})


_deterioration_spec = _spec(
    [M("percent_patients", conditions=DEATH, label="mortality_rate"), M("mean_patient", "admission_sofa_score", label="avg_sofa"),
     M("mean_patient", "icu_length_of_stay_days", label="avg_los"),
     M("percent_patients", conditions=[C("mechanical_ventilation", "=", 1)], label="pct_ventilated")],
    cohort=[C("icu_length_of_stay_days", ">=", 3)])
_deterioration_spec.update({
    "changes": [{"column": "lowest_map_mmhg", "from_day": 1, "to_day": 3, "direction": "fall", "at_least": 10},
                {"column": "highest_creatinine_mg_dl", "from_day": 1, "to_day": 3, "direction": "rise", "at_least": 0.3}],
    "compare_to_rest": True, "met_label": "Met both", "rest_label": "Did not meet both",
    "group_by_bands": {"column": "age_years", "edges": [40, 65], "labels": ["under 40", "40\u201364", "65 or older"]}})
BANK.extend([
    _fits("f40_deterioration_compare_bands", "heldout", Q_DETERIORATION, t_deterioration, _deterioration_spec,
          groups=("comparison_group", "age_group")),
    _fits("f41_ventilated_survivor_share", "dev", Q_VENT_SURVIVOR_SHARE, t_vent_survivor_share,
          _spec([M("share_of_subset", conditions=[C("in_hospital_death", "=", 0)], label="share_pct")],
                cohort=[C("mechanical_ventilation", "=", 1)], group_by=["icu_discharge_location"]),
          groups=("icu_discharge_location",)),
])

# ---- a run of consecutive ICU days and a recovery after it
Q_INSTABILITY_RECOVERY = (
    "Identify patients who experienced at least two consecutive ICU days during which their lowest mean arterial "
    "pressure was below 65 mmHg and they received vasopressors on both days.\n\n"
    "For each qualifying patient, determine the first day of instability, the longest consecutive period of "
    "instability, and whether they subsequently recovered, defined as maintaining a lowest mean arterial pressure of at "
    "least 65 mmHg without vasopressors for two consecutive ICU days. Group patients by primary diagnosis category and "
    "calculate the number of qualifying patients, recovery rate, average time from initial instability to the start of "
    "recovery among recovered patients, mortality rate among recovered patients, and mortality rate among non-recovered "
    "patients. Only include diagnosis categories with at least three qualifying patients and rank them by recovery rate "
    "in descending order.")
Q_INSTABILITY_RATE = (
    "Identify patients who experienced at least two consecutive ICU days during which their lowest mean arterial "
    "pressure was below 65 mmHg and they received vasopressors on both days. Group patients by primary diagnosis "
    "category and calculate the number of qualifying patients, the recovery rate, where recovered means maintaining a "
    "lowest mean arterial pressure of at least 65 mmHg without vasopressors for two consecutive ICU days after the "
    "instability, and the in-hospital mortality rate. Only include diagnosis categories with at least three qualifying "
    "patients and rank them by recovery rate in descending order.")


def _instability(df):
    """One row per qualifying patient: diagnosis, death, recovered, days from the first unstable day to recovery.
    A pair of neighbouring days in a set is a run of two (this question only has runs of two)."""
    one = patients(df)
    unstable = (df["lowest_map_mmhg"] < 65) & (df["vasopressor_use"] == 1)
    stable = (df["lowest_map_mmhg"] >= 65) & (df["vasopressor_use"] == 0)
    bad = {pid: set(g["icu_day"]) for pid, g in df[unstable].groupby("patient_id")}
    good = {pid: set(g["icu_day"]) for pid, g in df[stable].groupby("patient_id")}
    rows = []
    for pid, days in bad.items():
        starts = sorted(d for d in days if d + 1 in days)
        if not starts:
            continue
        calm = good.get(pid, set())
        later = sorted(d for d in calm if d > starts[0] and d + 1 in calm)
        rows.append({"dx": one.loc[pid, DX], "died": float(one.loc[pid, "in_hospital_death"] == 1), "recovered": float(bool(later)),
                     "time": float(later[0] - starts[0]) if later else float("nan")})
    return pd.DataFrame(rows)


def t_instability_recovery(df):
    rows = []
    for dx, part in _instability(df).groupby("dx", sort=False):
        if len(part) < 3:
            continue
        got, lost = part[part.recovered == 1], part[part.recovered == 0]
        rows.append({DX: dx, "qualifying_patients": float(len(part)), "recovery_rate": 100.0 * part.recovered.mean(),
                     "avg_days_to_recovery": got.time.mean() if len(got) else float("nan"),
                     "mortality_recovered": 100.0 * got.died.mean() if len(got) else float("nan"),
                     "mortality_not_recovered": 100.0 * lost.died.mean() if len(lost) else float("nan")})
    return pd.DataFrame(rows).sort_values("recovery_rate", ascending=False, kind="stable").reset_index(drop=True)


def t_instability_rate(df):
    """Gold answer, in plain pandas, for bank question f42_instability_recovery_rate.

    Asks: Identify patients who experienced at least two consecutive ICU days during which their lowest mean arterial pressure was below 65 mmHg and they received vasopressors on both days. Group patients by primary diagnosis category and calculate the number of qualifying patients, the recovery rate, where recovered means maintaining a lowest mean arterial pressure of at least 65 mmHg without vasopressors for two consecutive ICU days after the instability, and the in-hospital mortality rate. Only include diagnosis categories with at least three qualifying patients and rank them by recovery rate in descending order.
    """
    rows = []
    for dx, part in _instability(df).groupby("dx", sort=False):
        if len(part) >= 3:
            rows.append({DX: dx, "qualifying_patients": float(len(part)), "recovery_rate": 100.0 * part.recovered.mean(),
                         "mortality_rate": 100.0 * part.died.mean()})
    return pd.DataFrame(rows).sort_values("recovery_rate", ascending=False, kind="stable").reset_index(drop=True)


_RUN = [C("lowest_map_mmhg", "<", 65), C("vasopressor_use", "=", 1)]
_RECOVERY = [C("lowest_map_mmhg", ">=", 65), C("vasopressor_use", "=", 0)]
_instability_spec = _spec(
    [M("count_patients", label="qualifying_patients"), M("recovery_rate", label="recovery_rate"),
     M("mean_days_to_recovery", label="avg_days_to_recovery"),
     M("percent_among_recovered", conditions=DEATH, label="mortality_recovered"),
     M("percent_among_not_recovered", conditions=DEATH, label="mortality_not_recovered")],
    group_by=[DX], min_patients=3, order="desc")
_instability_spec.update({"consecutive": {"conditions": _RUN, "min_days": 2}, "recovery": {"conditions": _RECOVERY, "min_days": 2},
                          "order_by": "recovery_rate"})
_instability_rate_spec = _spec(
    [M("count_patients", label="qualifying_patients"), M("recovery_rate", label="recovery_rate"),
     M("percent_patients", conditions=DEATH, label="mortality_rate")],
    group_by=[DX], min_patients=3, order="desc")
_instability_rate_spec.update({"consecutive": {"conditions": _RUN, "min_days": 2}, "recovery": {"conditions": _RECOVERY, "min_days": 2},
                               "order_by": "recovery_rate"})
BANK.extend([
    _fits("f42_instability_recovery_rate", "heldout", Q_INSTABILITY_RATE, t_instability_rate, _instability_rate_spec,
          groups=(DX,)),  # the rank is checked in test_query_spec (the bank's ordered check wants the first measure to be the sort key)
    # a list of thresholds with no count of how many each patient met is not a form shape (the free SQL writer takes it)
    Entry("n11_abnormality_list",
          "List every patient who had any of the following in their first three ICU days: lactate above 4, creatinine "
          "above 2, or platelets below 100.", "heldout", "must_not_fit"),
])

# ---- a count of how many listed findings each patient met, with the measurement coverage of each lab
Q_ABNORMALITY_COUNT = (
    "Among patients with an admission SOFA score of at least 6, identify whether each patient experienced any of the "
    "following laboratory abnormalities during their first three ICU days:\n"
    "- Lactate greater than 4 mmol/L.\n"
    "- Creatinine greater than 2 mg/dL.\n"
    "- Platelet count below 100 K/\u00b5L.\n"
    "- Total bilirubin greater than 2 mg/dL.\n"
    "- Bicarbonate below 18 mmol/L.\n"
    "Group patients by the number of distinct abnormalities they experienced, from zero to five. For each group, "
    "calculate the patient count, mortality rate, average Charlson Comorbidity Index, average ICU length of stay, and "
    "percentage requiring vasopressors. Report measurement coverage for each laboratory variable separately, and do not "
    "classify missing measurements as normal results.")
_ABNORMALITIES = (("highest_lactate_mmol_l", ">", 4), ("highest_creatinine_mg_dl", ">", 2), ("lowest_platelets_k_per_ul", "<", 100),
                  ("highest_total_bilirubin_mg_dl", ">", 2), ("lowest_bicarbonate_mmol_l", "<", 18))


def t_abnormality_count(df):
    """Per patient (admission SOFA >= 6): how many of the five findings occurred on any of ICU days 1-3 (a lab with no value
    in the window is simply not met), then per count the patient count, mortality, Charlson, ICU stay and vasopressors (ever);
    the coverage of each lab (the share of ALL the patients with a recorded value in the window) is the same on every row."""
    one = patients(df)
    one = one[one.admission_sofa_score >= 6]
    early = df[(df["icu_day"] <= 3) & df["patient_id"].isin(one.index)]
    met = pd.DataFrame(index=one.index)
    seen = pd.DataFrame(index=one.index)
    for column, op, limit in _ABNORMALITIES:
        value = early[column]
        hit = (value > limit) if op == ">" else (value < limit)
        met[column] = (hit & value.notna()).groupby(early["patient_id"]).any().reindex(one.index).fillna(False)
        seen[column] = value.notna().groupby(early["patient_id"]).any().reindex(one.index).fillna(False)
    count = met.sum(axis=1)
    vaso = any_day(df, df["vasopressor_use"] == 1).reindex(one.index).fillna(False)
    rows = []
    for number in sorted(count.unique()):
        part = one[count == number]
        row = {"abnormalities": int(number), "patient_count": float(len(part)),
               "mortality_rate": 100.0 * (part.in_hospital_death == 1).mean(),
               "avg_charlson": part.charlson_comorbidity_index.mean(), "avg_icu_los": part.icu_length_of_stay_days.mean(),
               "pct_vasopressors": 100.0 * vaso[part.index].mean()}
        for column, _, _ in _ABNORMALITIES:
            row[f"{column}_coverage"] = 100.0 * seen[column].mean()
        rows.append(row)
    return pd.DataFrame(rows)


_abnormality_spec = _spec(
    [M("count_patients", label="patient_count"), M("percent_patients", conditions=DEATH, label="mortality_rate"),
     M("mean_patient", "charlson_comorbidity_index", label="avg_charlson"),
     M("mean_patient", "icu_length_of_stay_days", label="avg_icu_los"),
     M("percent_patients", conditions=[C("vasopressor_use", "=", 1)], label="pct_vasopressors"),
     M("criteria_coverage", label="coverage")],
    cohort=[C("admission_sofa_score", ">=", 6)])
_abnormality_spec.update({
    "criteria": [C(column, op, limit) for column, op, limit in _ABNORMALITIES], "criteria_first_days": 3,
    "criteria_label": "abnormalities"})
BANK.append(_fits("f43_abnormality_count", "heldout", Q_ABNORMALITY_COUNT, t_abnormality_count, _abnormality_spec,
                  groups=("abnormalities",)))

BY_ID = {e.id: e for e in BANK}


# Day-grain hand specs: kept apart and skipped by the test until query_spec has the day kinds
# (mean_daily, median_daily, max_daily, min_daily, percent_days, count_days). Patient and day kinds are not mixed.
DAY_HAND_SPECS: dict[str, dict] = {
    "d01_lactate_by_day": _spec([M("mean_daily", "highest_lactate_mmol_l", label="mean_lactate")], group_by=["icu_day"]),
    "d02_vent_share_days": _spec([M("percent_days", conditions=[C("mechanical_ventilation", "=", 1)], label="pct_days")]),
    "d03_vaso_days": _spec([M("count_days", conditions=[C("vasopressor_use", "=", 1)], label="vaso_days")]),
    "d04_creat_dx_daily": _spec([M("mean_daily", "highest_creatinine_mg_dl", label="mean_creatinine")], group_by=[DX]),
    "d05_vent_by_day": _spec([M("percent_days", conditions=[C("mechanical_ventilation", "=", 1)], label="pct_vent")], group_by=["icu_day"]),
    "d06_urine_median_sex": _spec([M("median_daily", "total_urine_output_ml", label="median_urine")], group_by=["sex"]),
    "d07_hr_first5": _spec([M("mean_daily", "highest_heart_rate_bpm", label="mean_hr")], cohort=[C("icu_day", "<=", 5)], group_by=["icu_day"]),
    "d08_sepsis_male_days": _spec([M("count_days", label="days")], cohort=[C("sex", "=", "Male"), C(DX, "=", "Sepsis")]),
}

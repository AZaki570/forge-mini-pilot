"""Ground truth (pandas) for a handful of questions, written in terms of ROLES so the same question can be answered over
every fixture whatever its column names are. The truths never touch the app code."""
from __future__ import annotations

import pandas as pd

# role -> column name, per fixture (None: the dataset has no such column)
ROLES: dict[str, dict[str, str | None]] = {
    "synthetic": dict(entity="patient_id", stay="icu_visit_id", day="icu_day", age="age_years", sex="sex", dx="primary_diagnosis_category",
                      source="icu_admission_source", sofa="admission_sofa_score", charlson="charlson_comorbidity_index",
                      death="in_hospital_death", vent="mechanical_ventilation", pressor="vasopressor_use", map="lowest_map_mmhg",
                      creat="highest_creatinine_mg_dl", lactate="highest_lactate_mmol_l", discharge="icu_discharge_location",
                      los="icu_length_of_stay_days", spo2="lowest_spo2_pct"),
    "mimic_daily": dict(entity="subject_id", stay="stay_id", day="icu_day_num", age="anchor_age", sex="gender", dx="dx_group",
                        source="admission_location", sofa="sofa_admit", charlson="charlson_score", death="hospital_expire_flag",
                        vent="vent_flag", pressor="vaso_flag", map="map_min", creat="creatinine_max", lactate="lactate_max",
                        discharge="discharge_location", los="los_icu", spo2="spo2_min"),
    "mimic_hours": dict(entity="subject_id", stay="stay_id", day="hours_since_admit", age="anchor_age", sex="gender", dx="dx_group",
                        source="admission_location", sofa="sofa_admit", charlson="charlson_score", death="hospital_expire_flag",
                        vent="vent_flag", pressor="vaso_flag", map="map_min", creat="creatinine_max", lactate="lactate_max",
                        discharge="discharge_location", los="los_icu", spo2="spo2_min"),
    "stay_grain": dict(entity="stay_id", stay="stay_id", day=None, age="age", sex="gender", dx="dx_group", source="admission_source",
                       sofa="sofa_on_admission", charlson=None, death="died", vent="ever_ventilated", pressor="ever_pressor",
                       map="min_map", creat="max_creatinine", lactate="max_lactate", discharge="disposition", los="icu_los_days", spo2=None),
    "lacking": dict(entity="patient_id", stay="icu_visit_id", day="icu_day", age="age_years", sex="sex", dx="primary_diagnosis_category",
                    source="icu_admission_source", sofa=None, charlson=None, death="in_hospital_death", vent="mechanical_ventilation",
                    pressor=None, map="lowest_map_mmhg", creat="highest_creatinine_mg_dl", lactate="highest_lactate_mmol_l",
                    discharge=None, los="icu_length_of_stay_days", spo2="lowest_spo2_pct"),
}
FIXTURES = [name for name in ROLES if name != "synthetic"]


def per_patient(frame: pd.DataFrame, roles: dict, columns: list[str]) -> pd.DataFrame:
    """One row per entity with the given (patient/stay-level) columns."""
    entity = roles["entity"]
    return frame[[entity, *columns]].drop_duplicates(subset=[entity]).reset_index(drop=True)


def avg_age_by_sex(frame, roles):
    """Truth: mean age per sex, one row per patient."""
    p = per_patient(frame, roles, [roles["age"], roles["sex"]])
    return p.groupby(roles["sex"])[roles["age"]].mean().round(4).to_dict()


def percent_died(frame, roles):
    """Truth: percentage of patients who died."""
    p = per_patient(frame, roles, [roles["death"]])
    return round(100 * p[roles["death"]].mean(), 4)


def top3_dx_by_mortality(frame, roles):
    """Truth: the three diagnoses with the highest mortality rate (list, and every rate)."""
    p = per_patient(frame, roles, [roles["dx"], roles["death"]])
    rate = p.groupby(roles["dx"])[roles["death"]].mean().sort_values(ascending=False, kind="stable")
    return list(rate.index[:3]), rate.round(4).to_dict()


def mean_map_by_day(frame, roles):
    """Truth: mean of the MAP column per day index."""
    return frame.groupby(roles["day"])[roles["map"]].mean().round(4).to_dict()


def patients_with_map_fall_and_creat_rise(frame, roles, day_a=1, day_b=3, fall=10, rise=0.3):
    """Patients whose lowest MAP fell by >= `fall` and whose creatinine rose by >= `rise` between two days."""
    day, entity = roles["day"], roles["entity"]
    wide_m = frame.pivot_table(index=entity, columns=day, values=roles["map"], aggfunc="max")
    wide_c = frame.pivot_table(index=entity, columns=day, values=roles["creat"], aggfunc="max")
    a, b = (day_a, day_b) if day_a in wide_m.columns else (wide_m.columns.min(), wide_m.columns.max())
    ok = ((wide_m[a] - wide_m[b]) >= fall) & ((wide_c[b] - wide_c[a]) >= rise)
    return int(ok.sum())


def share_of_deaths_by_source(frame, roles):
    """Truth: for patients who died, the percentage coming from each admission source."""
    p = per_patient(frame, roles, [roles["source"], roles["death"]])
    died = p[p[roles["death"]] == 1]
    return (100 * died[roles["source"]].value_counts(normalize=True)).round(4).to_dict()


def patients_with_high_lactate_first3(frame, roles, threshold=4, days=3):
    """Truth: number of patients whose lactate exceeded `threshold` within the first `days` days (the stay-level maximum on a stay-grain dataset)."""
    if roles["day"] is None:  # stay grain: the stay-level maximum is all there is
        return int((frame[roles["lactate"]] > threshold).sum())
    day = roles["day"]
    first = sorted(frame[day].unique())[:days]
    window = frame[frame[day].isin(first)]
    return int(window.loc[window[roles["lactate"]] > threshold, roles["entity"]].nunique())


def percent_ever_ventilated(frame, roles):
    """Truth: percentage of patients with the ventilation flag on at least once."""
    entity = roles["entity"]
    return round(100 * frame.groupby(entity)[roles["vent"]].max().mean(), 4)


QUESTIONS = {
    "avg_age_by_sex": avg_age_by_sex,
    "percent_died": percent_died,
    "top3_dx_by_mortality": top3_dx_by_mortality,
    "mean_map_by_day": mean_map_by_day,
    "map_fall_and_creat_rise": patients_with_map_fall_and_creat_rise,
    "share_of_deaths_by_source": share_of_deaths_by_source,
    "high_lactate_first3": patients_with_high_lactate_first3,
    "percent_ever_ventilated": percent_ever_ventilated,
}

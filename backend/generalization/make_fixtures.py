"""Derive "alien" datasets (different column names, units, grain, dictionary habits) from the synthetic ICU data.

The app must not depend on the synthetic dataset's own names. These fixtures keep the SAME patients and values, so every
question has a pandas truth that does not change with the naming, and the probes can tell a naming failure from a logic
failure.

Fixtures (all written to backend/generalization/data/):
  mimic_daily   MIMIC-style names, one row per ICU day (stay_id / subject_id / hadm_id, icu_day_num, vent_flag, vaso_flag,
                map_min, creatinine_max ...), temperature in Fahrenheit, SpO2 as a 0-1 fraction, urine output in litres.
                Dictionary with real-world sloppiness (see below).
  mimic_hours   The same, but the day index is `hours_since_admit` (0, 24, 48 ...): no column named like a day.
  stay_grain    One row per ICU stay, daily columns collapsed (min_map, max_creatinine, ever_vent, days_vent ...), a stay
                id only, and a dictionary with NO level column.
  lacking       The synthetic names, but without SOFA, Charlson, discharge location, vasopressor columns (and hospital LOS).
  misleading    Names and data statistics point the wrong way, the dictionary is right (the dictionary-contract fixture).

Each fixture has a `<name>.csv` and `<name>_dictionary.csv`; some have extra dictionary variants
(`<name>_dictionary_<variant>.csv`) used to probe the dictionary import.

Run: python backend/generalization/make_fixtures.py
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / "data"
SOURCE = pd.read_csv(ROOT / "data" / "icu_synthetic_patient_days.csv")
SOURCE_DICTIONARY = pd.read_csv(ROOT / "data" / "data_dictionary.csv")

# --- MIMIC-style naming ---------------------------------------------------------------------------------------------
UNIT_OF_CARE = {  # first_careunit, derived from the diagnosis category
    "Sepsis": "Medical Intensive Care Unit (MICU)", "Respiratory failure": "Medical Intensive Care Unit (MICU)",
    "Cardiac": "Coronary Care Unit (CCU)", "Neurologic": "Neuro Surgical Intensive Care Unit (Neuro SICU)",
    "Trauma": "Trauma SICU (TSICU)", "GI/Hepatic": "Surgical Intensive Care Unit (SICU)",
    "Post-surgical": "Surgical Intensive Care Unit (SICU)", "Other": "Medical/Surgical Intensive Care Unit (MICU/SICU)",
}
ADMISSION_LOCATION = {
    "Emergency department": "EMERGENCY ROOM", "Hospital ward": "PHYSICIAN REFERRAL",
    "Operating room": "TRANSFER FROM HOSPITAL", "Transfer from outside hospital": "TRANSFER FROM SKILLED NURSING FACILITY",
}
DISCHARGE = {  # MIMIC discharge_location wording
    "Home": "HOME", "Skilled nursing facility": "SKILLED NURSING FACILITY", "Inpatient rehabilitation": "REHAB",
    "Long-term acute care hospital": "LONG TERM CARE HOSPITAL", "Hospice": "HOSPICE",
    "Another acute care hospital": "ACUTE HOSPITAL", "Death": "DIED",
}

# synthetic name -> (new name, level word in the new dictionary, new type word, units/values, description or None)
# None as a description = the dictionary row has no description (real dictionaries are often incomplete).
MIMIC = {
    "patient_id": ("subject_id", "static", "int", "", "Patient identifier."),
    "icu_visit_id": ("stay_id", "stay", "int", "", "ICU stay identifier."),
    "age_years": ("anchor_age", "static", "int", "years", "Patient age at the anchor year."),
    "sex": ("gender", "static", "category", "M; F", "Patient gender."),
    "race": ("race", "static", "category", "", None),
    "bmi": ("bmi", "static", "float", "kg/m2", None),
    "charlson_comorbidity_index": ("charlson_score", "static", "int", "0-10", "Charlson comorbidity index."),
    "primary_diagnosis_category": ("dx_group", "stay", "category", "", "Primary diagnosis group of the stay."),
    "icu_admission_source": ("admission_location", "stay", "category", "", "Where the patient was admitted from."),
    "admission_sofa_score": ("sofa_admit", "stay", "int", "0-20", "SOFA score on ICU admission."),
    "icu_admit_date": ("intime", "stay", "date", "", "Time the patient entered the ICU."),
    "icu_length_of_stay_days": ("los_icu", "stay", "int", "days", "Length of the ICU stay in days."),
    "hospital_length_of_stay_days": ("los_hospital", "stay", "int", "days", None),
    "icu_discharge_location": ("discharge_location", "stay", "category", "", "Where the patient went after the hospital stay."),
    "in_hospital_death": ("hospital_expire_flag", "stay", "binary flag", "0/1", "1 if the patient died during the hospital stay."),
    "icu_day": ("icu_day_num", "daily", "int", "", "Day of the ICU stay (1 = first day)."),
    "calendar_date": ("charttime", "daily", "date", "", None),
    "mechanical_ventilation": ("vent_flag", "daily", "binary flag", "0/1", "Invasive ventilation on that day."),
    "vasopressor_use": ("vaso_flag", "daily", "binary flag", "0/1", "Any vasopressor on that day."),
    "highest_temp_c": ("temp_max", "daily", "float", "degrees F", "Highest temperature of the day."),
    "lowest_temp_c": ("temp_min", "daily", "float", "degrees F", "Lowest temperature of the day."),
    "highest_heart_rate_bpm": ("hr_max", "daily", "int", "bpm", "Highest heart rate."),
    "highest_resp_rate_per_min": ("rr_max", "daily", "int", "/min", "Highest respiratory rate."),
    "lowest_spo2_pct": ("spo2_min", "daily", "float", "fraction 0-1", "Lowest oxygen saturation (a fraction, not a percent)."),
    "lowest_systolic_bp_mmhg": ("sbp_min", "daily", "int", "mmHg", None),
    "lowest_map_mmhg": ("map_min", "daily", "int", "mmHg", "Lowest mean arterial pressure."),
    "lowest_gcs": ("gcs_min", "daily", "int", "3-15", "Lowest Glasgow Coma Scale."),
    "total_urine_output_ml": ("urine_output_l", "daily", "float", "litres", "Urine output of the day in litres."),
    "highest_fio2_pct": ("fio2_max", "daily", "int", "%", None),
    "lowest_pao2_fio2_ratio": ("pf_ratio_min", "daily", "float", "", "PaO2/FiO2 ratio (lowest)."),
    "highest_wbc_k_per_ul": ("wbc_max", "daily", "float", "K/uL", None),
    "lowest_platelets_k_per_ul": ("platelet_min", "daily", "float", "K/uL", "Lowest platelet count."),
    "lowest_hemoglobin_g_dl": ("hemoglobin_min", "daily", "float", "g/dL", None),
    "lowest_sodium_mmol_l": ("sodium_min", "daily", "float", "mEq/L", None),
    "highest_potassium_mmol_l": ("potassium_max", "daily", "float", "mEq/L", None),
    "lowest_bicarbonate_mmol_l": ("bicarbonate_min", "daily", "float", "mEq/L", "Lowest bicarbonate."),
    "highest_bun_mg_dl": ("bun_max", "daily", "float", "mg/dL", None),
    "highest_creatinine_mg_dl": ("creatinine_max", "daily", "float", "mg/dL", "Highest creatinine of the day."),
    "highest_total_bilirubin_mg_dl": ("bilirubin_total_max", "daily", "float", "mg/dL", "Highest total bilirubin."),
    "highest_lactate_mmol_l": ("lactate_max", "daily", "float", "mmol/L", "Highest lactate."),
    "highest_glucose_mg_dl": ("glucose_max", "daily", "float", "mg/dL", None),
}
# the dictionary spells some names with other capitalisation than the data (real-world sloppiness)
SLOPPY_CASE = {"map_min": "MAP_min", "subject_id": "SUBJECT_ID", "creatinine_max": "Creatinine_Max", "hospital_expire_flag": "Hospital_Expire_Flag"}


def mimic_daily() -> pd.DataFrame:
    """The synthetic daily data with a hospital-database look: different column names, Fahrenheit temperatures, a fraction for SpO2, litres for urine, M/F sex codes, other identifiers."""
    d = SOURCE.copy()
    d["dx_group"] = d["primary_diagnosis_category"]
    out = pd.DataFrame({new: d[old] for old, (new, *_rest) in MIMIC.items()})
    out["first_careunit"] = d["primary_diagnosis_category"].map(UNIT_OF_CARE)
    out["hadm_id"] = d["patient_id"].str.replace("P", "H", regex=False)
    out["gender"] = out["gender"].map({"Male": "M", "Female": "F"})
    out["admission_location"] = d["icu_admission_source"].map(ADMISSION_LOCATION)
    out["discharge_location"] = d["icu_discharge_location"].map(DISCHARGE)
    out["subject_id"] = d["patient_id"].str.replace("P", "", regex=False).astype(int) + 10_000_000
    out["stay_id"] = d["icu_visit_id"].str.replace("V", "", regex=False).astype(int) + 30_000_000
    out["temp_max"] = (d["highest_temp_c"] * 9 / 5 + 32).round(1)
    out["temp_min"] = (d["lowest_temp_c"] * 9 / 5 + 32).round(1)
    out["spo2_min"] = (d["lowest_spo2_pct"] / 100).round(3)
    out["urine_output_l"] = (d["total_urine_output_ml"] / 1000).round(3)
    return out


def _dictionary_rows(frame: pd.DataFrame) -> list[dict]:
    rows = []
    by_new = {new: (level, kind, units, descr) for old, (new, level, kind, units, descr) in MIMIC.items()}
    extra = {
        "first_careunit": ("stay", "category", "", "First ICU care unit of the stay."),
        "hadm_id": ("stay", "int", "", "Hospital admission identifier."),
    }
    for column in frame.columns:
        level, kind, units, descr = by_new.get(column) or extra[column]
        rows.append({"variable": SLOPPY_CASE.get(column, column), "level": level, "type": kind, "units_or_values": units,
                     "description": descr or ""})
    return rows


def write_mimic() -> None:
    """Write the mimic-style daily fixture, its dictionary, and its variants (a dictionary whose first column is not named `variable` and has no level column; hours since admission instead of a day number)."""
    daily = mimic_daily()
    daily.to_csv(OUT / "mimic_daily.csv", index=False)
    rows = _dictionary_rows(daily)
    pd.DataFrame(rows).to_csv(OUT / "mimic_daily_dictionary.csv", index=False)
    # the same dictionary, but the first column is not called `variable` (a very common header) and levels are missing
    alt = pd.DataFrame(rows).rename(columns={"variable": "column_name"}).drop(columns=["level"])
    alt.to_csv(OUT / "mimic_daily_dictionary_namecol.csv", index=False)
    # hours since admission instead of a day number
    hours = daily.copy()
    hours["hours_since_admit"] = (hours["icu_day_num"] - 1) * 24
    hours = hours.drop(columns=["icu_day_num"])
    hours.to_csv(OUT / "mimic_hours.csv", index=False)
    hrows = [dict(r) for r in rows if r["variable"] != "icu_day_num"]
    hrows.append({"variable": "hours_since_admit", "level": "daily", "type": "int", "units_or_values": "hours",
                  "description": "Hours since ICU admission at the start of the charted day."})
    pd.DataFrame(hrows).to_csv(OUT / "mimic_hours_dictionary.csv", index=False)


# --- one row per stay ------------------------------------------------------------------------------------------------
def write_stay_grain() -> None:
    """Write the one-row-per-ICU-stay fixture and its dictionary (same patients, stay-level columns only)."""
    d = SOURCE
    per = d.groupby("icu_visit_id", sort=False)
    first = per.first()
    out = pd.DataFrame({
        "stay_id": first.index.str.replace("V", "", regex=False).astype(int) + 30_000_000,
        "age": first["age_years"].values,
        "gender": first["sex"].map({"Male": "M", "Female": "F"}).values,
        "dx_group": first["primary_diagnosis_category"].values,
        "admission_source": first["icu_admission_source"].values,
        "sofa_on_admission": first["admission_sofa_score"].values,
        "icu_los_days": first["icu_length_of_stay_days"].values,
        "died": first["in_hospital_death"].values,
        "min_map": per["lowest_map_mmhg"].min().values,
        "max_creatinine": per["highest_creatinine_mg_dl"].max().values,
        "max_lactate": per["highest_lactate_mmol_l"].max().values,
        "min_gcs": per["lowest_gcs"].min().values,
        "ever_ventilated": per["mechanical_ventilation"].max().values,
        "days_ventilated": per["mechanical_ventilation"].sum().values,
        "ever_pressor": per["vasopressor_use"].max().values,
        "disposition": first["icu_discharge_location"].values,
    })
    out.to_csv(OUT / "stay_grain.csv", index=False)
    rows = [
        ("stay_id", "int", "ICU stay id"), ("age", "int", "Age in years"), ("gender", "text", "M or F"),
        ("dx_group", "text", "Primary diagnosis group"), ("admission_source", "text", ""),
        ("sofa_on_admission", "int", "SOFA on admission"), ("icu_los_days", "int", "Days in the ICU"),
        ("died", "flag", "Died in hospital (1 = yes)"), ("min_map", "int", "Lowest MAP during the stay"),
        ("max_creatinine", "float", "Highest creatinine during the stay"), ("max_lactate", "float", "Highest lactate"),
        ("min_gcs", "int", "Lowest GCS"), ("ever_ventilated", "flag", "Any ventilation during the stay"),
        ("days_ventilated", "int", "Days on a ventilator"), ("ever_pressor", "flag", "Any vasopressor during the stay"),
        ("disposition", "text", "Where the patient went"),
    ]
    # no level column and no units column at all
    pd.DataFrame(rows, columns=["variable", "type", "description"]).to_csv(OUT / "stay_grain_dictionary.csv", index=False)
    pd.DataFrame(rows, columns=["name", "type", "description"]).to_csv(OUT / "stay_grain_dictionary_namecol.csv", index=False)


# --- a dataset that lacks columns the repo assumes --------------------------------------------------------------------
LACKING_DROP = ["admission_sofa_score", "charlson_comorbidity_index", "icu_discharge_location", "vasopressor_use",
                "hospital_length_of_stay_days"]


def write_lacking() -> None:
    """Write the fixture with the LACKING_DROP columns removed (and from its dictionary): tests that the app copes with a dataset that lacks some columns."""
    d = SOURCE.drop(columns=LACKING_DROP)
    d.to_csv(OUT / "lacking.csv", index=False)
    dictionary = SOURCE_DICTIONARY[~SOURCE_DICTIONARY["variable"].isin(LACKING_DROP)]
    dictionary.to_csv(OUT / "lacking_dictionary.csv", index=False)


# --- a dataset whose NAMES and DATA STATISTICS point the wrong way while the DICTIONARY is right -----------------------
def write_misleading() -> None:
    """Every trap the contract forbids falling into: the dictionary is the only truth about what a column means.

      seq            looks like nothing, is the day number (dictionary: "Day number within the ICU stay")
      day_count      NAMED like a day index, is the ICU stay length (dictionary says so; constant per patient)
      flag_x         NAMED like nothing, is the death outcome (dictionary says so)
      vent           NAMED like ventilation, is a ventral hernia indicator (dictionary says it is NOT ventilation)
      resp_support   named like nothing, is mechanical ventilation (dictionary says so)
      sofa_total     NAMED like a SOFA score, is a billing amount (dictionary says so)
      home_unit      varies from row to row in the data, but the dictionary says Patient level
      site_code      constant in the data, but the dictionary says Day level
      pt_ref         the patient identifier (dictionary says so); stay_ref the ICU stay identifier
    """
    d = SOURCE
    rng = np.random.default_rng(7)
    out = pd.DataFrame({
        "pt_ref": d["patient_id"].str.replace("P", "pt", regex=False),
        "stay_ref": d["icu_visit_id"].str.replace("V", "st", regex=False),
        "seq": d["icu_day"],
        "day_count": d["icu_length_of_stay_days"],
        "flag_x": d["in_hospital_death"],
        "vent": rng.integers(0, 2, len(d)),
        "resp_support": d["mechanical_ventilation"],
        "sofa_total": (d["admission_sofa_score"] * 137.5).round(2),
        "years": d["age_years"],
        "g1": d["sex"].map({"Male": "M", "Female": "F"}),
        "home_unit": rng.choice(["Unit A", "Unit B", "Unit C"], len(d)),
        "site_code": "S1",
        "map_low": d["lowest_map_mmhg"],
    })
    out.to_csv(OUT / "misleading.csv", index=False)
    rows = [
        ("pt_ref", "Patient", "string", "", "Unique patient identifier."),
        ("stay_ref", "Visit", "string", "", "Unique ICU stay identifier."),
        ("seq", "Day", "int", "", "Day number within the ICU stay (1 = first day)."),
        ("day_count", "Visit", "int", "days", "Total length of the ICU stay in days (the same on every row of a patient)."),
        ("flag_x", "Visit", "int", "0 = survived; 1 = died", "1 if the patient died in hospital."),
        ("vent", "Day", "binary flag", "0/1", "Ventral hernia repair indicator; not related to breathing support."),
        ("resp_support", "Day", "binary flag", "0/1", "Invasive mechanical ventilation on that day."),
        ("sofa_total", "Visit", "float", "dollars", "Total hospital billing amount for the stay."),
        ("years", "Patient", "int", "years", "Age at ICU admission."),
        ("g1", "Patient", "category", "M; F", "Sex recorded at registration."),
        ("home_unit", "Patient", "category", "", "Home unit of the patient."),
        ("site_code", "Day", "category", "", "Site code."),
        ("map_low", "Day", "int", "mmHg", "Lowest mean arterial pressure."),
    ]
    pd.DataFrame(rows, columns=["variable", "level", "type", "units_or_values", "description"]).to_csv(
        OUT / "misleading_dictionary.csv", index=False)


def main() -> None:
    """Regenerate every fixture CSV in generalization/data/ and print its row count."""
    OUT.mkdir(parents=True, exist_ok=True)
    write_misleading()
    write_mimic()
    write_stay_grain()
    write_lacking()
    for path in sorted(OUT.glob("*.csv")):
        print(path.name, len(pd.read_csv(path)))


if __name__ == "__main__":
    main()

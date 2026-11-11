"""Known-correct SQL for the benchmark questions, with what each answer counts.

Used by the --fake benchmark score and its tests to run the backend path without calling an LLM.
"""
from sql_agent.state import SQLResponse

DISTINCT_PATIENTS = "(SELECT DISTINCT patient_id, {cols} FROM patients)"


def _gold(sql: str, counted_by: str, denominator: str | None = None) -> SQLResponse:
    return SQLResponse(status="success", sql=sql, tables_used=["patients"], counted_by=counted_by,
                       denominator=denominator)


GOLD_SQL: dict[str, SQLResponse] = {
    "Q01": _gold("SELECT COUNT(DISTINCT patient_id) AS n FROM patients WHERE mechanical_ventilation = 1",
                 "patients"),
    "Q02": _gold("SELECT ROUND(AVG(age_years), 1) AS mean_age FROM "
                 + DISTINCT_PATIENTS.format(cols="age_years"), "value"),
    "Q03": _gold("SELECT COUNT(DISTINCT patient_id) AS n FROM patients "
                 "WHERE icu_discharge_location = 'Inpatient rehabilitation' AND patient_id IN "
                 "(SELECT patient_id FROM patients WHERE mechanical_ventilation = 1)", "patients"),
    "Q04": _gold("SELECT ROUND(100 * AVG(in_hospital_death), 1) AS pct_died FROM "
                 + DISTINCT_PATIENTS.format(cols="in_hospital_death"), "percent", "patients"),
    "Q05": _gold("SELECT primary_diagnosis_category FROM "
                 + DISTINCT_PATIENTS.format(cols="primary_diagnosis_category, in_hospital_death")
                 + " GROUP BY primary_diagnosis_category ORDER BY AVG(in_hospital_death) DESC LIMIT 1", "text"),
    "Q06": _gold("SELECT MEDIAN(icu_length_of_stay_days) AS median_los FROM "
                 + DISTINCT_PATIENTS.format(cols="primary_diagnosis_category, icu_length_of_stay_days")
                 + " WHERE primary_diagnosis_category = 'Sepsis'", "value"),
    "Q07": _gold("SELECT ROUND(AVG(highest_lactate_mmol_l), 2) AS mean_lactate FROM patients WHERE icu_day = 1",
                 "value"),
    "Q08": _gold("SELECT COUNT(DISTINCT patient_id) AS n FROM patients WHERE highest_lactate_mmol_l > 4",
                 "patients"),
    "Q09": _gold("SELECT ROUND(AVG(lowest_pao2_fio2_ratio), 1) AS mean_pf FROM patients "
                 "WHERE mechanical_ventilation = 1", "value"),
    "Q10": _gold("SELECT CAST(SUM(vasopressor_use) AS INTEGER) AS n FROM patients WHERE icu_day = 1", "patients"),
    "Q11": _gold("SELECT COUNT(*) AS n FROM patients WHERE lowest_map_mmhg < 65", "patient_days"),
    "Q12": _gold("SELECT ROUND(100 * AVG(in_hospital_death), 1) AS pct_died FROM "
                 + DISTINCT_PATIENTS.format(cols="in_hospital_death")
                 + " WHERE patient_id IN (SELECT patient_id FROM patients WHERE vasopressor_use = 1)",
                 "percent", "patients"),
    "Q13": _gold("SELECT ROUND(AVG(bmi), 1) AS mean_bmi FROM " + DISTINCT_PATIENTS.format(cols="bmi"), "value"),
    "Q14": _gold("SELECT ROUND(AVG(age_years), 1) AS mean_age FROM "
                 + DISTINCT_PATIENTS.format(cols="age_years")
                 + " WHERE patient_id IN (SELECT patient_id FROM patients WHERE vasopressor_use = 1)", "value"),
    "Q15": _gold("SELECT ROUND(COUNT(*) * 1.0 / COUNT(DISTINCT patient_id), 1) AS days_per_patient FROM patients",
                 "value"),
}

# The double-counting mistake: ventilated patient-days instead of patients (110, not 40).
WRONG_Q01 = _gold("SELECT COUNT(*) AS n FROM patients WHERE mechanical_ventilation = 1", "patients")

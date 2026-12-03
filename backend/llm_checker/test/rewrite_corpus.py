"""Correct, ordinary queries of the kinds an unseen question produces, each with the question it answers.

The automatic rewrites (`apply_query_rewrites`) and the validator repairs run on every writer and checker SQL. For a query
that is already right they must be a no-op, or at least result-preserving. `test_rewrite_corpus.py` checks exactly that on
these queries, on the golden corpus and on every recipe skeleton.
"""
from __future__ import annotations

# (name, question, sql)
NORMAL: list[tuple[str, str, str]] = [
    ("avg_age_by_sex", "What is the average age for each sex?",
     "SELECT sex, AVG(age_years) AS avg_age FROM (SELECT DISTINCT patient_id, sex, age_years FROM patients) GROUP BY sex ORDER BY sex"),
    ("pct_died", "What percentage of patients died in hospital?",
     "SELECT 100.0 * AVG(died) AS mortality_pct FROM (SELECT patient_id, MAX(in_hospital_death) AS died FROM patients GROUP BY patient_id)"),
    ("mortality_by_dx", "What is the in-hospital mortality rate by diagnosis category?",
     "WITH p AS (SELECT patient_id, primary_diagnosis_category, MAX(in_hospital_death) AS died FROM patients GROUP BY ALL) "
     "SELECT primary_diagnosis_category, 100.0 * AVG(died) AS mortality_rate, COUNT(*) AS n FROM p GROUP BY 1 ORDER BY 1"),
    ("count_patients", "How many patients are there?",
     "SELECT COUNT(DISTINCT patient_id) AS patients FROM patients"),
    ("count_icu_days", "How many patient-days are recorded?",
     "SELECT COUNT(*) AS patient_days FROM patients"),
    ("hr_trend", "What is the average highest heart rate on each ICU day?",
     "SELECT icu_day, AVG(highest_heart_rate_bpm) AS avg_hr FROM patients GROUP BY icu_day ORDER BY icu_day"),
    ("top5_dx", "Which are the top 5 diagnosis categories by number of patients?",
     "SELECT primary_diagnosis_category, COUNT(DISTINCT patient_id) AS patients FROM patients GROUP BY 1 ORDER BY patients DESC LIMIT 5"),
    ("corr_age_bmi", "Is age related to BMI?",
     "SELECT CORR(age_years, bmi) AS r FROM (SELECT DISTINCT patient_id, age_years, bmi FROM patients)"),
    ("pct_ever_vent_by_sex", "What percentage of patients were ever on mechanical ventilation, by sex?",
     "WITH p AS (SELECT patient_id, sex, MAX(mechanical_ventilation) AS vent FROM patients GROUP BY ALL) "
     "SELECT sex, 100.0 * AVG(vent) AS pct_ventilated FROM p GROUP BY sex ORDER BY sex"),
    ("recovery_rate_ok", "What is the recovery rate by diagnosis category?",
     "WITH p AS (SELECT patient_id, primary_diagnosis_category, "
     "MAX(CASE WHEN lowest_map_mmhg >= 65 AND vasopressor_use = 0 THEN 1 ELSE 0 END) AS recovered FROM patients GROUP BY ALL) "
     "SELECT primary_diagnosis_category, 100.0 * AVG(recovered) AS recovery_rate FROM p GROUP BY 1 ORDER BY 1"),
    ("share_of_icu_days", "What share of ICU days were on mechanical ventilation?",
     "SELECT 100.0 * AVG(mechanical_ventilation) AS share_of_icu_days FROM patients"),
    ("coverage_true", "What share of patients have at least one lactate measurement?",
     "SELECT 100.0 * AVG(CASE WHEN n_lactate > 0 THEN 1 ELSE 0 END) AS lactate_coverage_pct "
     "FROM (SELECT patient_id, COUNT(highest_lactate_mmol_l) AS n_lactate FROM patients GROUP BY patient_id)"),
    ("pct_on_vasopressors", "What percentage of patients ever received vasopressors?",
     "SELECT 100.0 * SUM(on_vaso) / COUNT(*) AS pct_on_vasopressors "
     "FROM (SELECT patient_id, MAX(vasopressor_use) AS on_vaso FROM patients GROUP BY patient_id)"),
    ("rank_dx_los", "Rank diagnosis categories by mean ICU length of stay.",
     "WITH p AS (SELECT DISTINCT patient_id, primary_diagnosis_category, icu_length_of_stay_days FROM patients) "
     "SELECT primary_diagnosis_category, AVG(icu_length_of_stay_days) AS mean_los, "
     "RANK() OVER (ORDER BY AVG(icu_length_of_stay_days) DESC) AS rnk FROM p GROUP BY 1 ORDER BY rnk"),
    ("cohort_sofa_by_sex", "Among patients aged 65 or older, what is the average admission SOFA score by sex?",
     "SELECT sex, AVG(admission_sofa_score) AS avg_sofa FROM (SELECT DISTINCT patient_id, sex, admission_sofa_score FROM patients "
     "WHERE age_years >= 65) GROUP BY sex ORDER BY sex"),
    ("median_hosp_los", "What is the median hospital length of stay?",
     "SELECT MEDIAN(hospital_length_of_stay_days) AS median_hosp_los FROM (SELECT DISTINCT patient_id, hospital_length_of_stay_days FROM patients)"),
    ("avg_daily_spo2", "What is the average daily lowest oxygen saturation?",
     "SELECT AVG(lowest_spo2_pct) AS avg_daily_lowest_spo2 FROM patients"),
    ("avg_lowest_gcs", "What is the average lowest GCS per patient among patients who died?",
     "SELECT AVG(min_gcs) AS avg_lowest_gcs FROM (SELECT patient_id, MIN(lowest_gcs) AS min_gcs, MAX(in_hospital_death) AS died "
     "FROM patients GROUP BY patient_id HAVING MAX(in_hospital_death) = 1)"),
    ("max_creat_by_dx", "What is the maximum creatinine by diagnosis category?",
     "SELECT primary_diagnosis_category, MAX(highest_creatinine_mg_dl) AS max_creatinine FROM patients GROUP BY 1 ORDER BY 1"),
    ("mortality_vent_cohort", "What is the mortality rate among patients who were ever ventilated?",
     "SELECT 100.0 * AVG(died) AS mortality_rate FROM (SELECT patient_id, MAX(in_hospital_death) AS died FROM patients "
     "GROUP BY patient_id HAVING SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) > 0)"),
    ("survival_by_sex", "What percentage of patients survived, by sex?",
     "WITH p AS (SELECT patient_id, sex, MAX(CASE WHEN in_hospital_death = 0 THEN 1 ELSE 0 END) AS survived FROM patients GROUP BY ALL) "
     "SELECT sex, 100.0 * AVG(survived) AS survival_rate FROM p GROUP BY sex ORDER BY sex"),
    ("age_bands", "How many patients are in each age band: under 40, 40-64, 65 or older?",
     "SELECT CASE WHEN age_years < 40 THEN 'under 40' WHEN age_years < 65 THEN '40-64' ELSE '65+' END AS band, "
     "COUNT(DISTINCT patient_id) AS patients FROM patients GROUP BY 1 ORDER BY 1"),
    ("los_by_outcome", "What is the average ICU length of stay for survivors versus non-survivors?",
     "SELECT in_hospital_death, AVG(icu_length_of_stay_days) AS avg_los FROM (SELECT DISTINCT patient_id, in_hospital_death, "
     "icu_length_of_stay_days FROM patients) GROUP BY in_hospital_death ORDER BY in_hospital_death"),
    ("temp_by_day_sex", "What is the mean highest temperature by ICU day and sex?",
     "SELECT icu_day, sex, AVG(highest_temp_c) AS mean_temp FROM patients GROUP BY icu_day, sex ORDER BY icu_day, sex"),
    ("vaso_day1", "How many patients had vasopressors on day 1?",
     "SELECT COUNT(DISTINCT patient_id) AS patients FROM patients WHERE icu_day = 1 AND vasopressor_use = 1"),
    ("mortality_high_lactate", "What is the mortality rate for patients with lactate above 4 at any point?",
     "SELECT 100.0 * AVG(died) AS mortality_rate FROM (SELECT patient_id, MAX(in_hospital_death) AS died FROM patients "
     "GROUP BY patient_id HAVING MAX(highest_lactate_mmol_l) > 4)"),
    ("mortality_stay3_by_sex", "Among patients who stayed in the ICU for at least three days, what is the mortality rate by sex?",
     "WITH p AS (SELECT patient_id, sex, MAX(in_hospital_death) AS died FROM patients WHERE icu_length_of_stay_days >= 3 GROUP BY ALL) "
     "SELECT sex, 100.0 * AVG(died) AS mortality_rate FROM p GROUP BY sex ORDER BY sex"),
    ("pct_vent_elderly_sofa8", "Among patients aged 65 or older with an admission SOFA score of at least 8, what percentage were ever ventilated?",
     "WITH p AS (SELECT patient_id, MAX(mechanical_ventilation) AS vent FROM patients WHERE age_years >= 65 AND admission_sofa_score >= 8 "
     "GROUP BY patient_id) SELECT 100.0 * AVG(vent) AS pct_ventilated FROM p"),
    ("map_change_d1_d3", "What is the average change in lowest MAP between ICU day 1 and day 3?",
     "WITH p AS (SELECT patient_id, MAX(CASE WHEN icu_day = 1 THEN lowest_map_mmhg END) AS map_d1, "
     "MAX(CASE WHEN icu_day = 3 THEN lowest_map_mmhg END) AS map_d3 FROM patients GROUP BY patient_id) "
     "SELECT AVG(map_d3 - map_d1) AS avg_change FROM p WHERE map_d1 IS NOT NULL AND map_d3 IS NOT NULL"),
    ("los_by_dx_sex", "What is the average ICU length of stay by diagnosis category and sex?",
     "WITH p AS (SELECT DISTINCT patient_id, primary_diagnosis_category, sex, icu_length_of_stay_days FROM patients) "
     "SELECT primary_diagnosis_category, sex, AVG(icu_length_of_stay_days) AS avg_los FROM p GROUP BY 1, 2 ORDER BY 1, 2"),
    ("distinct_cohort_count", "How many patients aged 65 or older were ever ventilated?",
     "WITH q AS (SELECT DISTINCT patient_id FROM patients WHERE age_years >= 65 AND mechanical_ventilation = 1) SELECT COUNT(*) AS patients FROM q"),
    ("mortality_two_step_x100", "What is the mortality rate by sex?",
     "WITH p AS (SELECT patient_id, sex, MAX(in_hospital_death) AS died FROM patients GROUP BY ALL), "
     "r AS (SELECT sex, 100.0 * AVG(died) AS mortality_rate FROM p GROUP BY sex) SELECT sex, mortality_rate FROM r ORDER BY sex"),
    ("vent_rate_ratio_of_sums", "What is the ventilation rate: ventilated days per 100 ICU days?",
     "SELECT 100.0 * SUM(mechanical_ventilation) / COUNT(*) AS ventilation_rate FROM patients"),
    ("fraction_ventilated", "What fraction of patients were ever ventilated?",
     "SELECT AVG(vent) AS fraction_ventilated FROM (SELECT patient_id, MAX(mechanical_ventilation) AS vent FROM patients GROUP BY patient_id)"),
    ("pct_over_100_sum_count", "What percentage of ICU days had vasopressor use?",
     "SELECT 100.0 * SUM(vasopressor_use) / COUNT(*) AS pct_vasopressor_days FROM patients"),
    ("daily_avg_per_ventilated", "What is the average daily lowest SpO2 on ventilated days?",
     "SELECT AVG(lowest_spo2_pct) AS avg_daily_lowest_spo2 FROM patients WHERE mechanical_ventilation = 1"),
    ("deaths_count_named_mortality", "How many deaths were there (mortality count)?",
     "SELECT SUM(died) AS mortality_count FROM (SELECT patient_id, MAX(in_hospital_death) AS died FROM patients GROUP BY patient_id)"),
    ("summary_ever_vent", "What percentage of patients were ever ventilated?",
     "SELECT 100.0 * AVG(ever_mechanical_ventilation) AS pct_ventilated FROM patient_summary"),
    ("summary_mortality_by_dx", "What is the in-hospital mortality rate by diagnosis category?",
     "SELECT primary_diagnosis_category, 100.0 * AVG(in_hospital_death) AS mortality_rate FROM patient_summary GROUP BY 1 ORDER BY 1"),
]

NORMAL += [
    ("pct_lactate_high_any", "What percentage of patients had a lactate above 4 at any point?",
     "SELECT 100.0 * AVG(hi) AS pct_high_lactate FROM (SELECT patient_id, MAX(CASE WHEN highest_lactate_mmol_l > 4 THEN 1 ELSE 0 END) AS hi FROM patients GROUP BY patient_id)"),
    ("mean_creatinine_by_outcome", "What is the mean peak creatinine for patients who died versus survived?",
     "SELECT in_hospital_death, AVG(peak) AS mean_peak_creatinine FROM (SELECT patient_id, MAX(in_hospital_death) AS in_hospital_death, "
     "MAX(highest_creatinine_mg_dl) AS peak FROM patients GROUP BY patient_id) GROUP BY in_hospital_death ORDER BY 1"),
    ("avg_charlson_by_sex", "What is the average Charlson comorbidity index by sex?",
     "SELECT sex, AVG(charlson_comorbidity_index) AS avg_charlson FROM (SELECT DISTINCT patient_id, sex, charlson_comorbidity_index FROM patients) GROUP BY sex ORDER BY sex"),
    ("count_by_admission_source", "How many patients were admitted from each ICU admission source?",
     "SELECT icu_admission_source, COUNT(DISTINCT patient_id) AS patients FROM patients GROUP BY 1 ORDER BY 1"),
    ("mean_sofa_died", "What is the mean admission SOFA score of patients who died?",
     "SELECT AVG(admission_sofa_score) AS mean_sofa FROM (SELECT DISTINCT patient_id, admission_sofa_score, in_hospital_death FROM patients) WHERE in_hospital_death = 1"),
    ("pct_vent_days_by_dx", "What percentage of ICU days involve mechanical ventilation, by diagnosis category?",
     "SELECT primary_diagnosis_category, 100.0 * AVG(mechanical_ventilation) AS pct_ventilated_days FROM patients GROUP BY 1 ORDER BY 1"),
    ("mortality_by_age_band", "What is the in-hospital mortality rate by age group (under 40, 40-64, 65+)?",
     "WITH p AS (SELECT patient_id, CASE WHEN age_years < 40 THEN 'under 40' WHEN age_years < 65 THEN '40-64' ELSE '65+' END AS band, "
     "MAX(in_hospital_death) AS died FROM patients GROUP BY patient_id, age_years) "
     "SELECT band, 100.0 * AVG(died) AS mortality_rate, COUNT(*) AS n FROM p GROUP BY band ORDER BY band"),
    ("sofa_vs_death_corr", "Is SOFA score correlated with in-hospital death?",
     "SELECT CORR(admission_sofa_score, in_hospital_death) AS r FROM (SELECT DISTINCT patient_id, admission_sofa_score, in_hospital_death FROM patients)"),
    ("avg_urine_by_day", "What is the average total urine output on each ICU day?",
     "SELECT icu_day, AVG(total_urine_output_ml) AS avg_urine FROM patients GROUP BY icu_day ORDER BY icu_day"),
    ("max_day_per_patient", "What is the longest ICU stay observed?",
     "SELECT MAX(n_days) AS longest_stay FROM (SELECT patient_id, COUNT(*) AS n_days FROM patients GROUP BY patient_id)"),
    ("patients_with_both", "How many patients were both ventilated and on vasopressors on the same day?",
     "SELECT COUNT(DISTINCT patient_id) AS patients FROM patients WHERE mechanical_ventilation = 1 AND vasopressor_use = 1"),
    ("pct_both_same_day", "What percentage of patients were ventilated and on vasopressors on the same day?",
     "WITH p AS (SELECT patient_id, MAX(CASE WHEN mechanical_ventilation = 1 AND vasopressor_use = 1 THEN 1 ELSE 0 END) AS both_flag FROM patients GROUP BY patient_id) "
     "SELECT 100.0 * AVG(both_flag) AS pct_both FROM p"),
    ("mean_los_died", "What is the average ICU length of stay among patients who died?",
     "SELECT AVG(icu_length_of_stay_days) AS avg_icu_los FROM (SELECT DISTINCT patient_id, icu_length_of_stay_days, in_hospital_death FROM patients) WHERE in_hospital_death = 1"),
    ("quantiles_hosp_los", "What are the quartiles of hospital length of stay?",
     "SELECT QUANTILE_CONT(hospital_length_of_stay_days, 0.25) AS q1, MEDIAN(hospital_length_of_stay_days) AS q2, "
     "QUANTILE_CONT(hospital_length_of_stay_days, 0.75) AS q3 FROM (SELECT DISTINCT patient_id, hospital_length_of_stay_days FROM patients)"),
    ("discharge_loc_counts", "How many survivors were discharged to each location?",
     "SELECT icu_discharge_location, COUNT(DISTINCT patient_id) AS survivors FROM patients WHERE in_hospital_death = 0 GROUP BY 1 ORDER BY 1"),
    ("discharge_share_survivors", "What share of survivors went to each discharge location?",
     "WITH s AS (SELECT DISTINCT patient_id, icu_discharge_location FROM patients WHERE in_hospital_death = 0) "
     "SELECT icu_discharge_location, 100.0 * COUNT(*) / SUM(COUNT(*)) OVER () AS share_pct FROM s GROUP BY 1 ORDER BY 1"),
    ("mean_gcs_day1", "What is the mean GCS on ICU day 1?",
     "SELECT AVG(lowest_gcs) AS mean_gcs FROM patients WHERE icu_day = 1"),
    ("deaths_by_sex_count", "How many patients died, by sex?",
     "SELECT sex, SUM(died) AS deaths FROM (SELECT patient_id, sex, MAX(in_hospital_death) AS died FROM patients GROUP BY patient_id, sex) GROUP BY sex ORDER BY sex"),
    ("pct_hypotension", "What percentage of patients ever had a lowest MAP below 65?",
     "SELECT 100.0 * AVG(hypo) AS pct_hypotensive FROM (SELECT patient_id, MAX(CASE WHEN lowest_map_mmhg < 65 THEN 1 ELSE 0 END) AS hypo FROM patients GROUP BY patient_id)"),
    ("avg_vent_days_per_patient", "What is the average number of ventilated days per ventilated patient?",
     "SELECT AVG(vd) AS avg_ventilated_days FROM (SELECT patient_id, SUM(mechanical_ventilation) AS vd FROM patients GROUP BY patient_id HAVING SUM(mechanical_ventilation) > 0)"),
    ("share_vaso_days_by_sex", "What proportion of ICU days involved vasopressors, by sex?",
     "SELECT sex, 100.0 * AVG(vasopressor_use) AS pct_vasopressor_days FROM patients GROUP BY sex ORDER BY sex"),
    ("count_died_vent", "How many patients who were ventilated died?",
     "SELECT COUNT(*) AS patients FROM (SELECT patient_id, MAX(in_hospital_death) AS died FROM patients GROUP BY patient_id HAVING MAX(mechanical_ventilation) = 1) WHERE died = 1"),
    ("mortality_percent_cohort_sofa", "Among patients with an admission SOFA score of at least 6, what percent died?",
     "SELECT 100.0 * AVG(died) AS pct_died FROM (SELECT patient_id, MAX(in_hospital_death) AS died FROM patients WHERE admission_sofa_score >= 6 GROUP BY patient_id)"),
    ("avg_age_survivors_dx", "What is the average age of survivors in each diagnosis category?",
     "SELECT primary_diagnosis_category, AVG(age_years) AS avg_age FROM (SELECT DISTINCT patient_id, primary_diagnosis_category, age_years FROM patients WHERE in_hospital_death = 0) GROUP BY 1 ORDER BY 1"),
    ("rows_per_patient", "How many ICU days does each patient have on average?",
     "SELECT AVG(n_days) AS avg_icu_days FROM (SELECT patient_id, COUNT(*) AS n_days FROM patients GROUP BY patient_id)"),
    ("pct_day3_vent_among_stay3", "Among patients who stayed at least three days, what percentage were ventilated on day 3?",
     "SELECT 100.0 * AVG(v) AS pct_vent_day3 FROM (SELECT patient_id, MAX(CASE WHEN icu_day = 3 THEN mechanical_ventilation END) AS v FROM patients "
     "WHERE icu_length_of_stay_days >= 3 GROUP BY patient_id)"),
    ("mean_bicarb_died", "What is the mean lowest bicarbonate of patients who died?",
     "SELECT AVG(lb) AS mean_bicarbonate FROM (SELECT patient_id, MIN(lowest_bicarbonate_mmol_l) AS lb, MAX(in_hospital_death) AS died FROM patients GROUP BY patient_id HAVING MAX(in_hospital_death) = 1)"),
    ("mortality_with_cohort_flag_join", "What is the mortality rate among patients who ever had a lactate above 4?",
     "WITH hi AS (SELECT patient_id FROM patients GROUP BY patient_id HAVING MAX(highest_lactate_mmol_l) > 4), "
     "o AS (SELECT patient_id, MAX(in_hospital_death) AS died FROM patients GROUP BY patient_id) "
     "SELECT 100.0 * AVG(o.died) AS mortality_rate FROM o JOIN hi ON o.patient_id = hi.patient_id"),
]

NORMAL += [
    ("pct_vaso_any_day_by_dx", "What percent of patients in each diagnosis category were on vasopressors on any day?",
     "WITH p AS (SELECT patient_id, primary_diagnosis_category, MAX(vasopressor_use) AS v FROM patients GROUP BY ALL) "
     "SELECT primary_diagnosis_category, 100.0 * AVG(v) AS pct_on_vasopressors FROM p GROUP BY 1 ORDER BY 1"),
    ("compare_mortality_vaso_vs_not", "Compare the mortality rate of patients who received vasopressors against patients who did not.",
     "WITH p AS (SELECT patient_id, MAX(vasopressor_use) AS v, MAX(in_hospital_death) AS died FROM patients GROUP BY patient_id) "
     "SELECT CASE WHEN v = 1 THEN 'Vasopressors' ELSE 'No vasopressors' END AS grp, 100.0 * AVG(died) AS mortality_rate, COUNT(*) AS n FROM p GROUP BY 1 ORDER BY 1"),
    ("how_many_died_stay5", "Among patients who stayed in the ICU for at least 5 days, how many died?",
     "SELECT COUNT(*) AS deaths FROM (SELECT patient_id, MAX(in_hospital_death) AS died FROM patients WHERE icu_length_of_stay_days >= 5 GROUP BY patient_id) WHERE died = 1"),
    ("median_stay_elderly", "Among patients aged 65 or older, what is the median ICU length of stay?",
     "SELECT MEDIAN(icu_length_of_stay_days) AS median_los FROM (SELECT DISTINCT patient_id, icu_length_of_stay_days FROM patients WHERE age_years >= 65)"),
    ("avg_daily_map_died", "What is the average daily lowest MAP for patients who died?",
     "SELECT AVG(lowest_map_mmhg) AS avg_daily_lowest_map FROM patients WHERE in_hospital_death = 1"),
    ("mean_hr_vent_days", "What is the mean daily highest heart rate during ventilated days?",
     "SELECT AVG(highest_heart_rate_bpm) AS mean_daily_hr FROM patients WHERE mechanical_ventilation = 1"),
    ("survivors_home_pct", "What percentage of survivors were discharged home?",
     "SELECT 100.0 * AVG(CASE WHEN icu_discharge_location = 'Home' THEN 1 ELSE 0 END) AS pct_home FROM (SELECT DISTINCT patient_id, icu_discharge_location FROM patients WHERE in_hospital_death = 0)"),
    ("ventilated_survived_share", "What share of ventilated patients survived?",
     "SELECT 100.0 * AVG(1 - died) AS pct_survived FROM (SELECT patient_id, MAX(in_hospital_death) AS died FROM patients GROUP BY patient_id HAVING MAX(mechanical_ventilation) = 1)"),
    ("died_were_ventilated", "What percentage of patients who died were ventilated?",
     "SELECT 100.0 * AVG(vent) AS pct_ventilated FROM (SELECT patient_id, MAX(mechanical_ventilation) AS vent FROM patients GROUP BY patient_id HAVING MAX(in_hospital_death) = 1)"),
    ("consecutive_vaso_count", "How many patients had at least 2 consecutive ICU days on vasopressors?",
     "WITH f AS (SELECT patient_id, icu_day - ROW_NUMBER() OVER (PARTITION BY patient_id ORDER BY icu_day) AS g FROM patients WHERE vasopressor_use = 1), "
     "r AS (SELECT patient_id, g, COUNT(*) AS len FROM f GROUP BY patient_id, g HAVING COUNT(*) >= 2) SELECT COUNT(DISTINCT patient_id) AS patients FROM r"),
    ("max_creat_any_day", "What was the highest creatinine reported on any day?",
     "SELECT MAX(highest_creatinine_mg_dl) AS max_creatinine FROM patients"),
    ("los_by_ever_vent", "What is the average ICU length of stay by whether the patient was ever ventilated?",
     "WITH p AS (SELECT patient_id, MAX(mechanical_ventilation) AS vent, MAX(icu_length_of_stay_days) AS los FROM patients GROUP BY patient_id) "
     "SELECT vent, AVG(los) AS avg_los FROM p GROUP BY vent ORDER BY vent"),
    ("vent_more_than_5_days", "How many patients were ventilated for more than 5 days?",
     "SELECT COUNT(*) AS patients FROM (SELECT patient_id, SUM(mechanical_ventilation) AS vd FROM patients GROUP BY patient_id HAVING SUM(mechanical_ventilation) > 5)"),
    ("mortality_by_sofa_band", "What is the mortality rate by admission SOFA band (0-5, 6-10, 11+)?",
     "WITH p AS (SELECT patient_id, CASE WHEN admission_sofa_score <= 5 THEN '0-5' WHEN admission_sofa_score <= 10 THEN '6-10' ELSE '11+' END AS band, "
     "MAX(in_hospital_death) AS died FROM patients GROUP BY patient_id, admission_sofa_score) SELECT band, 100.0 * AVG(died) AS mortality_rate FROM p GROUP BY band ORDER BY band"),
    ("avg_age_dead_vs_alive", "What is the average age of patients who died compared with those who survived?",
     "SELECT in_hospital_death, AVG(age_years) AS avg_age FROM (SELECT DISTINCT patient_id, age_years, in_hospital_death FROM patients) GROUP BY in_hospital_death ORDER BY 1"),
    ("temp_max_by_dx", "What is the highest temperature recorded in each diagnosis category?",
     "SELECT primary_diagnosis_category, MAX(highest_temp_c) AS max_temp FROM patients GROUP BY 1 ORDER BY 1"),
    ("pct_stay_over_week", "What percentage of patients stayed in the ICU for more than a week?",
     "SELECT 100.0 * AVG(CASE WHEN icu_length_of_stay_days > 7 THEN 1 ELSE 0 END) AS pct_over_week FROM (SELECT DISTINCT patient_id, icu_length_of_stay_days FROM patients)"),
    ("fio2_by_day_vent", "What is the average FiO2 on each ICU day for ventilated patients?",
     "SELECT icu_day, AVG(highest_fio2_pct) AS avg_fio2 FROM patients WHERE mechanical_ventilation = 1 GROUP BY icu_day ORDER BY icu_day"),
    ("bmi_by_sex", "What is the average BMI by sex?",
     "SELECT sex, AVG(bmi) AS avg_bmi FROM (SELECT DISTINCT patient_id, sex, bmi FROM patients) GROUP BY sex ORDER BY sex"),
    ("race_counts", "How many patients are there in each race category?",
     "SELECT race, COUNT(DISTINCT patient_id) AS patients FROM patients GROUP BY race ORDER BY race"),
    ("mortality_rate_among_vent_by_sex", "Among ventilated patients, what is the mortality rate by sex?",
     "SELECT sex, 100.0 * AVG(died) AS mortality_rate FROM (SELECT patient_id, sex, MAX(in_hospital_death) AS died FROM patients GROUP BY patient_id, sex HAVING MAX(mechanical_ventilation) = 1) GROUP BY sex ORDER BY sex"),
    ("pct_gcs_below_8_any_day", "What percentage of patients had a GCS below 8 on any day?",
     "SELECT 100.0 * AVG(low) AS pct_low_gcs FROM (SELECT patient_id, MAX(CASE WHEN lowest_gcs < 8 THEN 1 ELSE 0 END) AS low FROM patients GROUP BY patient_id)"),
    ("lactate_by_outcome_daily", "What is the mean daily highest lactate for survivors and non-survivors?",
     "SELECT in_hospital_death, AVG(highest_lactate_mmol_l) AS mean_daily_lactate FROM patients GROUP BY in_hospital_death ORDER BY 1"),
    ("rate_of_vent_by_sex_days", "What is the rate of ventilation among ICU days, by sex?",
     "SELECT sex, 100.0 * AVG(mechanical_ventilation) AS vent_rate FROM patients GROUP BY sex ORDER BY sex"),
    ("recovered_share", "What proportion of patients recovered (MAP at least 65 without vasopressors on their last day)?",
     "SELECT 100.0 * AVG(rec) AS pct_recovered FROM (SELECT patient_id, arg_max(CASE WHEN lowest_map_mmhg >= 65 AND vasopressor_use = 0 THEN 1 ELSE 0 END, icu_day) AS rec FROM patients GROUP BY patient_id)"),
]

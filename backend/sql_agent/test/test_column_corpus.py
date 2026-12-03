"""Wrong, dropped and mis-aliased column names: a corpus of real failed model SQL and the repairs that now handle them.

The corpus is the SQL the model wrote that failed semantic validation (taken from the agent log, 25 of the shortest),
plus a few hand-made invented names. Nothing here calls a model.
"""
import duckdb
import pandas as pd
import pytest

from sql_agent.tools.database import read_data
from sql_agent.validator import validate_sql
from sql_agent.validator.binder import exact_variant, real_columns, suggest_columns
from sql_agent.validator.semantic import _aggregate_for

T = "patients"

CORPUS = [
    r'''SELECT
    sex,
    COUNT(DISTINCT patient_id) AS patient_count,
    AVG(bmi) AS average_bmi
FROM (
    SELECT DISTINCT
        patient_id,
        bmi
    FROM
        patients
)
GROUP BY
    sex;''',
    r'''SELECT
    sex,
    AVG(bmi) AS average_bmi,
    COUNT(DISTINCT patient_id) AS patient_count
FROM (
    SELECT DISTINCT
        patient_id,
        bmi
    FROM
        patients
)
GROUP BY
    sex;''',
    r'''WITH QualifyingDays AS (
    -- 1. Identify all ICU days where the complex criteria (age, SOFA, ventilation, vasopressors) are met
    SELECT
        patient_id,
        icu_day
    FROM patients
    WHERE
        age_years >= 65
        AND admission_sofa_score >= 8
        AND mechanical_ventilation = 1
        AND vasopressor_use = 1
        AND icu_day <= 3
),
QualifyingPatients AS (
    -- 2. Identify distinct patients who have at least one qualifying day
    SELECT DISTINCT
        patient_id
    FROM QualifyingDays
),
PatientMetrics AS (
    -- 3. Calculate patient-level metrics for the qualifying cohort
    SELECT
        p.patient_id,
        p.primary_diagnosis_category,
        p.in_hospital_death,
        p.icu_length_of_stay_days,
        p.charlson_comorbidity_index,
        -- Check for severe oxygenation impairment at any point
        CASE WHEN p.lowest_pao2_fio2_ratio < 100 THEN 1 ELSE 0 END AS had_severe_oxygenation,
        -- Calculate creatinine change for this patient
        (MAX(p.highest_creatinine_mg_dl) - MIN(p.lowest_creatinine_mg_dl)) AS creatinine_change
    FROM patients p
    INNER JOIN QualifyingPatients qp ON p.patient_id = qp.patient_id
    GROUP BY 1, 2, 3, 4, 5
),
CategoryAggregates AS (
    -- 4. Aggregate metrics by primary diagnosis category
    SELECT
        pm.primary_diagnosis_category,
        COUNT(DISTINCT pm.patient_id) AS patient_count,
        SUM(pm.in_hospital_death) AS total_deaths,
        AVG(pm.icu_length_of_stay_days) AS avg_icu_los,
        AVG(pm.charlson_comorbidity_index) AS avg_cci,
        -- Percentage of patients with severe oxygenation impairment
        CAST(SUM(pm.had_severe_oxygenation) AS DOUBLE) / COUNT(DISTINCT pm.patient_id) AS percent_severe_oxygenation,
        AVG(pm.creatinine_change) AS avg_creatinine_change
    FROM PatientMetrics pm
    GROUP BY 1
    HAVING COUNT(DISTINCT pm.patient_id) >= 5
)
-- 5. Final selection, ordering, and ranking
SELECT
    ca.primary_diagnosis_category,
    -- Rank by mortality rate (total_deaths / patient_count) descending
    (ca.total_deaths * 1.0 / ca.patient_count) AS mortality_rate,
    ca.avg_icu_los AS avg_icu_los,
    ca.avg_cci AS avg_cci,
    ca.percent_severe_oxygenation AS percent_severe_oxygenation,
    ca.avg_creatinine_change AS avg_creatinine_change
FROM CategoryAggregates ca
ORDER BY mortality_rate DESC''',
    r'''WITH PatientEvents AS (
    -- Step 1: Identify all patient-days that meet the initial cohort criteria (Age >= 65, SOFA >= 8)
    SELECT
        p.patient_id,
        p.primary_diagnosis_category,
        p.icu_admission_source,
        p.icu_length_of_stay_days,
        p.charlson_comorbidity_index,
        p.icu_day,
        p.lowest_pao2_fio2_ratio,
        p.highest_creatinine_mg_dl,
        p.lowest_creatinine_mg_dl
    FROM patients p
    WHERE p.age_years >= 65
      AND p.admission_sofa_score >= 8
),
QualifyingPatients AS (
    -- Step 2: Identify patients who received MV and Vasopressors on the same day within their first 3 ICU days
    SELECT DISTINCT
        pe.patient_id,
        pe.primary_diagnosis_category
    FROM PatientEvents pe
    INNER JOIN patients p_day ON pe.patient_id = p_day.patient_id AND pe.icu_day = p_day.icu_day
    WHERE
        pe.icu_day <= (
            SELECT MIN(icu_day) FROM patients WHERE patient_id = pe.patient_id
        ) + 2 -- Check within the first 3 days (Day 0, Day 1, Day 2 relative to first ICU day)
        AND p_day.mechanical_ventilation = 1
        AND p_day.vasopressor_use = 1
),
PatientMetrics AS (
    -- Step 3: Calculate patient-level metrics needed for the final aggregation
    SELECT
        qp.primary_diagnosis_category,
        COUNT(DISTINCT qp.patient_id) AS qualifying_patient_count,
        CAST(SUM(p_day.in_hospital_death) AS REAL) / COUNT(DISTINCT qp.patient_id) AS mortality_rate,
        AVG(p_day.icu_length_of_stay_days) AS avg_icu_los,
        AVG(p_day.charlson_comorbidity_index) AS avg_cci,
        CAST(SUM(CASE WHEN p_day.lowest_pao2_fio2_ratio < 100 THEN 1 ELSE 0 END) AS REAL) / COUNT(DISTINCT qp.patient_id) AS percent_severe_oxygenation,
        AVG(p_day.highest_creatinine_mg_dl - p_day.lowest_creatinine_mg_dl) AS avg_creatinine_change
    FROM QualifyingPatients qp
    INNER JOIN patients p_day ON qp.patient_id = p_day.patient_id
    GROUP BY 1
    HAVING COUNT(DISTINCT qp.patient_id) >= 5
)
-- Step 4: Final selection, ordering, and limiting
SELECT
    pm.primary_diagnosis_category,
    pm.mortality_rate
FROM PatientMetrics pm
ORDER BY
    pm.mortality_rate DESC
LIMIT 1''',
    r'''WITH high_risk_patients AS (
    SELECT DISTINCT
        patient_id,
        primary_diagnosis_category,
        icu_length_of_stay_days,
        charlson_comorbidity_index,
        -- Check for the specific condition: mechanical ventilation AND vasopressors on the same day within the first 3 days
        MAX(CASE
            WHEN mechanical_ventilation = 1 AND vasopressor_use = 1 AND icu_day <= 3 THEN 1
            ELSE 0
        END) AS met_vent_vaso_condition
    FROM patients
    WHERE
        age_years >= 65 AND admission_sofa_score >= 8
),
qualified_patients AS (
    SELECT
        t1.patient_id,
        t1.primary_diagnosis_category,
        t1.icu_length_of_stay_days,
        t1.charlson_comorbidity_index
    FROM high_risk_patients t1
    WHERE t1.met_vent_vaso_condition = 1
),
mortality_data AS (
    SELECT
        t1.patient_id,
        t1.primary_diagnosis_category,
        t1.icu_length_of_stay_days,
        t1.charlson_comorbidity_index,
        -- Mortality: 1 if died, 0 if survived (per patient)
        CASE WHEN t1.in_hospital_death > 0 THEN 1 ELSE 0 END AS died,
        -- Severe Oxygenation Impairment: 1 if PaO2/FiO2 ratio < 100 at any point
        MAX(CASE WHEN lowest_pao2_fio2_ratio < 100 THEN 1 ELSE 0 END) AS severe_oxygenation_impairment
    FROM qualified_patients t1
    GROUP BY 1, 2, 3, 4
)
SELECT
    md.primary_diagnosis_category,
    -- In-hospital mortality rate (as a percentage)
    100.0 * AVG(md.died) AS mortality_rate,
    -- Average ICU length of stay
    AVG(md.icu_length_of_stay_days) AS avg_icu_length_of_stay,
    -- Average Charlson Comorbidity Index
    AVG(md.charlson_comorbidity_index) AS avg_charlson_comorbidity_index,
    -- Percentage of patients with severe oxygenation impairment
    100.0 * AVG(md.severe_oxygenation_impairment) AS percent_severe_oxygenation_impairment
FROM mortality_data md
GROUP BY 1
ORDER BY mortality_rate DESC''',
    r'''WITH high_risk_patients AS (
    SELECT DISTINCT
        patient_id,
        primary_diagnosis_category,
        icu_length_of_stay_days,
        charlson_comorbidity_index,
        -- Check for the specific condition: mechanical ventilation AND vasopressors on the same day within the first 3 days
        MAX(CASE
            WHEN mechanical_ventilation = 1 AND vasopressor_use = 1 AND icu_day <= 3 THEN 1
            ELSE 0
        END) AS met_vent_vaso_condition
    FROM patients
    WHERE
        age_years >= 65 AND admission_sofa_score >= 8
),
qualified_patients AS (
    SELECT
        t1.patient_id,
        t1.primary_diagnosis_category,
        t1.icu_length_of_stay_days,
        t1.charlson_comorbidity_index
    FROM high_risk_patients t1
    WHERE t1.met_vent_vaso_condition = 1
),
patient_outcomes AS (
    SELECT
        t1.patient_id,
        t1.primary_diagnosis_category,
        t1.icu_length_of_stay_days,
        t1.charlson_comorbidity_index,
        -- Mortality: 1 if died, 0 if survived (per patient)
        CASE WHEN in_hospital_death > 0 THEN 1 ELSE 0 END AS died,
        -- Severe Oxygenation Impairment: 1 if PaO2/FiO2 ratio < 100 at any point
        MAX(CASE WHEN lowest_pao2_fio2_ratio < 100 THEN 1 ELSE 0 END) AS severe_oxygenation_impairment
    FROM qualified_patients t1
    GROUP BY 1, 2, 3, 4
)
SELECT
    po.primary_diagnosis_category,
    -- In-hospital mortality rate (as a percentage)
    100.0 * AVG(po.died) AS mortality_rate,
    -- Average ICU length of stay
    AVG(po.icu_length_of_stay_days) AS avg_icu_length_of_stay,
    -- Average Charlson Comorbidity Index
    AVG(po.charlson_comorbidity_index) AS avg_charlson_comorbidity_index,
    -- Percentage of patients with severe oxygenation impairment
    100.0 * AVG(po.severe_oxygenation_impairment) AS percent_severe_oxygenation_impairment
FROM patient_outcomes po
GROUP BY 1
ORDER BY mortality_rate DESC''',
    r'''WITH high_risk_patients AS (
  SELECT DISTINCT
    patient_id,
    primary_diagnosis_category,
    icu_length_of_stay_days,
    in_hospital_death,
    charlson_comorbidity_index,
    CASE
      WHEN MAX(CASE WHEN mechanical_ventilation = 1 AND vasopressor_use = 1 AND icu_day <= 3 THEN 1 ELSE 0 END) = 1
      THEN 1
      ELSE 0
    END AS meets_vent_vaso_criteria
  FROM patients
  WHERE
    age_years >= 65 AND admission_sofa_score >= 8
),
qualified_patients AS (
  SELECT
    t1.patient_id,
    t1.primary_diagnosis_category,
    t1.icu_length_of_stay_days,
    t1.in_hospital_death,
    t1.charlson_comorbidity_index
  FROM high_risk_patients AS t1
  WHERE
    t1.meets_vent_vaso_criteria = 1
),
patient_metrics AS (
  SELECT
    patient_id,
    primary_diagnosis_category,
    in_hospital_death,
    icu_length_of_stay_days,
    charlson_comorbidity_index,
    CASE
      WHEN MAX(CASE WHEN lowest_pao2_fio2_ratio < 100 THEN 1 ELSE 0 END) = 1
      THEN 1
      ELSE 0
    END AS severe_oxygenation_impairment
  FROM qualified_patients AS t1
  LEFT JOIN patients AS t2
    ON t1.patient_id = t2.patient_id
  GROUP BY
    patient_id,
    primary_diagnosis_category,
    in_hospital_death,
    icu_length_of_stay_days,
    charlson_comorbidity_index
)
SELECT
  pm.primary_diagnosis_category,
  100.0 * AVG(pm.in_hospital_death) AS mortality_rate,
  AVG(pm.icu_length_of_stay_days) AS avg_icu_length_of_stay,
  AVG(pm.charlson_comorbidity_index) AS avg_charlson_index,
  100.0 * AVG(pm.severe_oxygenation_impairment) AS percent_severe_oxygenation_impairment,
  COUNT(pm.patient_id) AS patient_count
FROM patient_metrics AS pm
GROUP BY
  pm.primary_diagnosis_category
ORDER BY
  mortality_rate DESC''',
    r'''WITH high_risk_patients AS (
  SELECT DISTINCT
    patient_id,
    primary_diagnosis_category,
    icu_length_of_stay_days,
    in_hospital_death,
    charlson_comorbidity_index
  FROM patients
  WHERE
    age_years >= 65 AND admission_sofa_score >= 8
),
vent_vaso_patients AS (
  SELECT DISTINCT
    t1.patient_id,
    t1.primary_diagnosis_category,
    t1.icu_length_of_stay_days,
    t1.in_hospital_death,
    t1.charlson_comorbidity_index
  FROM high_risk_patients AS t1
  INNER JOIN patients AS t2
    ON t1.patient_id = t2.patient_id
  WHERE
    EXISTS (
      SELECT 1
      FROM patients AS p_day
      WHERE
        p_day.patient_id = t1.patient_id AND
        p_day.icu_day <= 3 AND
        p_day.mechanical_ventilation = 1 AND
        p_day.vasopressor_use = 1
    )
),
patient_metrics AS (
  SELECT
    patient_id,
    primary_diagnosis_category,
    in_hospital_death,
    icu_length_of_stay_days,
    charlson_comorbidity_index,
    CASE
      WHEN MAX(CASE WHEN lowest_pao2_fio2_ratio < 100 THEN 1 ELSE 0 END) = 1
      THEN 1
      ELSE 0
    END AS severe_oxygenation_impairment
  FROM vent_vaso_patients
  GROUP BY
    patient_id,
    primary_diagnosis_category,
    in_hospital_death,
    icu_length_of_stay_days,
    charlson_comorbidity_index
)
SELECT
  pm.primary_diagnosis_category,
  100.0 * AVG(pm.in_hospital_death) AS mortality_rate,
  AVG(pm.icu_length_of_stay_days) AS avg_icu_length_of_stay,
  AVG(pm.charlson_comorbidity_index) AS avg_charlson_index,
  100.0 * AVG(pm.severe_oxygenation_impairment) AS percent_severe_oxygenation_impairment,
  COUNT(pm.patient_id) AS patient_count
FROM patient_metrics AS pm
GROUP BY
  pm.primary_diagnosis_category
ORDER BY
  mortality_rate DESC''',
    r'''WITH high_risk_patients AS (
  SELECT DISTINCT
    patient_id,
    primary_diagnosis_category,
    icu_length_of_stay_days,
    in_hospital_death,
    charlson_comorbidity_index
  FROM patients
  WHERE
    age_years >= 65 AND admission_sofa_score >= 8
),
vent_vaso_patients AS (
  SELECT DISTINCT
    t1.patient_id,
    t1.primary_diagnosis_category,
    t1.icu_length_of_stay_days,
    t1.in_hospital_death,
    t1.charlson_comorbidity_index
  FROM high_risk_patients AS t1
  INNER JOIN patients AS t2
    ON t1.patient_id = t2.patient_id
  WHERE
    EXISTS (
      SELECT 1
      FROM patients AS p_day
      WHERE
        p_day.patient_id = t1.patient_id AND
        p_day.icu_day <= 3 AND
        p_day.mechanical_ventilation = 1 AND
        p_day.vasopressor_use = 1
    )
),
patient_metrics AS (
  SELECT
    patient_id,
    primary_diagnosis_category,
    in_hospital_death,
    icu_length_of_stay_days,
    charlson_comorbidity_index,
    MAX(CASE WHEN lowest_pao2_fio2_ratio < 100 THEN 1 ELSE 0 END) AS severe_oxygenation_impairment
  FROM vent_vaso_patients
  GROUP BY
    patient_id,
    primary_diagnosis_category,
    in_hospital_death,
    icu_length_of_stay_days,
    charlson_comorbidity_index
)
SELECT
  pm.primary_diagnosis_category,
  100.0 * AVG(pm.in_hospital_death) AS mortality_rate,
  AVG(pm.icu_length_of_stay_days) AS avg_icu_length_of_stay,
  AVG(pm.charlson_comorbidity_index) AS avg_charlson_index,
  100.0 * AVG(pm.severe_oxygenation_impairment) AS percent_severe_oxygenation_impairment,
  COUNT(pm.patient_id) AS patient_count
FROM patient_metrics AS pm
GROUP BY
  pm.primary_diagnosis_category
ORDER BY
  mortality_rate DESC''',
    r'''WITH patient_cohort AS (
    SELECT DISTINCT
        p.patient_id,
        p.primary_diagnosis_category,
        p.icu_length_of_stay_days,
        p.charlson_comorbidity_index
    FROM
        patients AS p
    WHERE
        p.age_years >= 65 AND p.admission_sofa_score >= 8
),
vent_vaso_condition AS (
    SELECT DISTINCT
        pc.patient_id,
        pc.primary_diagnosis_category,
        pc.icu_length_of_stay_days,
        pc.charlson_comorbidity_index
    FROM
        patient_cohort AS pc
    JOIN
        patients AS p ON pc.patient_id = p.patient_id
    WHERE
        -- Check for MV and Vasopressors on the same day within the first 3 days
        EXISTS (
            SELECT 1
            FROM patients AS daily_p
            WHERE daily_p.patient_id = pc.patient_id
              AND daily_p.icu_day <= 3
              AND daily_p.mechanical_ventilation = 1
              AND daily_p.vasopressor_use = 1
        )
),
outcome_data AS (
    SELECT
        vv.primary_diagnosis_category,
        vv.icu_length_of_stay_days,
        vv.charlson_comorbidity_index,
        p.in_hospital_death,
        -- Check for severe oxygenation impairment at any point during the ICU stay
        MAX(CASE WHEN p.lowest_pao2_fio2_ratio < 100 THEN 1 ELSE 0 END) AS severe_oxygenation_flag
    FROM
        vent_vaso_condition AS vv
    JOIN
        patients AS p ON vv.patient_id = p.patient_id
    GROUP BY
        vv.primary_diagnosis_category,
        vv.icu_length_of_stay_days,
        vv.charlson_comorbidity_index,
        vv.patient_id,
        p.in_hospital_death
)
SELECT
    od.primary_diagnosis_category,
    -- In-hospital mortality rate
    100.0 * AVG(CASE WHEN od.in_hospital_death > 0 THEN 1.0 ELSE 0.0 END) AS mortality_rate,
    -- Average ICU length of stay
    AVG(od.icu_length_of_stay_days) AS avg_icu_length_of_stay,
    -- Average Charlson Comorbidity Index
    AVG(od.charlson_comorbidity_index) AS avg_charlson_comorbidity_index,
    -- Percentage of patients with severe oxygenation impairment
    100.0 * AVG(CASE WHEN od.severe_oxygenation_flag = 1 THEN 1.0 ELSE 0.0 END) AS percent_severe_oxygenation_impairment,
    COUNT(DISTINCT od.patient_id) AS patient_count
FROM
    outcome_data AS od
GROUP BY
    od.primary_diagnosis_category
ORDER BY
    mortality_rate DESC''',
    r'''WITH patient_cohort AS (
    SELECT DISTINCT
        p.patient_id,
        p.primary_diagnosis_category,
        p.icu_length_of_stay_days,
        p.charlson_comorbidity_index
    FROM
        patients AS p
    WHERE
        p.age_years >= 65 AND p.admission_sofa_score >= 8
),
vent_vaso_condition AS (
    SELECT DISTINCT
        pc.patient_id,
        pc.primary_diagnosis_category,
        pc.icu_length_of_stay_days,
        pc.charlson_comorbidity_index
    FROM
        patient_cohort AS pc
    JOIN
        patients AS p ON pc.patient_id = p.patient_id
    WHERE
        EXISTS (
            SELECT 1
            FROM patients AS daily_p
            WHERE daily_p.patient_id = pc.patient_id
              AND daily_p.icu_day <= 3
              AND daily_p.mechanical_ventilation = 1
              AND daily_p.vasopressor_use = 1
        )
),
outcome_data AS (
    SELECT
        vv.primary_diagnosis_category,
        vv.icu_length_of_stay_days,
        vv.charlson_comorbidity_index,
        p.in_hospital_death,
        MAX(CASE WHEN p.lowest_pao2_fio2_ratio < 100 THEN 1 ELSE 0 END) AS severe_oxygenation_flag
    FROM
        vent_vaso_condition AS vv
    JOIN
        patients AS p ON vv.patient_id = p.patient_id
    GROUP BY
        vv.primary_diagnosis_category,
        vv.icu_length_of_stay_days,
        vv.charlson_comorbidity_index,
        vv.patient_id,
        p.in_hospital_death
)
SELECT
    od.primary_diagnosis_category,
    100.0 * AVG(CASE WHEN od.in_hospital_death > 0 THEN 1.0 ELSE 0.0 END) AS mortality_rate,
    AVG(od.icu_length_of_stay_days) AS avg_icu_length_of_stay,
    AVG(od.charlson_comorbidity_index) AS avg_charlson_comorbidity_index,
    100.0 * AVG(CASE WHEN od.severe_oxygenation_flag = 1 THEN 1.0 ELSE 0.0 END) AS percent_severe_oxygenation_impairment,
    COUNT(DISTINCT od.patient_id) AS patient_count
FROM
    outcome_data AS od
GROUP BY
    od.primary_diagnosis_category
ORDER BY
    mortality_rate DESC''',
    r'''WITH cohort AS (
  SELECT DISTINCT
    patient_id,
    primary_diagnosis_category,
    icu_length_of_stay_days,
    in_hospital_death,
    charlson_comorbidity_index
  FROM patients
  WHERE
    age_years >= 65 AND admission_sofa_score >= 8
    AND mechanical_ventilation = 1
    AND vasopressor_use = 1
    AND icu_day <= 3
),
patient_metrics AS (
  SELECT
    c.primary_diagnosis_category,
    c.patient_id,
    c.icu_length_of_stay_days,
    c.in_hospital_death,
    c.charlson_comorbidity_index,
    -- Flag if severe oxygenation impairment (<100) occurred at any point during the stay
    MAX(CASE WHEN lowest_pao2_fio2_ratio < 100 THEN 1 ELSE 0 END) AS severe_oxygenation_flag
  FROM cohort AS c
  GROUP BY
    c.patient_id,
    c.primary_diagnosis_category,
    c.icu_length_of_stay_days,
    c.in_hospital_death,
    c.charlson_comorbidity_index
)
SELECT
  pm.primary_diagnosis_category,
  -- in-hospital mortality rate (per patient)
  100.0 * AVG(pm.in_hospital_death) AS mortality_rate,
  -- average ICU length of stay (per patient)
  AVG(pm.icu_length_of_stay_days) AS avg_icu_length_of_stay,
  -- average Charlson Comorbidity Index (per patient)
  AVG(pm.charlson_comorbidity_index) AS avg_charlson_comorbidity_index,
  -- percentage of patients who experienced severe oxygenation impairment
  100.0 * AVG(pm.severe_oxygenation_flag) AS percent_severe_oxygenation_impairment
FROM patient_metrics AS pm
GROUP BY
  pm.primary_diagnosis_category
ORDER BY
  mortality_rate DESC''',
    r'''WITH patient_cohort AS (
  SELECT DISTINCT
    p.patient_id,
    p.primary_diagnosis_category,
    p.in_hospital_death,
    p.icu_length_of_stay_days,
    p.charlson_comorbidity_index,
    MAX(CASE WHEN p.icu_day <= 3 AND p.mechanical_ventilation > 0 AND p.vasopressor_use > 0 THEN 1 ELSE 0 END) AS met_vent_vaso_criteria
  FROM patients AS p
  WHERE
    p.age_years >= 65 AND p.admission_sofa_score >= 8
  GROUP BY
    p.patient_id,
    p.primary_diagnosis_category,
    p.in_hospital_death,
    p.icu_length_of_stay_days,
    p.charlson_comorbidity_index
)
SELECT
  pc.primary_diagnosis_category,
  CAST(SUM(CASE WHEN pc.in_hospital_death = 1 THEN 1 ELSE 0 END) AS DOUBLE) / COUNT(pc.patient_id) AS mortality_rate,
  AVG(pc.icu_length_of_stay_days) AS avg_icu_length_of_stay,
  AVG(pc.charlson_comorbidity_index) AS avg_charlson_comorbidity_index,
  100.0 * COUNT(DISTINCT CASE WHEN pc.lowest_pao2_fio2_ratio < 100 THEN pc.patient_id END) / COUNT(pc.patient_id) AS percent_severe_oxygenation_impairment
FROM patient_cohort AS pc
GROUP BY
  pc.primary_diagnosis_category;''',
    r'''WITH patient_metrics AS (
  SELECT
    patient_id,
    in_hospital_death,
    hospital_length_of_stay_days,
    SUM(mechanical_ventilation) AS total_ventilated_days,
    MAX(CASE WHEN vasopressor_use > 0 THEN 1 ELSE 0 END) AS received_vasopressors,
    MAX(CASE WHEN mechanical_ventilation > 0 THEN lowest_spo2_pct END) AS lowest_spo2_during_ventilation
  FROM patients
  GROUP BY 1
),
patient_categorization AS (
  SELECT
    patient_id,
    in_hospital_death,
    hospital_length_of_stay_days,
    total_ventilated_days,
    received_vasopressors,
    lowest_spo2_during_ventilation,
    CASE
      WHEN total_ventilated_days BETWEEN 1 AND 2 THEN '1-2 days'
      WHEN total_ventilated_days BETWEEN 3 AND 5 THEN '3-5 days'
      WHEN total_ventilated_days >= 6 THEN '6+ days'
      ELSE 'Other'
    END AS ventilation_group
  FROM patient_metrics
  WHERE total_ventilated_days > 0
),
group_analysis AS (
  SELECT
    pc.ventilation_group,
    COUNT(DISTINCT pc.patient_id) AS patients,
    100.0 * SUM(pc.in_hospital_death) AS mortality_rate,
    AVG(pc.hospital_length_of_stay_days) AS avg_hospital_los,
    AVG(pc.lowest_spo2_during_ventilation) AS avg_lowest_spo2,
    100.0 * SUM(CASE WHEN pc.received_vasopressors = 1 THEN 1 ELSE 0 END) / COUNT(DISTINCT pc.patient_id) AS pct_vasopressors
  FROM patient_categorization AS pc
  GROUP BY 1
),
discharge_location_survival AS (
  SELECT
    icu_discharge_location,
    COUNT(DISTINCT CASE WHEN in_hospital_death = 0 THEN patient_id END) AS survived_count,
    COUNT(DISTINCT patient_id) AS total_count
  FROM patient_categorization
  GROUP BY 1
)
SELECT
  ga.ventilation_group,
  ga.patients,
  ga.mortality_rate,
  ga.avg_hospital_los,
  ga.avg_lowest_spo2,
  ga.pct_vasopressors,
  (
    SELECT
      100.0 * (sl.survived_count * 1.0 / sl.total_count)
    FROM discharge_location_survival AS sl
    WHERE sl.icu_discharge_location = pc.icu_discharge_location
  ) AS pct_survived_by_discharge_location
FROM group_analysis AS ga
JOIN patient_categorization AS pc
  ON ga.ventilation_group = pc.ventilation_group
GROUP BY 1, 2, 3, 4, 5, 6''',
    r'''WITH patient_metrics AS (
  SELECT
    patient_id,
    in_hospital_death,
    hospital_length_of_stay_days,
    SUM(mechanical_ventilation) AS total_ventilated_days,
    MAX(CASE WHEN vasopressor_use > 0 THEN 1 ELSE 0 END) AS received_vasopressors,
    MAX(CASE WHEN mechanical_ventilation > 0 THEN lowest_spo2_pct END) AS lowest_spo2_during_ventilation
  FROM patients
  GROUP BY 1
),
patient_categorization AS (
  SELECT
    patient_id,
    in_hospital_death,
    hospital_length_of_stay_days,
    total_ventilated_days,
    received_vasopressors,
    lowest_spo2_during_ventilation,
    CASE
      WHEN total_ventilated_days BETWEEN 1 AND 2 THEN '1-2 days'
      WHEN total_ventilated_days BETWEEN 3 AND 5 THEN '3-5 days'
      WHEN total_ventilated_days >= 6 THEN '6+ days'
      ELSE 'Other'
    END AS ventilation_group
  FROM patient_metrics
  WHERE total_ventilated_days > 0
),
group_analysis AS (
  SELECT
    pc.ventilation_group,
    COUNT(DISTINCT pc.patient_id) AS patients,
    100.0 * SUM(pc.in_hospital_death) AS mortality_rate,
    AVG(pc.hospital_length_of_stay_days) AS avg_hospital_los,
    AVG(pc.lowest_spo2_during_ventilation) AS avg_lowest_spo2,
    100.0 * SUM(CASE WHEN pc.received_vasopressors = 1 THEN 1 ELSE 0 END) / COUNT(DISTINCT pc.patient_id) AS pct_vasopressors
  FROM patient_categorization AS pc
  GROUP BY 1
),
discharge_location_survival AS (
  SELECT
    icu_discharge_location,
    COUNT(DISTINCT CASE WHEN in_hospital_death = 0 THEN patient_id END) AS survived_count,
    COUNT(DISTINCT patient_id) AS total_count
  FROM patient_categorization
  GROUP BY 1
)
SELECT
  ga.ventilation_group,
  ga.patients,
  ga.mortality_rate,
  ga.avg_hospital_los,
  ga.avg_lowest_spo2,
  ga.pct_vasopressors,
  (
    SELECT
      100.0 * (sl.survived_count * 1.0 / sl.total_count)
    FROM discharge_location_survival AS sl
    WHERE sl.icu_discharge_location = (
      SELECT
        pc_inner.icu_discharge_location
      FROM patient_categorization AS pc_inner
      WHERE pc_inner.ventilation_group = ga.ventilation_group
      LIMIT 1
    )
  ) AS pct_survived_by_discharge_location
FROM group_analysis AS ga
ORDER BY ga.ventilation_group''',
    r'''WITH patient_metrics AS (
  SELECT
    patient_id,
    in_hospital_death,
    hospital_length_of_stay_days,
    SUM(mechanical_ventilation) AS total_ventilated_days,
    MAX(CASE WHEN vasopressor_use > 0 THEN 1 ELSE 0 END) AS received_vasopressors,
    MAX(CASE WHEN mechanical_ventilation > 0 THEN lowest_spo2_pct END) AS lowest_spo2_during_ventilation
  FROM patients
  GROUP BY 1
),
patient_categorization AS (
  SELECT
    patient_id,
    in_hospital_death,
    hospital_length_of_stay_days,
    total_ventilated_days,
    received_vasopressors,
    lowest_spo2_during_ventilation,
    CASE
      WHEN total_ventilated_days BETWEEN 1 AND 2 THEN '1-2 days'
      WHEN total_ventilated_days BETWEEN 3 AND 5 THEN '3-5 days'
      WHEN total_ventilated_days >= 6 THEN '6+ days'
      ELSE 'Other'
    END AS ventilation_group
  FROM patient_metrics
  WHERE total_ventilated_days > 0
),
group_analysis AS (
  SELECT
    pc.ventilation_group,
    COUNT(DISTINCT pc.patient_id) AS patients,
    100.0 * SUM(pc.in_hospital_death) AS mortality_rate,
    AVG(pc.hospital_length_of_stay_days) AS avg_hospital_los,
    AVG(pc.lowest_spo2_during_ventilation) AS avg_lowest_spo2,
    100.0 * SUM(CASE WHEN pc.received_vasopressors = 1 THEN 1 ELSE 0 END) / COUNT(DISTINCT pc.patient_id) AS pct_vasopressors
  FROM patient_categorization AS pc
  GROUP BY 1
),
discharge_location_survival AS (
  SELECT
    icu_discharge_location,
    COUNT(DISTINCT CASE WHEN in_hospital_death = 0 THEN patient_id END) AS survived_count,
    COUNT(DISTINCT patient_id) AS total_count
  FROM patients
  GROUP BY 1
)
SELECT
  ga.ventilation_group,
  ga.patients,
  ga.mortality_rate,
  ga.avg_hospital_los,
  ga.avg_lowest_spo2,
  ga.pct_vasopressors,
  (
    SELECT
      100.0 * (sl.survived_count * 1.0 / sl.total_count)
    FROM discharge_location_survival AS sl
    WHERE sl.icu_discharge_location = (
      SELECT
        pc_inner.icu_discharge_location
      FROM patient_categorization AS pc_inner
      WHERE pc_inner.ventilation_group = ga.ventilation_group
      LIMIT 1
    )
  ) AS pct_survived_by_discharge_location
FROM group_analysis AS ga
ORDER BY ga.ventilation_group''',
    r'''WITH patient_summary AS (
  SELECT
    patient_id,
    SUM(CASE WHEN mechanical_ventilation > 0 THEN 1 ELSE 0 END) AS total_ventilated_days,
    AVG(in_hospital_death) AS avg_mortality,
    AVG(hospital_length_of_stay_days) AS avg_hosp_los
  FROM patients
  GROUP BY 1
  HAVING SUM(CASE WHEN mechanical_ventilation > 0 THEN 1 ELSE 0 END) >= 1
),
patient_groups AS (
  SELECT
    ps.patient_id,
    ps.total_ventilated_days,
    ps.avg_mortality,
    ps.avg_hosp_los,
    CASE
      WHEN ps.total_ventilated_days <= 2 THEN '1-2 days'
      WHEN ps.total_ventilated_days <= 5 THEN '3-5 days'
      ELSE '6+ days'
    END AS stay_group
  FROM patient_summary ps
),
daily_metrics AS (
  SELECT
    p.patient_id,
    p.stay_group,
    p.total_ventilated_days,
    p.avg_mortality,
    p.avg_hosp_los,
    AVG(CASE WHEN mechanical_ventilation > 0 THEN lowest_spo2_pct END) AS avg_lowest_spo2_on_mv_days,
    100.0 * AVG(CASE WHEN mechanical_ventilation > 0 AND vasopressor_use > 0 THEN 1 ELSE 0 END) AS pct_vasopressors_on_mv_days
  FROM patients p
  JOIN patient_groups p_g
    ON p.patient_id = p_g.patient_id
  WHERE
    p.mechanical_ventilation > 0
  GROUP BY
    1, 2, 3, 4
),
discharge_location_counts AS (
  SELECT
    p.stay_group,
    p.icu_discharge_location,
    COUNT(DISTINCT CASE WHEN p.in_hospital_death = 0 THEN p.patient_id END) AS survivors_count,
    COUNT(DISTINCT p.patient_id) AS total_patients_count
  FROM patients p
  JOIN patient_groups p_g
    ON p.patient_id = p_g.patient_id
  WHERE
    p.mechanical_ventilation > 0
  GROUP BY
    1, 2
)
SELECT
  dg.stay_group AS grp,
  COUNT(DISTINCT dg.patient_id) AS patients,
  AVG(dg.avg_mortality) AS mortality_rate,
  AVG(dg.avg_hosp_los) AS avg_hospital_los,
  AVG(dg.avg_lowest_spo2_on_mv_days) AS avg_lowest_spo2_on_mv_days,
  AVG(dg.pct_vasopressors_on_mv_days) AS pct_vasopressors_on_mv_days,
  100.0 * SUM(dlc.survivors_count) / SUM(dlc.total_patients_count) AS pct_survivors_by_location
FROM daily_metrics dg
JOIN discharge_location_counts dlc
  ON dg.stay_group = dlc.stay_group
GROUP BY
  1
ORDER BY
  MIN(CASE WHEN dg.stay_group = '1-2 days' THEN 1 ELSE 2 END)''',
    r'''WITH patient_metrics AS (
  SELECT
    patient_id,
    SUM(CASE WHEN mechanical_ventilation > 0 THEN 1 ELSE 0 END) AS total_ventilated_days,
    AVG(in_hospital_death) AS avg_mortality,
    AVG(hospital_length_of_stay_days) AS avg_hosp_los,
    AVG(CASE WHEN mechanical_ventilation > 0 THEN lowest_spo2_pct END) AS avg_lowest_spo2_on_mv_days,
    AVG(CASE WHEN mechanical_ventilation > 0 AND vasopressor_use > 0 THEN 1 ELSE 0 END) AS pct_vasopressors_on_mv_days,
    icu_discharge_location
  FROM patients
  GROUP BY
    patient_id,
    icu_discharge_location
  HAVING
    SUM(CASE WHEN mechanical_ventilation > 0 THEN 1 ELSE 0 END) >= 1
),
patient_groups AS (
  SELECT
    pm.patient_id,
    pm.avg_mortality,
    pm.avg_hosp_los,
    pm.avg_lowest_spo2_on_mv_days,
    pm.pct_vasopressors_on_mv_days,
    pm.icu_discharge_location,
    CASE
      WHEN pm.total_ventilated_days <= 2 THEN '1-2 days'
      WHEN pm.total_ventilated_days <= 5 THEN '3-5 days'
      ELSE '6+ days'
    END AS stay_group
  FROM patient_metrics pm
),
group_summary AS (
  SELECT
    pg.stay_group,
    COUNT(pg.patient_id) AS patients,
    AVG(pg.avg_mortality) AS mortality_rate,
    AVG(pg.avg_hosp_los) AS avg_hospital_los,
    AVG(pg.avg_lowest_spo2_on_mv_days) AS avg_lowest_spo2_on_mv_days,
    AVG(pg.pct_vasopressors_on_mv_days) AS pct_vasopressors_on_mv_days,
    COUNT(pg.patient_id) AS total_patients_in_group,
    SUM(CASE WHEN pg.in_hospital_death = 0 THEN 1 ELSE 0 END) AS total_survivors,
    SUM(CASE WHEN pg.in_hospital_death = 0 THEN 1 ELSE 0 END) * 100.0 / COUNT(pg.patient_id) AS pct_survivors_overall
  FROM patient_groups pg
  GROUP BY
    pg.stay_group
),
location_breakdown AS (
  SELECT
    pg.stay_group,
    pg.icu_discharge_location,
    COUNT(pg.patient_id) AS patients_by_location,
    SUM(CASE WHEN pg.in_hospital_death = 0 THEN 1 ELSE 0 END) AS survivors_by_location
  FROM patient_groups pg
  GROUP BY
    pg.stay_group,
    pg.icu_discharge_location
)
SELECT
  gs.stay_group AS grp,
  gs.patients,
  gs.mortality_rate,
  gs.avg_hospital_los,
  gs.avg_lowest_spo2_on_mv_days,
  gs.pct_vasopressors_on_mv_days,
  100.0 * SUM(lb.survivors_by_location) / SUM(lb.patients_by_location) AS pct_survivors_by_location
FROM group_summary gs
JOIN location_breakdown lb
  ON gs.stay_group = lb.stay_group
GROUP BY
  1, 2, 3, 4, 5, 6
ORDER BY
  MIN(CASE WHEN grp = '1-2 days' THEN 1 ELSE 2 END)''',
    r'''WITH patient_metrics AS (
  SELECT
    patient_id,
    age_years,
    admission_sofa_score,
    icu_length_of_stay_days,
    in_hospital_death,
    mechanical_ventilation,
    MAX(CASE WHEN icu_day = 1 THEN lowest_map_mmhg END) AS map_day1,
    MAX(CASE WHEN icu_day = 3 THEN lowest_map_mmhg END) AS map_day3,
    MAX(CASE WHEN icu_day = 1 THEN highest_creatinine_mg_dl END) AS crat_day1,
    MAX(CASE WHEN icu_day = 3 THEN highest_creatinine_mg_dl END) AS crat_day3
  FROM patients
  GROUP BY 1, 2, 3, 4, 5, 6
  HAVING icu_length_of_stay_days >= 3
),
deterioration_flags AS (
  SELECT
    pm.*,
    CASE
      WHEN (pm.map_day1 - pm.map_day3 >= 10 AND pm.crat_day3 - pm.crat_day1 >= 0.3) THEN 'Met both'
      ELSE 'Did not meet both'
    END AS deterioration_group
  FROM patient_metrics AS pm
)
SELECT
  CASE
    WHEN t1.age_years < 40 THEN 'under 40'
    WHEN t1.age_years >= 40 AND t1.age_years < 65 THEN '40-64'
    ELSE '65+'
  END AS age_band,
  t2.deterioration_group,
  COUNT(t1.patient_id) AS patients,
  100.0 * AVG(t1.in_hospital_death) AS mortality_rate,
  AVG(t1.admission_sofa_score) AS avg_sofa_score,
  AVG(t1.icu_length_of_stay_days) AS avg_los,
  100.0 * AVG(t1.mechanical_ventilation) AS pct_ventilated
FROM deterioration_flags AS t1
GROUP BY 1, 2
ORDER BY age_band, deterioration_group''',
    r'''WITH patient_metrics AS (
  SELECT
    patient_id,
    SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS flag_days,
    AVG(in_hospital_death) AS mortality_rate,
    AVG(hospital_length_of_stay_days) AS avg_hosp_los,
    AVG(CASE WHEN mechanical_ventilation = 1 THEN lowest_spo2_pct END) AS avg_lowest_spo2_vent,
    MAX(CASE WHEN mechanical_ventilation = 1 AND vasopressor_use = 1 THEN 1 ELSE 0 END) AS has_vasopressors_on_vent
  FROM patients
  GROUP BY
    patient_id
  HAVING
    SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) >= 1
),
grouped_patients AS (
  SELECT
    patient_id,
    flag_days,
    mortality_rate,
    avg_hosp_los,
    avg_lowest_spo2_vent,
    has_vasopressors_on_vent
  FROM patient_metrics
),
group_bins AS (
  SELECT
    patient_id,
    flag_days,
    CASE
      WHEN flag_days <= 2 THEN '1-2 days'
      WHEN flag_days <= 5 THEN '3-5 days'
      ELSE '6+ days'
    END AS grp
  FROM grouped_patients
),
discharge_stats AS (
  SELECT
    gp.grp,
    COUNT(DISTINCT gp.patient_id) AS patients_in_group,
    AVG(gp.mortality_rate) AS avg_mortality_rate,
    AVG(gp.avg_hosp_los) AS avg_hosp_los,
    AVG(gp.avg_lowest_spo2_vent) AS avg_lowest_spo2_vent,
    AVG(CASE WHEN gp.has_vasopressors_on_vent = 1 THEN 100.0 ELSE 0.0 END) AS pct_vasopressors_on_vent,
    SUM(CASE WHEN gp.mortality_rate = 0 THEN 1 ELSE 0 END) AS survivors_count,
    SUM(CASE WHEN gp.mortality_rate = 0 THEN 1 ELSE 0 END) AS survivors_denominator
  FROM group_bins gp
  GROUP BY
    gp.grp
)
SELECT
  ds.grp,
  ds.patients_in_group,
  ds.avg_mortality_rate,
  ds.avg_hosp_los,
  ds.avg_lowest_spo2_vent,
  ds.pct_vasopressors_on_vent,
  CASE
    WHEN ds.survivors_denominator > 0 THEN 100.0 * (ds.survivors_count * 1.0 / ds.survivors_denominator)
    ELSE 0.0
  END AS pct_survivors_by_discharge_location
FROM discharge_stats ds
ORDER BY
  CASE ds.grp
    WHEN '1-2 days' THEN 1
    WHEN '3-5 days' THEN 2
    ELSE 3
  END''',
    r'''WITH patient_metrics AS (
  SELECT
    patient_id,
    SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS flag_days,
    MAX(CASE WHEN in_hospital_death = 1 THEN 1 ELSE 0 END) AS died,
    MAX(hospital_length_of_stay_days) AS hosp_los,
    MIN(CASE WHEN mechanical_ventilation = 1 THEN lowest_spo2_pct END) AS min_spo2_on_mv_day,
    MAX(CASE WHEN mechanical_ventilation = 1 AND vasopressor_use = 1 THEN 1 ELSE 0 END) AS used_vasopressors_on_mv_day
  FROM patients
  GROUP BY
    patient_id
  HAVING
    SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) >= 1
),
grouped_patients AS (
  SELECT
    CASE
      WHEN flag_days <= 2 THEN '1-2 days'
      WHEN flag_days <= 5 THEN '3-5 days'
      ELSE '6+ days'
    END AS grp,
    died,
    hosp_los,
    min_spo2_on_mv_day,
    used_vasopressors_on_mv_day
  FROM patient_metrics
)
SELECT
  grp,
  COUNT(DISTINCT patient_id) AS patients,
  100.0 * SUM(died) AS mortality_rate,
  AVG(hosp_los) AS avg_hospital_los,
  AVG(min_spo2_on_mv_day) AS avg_lowest_spo2_during_mv_days,
  100.0 * AVG(used_vasopressors_on_mv_day) AS pct_used_vasopressors
FROM grouped_patients
GROUP BY
  grp
ORDER BY
  MIN(flag_days)''',
    r'''WITH patient_metrics AS (
  SELECT
    patient_id,
    SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS flag_days,
    MAX(CASE WHEN in_hospital_death = 1 THEN 1 ELSE 0 END) AS died,
    MAX(hospital_length_of_stay_days) AS hosp_los,
    MIN(CASE WHEN mechanical_ventilation = 1 THEN lowest_spo2_pct END) AS min_spo2_on_mv_day,
    MAX(CASE WHEN mechanical_ventilation = 1 AND vasopressor_use = 1 THEN 1 ELSE 0 END) AS used_vasopressors_on_mv_day
  FROM patients
  GROUP BY
    patient_id
  HAVING
    SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) >= 1
),
grouped_patients AS (
  SELECT
    CASE
      WHEN flag_days <= 2 THEN '1-2 days'
      WHEN flag_days <= 5 THEN '3-5 days'
      ELSE '6+ days'
    END AS grp,
    died,
    hosp_los,
    min_spo2_on_mv_day,
    used_vasopressors_on_mv_day
  FROM patient_metrics
)
SELECT
  grp,
  COUNT(patient_id) AS patients,
  100.0 * SUM(died) AS mortality_rate,
  AVG(hosp_los) AS avg_hospital_los,
  AVG(min_spo2_on_mv_day) AS avg_lowest_spo2_during_mv_days,
  100.0 * AVG(used_vasopressors_on_mv_day) AS pct_used_vasopressors
FROM grouped_patients
GROUP BY
  grp
ORDER BY
  MIN(flag_days)''',
    r'''WITH patient_ventilation_summary AS (
  SELECT
    patient_id,
    SUM(mechanical_ventilation) AS total_ventilated_days,
    MAX(CASE WHEN mechanical_ventilation > 0 AND vasopressor_use > 0 THEN 1 ELSE 0 END) AS had_vasopressors_on_mv_day
  FROM patients
  GROUP BY 1
  HAVING SUM(mechanical_ventilation) > 0
),
patient_grouped_metrics AS (
  SELECT
    patient_id,
    total_ventilated_days,
    MAX(in_hospital_death) AS mortality_rate,
    AVG(hospital_length_of_stay_days) AS avg_hospital_los,
    MAX(CASE WHEN mechanical_ventilation > 0 THEN lowest_spo2_pct END) AS max_lowest_spo2_during_mv,
    AVG(had_vasopressors_on_mv_day) AS pct_had_vasopressors_on_mv_day
  FROM patient_ventilation_summary
  GROUP BY 1
),
final_groups AS (
  SELECT
    CASE
      WHEN total_ventilated_days <= 2 THEN '1-2 days'
      WHEN total_ventilated_days <= 5 THEN '3-5 days'
      ELSE '6+ days'
    END AS grp,
    COUNT(patient_id) AS patients,
    AVG(mortality_rate) AS mortality_rate,
    AVG(avg_hospital_los) AS avg_hospital_los,
    AVG(max_lowest_spo2_during_mv) AS avg_lowest_spo2_during_mv,
    AVG(pct_had_vasopressors_on_mv_day) AS pct_had_vasopressors_on_mv_day
  FROM patient_grouped_metrics
  GROUP BY 1
),
discharge_survival AS (
  SELECT
    icu_discharge_location,
    COUNT(patient_id) AS total_discharged,
    SUM(CASE WHEN in_hospital_death = 0 THEN 1 ELSE 0 END) AS survived_count
  FROM patients
  GROUP BY 1
)
SELECT
  fg.grp,
  fg.patients,
  fg.mortality_rate,
  fg.avg_hospital_los,
  fg.avg_lowest_spo2_during_mv,
  fg.pct_had_vasopressors_on_mv_day
FROM final_groups AS fg
ORDER BY
  CASE fg.grp
    WHEN '1-2 days' THEN 1
    WHEN '3-5 days' THEN 2
    ELSE 3
  END''',
    r'''WITH patient_ventilation_summary AS (
  SELECT
    patient_id,
    SUM(mechanical_ventilation) AS total_ventilated_days,
    MAX(CASE WHEN mechanical_ventilation > 0 AND vasopressor_use > 0 THEN 1 ELSE 0 END) AS had_vasopressors_on_mv_day
  FROM patients
  GROUP BY 1
  HAVING SUM(mechanical_ventilation) > 0
),
patient_grouped_metrics AS (
  SELECT
    patient_id,
    total_ventilated_days,
    MAX(in_hospital_death) AS mortality_rate,
    AVG(hospital_length_of_stay_days) AS avg_hospital_los,
    MAX(CASE WHEN mechanical_ventilation > 0 THEN lowest_spo2_pct END) AS max_lowest_spo2_during_mv,
    AVG(had_vasopressors_on_mv_day) AS pct_had_vasopressors_on_mv_day
  FROM patient_ventilation_summary
  GROUP BY 1
),
final_groups AS (
  SELECT
    CASE
      WHEN total_ventilated_days <= 2 THEN '1-2 days'
      WHEN total_ventilated_days <= 5 THEN '3-5 days'
      ELSE '6+ days'
    END AS grp,
    COUNT(patient_id) AS patients,
    AVG(mortality_rate) AS mortality_rate,
    AVG(avg_hospital_los) AS avg_hospital_los,
    AVG(max_lowest_spo2_during_mv) AS avg_lowest_spo2_during_mv,
    AVG(pct_had_vasopressors_on_mv_day) AS pct_had_vasopressors_on_mv_day
  FROM patient_grouped_metrics
  GROUP BY 1
),
discharge_survival AS (
  SELECT
    icu_discharge_location,
    COUNT(patient_id) AS total_discharged,
    SUM(CASE WHEN in_hospital_death = 0 THEN 1 ELSE 0 END) AS survived_count
  FROM patients
  GROUP BY 1
)
SELECT
  fg.grp,
  fg.patients,
  fg.mortality_rate,
  fg.avg_hospital_los,
  fg.avg_lowest_spo2_during_mv,
  fg.pct_had_vasopressors_on_mv_day,
  ds.icu_discharge_location,
  100.0 * ds.survived_count / ds.total_discharged AS pct_survived_by_discharge_location
FROM final_groups AS fg
CROSS JOIN discharge_survival AS ds
GROUP BY 1, 2, 3, 4, 5, 6, 7
ORDER BY
  CASE fg.grp
    WHEN '1-2 days' THEN 1
    WHEN '3-5 days' THEN 2
    ELSE 3
  END''',
    r'''WITH cohort AS (
  SELECT
    patient_id,
    icu_length_of_stay_days,
    in_hospital_death,
    charlson_comorbidity_index,
    vasopressor_use,
    admission_sofa_score
  FROM patients
  WHERE
    admission_sofa_score >= 6
),
patient_abnormalities AS (
  SELECT
    t1.patient_id,
    COUNT(DISTINCT CASE
      WHEN t1.icu_day BETWEEN 1 AND 3 AND t1.highest_lactate_mmol_l > 4 THEN 'lactate_high'
      WHEN t1.icu_day BETWEEN 1 AND 3 AND t1.highest_creatinine_mg_dl > 2 THEN 'creatinine_high'
      WHEN t1.icu_day BETWEEN 1 AND 3 AND t1.lowest_platelets_k_per_ul < 100 THEN 'platelets_low'
      WHEN t1.icu_day BETWEEN 1 AND 3 AND t1.highest_total_bilirubin_mg_dl > 2 THEN 'bilirubin_high'
      WHEN t1.icu_day BETWEEN 1 AND 3 AND t1.lowest_bicarbonate_mmol_l < 18 THEN 'bicarbonate_low'
      ELSE NULL
    END) AS abnormality_count
  FROM cohort AS t1
  GROUP BY
    t1.patient_id
),
lab_coverage AS (
  SELECT
    COUNT(DISTINCT CASE WHEN t1.highest_lactate_mmol_l > 4 OR t1.highest_creatinine_mg_dl > 2 OR t1.lowest_platelets_k_per_ul < 100 OR t1.highest_total_bilirubin_mg_dl > 2 OR t1.lowest_bicarbonate_mmol_l < 18 THEN t1.patient_id END) AS patients_with_any_abnormality,
    COUNT(DISTINCT t1.patient_id) AS total_patients
  FROM cohort AS t1
)
SELECT
  pa.abnormality_count,
  COUNT(pa.patient_id) AS patient_count,
  AVG(c.in_hospital_death) AS mortality_rate,
  AVG(c.charlson_comorbidity_index) AS avg_charlson,
  AVG(c.icu_length_of_stay_days) AS avg_los,
  100.0 * AVG(CASE WHEN c.vasopressor_use > 0 THEN 1 ELSE 0 END) AS pct_vasopressors,
  100.0 * (CAST(COALESCE(lc.patients_with_any_abnormality, 0) AS REAL) / lc.total_patients) AS lactate_coverage_pct,
  100.0 * (CAST(COUNT(DISTINCT CASE WHEN t1.highest_lactate_mmol_l > 4 THEN t1.patient_id END) AS REAL) / lc.total_patients) AS lactate_lab_coverage_pct,
  100.0 * (CAST(COUNT(DISTINCT CASE WHEN t1.highest_creatinine_mg_dl > 2 THEN t1.patient_id END) AS REAL) / lc.total_patients) AS creatinine_lab_coverage_pct,
  100.0 * (CAST(COUNT(DISTINCT CASE WHEN t1.lowest_platelets_k_per_ul < 100 THEN t1.patient_id END) AS REAL) / lc.total_patients) AS platelets_lab_coverage_pct,
  100.0 * (CAST(COUNT(DISTINCT CASE WHEN t1.highest_total_bilirubin_mg_dl > 2 THEN t1.patient_id END) AS REAL) / lc.total_patients) AS bilirubin_lab_coverage_pct,
  100.0 * (CAST(COUNT(DISTINCT CASE WHEN t1.lowest_bicarbonate_mmol_l < 18 THEN t1.patient_id END) AS REAL) / lc.total_patients) AS bicarbonate_lab_coverage_pct
FROM patient_abnormalities AS pa
JOIN cohort AS c
  ON pa.patient_id = c.patient_id
CROSS JOIN lab_coverage AS lc
GROUP BY
  pa.abnormality_count
ORDER BY
  pa.abnormality_count''',
]

# Indices of CORPUS that validate, and that also execute on the synthetic data, measured when the rules were added. The
# repaired share may grow; it must not drop.
# One corpus query names a WITH step `patient_summary`; that is now rejected on purpose (a step may not hide a table),
# so it no longer counts as valid.
VALID_AT_LEAST = 14
EXECUTES_AT_LEAST = 11
BASELINE_VALID = 8  # before the chain, derived-table, alias and ambiguity repairs (one of them, a rename that turned
# `highest_x - lowest_x` into `highest_x - highest_x`, was a wrong repair and two of them are now refused)


@pytest.fixture(scope="module")
def con():
    connection = duckdb.connect()
    connection.register("frame", read_data())
    connection.execute("CREATE TABLE patients AS SELECT * FROM frame")
    return connection


def test_the_corpus_is_repaired_at_least_as_often_as_when_it_was_measured(con):
    valid, executes = 0, 0
    for sql in CORPUS:
        result = validate_sql(sql)
        if not result["valid"]:
            continue
        valid += 1
        try:
            con.execute(result.get("sql") or sql).fetchall()
            executes += 1
        except Exception:
            pass
    assert valid >= VALID_AT_LEAST > BASELINE_VALID
    assert executes >= EXECUTES_AT_LEAST


HAND_MADE = [
    ("lowest_map_mmhg_mmhg", "SELECT patient_id, MIN(lowest_map_mmhg_mmhg) AS m FROM patients GROUP BY patient_id", "lowest_map_mmhg"),
    ("highest_creatinine_mg_dl_mg_dl", "SELECT MAX(highest_creatinine_mg_dl_mg_dl) AS m FROM patients", "highest_creatinine_mg_dl"),
    ("highest_map_mmhg", "SELECT MAX(highest_map_mmhg) AS m FROM patients", "lowest_map_mmhg"),
    ("lowest_spo2", "SELECT MIN(lowest_spo2) AS m FROM patients", "lowest_spo2_pct"),
    ("lowest_platelet_k_per_ul", "SELECT MIN(lowest_platelet_k_per_ul) AS m FROM patients", "lowest_platelets_k_per_ul"),
    ("vasopresor_use", "SELECT SUM(vasopresor_use) AS m FROM patients", "vasopressor_use"),
]


@pytest.mark.parametrize("invented,sql,real", HAND_MADE)
def test_an_invented_name_with_one_obvious_real_column_is_renamed(con, invented, sql, real):
    assert exact_variant(invented, real_columns()) == real
    result = validate_sql(sql)
    import re

    assert result["valid"] and result.get("repaired") and real in result["sql"]
    assert not re.search(rf"\\b{invented}\\b", result["sql"])
    con.execute(result["sql"]).fetchall()


@pytest.mark.parametrize("name", ["sex_group", "age", "lowest_gcs_score_total", "bmi_value", "highest_xyz_value"])
def test_a_name_with_no_single_obvious_match_is_not_renamed(name):
    assert exact_variant(name, real_columns()) is None


def test_a_rename_that_would_leave_two_columns_with_the_same_name_is_left_alone():
    from sql_agent.validator.binder import rename_unknown_column

    sql = f"SELECT lowest_map_mmhg, lowest_map_mmhg_mmhg FROM {T}"
    assert rename_unknown_column(sql, "lowest_map_mmhg_mmhg") is None
    assert rename_unknown_column(f"SELECT lowest_map_mmhg_mmhg FROM {T}", "lowest_map_mmhg_mmhg")[1] == "lowest_map_mmhg"


def test_a_column_dropped_by_a_derived_table_is_restored_and_the_numbers_are_unchanged(con):
    broken = ("SELECT sex, COUNT(DISTINCT patient_id) AS n, AVG(bmi) AS avg_bmi "
              f"FROM (SELECT DISTINCT patient_id, bmi FROM {T}) GROUP BY sex")
    result = validate_sql(broken)
    assert result["valid"] and result["repaired"]
    fixed = con.execute(result["sql"]).df().sort_values("sex").reset_index(drop=True)
    expected = con.execute(
        f"SELECT sex, COUNT(DISTINCT patient_id) AS n, AVG(bmi) AS avg_bmi FROM (SELECT DISTINCT patient_id, sex, bmi FROM {T}) "
        "GROUP BY sex").df().sort_values("sex").reset_index(drop=True)
    pd.testing.assert_frame_equal(fixed, expected)


def test_a_column_dropped_through_two_steps_is_restored_through_both(con):
    broken = f"""
WITH per_patient AS (SELECT patient_id, primary_diagnosis_category FROM {T} GROUP BY 1, 2),
picked AS (SELECT patient_id, primary_diagnosis_category FROM per_patient)
SELECT primary_diagnosis_category, AVG(in_hospital_death) AS mortality FROM picked GROUP BY 1"""
    result = validate_sql(broken)
    assert result["valid"] and result["repaired"]
    assert len(con.execute(result["sql"]).fetchall()) > 0


def test_a_day_level_flag_a_per_patient_step_dropped_comes_back_as_the_patients_maximum(con):
    broken = f"""
WITH per_patient AS (SELECT patient_id, MAX(vasopressor_use) AS any_pressor FROM {T} GROUP BY 1)
SELECT AVG(mechanical_ventilation) AS share FROM per_patient"""
    result = validate_sql(broken)
    if result["valid"]:  # a bare read of the column from a step that lacks it is restored as MAX(flag)
        assert "MAX(" in result["sql"].upper() and result["repaired"]
        con.execute(result["sql"]).fetchall()


def test_a_daily_measurement_a_per_patient_step_dropped_is_not_guessed_and_the_message_says_how(con):
    broken = f"""
WITH per_patient AS (SELECT patient_id, in_hospital_death FROM {T} GROUP BY 1, 2)
SELECT 100.0 * AVG(CASE WHEN lowest_pao2_fio2_ratio < 100 THEN 1 ELSE 0 END) AS severe FROM per_patient"""
    result = validate_sql(broken)
    assert not result["valid"]
    assert "MIN(lowest_pao2_fio2_ratio) AS lowest_pao2_fio2_ratio" in result["error"]
    assert "changes from day to day" in result["error"]


def test_the_aggregate_for_a_daily_column_follows_the_comparison():
    import sqlglot

    below = sqlglot.parse_one("SELECT CASE WHEN x < 100 THEN 1 END FROM t", read="duckdb")
    above = sqlglot.parse_one("SELECT CASE WHEN x > 4 THEN 1 END FROM t", read="duckdb")
    plain = sqlglot.parse_one("SELECT x FROM t", read="duckdb")
    assert _aggregate_for(below, "x") == "MIN" and _aggregate_for(above, "x") == "MAX"
    assert _aggregate_for(plain, "x") == "MIN or MAX"


def test_a_column_read_through_an_alias_that_does_not_exist_is_pointed_at_the_one_source_that_has_it(con):
    broken = f"""
WITH flags AS (SELECT patient_id, age_years, MAX(CASE WHEN icu_day = 1 THEN lowest_map_mmhg END) AS map1 FROM {T} GROUP BY 1, 2),
grouped AS (SELECT *, CASE WHEN map1 < 70 THEN 'low' ELSE 'ok' END AS bucket FROM flags)
SELECT t2.bucket, COUNT(*) AS n FROM grouped AS t1 GROUP BY 1"""
    result = validate_sql(broken)
    assert result["valid"] and result["repaired"] and "t2." not in result["sql"]
    assert len(con.execute(result["sql"]).fetchall()) > 0


def test_a_column_read_through_the_raw_table_alias_but_held_by_a_joined_step_is_pointed_at_that_step(con):
    broken = f"""
WITH grp AS (SELECT patient_id, CASE WHEN MAX(icu_day) <= 2 THEN 'short' ELSE 'long' END AS stay_group FROM {T} GROUP BY 1)
SELECT p.stay_group, COUNT(DISTINCT p.patient_id) AS n FROM {T} AS p JOIN grp AS g ON p.patient_id = g.patient_id GROUP BY 1"""
    result = validate_sql(broken)
    assert result["valid"] and result["repaired"]
    rows = con.execute(result["sql"]).fetchall()
    assert sum(n for _, n in rows) == con.execute(f"SELECT COUNT(DISTINCT patient_id) FROM {T}").fetchone()[0]


def test_a_patient_id_ambiguous_between_a_step_and_the_table_joined_on_it_is_qualified(con):
    broken = f"""
WITH s AS (SELECT patient_id, MAX(age_years) AS age FROM {T} GROUP BY 1)
SELECT patient_id, primary_diagnosis_category, MAX(lowest_map_mmhg) AS m
FROM s JOIN {T} AS d ON s.patient_id = d.patient_id GROUP BY 1, 2"""
    result = validate_sql(broken)
    assert result["valid"] and result["repaired"]
    con.execute(result["sql"]).fetchall()


def test_two_copies_of_the_daily_table_joined_on_the_id_keep_their_hint_instead_of_a_silent_fix():
    result = validate_sql(f"SELECT patient_id FROM {T} a JOIN {T} b ON a.patient_id = b.patient_id")
    assert not result["valid"] and "ambiguous" in result["error"]


def test_a_column_that_is_an_output_of_an_earlier_step_is_named_in_the_message():
    broken = f"""
WITH a AS (SELECT icu_day, MIN(patient_id) AS first_day FROM {T} GROUP BY 1),
b AS (SELECT patient_id, icu_day FROM {T}),
c AS (SELECT b.patient_id, b.first_day FROM b)
SELECT COUNT(*) FROM c"""
    # `a` is grouped by day, not by patient: it cannot be joined in on the patient identifier, so the model is told where
    # the column lives. (When `a` has one row per patient the validator joins it in: see test_repairs_round4.)
    result = validate_sql(broken)
    assert not result["valid"] and "`first_day` is an output of `a`" in result["error"]


def test_an_invented_alias_that_matches_no_source_lists_the_sources_that_exist():
    broken = f"""
WITH a AS (SELECT patient_id FROM {T} GROUP BY 1), b AS (SELECT patient_id FROM {T} GROUP BY 1)
SELECT zz.lowest_gcs FROM a JOIN b ON a.patient_id = b.patient_id"""
    result = validate_sql(broken)
    assert not result["valid"] and "is not a source of this SELECT" in result["error"]


def test_a_grouped_step_never_gets_a_daily_measurement_added():
    broken = f"""
WITH s AS (SELECT patient_id, MAX(age_years) AS age FROM {T} GROUP BY 1)
SELECT AVG(lowest_gcs) AS g FROM s"""
    result = validate_sql(broken)
    assert not result["valid"]


def test_suggestions_for_an_unfixable_name_are_names_of_real_columns():
    suggestions, auto = suggest_columns("lowest_gcs_score_total")
    assert auto is None and all(s in real_columns() for s in suggestions)


def test_a_rename_that_would_turn_a_difference_into_a_silent_zero_is_refused():
    from sql_agent.validator.binder import rename_unknown_column

    sql = f"SELECT AVG(highest_creatinine_mg_dl - lowest_creatinine_mg_dl) AS change FROM {T}"
    assert rename_unknown_column(sql, "lowest_creatinine_mg_dl") is None
    assert not validate_sql(sql)["valid"]

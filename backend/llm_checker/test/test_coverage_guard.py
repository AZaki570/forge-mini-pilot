"""Coverage guards in analytical_problem: requested measures, threshold boundaries, and 'at any point' scope."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from llm_checker.agent import analytical_problem  # noqa: E402

LONG_Q = ("Among ICU patients aged 65+ with admission SOFA >= 8, patients who had mechanical ventilation and vasopressors "
          "on the same day within their first three ICU days; group by primary diagnosis category and compare in-hospital "
          "mortality rate, average ICU length of stay, average Charlson index, and percentage with PaO2/FiO2 below 100 "
          "at any point during the ICU stay")

GOOD_LONG = """
WITH cohort AS (
  SELECT DISTINCT patient_id FROM patients
  WHERE mechanical_ventilation = 1 AND vasopressor_use = 1 AND icu_day <= 3),
pf AS (SELECT patient_id, MIN(lowest_pao2_fio2_ratio) AS min_pf FROM patients GROUP BY patient_id),
pt AS (SELECT DISTINCT patient_id, age_years, admission_sofa_score, primary_diagnosis_category, in_hospital_death,
       icu_length_of_stay_days, charlson_comorbidity_index FROM patients)
SELECT pt.primary_diagnosis_category,
       100.0 * AVG(pt.in_hospital_death) AS mortality_pct,
       AVG(pt.icu_length_of_stay_days) AS avg_los,
       AVG(pt.charlson_comorbidity_index) AS avg_charlson,
       100.0 * AVG(CASE WHEN pf.min_pf < 100 THEN 1 ELSE 0 END) AS pf_pct
FROM cohort JOIN pt USING (patient_id) JOIN pf USING (patient_id)
WHERE pt.age_years >= 65 AND pt.admission_sofa_score >= 8
GROUP BY pt.primary_diagnosis_category"""


def test_full_correct_query_passes():
    assert analytical_problem(LONG_Q, GOOD_LONG) is None


# --- measure coverage -------------------------------------------------------------------------------------------
def test_measure_missing_from_final_select_is_flagged():
    sql = GOOD_LONG.replace("       AVG(pt.charlson_comorbidity_index) AS avg_charlson,\n", "")
    problem = analytical_problem(LONG_Q, sql)
    assert problem and "Charlson" in problem


def test_length_of_stay_missing_is_flagged():
    sql = GOOD_LONG.replace("       AVG(pt.icu_length_of_stay_days) AS avg_los,\n", "")
    problem = analytical_problem(LONG_Q, sql)
    assert problem and "length of stay" in problem


def test_measure_reaching_final_through_cte_chain_passes():
    q = "What is the average Charlson index of patients by sex?"
    sql = ("WITH a AS (SELECT DISTINCT patient_id, sex, charlson_comorbidity_index AS c FROM patients), "
           "b AS (SELECT sex, c AS cc FROM a) SELECT sex, AVG(cc) FROM b GROUP BY sex")
    assert analytical_problem(q, sql) is None
    bad = ("WITH a AS (SELECT DISTINCT patient_id, sex, charlson_comorbidity_index AS c FROM patients) "
           "SELECT sex, COUNT(DISTINCT patient_id) FROM a GROUP BY sex")
    assert analytical_problem(q, bad) is not None


def test_generic_dictionary_measure():
    q = "What is the average lactate by diagnosis category?"
    assert analytical_problem(q, "SELECT primary_diagnosis_category, AVG(highest_lactate_mmol_l) FROM patients "
                                 "GROUP BY primary_diagnosis_category") is None
    assert analytical_problem(q, "SELECT primary_diagnosis_category, COUNT(*) FROM patients "
                                 "GROUP BY primary_diagnosis_category") is not None


def test_filter_use_of_measure_word_is_not_a_measure():
    q = "How many patients had admission SOFA at least 8?"
    assert analytical_problem(q, "SELECT COUNT(DISTINCT patient_id) FROM patients WHERE admission_sofa_score >= 8") is None
    q2 = "What is the average age of patients with admission SOFA >= 8?"
    assert analytical_problem(q2, "SELECT AVG(age_years) FROM (SELECT DISTINCT patient_id, age_years FROM patients "
                                  "WHERE admission_sofa_score >= 8)") is None


def test_which_category_top_query_not_flagged():
    q = "Which diagnosis category has the highest average Charlson index?"
    assert analytical_problem(q, "SELECT primary_diagnosis_category FROM (SELECT DISTINCT patient_id, primary_diagnosis_category, "
                                 "charlson_comorbidity_index FROM patients) GROUP BY 1 ORDER BY AVG(charlson_comorbidity_index) DESC LIMIT 1") is None


# --- thresholds --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("question,sql", [
    ("How many patients are aged 65 or older?", "SELECT COUNT(DISTINCT patient_id) FROM patients WHERE age_years >= 65"),
    ("How many patients are aged 65+?", "SELECT COUNT(DISTINCT patient_id) FROM patients WHERE age_years > 64"),
    ("How many patients had a SOFA of at least 8?", "SELECT COUNT(DISTINCT patient_id) FROM patients WHERE admission_sofa_score >= 8"),
    ("How many patient-days had PaO2/FiO2 below 100?", "SELECT COUNT(*) FROM patients WHERE lowest_pao2_fio2_ratio < 100"),
    ("How many patients were older than 65?", "SELECT COUNT(DISTINCT patient_id) FROM patients WHERE age_years > 65"),
    ("How many patients had mechanical ventilation within the first three ICU days?",
     "SELECT COUNT(DISTINCT patient_id) FROM patients WHERE mechanical_ventilation = 1 AND icu_day <= 3"),
    ("How many patients had ventilation in the first 3 days?",
     "SELECT COUNT(DISTINCT patient_id) FROM patients WHERE mechanical_ventilation = 1 AND icu_day < 4"),
    ("How many patients had ventilation in the first 3 days?",
     "SELECT COUNT(DISTINCT patient_id) FROM patients WHERE mechanical_ventilation = 1 AND icu_day BETWEEN 1 AND 3"),
    ("How many patients had ventilation for at least 50% of days?",
     "SELECT COUNT(*) FROM (SELECT patient_id FROM patients GROUP BY patient_id HAVING AVG(mechanical_ventilation) >= 0.5)"),
])
def test_matching_thresholds_pass(question, sql):
    assert analytical_problem(question, sql) is None


@pytest.mark.parametrize("question,sql,fragment", [
    ("How many patients are aged 65 or older?", "SELECT COUNT(DISTINCT patient_id) FROM patients WHERE age_years > 65", "65"),
    ("How many patients had a SOFA of at least 8?", "SELECT COUNT(DISTINCT patient_id) FROM patients WHERE admission_sofa_score > 8", "8"),
    ("How many patient-days had PaO2/FiO2 below 100?", "SELECT COUNT(*) FROM patients WHERE lowest_pao2_fio2_ratio <= 100", "100"),
    ("How many patients were older than 65?", "SELECT COUNT(DISTINCT patient_id) FROM patients WHERE age_years >= 65", "65"),
    ("How many patient-days had PaO2/FiO2 below 150?", "SELECT COUNT(*) FROM patients WHERE lowest_pao2_fio2_ratio < 300", "150"),
    ("How many patients had ventilation in the first three ICU days?",
     "SELECT COUNT(DISTINCT patient_id) FROM patients WHERE mechanical_ventilation = 1 AND icu_day < 3", "first"),
    ("How many patients had ventilation in the first 3 days?",
     "SELECT COUNT(DISTINCT patient_id) FROM patients WHERE mechanical_ventilation = 1", "icu_day"),
])
def test_threshold_mismatch_is_flagged(question, sql, fragment):
    problem = analytical_problem(question, sql)
    assert problem and fragment in problem


# --- "at any point" ----------------------------------------------------------------------------------------------
ANY_Q = ("Among patients with mechanical ventilation within their first three ICU days, what percentage had PaO2/FiO2 "
         "below 100 at any point during the ICU stay?")


def test_any_point_per_patient_over_all_days_passes():
    sql = ("WITH cohort AS (SELECT DISTINCT patient_id FROM patients WHERE mechanical_ventilation = 1 AND icu_day <= 3), "
           "pf AS (SELECT patient_id, MIN(lowest_pao2_fio2_ratio) AS m FROM patients GROUP BY patient_id) "
           "SELECT 100.0 * AVG(CASE WHEN pf.m < 100 THEN 1 ELSE 0 END) FROM cohort JOIN pf USING (patient_id)")
    assert analytical_problem(ANY_Q, sql) is None


def test_any_point_taken_only_from_filtered_days_is_flagged():
    sql = ("WITH f AS (SELECT patient_id, MIN(lowest_pao2_fio2_ratio) AS m FROM patients "
           "WHERE mechanical_ventilation = 1 AND icu_day <= 3 GROUP BY patient_id) "
           "SELECT 100.0 * AVG(CASE WHEN m < 100 THEN 1 ELSE 0 END) FROM f")
    problem = analytical_problem(ANY_Q, sql)
    assert problem and "any point" in problem


def test_any_point_through_filtered_cte_is_flagged():
    sql = ("WITH days AS (SELECT patient_id, lowest_pao2_fio2_ratio FROM patients "
           "WHERE mechanical_ventilation = 1 AND icu_day <= 3), "
           "f AS (SELECT patient_id, MIN(lowest_pao2_fio2_ratio) AS m FROM days GROUP BY patient_id) "
           "SELECT 100.0 * AVG(CASE WHEN m < 100 THEN 1 ELSE 0 END) FROM f")
    assert "any point" in (analytical_problem(ANY_Q, sql) or "")


def test_no_any_point_phrase_means_no_guard():
    q = "Among patients with mechanical ventilation within the first three ICU days, what percentage had PaO2/FiO2 below 100?"
    sql = ("WITH f AS (SELECT patient_id, MIN(lowest_pao2_fio2_ratio) AS m FROM patients "
           "WHERE mechanical_ventilation = 1 AND icu_day <= 3 GROUP BY patient_id) "
           "SELECT 100.0 * AVG(CASE WHEN m < 100 THEN 1 ELSE 0 END) FROM f")
    assert analytical_problem(q, sql) is None


# --- corpus-driven regressions ---------------------------------------------------------------------------------
def test_group_by_all_per_patient_flag_is_not_a_daily_percentage():
    q = "Among patients aged 50 or older, what percent had a PaO2/FiO2 ratio below 200 at any point during the stay, by ICU admission source?"
    sql = ("WITH pp AS (SELECT patient_id, icu_admission_source, MAX(CASE WHEN lowest_pao2_fio2_ratio < 200 THEN 1 ELSE 0 END) AS f "
           "FROM patients WHERE age_years >= 50 GROUP BY ALL) SELECT icu_admission_source, 100.0 * AVG(f) FROM pp GROUP BY 1")
    assert analytical_problem(q, sql) is None


def test_top_n_categories_may_return_the_metric():
    q = "Among ventilated patients, which 3 primary diagnosis categories have the highest mortality rate?"
    sql = ("WITH pp AS (SELECT patient_id, primary_diagnosis_category, in_hospital_death, MAX(mechanical_ventilation) AS v "
           "FROM patients GROUP BY ALL) SELECT primary_diagnosis_category, 100.0 * AVG(in_hospital_death) AS m FROM pp "
           "WHERE v = 1 GROUP BY 1 ORDER BY m DESC LIMIT 3")
    assert analytical_problem(q, sql) is None


def test_measure_used_only_as_a_condition_needs_no_output():
    q = "For patients whose highest lactate exceeded 2 mmol/L on any day, what is the mean age by sex?"
    sql = ("WITH pp AS (SELECT patient_id, sex, age_years, MAX(CASE WHEN highest_lactate_mmol_l > 2 THEN 1 ELSE 0 END) AS h "
           "FROM patients GROUP BY ALL) SELECT sex, AVG(age_years) FROM pp WHERE h = 1 GROUP BY sex")
    assert analytical_problem(q, sql) is None


def test_daily_row_guards():
    q = "By primary diagnosis category, what is the mean peak lactate and the mortality rate of patients?"
    assert analytical_problem(q, "SELECT primary_diagnosis_category, AVG(highest_lactate_mmol_l), 100.0 * AVG(in_hospital_death) "
                                 "FROM patients GROUP BY 1") is not None
    assert analytical_problem("What is the mean age of patients?", "SELECT AVG(DISTINCT age_years) FROM patients") is not None
    qr = "What is the ratio of patients who ever received vasopressors to patients who were ever ventilated?"
    assert analytical_problem(qr, "SELECT 1.0 * SUM(vasopressor_use) / SUM(mechanical_ventilation) FROM patients") is not None
    assert analytical_problem(qr, "SELECT 1.0 * COUNT(DISTINCT CASE WHEN vasopressor_use = 1 THEN patient_id END) / "
                                  "COUNT(DISTINCT CASE WHEN mechanical_ventilation = 1 THEN patient_id END) FROM patients") is None
    qd = "How many ventilated patient-days were there by diagnosis category?"
    assert analytical_problem(qd, "SELECT primary_diagnosis_category, COUNT(DISTINCT icu_day) FROM patients WHERE mechanical_ventilation = 1 "
                                  "GROUP BY 1") is not None
    assert analytical_problem(qd, "SELECT primary_diagnosis_category, COUNT(*) FROM patients WHERE mechanical_ventilation = 1 "
                                  "GROUP BY 1") is None
    qm = "Among ventilated patients, what is the mortality rate by category?"
    assert analytical_problem(qm, "SELECT primary_diagnosis_category, 100.0*AVG(in_hospital_death) FROM patients "
                                  "WHERE mechanical_ventilation = 1 GROUP BY 1") is not None


def test_a_transient_model_error_gets_one_more_try_and_other_errors_name_themselves():
    from llm_checker.agent import check_question

    class LengthFinishReasonError(Exception):
        pass

    calls = []

    def flaky(system, user):
        calls.append(user)
        if len(calls) == 1:
            raise LengthFinishReasonError("length limit reached")
        return ('{"analysis":"x","status":"cannot_answer","sql":null,"grain":null,"unit":null,"assumptions":[],'
                '"clarification_question":null,"key_columns":[],"n_column":null}')

    result = check_question("How many patients are there?", flaky, max_attempts=2)
    assert len(calls) == 2 and "could not be used" in calls[1]  # the second request carries the short-reply feedback
    assert any(d.get("stage") == "model_error" and d.get("error") == "LengthFinishReasonError" for d in result.diagnostics)

    def broken(system, user):
        raise RuntimeError("boom")

    out = check_question("How many patients are there?", broken, max_attempts=2)
    assert out.status == "cannot_verify" and "(RuntimeError)" in out.reason  # not retried, and named

"""Two grain guards found while testing long questions: a daily-table join that multiplies patients, and a mortality
rate that counts survivors."""
from llm_checker.agent import analytical_problem

PEOPLE = "Among patients, compare the in-hospital mortality rate for patients who met the criteria."


def test_a_per_patient_step_joined_back_to_the_daily_table_then_averaged_is_refused():
    sql = """
WITH p AS (SELECT patient_id, MAX(CASE WHEN icu_day = 1 THEN lowest_map_mmhg END) AS m1 FROM patients GROUP BY patient_id)
SELECT AVG(t.admission_sofa_score) AS avg_score
FROM p JOIN patients AS t ON t.patient_id = p.patient_id
WHERE p.m1 < 65"""
    problem = analytical_problem("What is the average admission SOFA score of patients with low MAP?", sql) or ""
    assert "ICU day" in problem


def test_a_self_join_on_patient_id_with_an_average_is_refused_but_a_day_pairing_is_not():
    fan = """
SELECT AVG(T1.admission_sofa_score) AS s FROM patients AS T1 JOIN patients AS T3 ON T1.patient_id = T3.patient_id
WHERE T3.lowest_map_mmhg < 65"""
    assert "ICU day" in (analytical_problem("What is the average SOFA score of patients?", fan) or "")
    paired = """
SELECT AVG(T1.admission_sofa_score) AS s FROM patients AS T1 JOIN patients AS T3 ON T1.patient_id = T3.patient_id
WHERE T1.icu_day = 1 AND T3.icu_day = 3 AND T1.lowest_map_mmhg - T3.lowest_map_mmhg >= 10"""
    assert analytical_problem("What is the average SOFA score of patients?", paired) is None


def test_joins_between_steps_with_one_row_per_patient_or_group_are_left_alone():
    sql = """
WITH a AS (SELECT patient_id, primary_diagnosis_category AS c, MAX(in_hospital_death) AS d FROM patients GROUP BY ALL),
b AS (SELECT patient_id, MIN(icu_day) AS s FROM patients WHERE mechanical_ventilation = 1 GROUP BY patient_id)
SELECT a.c, COUNT(*) AS n, 100.0 * AVG(a.d) AS mortality FROM a LEFT JOIN b ON a.patient_id = b.patient_id GROUP BY a.c"""
    assert "ICU day" not in (analytical_problem(PEOPLE, sql) or "")


def test_a_mortality_rate_that_counts_survivors_is_refused():
    sql = """
SELECT AVG(CASE WHEN in_hospital_death = 0 THEN 1.0 ELSE NULL END) AS mortality_rate
FROM (SELECT patient_id, MAX(in_hospital_death) AS in_hospital_death FROM patients GROUP BY patient_id)"""
    problem = analytical_problem("Calculate the in-hospital mortality rate for each group.", sql) or ""
    assert "counts survivors" in problem and "in_hospital_death = 1" in problem


def test_survivors_are_fine_when_the_question_asks_for_them_or_deaths_are_also_counted():
    sql = """
SELECT AVG(CASE WHEN in_hospital_death = 0 THEN 1.0 END) AS survival_rate
FROM (SELECT patient_id, MAX(in_hospital_death) AS in_hospital_death FROM patients GROUP BY patient_id)"""
    assert "counts survivors" not in (analytical_problem("What percentage of patients survived?", sql) or "")
    both = """
SELECT 100.0 * AVG(in_hospital_death) AS mortality_rate, AVG(CASE WHEN in_hospital_death = 0 THEN 1.0 END) AS survival
FROM (SELECT patient_id, MAX(in_hospital_death) AS in_hospital_death FROM patients GROUP BY patient_id)"""
    assert "counts survivors" not in (analytical_problem("Report the mortality rate and survival.", both) or "")


def test_counting_joined_back_rows_is_caught_even_when_the_older_average_guard_does_not_apply():
    sql = """
WITH p AS (SELECT patient_id, MAX(CASE WHEN icu_day = 1 THEN lowest_map_mmhg END) AS m1 FROM patients GROUP BY patient_id)
SELECT COUNT(p.patient_id) AS patients_low_map
FROM p JOIN patients AS t ON t.patient_id = p.patient_id
WHERE p.m1 < 65 AND t.mechanical_ventilation = 1"""
    assert "ICU day" in (analytical_problem("How many patients with low MAP were ventilated?", sql) or "")

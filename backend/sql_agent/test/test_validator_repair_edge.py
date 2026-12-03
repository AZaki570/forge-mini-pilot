"""Edge cases for the deterministic SQL repairs: they must not change what a query means."""
import pytest

from sql_agent.validator import validate_sql
from sql_agent.tools.execution import run_sql

T = "patients"


def _repaired(sql: str) -> dict:
    return validate_sql(sql)


@pytest.mark.parametrize(
    "sql",
    [
        # grouping shapes the author chose on purpose are never extended
        f"SELECT patient_id, age_years, MAX(icu_day) m FROM {T} GROUP BY ROLLUP(patient_id)",
        f"SELECT patient_id, age_years, MAX(icu_day) m FROM {T} GROUP BY CUBE(patient_id)",
        f"SELECT patient_id, age_years, MAX(icu_day) m FROM {T} GROUP BY GROUPING SETS ((patient_id), ())",
        # a group coarser than one patient would be split by a patient-level column
        f"SELECT icu_day, sex, AVG(lowest_gcs) FROM {T} GROUP BY icu_day",
        # a global aggregate step / a DISTINCT without an identifier must not be widened
        f"WITH a AS (SELECT MAX(icu_day) m FROM {T}) SELECT m, sex FROM a",
        f"WITH a AS (SELECT DISTINCT icu_day FROM {T}) SELECT icu_day, sex FROM a",
        f"WITH a AS (SELECT icu_day, AVG(lowest_gcs) m FROM {T} GROUP BY icu_day) SELECT icu_day, sex FROM a",
        f"WITH a AS (SELECT icu_day, AVG(lowest_gcs) m FROM {T} GROUP BY ROLLUP(icu_day)) SELECT icu_day, sex FROM a",
    ],
)
def test_meaning_changing_repairs_are_refused(sql):
    result = _repaired(sql)
    assert not result.get("repaired")


def test_group_by_all_is_left_alone():
    sql = f"SELECT patient_id, age_years, MAX(icu_day) m FROM {T} GROUP BY ALL"
    result = _repaired(sql)
    assert result["valid"] and not result.get("repaired") and result["sql"] == sql


def test_filter_clause_columns_are_not_grouped():
    sql = f"SELECT patient_id, COUNT(*) FILTER (WHERE sex = 'Male') c FROM {T}"
    result = _repaired(sql)
    assert result["repaired"]
    assert result["sql"].upper().count("GROUP BY") == 1
    group_part = result["sql"].upper().split("GROUP BY")[1]
    assert "SEX" not in group_part


def test_step_repair_in_group_by_all_step_runs():
    sql = (
        f"WITH a AS (SELECT patient_id, MAX(icu_day) m FROM {T} GROUP BY ALL) "
        "SELECT patient_id, sex, m FROM a"
    )
    outcome = run_sql(sql)
    assert outcome["status"] == "success" and outcome.get("sql")


def test_repair_matches_hand_written_query():
    broken = f"SELECT patient_id, sex, AVG(lowest_gcs) g FROM {T} GROUP BY patient_id"
    fixed = f"SELECT patient_id, sex, AVG(lowest_gcs) g FROM {T} GROUP BY patient_id, sex"
    a, b = run_sql(broken), run_sql(fixed)
    assert a["status"] == b["status"] == "success"
    key = lambda row: str(row["patient_id"])  # no ORDER BY in either query, so compare in a fixed order
    assert sorted(a["rows"], key=key) == sorted(b["rows"], key=key) and a.get("sql")


# --- A per-patient step must not be split by a day-level column -------------------------------------------------

PASTED = f"""
WITH patient_daily_metrics AS (
  SELECT patient_id, age_years, icu_length_of_stay_days, in_hospital_death, admission_sofa_score, mechanical_ventilation,
    MAX(CASE WHEN icu_day = 1 THEN lowest_map_mmhg END) AS map_day1,
    MAX(CASE WHEN icu_day = 3 THEN lowest_map_mmhg END) AS map_day3
  FROM {T}
  GROUP BY 1, 2, 3, 4, 5, 6
)
SELECT COUNT(*) AS rows_out, COUNT(DISTINCT patient_id) AS patients, 100.0 * AVG(mechanical_ventilation) AS pct_vent
FROM patient_daily_metrics
"""


def _unrepaired_rows(sql: str) -> tuple[int, int]:
    """Run the SQL exactly as written (run_sql would repair it first), straight on the synthetic data."""
    import duckdb
    from sql_agent.tools.database import DB_PATH

    con = duckdb.connect()
    con.execute(f"CREATE TABLE {T} AS SELECT * FROM read_csv_auto('{DB_PATH}')")
    return con.execute(sql).fetchone()[:2]


def _patients_and_rows(sql: str) -> tuple[int, int]:
    result = run_sql(sql)
    assert result["status"] == "success", result
    row = result["rows"][0]
    return row["rows_out"], row["patients"]


def test_a_binary_day_flag_in_the_group_by_becomes_a_per_patient_max():
    from sql_agent.validator.repair import day_columns_splitting_patients, fix_split_by_day_column

    assert day_columns_splitting_patients(PASTED) == ["mechanical_ventilation"]
    rows, patients = _unrepaired_rows(PASTED)
    assert rows > patients  # the bug: a patient with mixed ventilation days is two rows

    fixed = fix_split_by_day_column(PASTED)
    assert "MAX(mechanical_ventilation) AS mechanical_ventilation" in fixed
    assert day_columns_splitting_patients(fixed) == []
    rows, patients = _unrepaired_rows(fixed)
    assert rows == patients  # one row per patient, even without run_sql repairing it


def test_validate_sql_applies_the_repair_and_marks_it_repaired():
    result = validate_sql(PASTED)
    assert result["valid"] and result.get("repaired") is True
    rows, patients = _patients_and_rows(result["sql"])
    assert rows == patients


def test_group_by_all_and_named_group_by_are_repaired_too():
    from sql_agent.validator.repair import fix_split_by_day_column

    all_form = f"""WITH p AS (SELECT patient_id, in_hospital_death, mechanical_ventilation AS vent,
        MAX(CASE WHEN icu_day = 1 THEN lowest_map_mmhg END) AS m1 FROM {T} GROUP BY ALL)
        SELECT COUNT(*) AS rows_out, COUNT(DISTINCT patient_id) AS patients FROM p"""
    named = f"""WITH p AS (SELECT patient_id, in_hospital_death, mechanical_ventilation,
        MAX(CASE WHEN icu_day = 1 THEN lowest_map_mmhg END) AS m1 FROM {T}
        GROUP BY patient_id, in_hospital_death, mechanical_ventilation)
        SELECT COUNT(*) AS rows_out, COUNT(DISTINCT patient_id) AS patients FROM p"""
    for sql in (all_form, named):
        rows, patients = _unrepaired_rows(sql)
        assert rows > patients
        fixed = fix_split_by_day_column(sql)
        assert "MAX(mechanical_ventilation)" in fixed
        rows, patients = _unrepaired_rows(fixed)
        assert rows == patients


@pytest.mark.parametrize(
    "sql",
    [
        # grouped by the day itself, or no identifier in the group: a real per-day / per-status question
        f"SELECT patient_id, icu_day, MAX(lowest_map_mmhg) m FROM {T} GROUP BY patient_id, icu_day",
        f"SELECT mechanical_ventilation, MAX(lowest_map_mmhg) m FROM {T} GROUP BY mechanical_ventilation",
        # days counted per patient and status
        f"SELECT patient_id, mechanical_ventilation, COUNT(*) n FROM {T} GROUP BY patient_id, mechanical_ventilation",
        # the flag is also read elsewhere in the step
        f"SELECT patient_id, mechanical_ventilation, MAX(lowest_map_mmhg) m FROM {T} "
        f"GROUP BY patient_id, mechanical_ventilation HAVING mechanical_ventilation = 1",
        # patient-level columns only
        f"SELECT patient_id, age_years, MAX(lowest_map_mmhg) m FROM {T} GROUP BY patient_id, age_years",
    ],
)
def test_legitimate_groupings_are_left_alone(sql):
    from sql_agent.validator.repair import day_columns_splitting_patients, fix_split_by_day_column

    assert fix_split_by_day_column(sql) == sql
    if "HAVING" not in sql:
        assert day_columns_splitting_patients(sql) == []


def test_a_non_binary_day_column_is_reported_by_the_grain_guard_not_rewritten():
    from llm_checker.agent import analytical_problem
    from sql_agent.validator.repair import fix_split_by_day_column

    sql = f"""WITH p AS (SELECT patient_id, lowest_gcs, MAX(CASE WHEN icu_day = 1 THEN lowest_map_mmhg END) AS m1
        FROM {T} GROUP BY patient_id, lowest_gcs) SELECT AVG(m1) FROM p"""
    assert fix_split_by_day_column(sql) == sql
    problem = analytical_problem("average MAP on day 1", sql) or ""
    assert "lowest_gcs" in problem and "splits one patient into several rows" in problem
    assert "splits one patient" not in (analytical_problem("average MAP on day 1", fix_split_by_day_column(PASTED)) or "")


def test_a_union_is_refused_with_a_message_that_says_what_to_do_instead():
    from sql_agent.validator import validate_sql

    result = validate_sql("SELECT 1 AS a UNION ALL SELECT 2 AS a")
    assert result["valid"] is False
    assert "UNION" in result["error"] and "ONE plain SELECT" in result["error"]
    assert validate_sql("DROP TABLE patients")["error"] == "Only SELECT statements are permitted."


_PER_PATIENT = (
    f"patient_metrics AS (SELECT patient_id, in_hospital_death, "
    f"SUM(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS flag_days FROM {T} "
    "GROUP BY patient_id, in_hospital_death)"
)


def test_a_column_dropped_by_a_plain_projection_is_restored_even_when_it_is_an_aggregate_alias():
    broken = (
        f"WITH {_PER_PATIENT}, grouped_patients AS (SELECT in_hospital_death FROM patient_metrics) "
        "SELECT CASE WHEN flag_days <= 2 THEN 'short' ELSE 'long' END AS band, COUNT(*) AS n, "
        "AVG(in_hospital_death) AS death_rate FROM grouped_patients GROUP BY 1 ORDER BY 1"
    )
    by_hand = (
        f"WITH {_PER_PATIENT}, grouped_patients AS (SELECT in_hospital_death, flag_days FROM patient_metrics) "
        "SELECT CASE WHEN flag_days <= 2 THEN 'short' ELSE 'long' END AS band, COUNT(*) AS n, "
        "AVG(in_hospital_death) AS death_rate FROM grouped_patients GROUP BY 1 ORDER BY 1"
    )
    result = validate_sql(broken)
    assert result["valid"] and result.get("repaired"), result
    fixed, expected = run_sql(result["sql"]), run_sql(by_hand)
    assert fixed["status"] == "success" and expected["status"] == "success"
    assert fixed["rows"] == expected["rows"] and fixed["row_count"] >= 1


def test_the_original_shape_with_patient_id_dropped_too_is_repaired():
    broken = (
        f"WITH {_PER_PATIENT}, grouped_patients AS (SELECT in_hospital_death FROM patient_metrics) "
        "SELECT COUNT(DISTINCT patient_id) AS n, AVG(flag_days) AS avg_days FROM grouped_patients"
    )
    result = validate_sql(broken)
    assert result["valid"] and result.get("repaired"), result
    assert run_sql(result["sql"])["status"] == "success"


def test_a_grouped_step_that_dropped_an_aggregate_alias_stays_unrepaired():
    broken = (
        f"WITH {_PER_PATIENT}, by_death AS (SELECT in_hospital_death, COUNT(*) AS n FROM patient_metrics "
        "GROUP BY in_hospital_death) SELECT in_hospital_death, flag_days FROM by_death"
    )
    result = validate_sql(broken)
    assert not result["valid"] and not result.get("repaired")


# --- Q2 as the model wrote it: ungrouped per-patient columns, and a group key that is not shown ----------------------

Q2_STEP = f"""
WITH patient_daily_metrics AS (
  SELECT patient_id, age_years, icu_length_of_stay_days, in_hospital_death, admission_sofa_score, mechanical_ventilation,
    MAX(CASE WHEN icu_day = 1 THEN lowest_map_mmhg END) AS map_d1,
    MAX(CASE WHEN icu_day = 3 THEN lowest_map_mmhg END) AS map_d3
  FROM {T}
  GROUP BY 1
), patient_cohort AS (
  SELECT *,
    CASE WHEN icu_length_of_stay_days >= 3 AND (map_d1 - map_d3) >= 10 THEN 'Met' ELSE 'Not met' END AS grp,
    CASE WHEN age_years < 40 THEN 'under 40' WHEN age_years < 65 THEN '40-64' ELSE '65+' END AS age_band
  FROM patient_daily_metrics
)
SELECT pc.age_band, pc.grp, COUNT(pc.patient_id) AS patients, AVG(pc.in_hospital_death) AS mortality_rate,
  AVG(pc.admission_sofa_score) AS avg_sofa_score, AVG(pc.icu_length_of_stay_days) AS avg_los,
  100.0 * COUNT(DISTINCT CASE WHEN pc.mechanical_ventilation > 0 THEN pc.patient_id END) / COUNT(pc.patient_id) AS pct_vent
FROM patient_cohort AS pc
GROUP BY pc.age_band, pc.grp, pc.age_years
ORDER BY pc.age_band, pc.grp
"""

Q2_HAND = f"""
WITH patient_daily_metrics AS (
  SELECT patient_id, age_years, icu_length_of_stay_days, in_hospital_death, admission_sofa_score,
    MAX(mechanical_ventilation) AS mechanical_ventilation,
    MAX(CASE WHEN icu_day = 1 THEN lowest_map_mmhg END) AS map_d1,
    MAX(CASE WHEN icu_day = 3 THEN lowest_map_mmhg END) AS map_d3
  FROM {T}
  GROUP BY patient_id, age_years, icu_length_of_stay_days, in_hospital_death, admission_sofa_score
), patient_cohort AS (
  SELECT *,
    CASE WHEN icu_length_of_stay_days >= 3 AND (map_d1 - map_d3) >= 10 THEN 'Met' ELSE 'Not met' END AS grp,
    CASE WHEN age_years < 40 THEN 'under 40' WHEN age_years < 65 THEN '40-64' ELSE '65+' END AS age_band
  FROM patient_daily_metrics
)
SELECT pc.age_band, pc.grp, COUNT(pc.patient_id) AS patients, AVG(pc.in_hospital_death) AS mortality_rate,
  AVG(pc.admission_sofa_score) AS avg_sofa_score, AVG(pc.icu_length_of_stay_days) AS avg_los,
  100.0 * COUNT(DISTINCT CASE WHEN pc.mechanical_ventilation > 0 THEN pc.patient_id END) / COUNT(pc.patient_id) AS pct_vent
FROM patient_cohort AS pc
GROUP BY pc.age_band, pc.grp
ORDER BY pc.age_band, pc.grp
"""


def test_the_q2_shape_is_repaired_and_matches_the_hand_written_query():
    repaired = validate_sql(Q2_STEP)
    assert repaired["valid"] and repaired["repaired"]
    assert "MAX(mechanical_ventilation) AS mechanical_ventilation" in repaired["sql"]
    assert "age_years" not in repaired["sql"].split("GROUP BY")[-1].split("ORDER BY")[0]
    mine, hand = run_sql(repaired["sql"]), run_sql(Q2_HAND)
    assert mine["status"] == hand["status"] == "success"
    assert mine["rows"] == hand["rows"]
    assert sum(row["patients"] for row in mine["rows"]) == 100  # one row per patient: every patient counted once


def test_the_unshown_group_key_is_dropped_only_when_nothing_uses_it():
    from sql_agent.validator.repair import fix_extra_group_keys

    base = f"WITH p AS (SELECT patient_id, age_years, sex, in_hospital_death FROM {T} GROUP BY ALL) "
    dropped = fix_extra_group_keys(base + "SELECT sex, COUNT(*) n FROM p GROUP BY sex, age_years")
    assert "age_years" not in dropped.split("GROUP BY")[-1]
    # used by a select item, ORDER BY or HAVING: kept
    for tail in ("SELECT sex, AVG(age_years) a FROM p GROUP BY sex, age_years",
                 "SELECT sex, COUNT(*) n FROM p GROUP BY sex, age_years ORDER BY age_years",
                 "SELECT sex, COUNT(*) n FROM p GROUP BY sex, age_years HAVING MAX(age_years) > 50"):
        assert fix_extra_group_keys(base + tail) == base + tail
    # the only key is never removed; ordinals, ROLLUP and a daily column are left alone
    for sql in (f"SELECT sex, COUNT(*) n FROM {T} GROUP BY age_years",
                f"SELECT sex, COUNT(*) n FROM {T} GROUP BY 1, age_years",
                f"SELECT sex, COUNT(*) n FROM {T} GROUP BY ROLLUP(sex, age_years)",
                f"SELECT sex, COUNT(*) n FROM {T} GROUP BY sex, lowest_map_mmhg"):
        assert fix_extra_group_keys(sql) == sql


def test_a_non_binary_day_column_next_to_patient_columns_is_still_refused():
    sql = f"SELECT patient_id, age_years, lowest_map_mmhg, MAX(icu_day) m FROM {T} GROUP BY 1"
    out = validate_sql(sql)
    assert out["sql"] == sql and "repaired" not in out  # a varying measurement is not turned into MAX behind the author's back


Q4_FILTER_ONLY_STEP = """WITH cohort AS (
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
  pa.abnormality_count"""


def test_a_plain_filter_step_that_dropped_daily_columns_gets_them_back_and_a_stray_alias_is_pointed_at_its_step():
    from sql_agent.validator import validate_sql

    result = validate_sql(Q4_FILTER_ONLY_STEP)
    assert result["valid"] and result.get("repaired")
    cohort = result["sql"].split("patient_abnormalities AS")[0]
    for column in ("icu_day", "highest_lactate_mmol_l", "highest_creatinine_mg_dl", "lowest_platelets_k_per_ul",
                   "highest_total_bilirubin_mg_dl", "lowest_bicarbonate_mmol_l"):
        assert column in cohort
    assert "t1.highest_lactate_mmol_l" not in result["sql"].split("FROM patient_abnormalities AS pa")[0].split("SELECT\n  pa.")[-1]


def test_the_same_step_reading_a_column_the_data_does_not_have_stays_an_error():
    from sql_agent.validator import validate_sql

    sql = """WITH cohort AS (SELECT patient_id, in_hospital_death FROM patients WHERE admission_sofa_score >= 6)
SELECT c.patient_id, MAX(c.not_a_real_column) AS m FROM cohort AS c GROUP BY 1"""
    result = validate_sql(sql)
    assert result["valid"] is False


def test_a_grouped_step_is_not_given_a_daily_column_it_dropped():
    from sql_agent.validator import validate_sql

    sql = """WITH per AS (SELECT patient_id, MAX(in_hospital_death) AS died FROM patients GROUP BY patient_id)
SELECT AVG(per.died) AS rate, MAX(per.lowest_map_mmhg) AS m FROM per"""
    result = validate_sql(sql)
    assert result["valid"] is False

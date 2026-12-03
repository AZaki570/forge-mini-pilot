"""Name suggestions, safe auto-rename, window-in-WHERE repair, structural errors and the sandbox running repaired SQL.

Every repair is compared with a hand-written correct query on the real dataset.
"""
import pytest

from sql_agent.tools.database import read_data, read_data_dictionary
from sql_agent.tools.execution import MAX_RESULT_ROWS, _execute_query, run_sandbox_sql, run_sql
from sql_agent.validator import validate_sql
from sql_agent.validator.binder import duckdb_hint, suggest_columns

T = "patients"


def _rows(sql: str) -> list:
    out = _execute_query(sql, MAX_RESULT_ROWS)
    assert out["status"] == "success", out
    # DuckDB runs with two threads and these queries have no ORDER BY, so compare in a fixed order
    return sorted(out["rows"], key=lambda row: [str(v) for v in row.values()])


def test_suggestions_swap_prefix_and_auto_only_when_unambiguous():
    cols = [str(c) for c in read_data().columns]
    suggestions, auto = suggest_columns("highest_pao2_fio2_ratio", cols)
    assert suggestions[0] == "lowest_pao2_fio2_ratio" and auto == "lowest_pao2_fio2_ratio"
    # two real columns share the suffix (highest_temp_c, lowest_temp_c): hint only
    suggestions, auto = suggest_columns("max_temp_c", cols)
    assert auto is None and {"highest_temp_c", "lowest_temp_c"} <= set(suggestions)
    # short suffix, similarity below 0.9: hint only
    assert suggest_columns("max_gcs", cols)[1] is None
    # a real column has nothing to suggest
    assert suggest_columns("lowest_gcs", cols) == ([], None)


def test_invented_column_is_renamed_and_matches_the_hand_written_query():
    bad = f"SELECT patient_id, icu_day FROM {T} WHERE highest_pao2_fio2_ratio < 100 ORDER BY 1, 2"
    good = f"SELECT patient_id, icu_day FROM {T} WHERE lowest_pao2_fio2_ratio < 100 ORDER BY 1, 2"
    checked = validate_sql(bad)
    assert checked["valid"] and checked["repaired"] and checked["renamed"] == {
        "highest_pao2_fio2_ratio": "lowest_pao2_fio2_ratio"
    }
    assert _rows(checked["sql"]) == _rows(good)
    assert run_sql(bad)["rows"] == _rows(good)[:100]


def test_invented_column_inside_cte_chain_is_renamed():
    bad = (
        f"WITH a AS (SELECT patient_id, MIN(highest_pao2_fio2_ratio) AS m FROM {T} GROUP BY patient_id) "
        "SELECT COUNT(*) AS n FROM a WHERE m < 100"
    )
    good = (
        f"WITH a AS (SELECT patient_id, MIN(lowest_pao2_fio2_ratio) AS m FROM {T} GROUP BY patient_id) "
        "SELECT COUNT(*) AS n FROM a WHERE m < 100"
    )
    checked = validate_sql(bad)
    assert checked["valid"] and _rows(checked["sql"]) == _rows(good)


def test_ambiguous_or_unrelated_unknown_column_gets_a_hint_not_a_repair():
    result = validate_sql(f"SELECT max_temp_c FROM {T}")
    assert not result["valid"]
    assert "Did you mean" in result["error"] and "highest_temp_c" in result["error"]
    result = validate_sql(f"SELECT zzz_unrelated FROM {T}")
    assert not result["valid"] and "not a column" in result["error"]


def test_query_defined_alias_is_not_mistaken_for_a_dataset_column():
    # `max_age` is defined by the query itself; the renamer must not touch it
    sql = (
        f"WITH a AS (SELECT patient_id, MAX(age_years) AS max_age FROM {T} GROUP BY patient_id), "
        "b AS (SELECT patient_id FROM a) SELECT max_age FROM b"
    )
    result = validate_sql(sql)
    # the step that dropped it is a plain projection of `a`, so the column is restored there (not renamed to a dataset column)
    assert result["valid"] and result.get("repaired") and "renamed" not in result
    assert "max_age" in result["sql"] and _rows(result["sql"])


def test_window_only_where_becomes_qualify():
    bad = f"SELECT patient_id, icu_day FROM {T} WHERE ROW_NUMBER() OVER (PARTITION BY patient_id ORDER BY icu_day) = 1"
    good = (
        f"SELECT patient_id, icu_day FROM {T} "
        "QUALIFY ROW_NUMBER() OVER (PARTITION BY patient_id ORDER BY icu_day) = 1"
    )
    checked = validate_sql(bad)
    assert checked["valid"] and checked["repaired"]
    assert _rows(checked["sql"]) == _rows(good)


def test_window_mixed_with_plain_where_is_not_repaired():
    result = validate_sql(
        f"SELECT patient_id FROM {T} WHERE age_years > 65 AND "
        "ROW_NUMBER() OVER (PARTITION BY patient_id ORDER BY icu_day) = 1"
    )
    assert not result["valid"] and "QUALIFY" in result["error"]


@pytest.mark.parametrize(
    "sql, fragment",
    [
        (f"SELECT patient_id FROM {T} WHERE MAX(age_years) > 3 OR sex = 'F'", "HAVING"),
        (f"SELECT AVG(MAX(age_years)) FROM {T}", "nested"),
        (f"SELECT SUM(ROW_NUMBER() OVER (ORDER BY icu_day)) FROM {T}", "inside an aggregate"),
    ],
)
def test_structural_errors_are_explained_before_execution(sql, fragment):
    result = validate_sql(sql)
    assert not result["valid"] and fragment in result["error"]


def test_valid_window_and_aggregate_uses_still_pass():
    for sql in (
        f"SELECT patient_id, SUM(age_years) OVER (PARTITION BY patient_id) s FROM {T}",
        f"SELECT sex, COUNT(*) FROM {T} WHERE patient_id IN (SELECT patient_id FROM {T} GROUP BY patient_id HAVING MAX(icu_day) > 2) GROUP BY sex",
        f"SELECT patient_id FROM {T} WHERE age_years > (SELECT AVG(age_years) FROM {T})",
    ):
        assert validate_sql(sql)["valid"], sql


def test_ambiguous_join_column_hint_names_the_fix():
    result = validate_sql(f"SELECT patient_id FROM {T} a JOIN {T} b ON a.patient_id = b.patient_id")
    assert not result["valid"] and "ambiguous" in result["error"] and "a.patient_id" in result["error"]
    dup = validate_sql(f"SELECT 1 FROM {T} p JOIN {T} p ON p.patient_id = p.patient_id")
    assert not dup["valid"] and "own alias" in dup["error"]


def test_duckdb_message_hints():
    assert "QUALIFY" in duckdb_hint("Binder Error: WHERE clause cannot contain window functions!")
    assert "GROUP BY" in duckdb_hint('Binder Error: column "x" must appear in the GROUP BY clause')
    assert duckdb_hint('Binder Error: Referenced column "highest_pao2_fio2_ratio" not found in FROM clause!') .startswith("Did you mean `lowest_pao2")


def test_sandbox_runs_the_repaired_sql():
    frame, dictionary = read_data(), read_data_dictionary()
    bad = f"SELECT patient_id, icu_day FROM {T} WHERE highest_pao2_fio2_ratio < 100 ORDER BY 1, 2"
    good = f"SELECT patient_id, icu_day FROM {T} WHERE lowest_pao2_fio2_ratio < 100 ORDER BY 1, 2"
    out = run_sandbox_sql(frame, dictionary, bad)
    assert out["status"] == "success" and "lowest_pao2_fio2_ratio" in out["sql"]
    expected = run_sandbox_sql(frame, dictionary, good)
    assert out["rows"] == expected["rows"] and "sql" not in expected


def test_unused_cohort_flag_is_applied_for_the_real_failing_query():
    from pathlib import Path

    from sql_agent.tools.execution import run_sql
    from sql_agent.validator import validate_sql
    from sql_agent.validator.repair import apply_unused_flag

    question = (
        "Among ICU patients aged 65 or older with an admission SOFA score of at least 8, identify patients who received "
        "mechanical ventilation and vasopressors on the same day within their first three ICU days. Group these "
        "patients by their primary diagnosis category and compare their in-hospital mortality rate, average ICU "
        "length of stay, average Charlson Comorbidity Index, and percentage of patients who experienced severe "
        "oxygenation impairment (PaO2/FiO2 ratio below 100) at any point during their ICU stay."
    )
    sql = """
WITH patient_cohort AS (
  SELECT patient_id, primary_diagnosis_category, in_hospital_death, icu_length_of_stay_days, charlson_comorbidity_index,
    MAX(CASE WHEN age_years >= 65 AND admission_sofa_score >= 8 AND mechanical_ventilation = 1 AND vasopressor_use = 1 AND icu_day <= 3 THEN 1 ELSE 0 END) AS meets,
    MAX(CASE WHEN lowest_pao2_fio2_ratio < 100 THEN 1 ELSE 0 END) AS severe
  FROM patients GROUP BY ALL)
SELECT pc.primary_diagnosis_category, 100.0 * AVG(pc.in_hospital_death) AS mortality, AVG(pc.icu_length_of_stay_days) AS los,
       AVG(pc.charlson_comorbidity_index) AS cci, 100.0 * AVG(pc.severe) AS severe_pct
FROM patient_cohort AS pc GROUP BY 1 ORDER BY 2 DESC"""
    fixed = apply_unused_flag(sql, question)
    assert "pc.meets = 1" in fixed.replace("\n", " ").replace("  ", " ") or "meets" in fixed.split("FROM patient_cohort")[1]
    assert apply_unused_flag(sql, None) == sql  # without the question nothing is touched
    # the measure flag (severe) is read, and a flag that IS a requested measure is never turned into a filter
    unused_measure = sql.replace("100.0 * AVG(pc.severe) AS severe_pct", "1 AS one")
    assert "severe = 1" not in apply_unused_flag(unused_measure, question)
    assert validate_sql(fixed)["valid"] and run_sql(fixed)["status"] == "success"


def test_dropped_column_and_invented_column_in_one_query_report_both_problems():
    """A real checker query: a step dropped primary_diagnosis_category (restorable), and a later step reads a daily
    measure through a DISTINCT per-patient step (not safely fixable). The model must hear about both."""
    sql = """
WITH filtered_days AS (
  SELECT patient_id, icu_day, mechanical_ventilation, highest_pao2_fio2_ratio, in_hospital_death FROM patients WHERE age_years >= 65),
cohort AS (
  SELECT DISTINCT t1.patient_id, t1.primary_diagnosis_category, t1.in_hospital_death FROM filtered_days AS t1)
SELECT c.primary_diagnosis_category, AVG(CASE WHEN c.highest_pao2_fio2_ratio < 100 THEN 1 ELSE 0 END) AS pct
FROM cohort AS c GROUP BY c.primary_diagnosis_category"""
    result = validate_sql(sql)
    assert not result["valid"]
    assert "does not select `primary_diagnosis_category`" in result["error"]
    assert "Also, once that is fixed" in result["error"]
    assert "lowest_pao2_fio2_ratio" in result["error"]  # the did-you-mean for the invented column


def test_dropped_column_plus_an_invented_column_is_repaired_when_both_are_safe():
    sql = """
WITH fd AS (SELECT patient_id, icu_day, highest_pao2_fio2_ratio FROM patients WHERE age_years >= 65),
c AS (SELECT patient_id, primary_diagnosis_category, MAX(CASE WHEN highest_pao2_fio2_ratio < 100 THEN 1 ELSE 0 END) AS low
      FROM fd GROUP BY ALL)
SELECT primary_diagnosis_category, AVG(low) AS pct FROM c GROUP BY 1"""
    result = validate_sql(sql)
    assert result["valid"] and result["repaired"]
    assert "lowest_pao2_fio2_ratio" in result["sql"] and "primary_diagnosis_category" in result["sql"].split("FROM patients")[0]
    assert run_sql(sql)["status"] == "success"


def _truth_age_by_sex():
    return read_data().drop_duplicates("patient_id").groupby("sex").age_years.mean().to_dict()


@pytest.mark.parametrize("sql", [
    "SELECT sex, AVG(age_years) AS avg_age FROM patients GROUP BY sex",
    "SELECT p.sex, AVG(p.age_years) AS avg_age FROM patients AS p GROUP BY p.sex",
    "SELECT sex, CAST(AVG(age_years) AS DOUBLE) AS avg_age FROM patients GROUP BY 1 ORDER BY sex",
])
def test_patient_level_averages_over_daily_rows_become_per_patient(sql):
    checked = validate_sql(sql)
    assert checked["valid"] and checked["repaired"] and "DISTINCT" in checked["sql"].upper()
    rows = run_sql(sql)["rows"]
    got = {row["sex"]: list(row.values())[1] for row in rows}
    assert got.keys() == _truth_age_by_sex().keys()
    for sex, value in _truth_age_by_sex().items():
        assert abs(got[sex] - value) < 1e-6


@pytest.mark.parametrize("sql", [
    "SELECT sex, AVG(highest_lactate_mmol_l) FROM patients GROUP BY sex",  # a daily column: averaging days is right
    "SELECT sex, COUNT(*) FROM patients GROUP BY sex",  # counting days
    "SELECT sex, AVG(age_years) FROM patients WHERE mechanical_ventilation = 1 GROUP BY sex",  # daily filter
    "SELECT sex, AVG(age_years) FROM (SELECT DISTINCT patient_id, sex, age_years FROM patients) GROUP BY sex",  # already per patient
])
def test_other_queries_are_not_rewritten_by_the_per_patient_repair(sql):
    from sql_agent.validator.repair import fix_repeated_attributes

    assert fix_repeated_attributes(sql) == sql


def test_workflow_answers_average_age_by_sex_per_patient_even_when_the_model_writes_it_raw():
    from unittest.mock import MagicMock

    from sql_agent.agent import ask_agent
    from sql_agent.state import SQLResponse
    from sql_agent.workflow import build_sql_workflow

    generator = MagicMock()
    generator.invoke.return_value = {"structured_response": SQLResponse(
        status="success", sql="SELECT sex, AVG(age_years) AS avg_age FROM patients GROUP BY sex",
        counted_by="value", key_columns=["sex"])}
    out = ask_agent(build_sql_workflow(generator), "What is the average age for each sex?",
                    dataset=read_data(), data_dictionary=read_data_dictionary())
    assert out.result.status == "success", out.result.error
    assert "DISTINCT" in out.result.metadata.sql.upper() and generator.invoke.call_count == 1
    got = {row["sex"]: row["avg_age"] for row in out.result.data.rows}
    for sex, value in _truth_age_by_sex().items():
        assert abs(got[sex] - value) < 1e-6

"""Problems found by running the hard questions: a patient split by a daily flag in a joined step, columns of a grouped step
left out of the GROUP BY, a WITH step that shadows a table, comments in the SQL, and a reply with no SQL."""
from pathlib import Path
from unittest.mock import MagicMock

import duckdb
import pandas as pd
import pytest

from sql_agent.agent import ask_agent
from sql_agent.state import SQLResponse
from sql_agent.tools.database import read_data, read_data_dictionary
from sql_agent.validator import strip_sql_comments, validate_sql
from sql_agent.validator.repair import fix_split_by_day_column, fix_ungrouped
from sql_agent.validator.safety import validate_safety
from sql_agent.workflow import build_sql_workflow

DATA = Path(__file__).resolve().parents[3] / "data" / "icu_synthetic_patient_days.csv"


@pytest.fixture(scope="module")
def con():
    connection = duckdb.connect()
    connection.register("frame", pd.read_csv(DATA))
    connection.execute("CREATE TABLE patients AS SELECT * FROM frame")
    return connection


# --- 1. a patient split by a daily flag (join, numbered GROUP BY, conditional counts) ------------------------------

SPLIT = """
WITH per_patient AS (
  SELECT t1.patient_id, t1.in_hospital_death, t1.charlson_comorbidity_index, t1.icu_length_of_stay_days, t1.vasopressor_use,
    MAX(CASE WHEN t1.icu_day <= 3 AND t1.highest_lactate_mmol_l > 4 THEN 1 ELSE 0 END) AS a_lactate,
    COUNT(CASE WHEN t1.icu_day <= 3 THEN t1.highest_lactate_mmol_l END) AS m_lactate
  FROM patients AS t1
  JOIN (SELECT DISTINCT patient_id FROM patients WHERE admission_sofa_score >= 6) AS t2 ON t1.patient_id = t2.patient_id
  GROUP BY 1, 2, 3, 4, 5
)
SELECT COUNT(*) AS n_rows, COUNT(DISTINCT patient_id) AS n_patients FROM per_patient
"""


def test_a_joined_step_with_numbered_group_by_and_conditional_counts_gets_one_row_per_patient(con):
    frame = pd.read_csv(DATA)
    expected = frame.loc[frame.admission_sofa_score >= 6, "patient_id"].nunique()
    n_rows, n_patients = con.execute(SPLIT).fetchone()
    assert n_patients == expected and n_rows > expected  # a patient on vasopressors some days and not others is two rows

    fixed = fix_split_by_day_column(SPLIT)
    assert fixed != SPLIT and "MAX(t1.vasopressor_use) AS vasopressor_use" in fixed
    assert con.execute(fixed).fetchone() == (expected, expected)
    assert validate_sql(SPLIT).get("repaired") is True


def test_counting_days_per_patient_and_status_is_still_left_alone():
    days = ("WITH s AS (SELECT patient_id, mechanical_ventilation, COUNT(*) AS n FROM patients GROUP BY 1, 2) "
            "SELECT * FROM s")
    assert fix_split_by_day_column(days) == days


# --- 2. columns of an already grouped step, grouped by the same key -------------------------------------------------

FROM_GROUPED = """
WITH pm AS (
  SELECT primary_diagnosis_category, COUNT(DISTINCT patient_id) AS qualifying_patients_count, AVG(in_hospital_death) AS mort
  FROM patients GROUP BY primary_diagnosis_category
), rec AS (
  SELECT primary_diagnosis_category AS cat, MAX(vasopressor_use) AS flag FROM patients GROUP BY primary_diagnosis_category, patient_id
)
SELECT pm.primary_diagnosis_category, pm.qualifying_patients_count, pm.mort, 100.0 * AVG(rec.flag) AS rate
FROM pm JOIN rec ON pm.primary_diagnosis_category = rec.cat
GROUP BY pm.primary_diagnosis_category
ORDER BY rate DESC
"""


def test_columns_of_a_step_grouped_by_the_same_key_are_added_to_the_group_by(con):
    with pytest.raises(duckdb.Error):
        con.execute(FROM_GROUPED)
    fixed = fix_ungrouped(FROM_GROUPED)
    assert fixed != FROM_GROUPED
    rows = con.execute(fixed).fetchall()
    categories = pd.read_csv(DATA)["primary_diagnosis_category"].nunique()
    assert len(rows) == categories  # one row per diagnosis category, no extra splitting
    assert validate_sql(FROM_GROUPED)["valid"] is True


def test_a_step_with_a_finer_key_than_the_select_groups_by_is_not_touched():
    finer = ("WITH pm AS (SELECT primary_diagnosis_category, sex, COUNT(*) AS n FROM patients GROUP BY 1, 2) "
             "SELECT pm.primary_diagnosis_category, pm.n, MAX(pm.n) AS m FROM pm GROUP BY pm.primary_diagnosis_category")
    assert fix_ungrouped(finer) == finer  # n differs between the sexes of one category: no single value to group by


def test_a_select_without_group_by_that_mixes_aggregates_and_the_columns_of_a_grouped_step_gets_one(con):
    mixed = ("WITH pm AS (SELECT primary_diagnosis_category, COUNT(*) AS n FROM patients GROUP BY primary_diagnosis_category) "
             "SELECT pm.primary_diagnosis_category, pm.n, MAX(pm.n) AS m FROM pm")
    fixed = fix_ungrouped(mixed)
    assert fixed != mixed
    assert len(con.execute(fixed).fetchall()) == pd.read_csv(DATA)["primary_diagnosis_category"].nunique()


# --- 3. a WITH step named like a table ------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["patient_summary", "patients", "PATIENTS"])
def test_a_step_named_like_a_table_is_rejected_with_a_clear_message(name):
    result = validate_safety(f"WITH {name} AS (SELECT patient_id FROM patients) SELECT COUNT(*) FROM {name}")
    assert result["valid"] is False
    assert "same as a table you can read" in result["error"] and name.lower() in result["error"].lower()


def test_an_ordinarily_named_step_is_fine():
    assert validate_safety("WITH per_patient AS (SELECT patient_id FROM patients) SELECT COUNT(*) FROM per_patient")["valid"]


# --- 4. comments ----------------------------------------------------------------------------------------------------


def test_comments_are_stripped_and_literals_are_kept():
    sql = ("-- the cohort\nSELECT COUNT(DISTINCT patient_id) AS n /* patients */ FROM patients "
           "WHERE primary_diagnosis_category <> '--not a comment' -- trailing")
    clean = strip_sql_comments(sql)
    assert "the cohort" not in clean and "patients */" not in clean and "trailing" not in clean
    assert "'--not a comment'" in clean
    assert strip_sql_comments("SELECT 1") == "SELECT 1"
    assert strip_sql_comments("not sql at all (") == "not sql at all ("


def test_stripping_comments_is_not_a_repair_and_the_checked_sql_is_the_clean_text():
    result = validate_sql("SELECT COUNT(DISTINCT patient_id) AS n -- how many\nFROM patients")
    assert result["valid"] is True and "how many" not in result["sql"] and not result.get("repaired")


def test_the_stored_sql_of_a_commented_query_is_the_stripped_one():
    commented = "SELECT COUNT(DISTINCT patient_id) AS patient_count -- how many\nFROM patients"
    agent = MagicMock()
    agent.invoke.return_value = {"structured_response": SQLResponse(status="success", sql=commented, counted_by="patients")}
    out = ask_agent(build_sql_workflow(agent), "How many patients are there?", dataset=read_data(),
                    data_dictionary=read_data_dictionary())
    assert out.result.status == "success"
    assert "how many" not in (out.result.metadata.sql or "")


# --- 5. a reply with no SQL -----------------------------------------------------------------------------------------


def test_a_reply_with_no_sql_is_asked_again_at_once_with_a_one_line_message():
    good = "SELECT COUNT(DISTINCT patient_id) AS patient_count FROM patients"
    replies = [SQLResponse(status="success", sql=None, counted_by="patients"),
               SQLResponse(status="success", sql=good, counted_by="patients")]
    agent = MagicMock()
    agent.invoke.side_effect = lambda _i, config=None: {"structured_response": replies.pop(0)}
    out = ask_agent(build_sql_workflow(agent), "How many patients are there?", dataset=read_data(),
                    data_dictionary=read_data_dictionary())
    assert out.result.status == "success" and agent.invoke.call_count == 2
    second = agent.invoke.call_args_list[1].args[0]["messages"][0]["content"]
    assert "The reply had no SQL; return the full query in the sql field." in second

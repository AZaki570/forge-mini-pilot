"""Small things found while hardening the pipeline: titles cut at a word, constant columns passed through plain steps."""
from pathlib import Path

import duckdb
import pandas as pd

from sql_agent.result_builder import clip_title
from sql_agent.validator import validate_sql

FRAME = pd.read_csv(Path(__file__).resolve().parents[3] / "data" / "icu_synthetic_patient_days.csv")
PF = ("pf AS (SELECT patient_id, SUM(CASE WHEN mechanical_ventilation > 0 THEN 1 ELSE 0 END) AS flag_days, "
      "MAX(in_hospital_death) AS died FROM patients GROUP BY patient_id)")


def run(sql):
    connection = duckdb.connect()
    connection.register("patients", FRAME)
    return connection.execute(sql).df()


def test_a_long_title_is_cut_at_a_word_with_an_ellipsis_never_inside_one():
    title = ("Mortality Rate and Recovery of Patients with Hypotension and Vasopressor Use Across Diagnosis Categories")
    clipped = clip_title(title)
    assert len(clipped) <= 80 and clipped.endswith("…")
    assert clipped[:-1] in title and title[len(clipped) - 1] == " "
    assert clip_title("Short title") == "Short title"
    assert clip_title("x" * 120) == "x" * 79 + "…"  # one long word: nothing to back up to


def test_a_column_passed_through_a_plain_step_from_a_per_patient_step_is_constant_per_patient():
    """`flag_days` is a SUM alias of the per-patient step: a later step that passes it on and groups by patient is fine."""
    sql = f"WITH {PF}, q AS (SELECT patient_id, flag_days, died FROM pf) SELECT patient_id, flag_days, MAX(died) AS d FROM q GROUP BY patient_id"
    checked = validate_sql(sql)
    assert checked["valid"] and checked.get("repaired")
    frame = run(checked["sql"])
    assert len(frame) == FRAME.patient_id.nunique()
    expected = FRAME.groupby("patient_id").mechanical_ventilation.sum()
    assert frame.set_index("patient_id").flag_days.sort_index().tolist() == expected.sort_index().tolist()


def test_a_chain_of_two_plain_steps_still_counts_as_constant():
    sql = (f"WITH {PF}, q AS (SELECT patient_id, flag_days FROM pf), r AS (SELECT patient_id, flag_days FROM q) "
           "SELECT patient_id, flag_days, COUNT(*) AS n FROM r GROUP BY patient_id")
    checked = validate_sql(sql)
    assert checked.get("repaired")
    assert len(run(checked["sql"])) == FRAME.patient_id.nunique()


def test_a_group_coarser_than_a_patient_is_still_left_alone():
    sql = f"WITH {PF} SELECT CASE WHEN flag_days <= 2 THEN 'a' ELSE 'b' END AS grp, flag_days, COUNT(*) AS n FROM pf GROUP BY 1"
    assert not validate_sql(sql).get("repaired")

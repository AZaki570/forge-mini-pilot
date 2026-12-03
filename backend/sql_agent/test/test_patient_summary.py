"""The code-built `patient_summary` relation: one row per patient, equal to an independent DuckDB computation."""
import json
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from core import patient_summary as ps
from sql_agent.prefetched_context import build_prefetched_context
from sql_agent.tools.database import use_dataset
from sql_agent.tools.execution import run_sandbox_sql, run_sql
from sql_agent.validator import validate_sql

DATA = Path(__file__).resolve().parents[3] / "data"


@pytest.fixture(scope="module")
def frame():
    return pd.read_csv(DATA / "icu_synthetic_patient_days.csv")


@pytest.fixture(scope="module")
def dictionary():
    return pd.read_csv(DATA / "data_dictionary.csv")


@pytest.fixture(scope="module")
def summary(frame, dictionary):
    built = ps.build_patient_summary(frame, dictionary)
    assert built is not None
    return built


def reference(frame, sql):
    con = duckdb.connect()
    con.register("patients", frame)
    return con.execute(sql).df()


def test_one_row_per_patient_with_the_stable_columns(summary, frame):
    out = summary.frame
    assert len(out) == frame["patient_id"].nunique() and out["patient_id"].is_unique
    assert summary.skipped == []
    for name in ("n_icu_days", "ever_mechanical_ventilation", "days_mechanical_ventilation",
                 "ever_vasopressor_use", "days_vasopressor_use"):
        assert name in out.columns


def test_flag_and_count_columns_equal_an_independent_computation(summary, frame):
    expected = reference(frame, """
        SELECT patient_id, COUNT(*) AS n_icu_days,
               MAX(mechanical_ventilation) AS ever_mechanical_ventilation,
               SUM(mechanical_ventilation) AS days_mechanical_ventilation,
               MAX(vasopressor_use) AS ever_vasopressor_use, SUM(vasopressor_use) AS days_vasopressor_use,
               ANY_VALUE(icu_discharge_location) AS icu_discharge_location, ANY_VALUE(age_years) AS age_years
        FROM patients GROUP BY patient_id ORDER BY patient_id""")
    got = summary.frame.sort_values("patient_id").reset_index(drop=True)
    for column in expected.columns:
        assert got[column].tolist() == expected[column].tolist(), column


def test_numeric_stay_summaries_equal_an_independent_computation(summary, frame):
    for column in summary.plan.numeric_day:
        expected = reference(frame, f"""
            SELECT patient_id, MIN({column}) AS lo, MAX({column}) AS hi, AVG({column}) AS mean_,
                   arg_min({column}, icu_day) AS first_, arg_max({column}, icu_day) AS last_
            FROM patients GROUP BY patient_id ORDER BY patient_id""")
        got = summary.frame.sort_values("patient_id").reset_index(drop=True)
        for mine, theirs in ((f"stay_min_{column}", "lo"), (f"stay_max_{column}", "hi"), (f"stay_mean_{column}", "mean_"),
                             (f"first_{column}", "first_"), (f"last_{column}", "last_")):
            pd.testing.assert_series_equal(
                got[mine].astype(float), expected[theirs].astype(float), check_names=False, check_exact=False,
                rtol=1e-9, obj=mine)


def test_every_derived_column_is_counted_and_described(summary, frame):
    plan = summary.plan
    derived = [c for c in summary.frame.columns if c not in frame.columns]
    # 1 + 2 per flag + 5 per numeric daily column (the 22 numeric daily columns of the synthetic data)
    assert len(derived) == 1 + 2 * len(plan.binary_day) + 5 * len(plan.numeric_day) == 115
    described = {e["name"] for e in ps.derived_entries(plan, None, set(frame.columns))}
    assert described == set(derived)


def test_the_dictionary_decides_which_columns_are_patient_level_not_the_data(frame, dictionary):
    """A column the dictionary files at Patient level is one value per patient (the first) even when the data varies; a column
    whose level the dictionary does not state is left out, whatever the data looks like."""
    broken = frame.copy()
    broken["sex"] = broken.groupby("patient_id").cumcount() % 2  # varies from day to day in the data
    built = ps.build_patient_summary(broken, dictionary)
    assert "sex" in built.frame.columns and len(built.frame) == broken["patient_id"].nunique()
    unstated = dictionary.copy()
    unstated.loc[unstated["variable"] == "sex", "level"] = "Unspecified"
    left_out = ps.build_patient_summary(frame, unstated)
    assert "sex" not in left_out.frame.columns

def test_the_identifier_is_detected_by_name_not_hardcoded(frame, dictionary):
    renamed = frame.rename(columns={"patient_id": "anonymized_id"})
    d = dictionary.copy()
    d["variable"] = d["variable"].replace({"patient_id": "anonymized_id"})
    built = ps.build_patient_summary(renamed, d)
    assert built is not None and built.plan.entity == "anonymized_id"
    assert built.frame["anonymized_id"].is_unique and "patient_id" not in built.frame.columns


def test_no_identifier_or_no_day_column_means_no_summary(frame, dictionary):
    assert ps.build_patient_summary(frame.drop(columns=["patient_id"]), dictionary) is None
    assert ps.build_patient_summary(frame.drop(columns=["icu_day"]), dictionary) is None
    assert ps.build_patient_summary(frame, dictionary.drop(columns=["level"])) is None


def test_the_relation_is_queryable_validated_and_matches_pandas(frame, dictionary):
    sql = ("SELECT icu_discharge_location, COUNT(*) AS patients FROM patient_summary "
           "WHERE ever_mechanical_ventilation = 1 AND in_hospital_death = 0 GROUP BY 1 ORDER BY 1")
    assert validate_sql(sql)["valid"]
    with use_dataset(frame, dictionary):
        result = run_sql(sql)
    assert result["status"] == "success", result
    vent = frame[frame.mechanical_ventilation == 1].patient_id.unique()
    per_patient = frame.drop_duplicates("patient_id")
    truth = (per_patient[per_patient.patient_id.isin(vent) & (per_patient.in_hospital_death == 0)]
             .groupby("icu_discharge_location").size().sort_index())
    assert {r["icu_discharge_location"]: r["patients"] for r in result["rows"]} == truth.to_dict()
    # the user's SQL sandbox sees it too
    sandbox = run_sandbox_sql(frame, dictionary, "SELECT COUNT(*) AS n FROM patient_summary")
    assert sandbox["status"] == "success" and sandbox["rows"][0]["n"] == frame["patient_id"].nunique()


def test_an_unknown_summary_column_is_still_a_semantic_error(frame, dictionary):
    with use_dataset(frame, dictionary):
        result = validate_sql("SELECT stay_median_lowest_map_mmhg FROM patient_summary")
    assert result["valid"] is False and result["stage"] == "semantic"


def test_the_prompt_lists_the_relation_and_only_the_relevant_stay_columns(frame, dictionary):
    context = json.loads(build_prefetched_context(
        "What is the average lowest mean arterial pressure of patients ever on mechanical ventilation?"
    ).split("\n", 1)[1].rsplit("\n", 1)[0])
    block = context["patient_summary"]
    assert block["table"] == "patient_summary" and "one row per patient" in block["use"].lower()
    assert "ever_mechanical_ventilation" in block["only_in_patient_summary_not_in_patients"]
    names = {e["name"] for e in context["data_dictionary"]["columns"]}
    assert "stay_min_lowest_map_mmhg" in names and "stay_min_lowest_gcs" not in names


def test_switched_off_it_disappears_everywhere(frame, dictionary, monkeypatch):
    monkeypatch.setenv("SECUREQUERY_PATIENT_SUMMARY", "off")
    context = build_prefetched_context("average lowest map for ventilated patients")
    assert "patient_summary" not in context
    sql = "SELECT COUNT(*) FROM patient_summary"
    with use_dataset(frame, dictionary):
        assert validate_sql(sql)["valid"] is False
        assert run_sql(sql)["status"] == "error"


def test_the_added_prompt_stays_small():
    import tiktoken

    encoder = tiktoken.get_encoding("o200k_base")
    assert len(encoder.encode(ps.USE_NOTE)) <= 150

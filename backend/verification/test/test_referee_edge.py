"""Referee/table edge cases: several measures in one table, unit scales, loose column names."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from forge.brief import dataset_facts  # noqa: E402
from forge.referee import referee  # noqa: E402
from forge.tests.test_tables import table_attempt  # noqa: E402
from forge.tests.conftest import df, dictionary, columns  # noqa: E402,F401

LACTATE = {"primary_diagnosis_category", "highest_lactate_mmol_l", "patient_id"}


@pytest.fixture
def facts(df, columns):
    return dataset_facts(df, columns)


def test_other_measures_are_not_range_checked_against_the_single_ranged_column(facts):
    # an average age beside a patient total, a percent share and a day count: only age has a documented range
    rows = [{"sex": "Female", "n": 20, "avg_age": 61.5, "total_days": 500, "share_pct": 45.0},
            {"sex": "Male", "n": 15, "avg_age": 58.2, "total_days": 400, "share_pct": 55.0}]
    used = {"sex", "age_years", "patient_id"}
    verdict = referee(table_attempt("writer", rows, keys=("sex",), columns_used=used),
                      table_attempt("checker", rows, keys=("sex",), columns_used=used), facts)
    assert verdict.status == "pass", verdict.reason


def test_percent_and_fraction_columns_in_one_table_still_compare(facts):
    writer = [{"diagnosis": "Sepsis", "n": 20, "rate_pct": 45.0, "avg_lactate": 3.1}]
    checker = [{"diagnosis": "Sepsis", "n": 20, "rate_pct": 45.0, "avg_lactate": 3.1}]
    assert referee(table_attempt("writer", writer), table_attempt("checker", checker), facts).status == "pass"
    wrong = [{"diagnosis": "Sepsis", "n": 20, "rate_pct": 0.45, "avg_lactate": 3.1}]
    assert referee(table_attempt("writer", writer), table_attempt("checker", wrong), facts).status == "retry"

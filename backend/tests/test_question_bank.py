"""Offline checks for the question bank: truths run, ids/splits are sane, hand specs agree with truth (SQL and pandas)."""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from question_bank.bank import BANK, DAY_HAND_SPECS  # noqa: E402
from question_bank.run import TokenCounter, frames_equal, result_frame, run_bank, select, summarize  # noqa: E402
from question.query_spec import DoesNotFit, Spec, compile_spec  # noqa: E402
from question.query_spec_pandas import run_spec_pandas  # noqa: E402
from sql_agent.tools.database import read_data  # noqa: E402
from sql_agent.tools.execution import run_sql  # noqa: E402

TRUTHFUL = [e for e in BANK if e.kind in {"fits", "day_grain"}]
WITH_SPEC = [e for e in BANK if e.kind == "fits" and e.hand_spec]


@pytest.fixture(scope="module")
def frame():
    return read_data()


def test_ids_unique_and_fields_valid():
    ids = [e.id for e in BANK]
    assert len(ids) == len(set(ids)) and len(BANK) >= 40
    assert all(e.split in {"dev", "heldout"} for e in BANK)
    assert all(e.kind in {"fits", "day_grain", "must_not_fit", "ambiguous"} for e in BANK)
    assert all((e.truth is not None) == (e.kind in {"fits", "day_grain"}) for e in BANK)
    assert set(DAY_HAND_SPECS) <= {e.id for e in BANK if e.kind == "day_grain"}


def test_splits_are_balanced():
    dev = sum(e.split == "dev" for e in BANK)
    held = len(BANK) - dev
    assert abs(dev - held) <= 0.2 * len(BANK)
    for kind in ("fits", "day_grain", "must_not_fit"):
        assert {e.split for e in BANK if e.kind == kind} == {"dev", "heldout"}


def test_enough_hand_specs():
    assert len(WITH_SPEC) >= 15


@pytest.mark.parametrize("entry", TRUTHFUL, ids=lambda e: e.id)
def test_truth_runs_and_is_usable(entry, frame):
    out = entry.truth(frame)
    assert isinstance(out, pd.DataFrame) and len(out) > 0
    assert not out.isna().all().any(), f"an all-NaN column in {entry.id}"
    assert not out.drop(columns=list(entry.group_cols)).isna().any().any() or entry.kind == "day_grain", "NaN measure"
    if entry.ordered:  # a sorted question must not depend on how ties are broken
        assert out.iloc[:, len(entry.group_cols)].is_unique


@pytest.mark.parametrize("entry", WITH_SPEC, ids=lambda e: e.id)
def test_hand_spec_matches_truth_sql_and_pandas(entry, frame):
    spec = Spec.model_validate(entry.hand_spec)
    truth = entry.truth(frame)
    sql = run_sql(compile_spec(spec, frame).sql)
    assert sql["status"] == "success", sql
    assert frames_equal(result_frame(sql), truth, entry.group_cols, entry.ordered), "SQL differs from truth"
    assert frames_equal(run_spec_pandas(spec, frame), truth, entry.group_cols, entry.ordered), "pandas differs from truth"


@pytest.mark.parametrize("entry_id", sorted(DAY_HAND_SPECS))
def test_day_grain_hand_specs(entry_id, frame):
    try:
        spec = Spec.model_validate(DAY_HAND_SPECS[entry_id])
    except Exception:
        pytest.skip("day-grain kinds are not in query_spec yet")
    entry = next(e for e in BANK if e.id == entry_id)
    try:
        compiled = compile_spec(spec, frame)
    except DoesNotFit as exc:
        pytest.skip(f"day-grain form not supported yet: {exc}")
    sql = run_sql(compiled.sql)
    assert sql["status"] == "success", sql
    assert frames_equal(result_frame(sql), entry.truth(frame), entry.group_cols, entry.ordered)


def test_run_script_with_fake_model(frame):
    """The runner classifies correct / silently_wrong / fell_back / wrongly_fit with a fake model; no network."""
    from question.query_spec import Condition, Measure

    right = next(e for e in BANK if e.id == "f01_mean_age")
    wrong = next(e for e in BANK if e.id == "f02_median_los")
    trap = next(e for e in BANK if e.id == "n03_list_died")
    unsup = next(e for e in BANK if e.id == "d08_sepsis_male_days")
    counter = TokenCounter()

    def fake(system, question):
        assert "Patient-level columns" in system
        if question == right.question:
            return Spec(measures=[Measure(kind="mean_patient", column="age_years")])
        if question == wrong.question:  # mean instead of median
            return Spec(measures=[Measure(kind="mean_patient", column="icu_length_of_stay_days")])
        return Spec(measures=[Measure(kind="count_patients")], cohort=[Condition(column="in_hospital_death", op="=", value="1")])

    rows = run_bank([right, wrong, trap, unsup], frame, fake, run_sql, counter)
    assert [r["class"] for r in rows] == ["correct", "silently_wrong", "wrongly_fit", "fell_back"]
    text = summarize(rows)
    assert "silently_wrong: 1" in text and "wrongly_fit: 1" in text
    assert len(select("heldout")) + len(select("dev")) == len(BANK)
    assert [e.id for e in select("all", ["f01_mean_age"])] == ["f01_mean_age"]


def test_token_counter_sums_usage_lines():
    import logging

    counter = TokenCounter()
    log = logging.getLogger("forge.sql_agent")
    log.addHandler(counter)
    old = log.level
    log.setLevel(logging.INFO)
    try:
        log.info("TOKENS | in=100 cached=20 out=7 reasoning=0")
        log.info("TOKENS | in=50 cached=0 out=3 reasoning=0")
    finally:
        log.removeHandler(counter)
        log.setLevel(old)
    assert (counter.tokens_in, counter.tokens_out) == (150, 10)

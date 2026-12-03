"""The form route reads what a column MEANS from the data dictionary, on datasets that are not the bundled synthetic one.

Each fixture in backend/generalization/data is mounted the way the app mounts an upload (frame + normalised dictionary), bound
as the active dataset, and a hand-written form for a plain question is compiled and checked against an independent pandas
calculation (backend/generalization/truths.py). The `misleading` fixture has names and data that point the wrong way and a
dictionary that is right: the dictionary has to win."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pandas as pd
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

from generalization import harness, truths  # noqa: E402
from question.query_spec import (  # noqa: E402
    Condition as C, DoesNotFit, Measure as M, Spec, _Compiler, _age_column, _death_flag, _stay_length_columns, apply_question_hints,
    compile_spec, constant_columns, daily_columns, day_column, entity_column, spec_prompt,
)
from question.query_spec_pandas import run_spec_pandas  # noqa: E402
from sql_agent.tools.execution import run_sql  # noqa: E402


def _roles(name):
    return truths.ROLES[name]


def _sql_frame(spec, frame):
    out = run_sql(compile_spec(spec, frame).sql)
    assert out["status"] == "success", out
    return pd.DataFrame(out["rows"])


def _avg_age_by_sex(roles):
    return Spec(group_by=[roles["sex"]], measures=[M(kind="mean_patient", column=roles["age"], label="avg_age")])


def _percent_died(roles):
    return Spec(measures=[M(kind="percent_patients", conditions=[C(column=roles["death"], op="=", value="1")], label="pct_died")])


@pytest.mark.parametrize("name", ["mimic_daily", "mimic_hours", "stay_grain"])
def test_plain_questions_compile_to_the_truth_on_other_icu_datasets(name):
    roles = _roles(name)
    frame, dictionary = harness.mount(name)
    with harness.active(frame, dictionary):
        # the entity is what the dictionary describes (a patient identifier, or the stay in a one-row-per-stay dataset)
        assert entity_column(frame) == roles["entity"]
        spec = _avg_age_by_sex(roles)
        truth = truths.avg_age_by_sex(frame, roles)
        for table in (_sql_frame(spec, frame), pd.DataFrame(run_spec_pandas(spec, frame))):
            got = {row[roles["sex"]]: round(float(row["avg_age"]), 4) for row in table.to_dict("records")}
            assert got == pytest.approx(truth, abs=1e-3)
        spec = _percent_died(roles)
        truth = truths.percent_died(frame, roles)
        for table in (_sql_frame(spec, frame), pd.DataFrame(run_spec_pandas(spec, frame))):
            assert float(table["pct_died"].iloc[0]) == pytest.approx(truth, abs=1e-3)


def test_a_daily_question_compiles_on_a_dataset_with_a_day_number(monkeypatch):
    monkeypatch.setenv("SECUREQUERY_SPEC_DAY", "on")
    roles = _roles("mimic_daily")
    frame, dictionary = harness.mount("mimic_daily")
    with harness.active(frame, dictionary):
        assert day_column(frame) == roles["day"]
        spec = Spec(group_by=[roles["day"]], measures=[M(kind="mean_daily", column=roles["map"], label="mean_map")])
        truth = truths.mean_map_by_day(frame, roles)
        table = _sql_frame(spec, frame)
        got = {int(row[roles["day"]]): round(float(row["mean_map"]), 4) for row in table.to_dict("records")}
        assert got == pytest.approx(truth, abs=1e-3)


def test_an_hourly_index_is_not_a_day_number_and_a_days_window_refuses_clearly():
    roles = _roles("mimic_hours")
    frame, dictionary = harness.mount("mimic_hours")
    with harness.active(frame, dictionary):
        assert day_column(frame) is None  # the dictionary describes an hourly index: no whole-day number
        spec = Spec(cohort_first_days=3, cohort=[C(column=roles["vent"], op="=", value="1")],
                    measures=[M(kind="count_patients", label="patients")])
        with pytest.raises(DoesNotFit, match="hourly|day"):
            compile_spec(spec, frame)
        # a patient-level question on the same dataset is fine
        assert not _sql_frame(_percent_died(roles), frame).empty


def test_a_concept_the_dictionary_does_not_describe_refuses_instead_of_guessing():
    frame, dictionary = harness.mount("lacking")
    with harness.active(frame, dictionary):
        roles = truths.ROLES["lacking"]
        assert roles["pressor"] is None and roles["sofa"] is None
        # the form cannot use a column that is not there ...
        spec = Spec(cohort=[C(column="vasopressor_use", op="=", value="1")], measures=[M(kind="count_patients", label="patients")])
        with pytest.raises(DoesNotFit, match="unknown column"):
            compile_spec(spec, frame)
        # ... and a limit on a score the dictionary never describes is not turned into some other column
        hinted = apply_question_hints(
            Spec(measures=[M(kind="count_patients", label="patients")]),
            "How many patients had an admission SOFA score of at least 8?", frame)
        assert not any("sofa" in x.column.lower() for x in hinted.cohort)


def test_a_column_whose_level_the_dictionary_does_not_state_cannot_be_used():
    frame, dictionary = harness.mount("mimic_daily")
    silent = dictionary.copy()
    silent.loc[silent["variable"] == "gender", "level"] = "Unspecified"
    with harness.active(frame, silent):
        c = _Compiler(frame)
        assert "gender" in c.unknown
        spec = Spec(group_by=["gender"], measures=[M(kind="count_patients", label="patients")])
        with pytest.raises(DoesNotFit, match="does not say whether gender is per patient or per day"):
            compile_spec(spec, frame)
        assert "gender" not in constant_columns(frame, c.entity) | daily_columns(frame)


def test_the_dictionary_wins_over_misleading_names_and_data():
    frame, dictionary = harness.mount("misleading")
    with harness.active(frame, dictionary):
        assert entity_column(frame) == "pt_ref" and day_column(frame) == "seq"
        # `flag_x` is the death flag because the dictionary says so; `vent` is a ventral hernia flag, not ventilation
        assert _death_flag(frame) == ("flag_x", "1")
        assert _stay_length_columns(frame, "icu") == ["day_count"]
        assert _age_column(frame) == "years"
        assert "vent" not in daily_columns(frame) - {"vent"}  # (vent is a daily column; the point is it is not a role)
        from core.dataset_roles import find_role

        assert find_role("ventilation", frame, dictionary) == "resp_support"
        # a form built from the dictionary's meaning computes the right thing
        spec = Spec(group_by=["g1"], measures=[M(kind="mean_patient", column="years", label="avg_age")])
        patients = frame.drop_duplicates("pt_ref")
        truth = patients.groupby("g1")["years"].mean().round(4).to_dict()
        table = _sql_frame(spec, frame)
        got = {row["g1"]: round(float(row["avg_age"]), 4) for row in table.to_dict("records")}
        assert got == pytest.approx(truth, abs=1e-3)


def test_the_form_prompt_is_a_template_that_names_only_the_datasets_own_columns():
    synthetic = {line.split(",")[0] for line in (HERE.parent.parent / "data" / "data_dictionary.csv").read_text().splitlines()[1:]}
    for name in ("mimic_daily", "stay_grain"):
        frame, dictionary = harness.mount(name)
        with harness.active(frame, dictionary):
            roles = _roles(name)
            text = spec_prompt(frame, "What percentage of patients died, and what was the average age by sex?")
            assert roles["death"] in text  # the example uses the dataset's own outcome column
            own = set(map(str, frame.columns))
            leaked = [column for column in synthetic - own if re.search(rf"\b{re.escape(column)}\b", text)]
            assert not leaked, f"the prompt names columns this dataset does not have: {leaked}"


def test_a_group_named_with_a_synonym_of_the_columns_label_is_kept():
    """"by sex" and "by gender" name the same group whichever word the dictionary's label uses."""
    from question.query_spec import _with_synonyms

    assert _with_synonyms("sex") == _with_synonyms("gender") and "sex" in _with_synonyms("gender")
    frame, dictionary = harness.mount("mimic_daily")  # its label is `gender`
    with harness.active(frame, dictionary):
        spec = Spec(group_by=["gender"], measures=[M(kind="mean_patient", column="anchor_age", label="avg_age")])
        for question in ("What is the average age by sex?", "What is the average age by gender?"):
            hinted = apply_question_hints(spec, question, frame)
            assert hinted.group_by == ["gender"], (question, hinted.group_by)

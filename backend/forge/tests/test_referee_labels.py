"""Band and category labels that mean the same thing match between the two tables; real differences still do not."""
import pytest

from forge.brief import dataset_facts
from forge.contracts import AgentReply, Attempt, RunResult
from forge.referee import referee
from forge.tables import _canonical_label

LACTATE = {"primary_diagnosis_category", "highest_lactate_mmol_l", "patient_id"}


def table(agent, labels, *, key="band", values=(3.1, 2.4, 1.9), counts=(20, 15, 30)):
    rows = [{key: label, "n": n, "avg_lactate": v} for label, n, v in zip(labels, counts, values)]
    return Attempt(
        agent=agent,
        reply=AgentReply(code="answer = ...", unit="value", key_columns=[key], n_column="n"),
        run=RunResult(ok=True, answer={"columns": [key, "n", "avg_lactate"], "rows": rows}),
        columns_in_code=sorted(LACTATE),
    )


@pytest.fixture
def facts(df, columns):
    return dataset_facts(df, columns)


def verdict(facts, writer_labels, checker_labels, **kwargs):
    return referee(table("writer", writer_labels, **kwargs), table("checker", checker_labels, **kwargs), facts)


@pytest.mark.parametrize("a,b", [
    ("6+ days", "6 or more days"),
    ("6+ days", "6+"),
    ("1-2 days", "1–2 days"),
    ("40-64", "40–64"),
    ("40-64", "40 to 64"),
    ("40-64 years", "40 - 64"),
    ("Under 40", "under 40"),
    ("Under 40", "<40"),
    ("under 40", "less than 40 years"),
    ("65+", "65 or older"),
    ("65+", "65 and over"),
    ("65+", "at least 65"),
    ("65+", "≥ 65"),
    ("65+", "65 plus"),
])
def test_equivalent_wordings_have_one_canonical_form(a, b):
    assert _canonical_label(a) == _canonical_label(b)


@pytest.mark.parametrize("a,b", [
    ("3-5 days", "3-6 days"),
    ("Home", "Hospice"),
    ("65+", "64+"),
    ("under 40", "under 41"),
    ("1-2 days", "1-3 days"),
])
def test_different_labels_stay_different(a, b):
    assert _canonical_label(a) != _canonical_label(b)


def test_the_q3_band_labels_agree(facts):
    writer = ["1-2 days", "3-5 days", "6+ days"]
    checker = ["1-2 days", "3-5 days", "6 or more days"]
    assert verdict(facts, writer, checker).status == "pass"


def test_dash_style_and_age_band_wordings_agree(facts):
    assert verdict(facts, ["Under 40", "40-64", "65+"], ["<40", "40–64", "65 or older"]).status == "pass"
    assert verdict(facts, ["under 40", "40-64", "65+"], ["Under 40", "40 to 64", "65 and over"]).status == "pass"


def test_real_label_differences_still_disagree(facts):
    result = verdict(facts, ["1-2 days", "3-5 days", "6+ days"], ["1-2 days", "3-6 days", "6+ days"])
    assert result.status == "retry" and result.category == "groups"



def test_values_are_still_compared_after_labels_match(facts):
    writer = table("writer", ["1-2 days", "3-5 days", "6+ days"])
    checker = table("checker", ["1-2 days", "3-5 days", "6 or more days"], values=(3.1, 2.4, 9.9))
    result = referee(writer, checker, facts)
    assert result.status == "retry" and result.category == "values"


def test_labels_that_would_collide_fall_back_to_the_exact_comparison(facts):
    # "65+" and "65 or older" are two different labels on the writer's side: merging them would turn two rows into
    # one and could hide a real disagreement, so the exact comparison stands and the tables are reported as different.
    writer = table("writer", ["40-64", "65+", "65 or older"], values=(3.1, 2.4, 2.4), counts=(20, 10, 5))
    checker = table("checker", ["40-64", "65+"], values=(3.1, 2.4), counts=(20, 15))
    result = referee(writer, checker, facts)
    assert result.status == "retry" and result.category == "groups"


def test_the_answer_shown_keeps_the_writers_own_labels(facts):
    writer = ["1-2 days", "3-5 days", "6+ days"]
    result = verdict(facts, writer, ["1-2 days", "3-5 days", "6 or more days"])
    assert [row["band"] for row in result.answer.rows] == writer

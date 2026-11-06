import pytest

from forge.brief import dataset_facts
from forge.contracts import AgentReply, Attempt, RunResult
from forge.referee import referee


def make_attempt(agent, answer, unit, columns, ok=True, ambiguous=False, interpretations=()):
    return Attempt(
        agent=agent,
        reply=AgentReply(
            code="answer = ...",
            unit=unit,
            question_is_ambiguous=ambiguous,
            interpretations=list(interpretations),
        ),
        run=RunResult(ok=ok, answer=answer if ok else None, error=None if ok else "ZeroDivisionError: boom"),
        columns_in_code=sorted(columns),
    )


@pytest.fixture
def facts(df, columns):
    return dataset_facts(df, columns)


VENT = {"mechanical_ventilation", "patient_id"}


def test_agreeing_attempts_pass(facts):
    verdict = referee(make_attempt("writer", 40, "patients", VENT), make_attempt("checker", 40, "patients", VENT), facts)
    assert verdict.status == "pass"
    assert verdict.answer == 40


def test_rounding_difference_passes(facts):
    cols = {"age_years", "patient_id"}
    verdict = referee(make_attempt("writer", 61.6, "value", cols), make_attempt("checker", 61.64, "value", cols), facts)
    assert verdict.status == "pass"


def test_unit_mismatch_is_retry(facts):
    verdict = referee(make_attempt("writer", 14, "patients", VENT), make_attempt("checker", 14, "days", VENT), facts)
    assert verdict.status == "retry"
    assert "unit" in verdict.reason
    assert "patients" in verdict.reason and "days" in verdict.reason


def test_double_counting_is_caught(facts):
    verdict = referee(make_attempt("writer", 40, "patients", VENT), make_attempt("checker", 110, "patients", VENT), facts)
    assert verdict.status == "retry"
    assert "40" in verdict.reason and "110" in verdict.reason


def test_both_wrong_same_way_fails_sanity(facts):
    verdict = referee(make_attempt("writer", 110, "patients", VENT), make_attempt("checker", 110, "patients", VENT), facts)
    assert verdict.status == "retry"
    assert verdict.reason.startswith("Sanity check failed")


def test_fractional_patient_count_fails_sanity(facts):
    verdict = referee(make_attempt("writer", 40.5, "patients", VENT), make_attempt("checker", 40.5, "patients", VENT), facts)
    assert verdict.reason.startswith("Sanity check failed")


def test_days_over_row_count_fails_sanity(facts):
    cols = {"lowest_map_mmhg"}
    verdict = referee(make_attempt("writer", 500, "days", cols), make_attempt("checker", 500, "days", cols), facts)
    assert verdict.reason.startswith("Sanity check failed")


def test_percent_over_100_fails_sanity(facts):
    cols = {"in_hospital_death", "patient_id"}
    verdict = referee(make_attempt("writer", 140.0, "percent", cols), make_attempt("checker", 140.0, "percent", cols), facts)
    assert verdict.status == "retry"
    assert verdict.reason.startswith("Sanity check failed")


def test_text_unit_needs_a_string(facts):
    cols = {"primary_diagnosis_category"}
    verdict = referee(make_attempt("writer", 3, "text", cols), make_attempt("checker", 3, "text", cols), facts)
    assert verdict.reason.startswith("Sanity check failed")


def test_text_answers_compare_case_insensitively(facts):
    cols = {"primary_diagnosis_category", "in_hospital_death"}
    verdict = referee(make_attempt("writer", "Cardiac", "text", cols), make_attempt("checker", "cardiac", "text", cols), facts)
    assert verdict.status == "pass"
    assert verdict.answer == "Cardiac"


def test_mean_age_outside_dictionary_range_fails_sanity(facts):
    cols = {"age_years", "patient_id"}
    verdict = referee(make_attempt("writer", 140, "value", cols), make_attempt("checker", 140, "value", cols), facts)
    assert verdict.status == "retry"
    assert verdict.reason.startswith("Sanity check failed")


def test_ambiguity_wins_over_disagreement(facts):
    writer = make_attempt("writer", 40, "patients", VENT)
    checker = make_attempt("checker", 12, "patients", VENT, ambiguous=True, interpretations=["any day", "at admission"])
    verdict = referee(writer, checker, facts)
    assert verdict.status == "unclear"
    assert "any day" in verdict.interpretations
    assert "at admission" in verdict.interpretations


def test_failed_run_is_retry(facts):
    verdict = referee(make_attempt("writer", None, "patients", VENT, ok=False), make_attempt("checker", 40, "patients", VENT), facts)
    assert verdict.status == "retry"
    assert "writer" in verdict.reason
    assert "ZeroDivisionError" in verdict.reason


def test_column_difference_is_retry(facts):
    writer = make_attempt("writer", 5, "patients", {"highest_lactate_mmol_l", "patient_id"})
    checker = make_attempt("checker", 5, "patients", {"lowest_map_mmhg", "patient_id"})
    verdict = referee(writer, checker, facts)
    assert verdict.status == "retry"
    assert "highest_lactate_mmol_l" in verdict.reason
    assert "lowest_map_mmhg" in verdict.reason


def test_id_column_difference_is_ignored(facts):
    writer = make_attempt("writer", 40, "patients", {"mechanical_ventilation", "patient_id"})
    checker = make_attempt("checker", 40, "patients", {"mechanical_ventilation", "icu_visit_id"})
    assert referee(writer, checker, facts).status == "pass"

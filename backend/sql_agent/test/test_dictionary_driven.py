"""The validator repairs, safety rule, prompts, answer contract and preflight answer from the DICTIONARY of whatever
dataset is mounted: the renamed MIMIC-style fixture, the misleading one (names and data point the wrong way, only the
dictionary is right) and the one that lacks columns."""
import re

import pandas as pd
import pytest

from generalization.harness import active, mount


def _entity(frame):
    from core.dataset_roles import entity_column

    return entity_column(frame)


@pytest.fixture(scope="module")
def mimic():
    return mount("mimic_daily")


@pytest.fixture(scope="module")
def misleading():
    return mount("misleading")


@pytest.fixture(scope="module")
def lacking():
    return mount("lacking")


# --- the repairs ask the dictionary ------------------------------------------------------------------------------------

def test_the_facts_come_from_the_dictionary_on_a_renamed_dataset(mimic):
    from sql_agent.validator import facts

    frame, dictionary = mimic
    with active(frame, dictionary):
        ids = {name.lower() for name in facts.identifiers()}
        assert {"subject_id", "stay_id"} <= ids
        assert facts.constant_per_entity("anchor_age") and facts.constant_per_entity("los_icu")
        assert facts.day_level("vent_flag") and facts.binary_day_flag("vent_flag") and not facts.day_level("subject_id")
        assert not facts.constant_per_entity("temp_max")


def test_the_dictionary_wins_over_names_and_data(misleading):
    from sql_agent.validator import facts

    frame, dictionary = misleading
    with active(frame, dictionary):
        assert facts.entity() == "pt_ref" and facts.day_index() == "seq"
        assert facts.is_identifier("stay_ref") and not facts.is_identifier("sofa_total")
        assert facts.constant_per_entity("day_count")  # named like a day count, the dictionary says it is a stay value
        assert not facts.constant_per_entity("seq")  # the day number is not a patient column
        assert facts.binary_day_flag("resp_support")


def test_repeated_attributes_are_wrapped_with_the_datasets_own_identifier(mimic):
    from sql_agent.validator.repair import fix_repeated_attributes

    frame, dictionary = mimic
    with active(frame, dictionary):
        entity = _entity(frame)
        fixed = fix_repeated_attributes("SELECT gender, AVG(anchor_age) AS mean_age FROM patients GROUP BY gender")
        assert "DISTINCT" in fixed.upper() and entity in fixed
        import duckdb

        got = duckdb.query(fixed.replace("patients", "frame")).df().sort_values("gender").reset_index(drop=True)
        once = frame.drop_duplicates(entity).groupby("gender")["anchor_age"].mean().reset_index()
        assert got["mean_age"].round(6).tolist() == once["anchor_age"].round(6).tolist()


def test_a_day_flag_that_splits_a_patient_becomes_max_on_a_renamed_dataset(mimic):
    from sql_agent.validator.repair import fix_split_by_day_column

    frame, dictionary = mimic
    with active(frame, dictionary):
        entity = _entity(frame)
        sql = f"SELECT {entity}, vent_flag, MAX(MAP_min) AS m FROM patients GROUP BY 1, 2"
        fixed = fix_split_by_day_column(sql)
        assert "MAX(vent_flag)" in fixed.replace(" ", "") or "MAX(vent_flag)" in fixed


def test_a_column_without_a_dictionary_level_is_never_repaired_and_the_error_says_why():
    from sql_agent.validator import facts
    from sql_agent.tools.database import use_dataset

    frame = pd.DataFrame({"pid": ["a", "a", "b"], "x": [1, 1, 2], "y": [3, 4, 5]})
    dictionary = pd.DataFrame({"variable": ["pid", "x", "y"], "level": ["Patient", "Unspecified", "Day"],
                               "type": ["string", "numeric", "numeric"],
                               "description": ["Patient identifier", "Some value", "Some daily value"]})
    with use_dataset(frame, dictionary):
        assert not facts.constant_per_entity("x")  # constant in the rows, but the dictionary does not say so
        assert "`x`" in facts.level_note(["x", "y"]) and "`y`" not in facts.level_note(["x", "y"])


# --- identifiers are never returned -------------------------------------------------------------------------------------

@pytest.mark.parametrize("fixture,column", [("synthetic", None), ("mimic_daily", "subject_id"), ("misleading", "pt_ref")])
def test_a_query_may_not_list_the_identifier(fixture, column, monkeypatch):
    from sql_agent.validator import validate_sql

    monkeypatch.setenv("SECUREQUERY_BLOCK_IDENTIFIERS", "on")
    frame, dictionary = mount(fixture)
    with active(frame, dictionary):
        name = column or _entity(frame)
        refused = validate_sql(f"SELECT {name} FROM patients LIMIT 5")
        assert not refused["valid"] and "identifiers" in refused["error"]
        assert not validate_sql("SELECT * FROM patients LIMIT 5")["valid"]
        assert not validate_sql(f"SELECT CAST({name} AS VARCHAR) AS x FROM patients")["valid"]
        assert validate_sql(f"SELECT COUNT(DISTINCT {name}) AS n FROM patients")["valid"]
        assert validate_sql(f"SELECT MAX({name}) AS n FROM patients")["valid"]
        # the user's own SQL in the sandbox may list ids
        assert validate_sql(f"SELECT {name} FROM patients LIMIT 5", allow_identifiers=True)["valid"]


def test_the_identifier_rule_is_on_by_default(monkeypatch):
    from sql_agent.validator import validate_sql

    monkeypatch.delenv("SECUREQUERY_BLOCK_IDENTIFIERS", raising=False)
    assert not validate_sql("SELECT patient_id FROM patients LIMIT 3")["valid"]


# --- the preflight --------------------------------------------------------------------------------------------------------

def test_a_concept_the_dictionary_never_mentions_is_named_not_invented(lacking):
    from sql_agent.prefetched_context import missing_concept_message

    frame, dictionary = lacking
    with active(frame, dictionary):
        for question, word in [
            ("What is the average SOFA score on admission by sex?", "SOFA"),
            ("Mean Charlson comorbidity index by diagnosis?", "Charlson"),
            ("How many patients received vasopressors?", "vasopressors"),
        ]:
            message = missing_concept_message(question)
            assert message and word in message, (question, message)
        assert missing_concept_message("What is the average age by sex?") is None


def test_a_missing_discharge_location_is_named_too():
    from sql_agent.prefetched_context import missing_concept_message
    from sql_agent.tools.database import use_dataset

    frame = pd.DataFrame({"pid": ["a", "b"], "age": [60, 70]})
    dictionary = pd.DataFrame({"variable": ["pid", "age"], "level": ["Patient", "Patient"], "type": ["string", "integer"],
                               "description": ["Patient identifier", "Age in years"]})
    with use_dataset(frame, dictionary):
        message = missing_concept_message("What share of patients were discharged to home?")
        assert message and "discharge location" in message


def test_the_preflight_stays_quiet_when_the_dictionary_covers_the_concept(monkeypatch):
    from sql_agent.prefetched_context import missing_concept_message

    for question in ("average SOFA score by sex", "how many patients were ventilated", "mean Charlson index",
                     "share discharged to each discharge location", "how many received vasopressors"):
        assert missing_concept_message(question) is None
    monkeypatch.setenv("SECUREQUERY_PREFLIGHT", "off")


def test_the_preflight_can_be_switched_off(lacking, monkeypatch):
    from sql_agent.prefetched_context import missing_concept_message

    frame, dictionary = lacking
    monkeypatch.setenv("SECUREQUERY_PREFLIGHT", "off")
    with active(frame, dictionary):
        assert missing_concept_message("average SOFA score by sex") is None


def test_the_workflow_answers_a_missing_concept_without_a_model_call(lacking):
    from sql_agent.workflow import make_generate_node

    def boom(*_args, **_kwargs):
        raise AssertionError("the model must not be called")

    frame, dictionary = lacking
    node = make_generate_node(boom)
    state = {"question": "What is the average SOFA score on admission?", "dataset": frame, "data_dictionary": dictionary,
             "attempts": 0}
    update = node(state)
    gen = update["generation_response"]
    assert gen["status"] == "clarification_required" and "SOFA" in gen["clarification_question"]


# --- grain note and prompts name the dataset's own columns -----------------------------------------------------------

def test_the_grain_note_names_the_datasets_own_columns(mimic):
    from core.shared_context import grain_note

    frame, dictionary = mimic
    with active(frame, dictionary):
        note = grain_note()
        entity = _entity(frame)
        assert f"identifier `{entity}`" in note and "icu_day_num" in note and "STRICT RULE" in note
        assert "patient_id" not in note and "icu_day`" not in note


def test_the_grain_note_does_not_claim_a_day_grain_when_the_dictionary_names_no_day_index():
    from core.shared_context import grain_note

    frame, dictionary = mount("stay_grain")
    with active(frame, dictionary):
        note = grain_note()
        assert "STRICT RULE" not in note and "names no day index" in note or "does not say" in note


def test_the_rule_text_is_a_template_without_the_synthetic_columns():
    from core import shared_context as sc
    from pathlib import Path

    synthetic = ("patient_id", "icu_visit_id", "icu_day", "mechanical_ventilation", "in_hospital_death")
    for text in (sc.ROW_GRAIN, sc.CHECKER_ROW_GRAIN, sc.COUNTING_RULES, sc.CHECKER_COUNTING_RULES,
                 *sc.SQL_AGENT_FORMATS.values(), *sc.CHECKER_FORMATS.values(),
                 (Path(__file__).resolve().parents[1] / "prompts" / "sql_agent.md").read_text(encoding="utf-8")):
        assert not [name for name in synthetic if name in text], [name for name in synthetic if name in text]


def test_template_names_are_filled_in_from_the_dictionary(mimic):
    from core.shared_context import resolve_names

    frame, dictionary = mimic
    with active(frame, dictionary):
        out = resolve_names("COUNT(DISTINCT <patient id column>) per <stay id column> by <day column>")
        assert "<" not in out and _entity(frame) in out and "icu_day_num" in out


# --- the answer contract -----------------------------------------------------------------------------------------------

Q_BANDS = ("Identify all patients who received mechanical ventilation at least once during their ICU stay. Calculate the "
           "total number of ventilated days for each patient and categorize them into three groups: 1–2 days, 3–5 days, "
           "and 6 or more days. For each group, calculate the number of unique patients, in-hospital mortality rate, "
           "average hospital length of stay, and percentage of patients who also received vasopressors on at least one "
           "ventilated day.")
Q_COMPARE = ("Among patients who stayed in the ICU for at least three days, identify those whose lowest mean arterial "
             "pressure decreased by at least 10 mmHg. Compare these patients against patients who did not meet both "
             "deterioration criteria. For each group, calculate the in-hospital mortality rate, average admission SOFA "
             "score, and percentage of patients who required mechanical ventilation at any point during their stay. "
             "Further stratify the results by age groups: under 40, 40–64, and 65 or older.")


def test_the_contract_copies_labels_population_and_measures_from_the_question():
    from core.shared_context import answer_contract

    bands = answer_contract(Q_BANDS)
    assert '"1–2 days", "3–5 days", "6 or more days"' in bands
    assert "Population: patients who received mechanical ventilation at least once during their ICU stay." in bands
    assert "1) number of unique patients; 2) in-hospital mortality rate;" in bands and "0 to 100" in bands
    compare = answer_contract(Q_COMPARE)
    assert '"Met both", "Did not meet both"' in compare and '"under 40", "40–64", "65 or older"' in compare
    assert "Population: patients who stayed in the ICU for at least three days." in compare
    assert "Unit: patients" in compare


def test_the_contract_is_empty_when_the_question_has_nothing_to_state_and_is_deterministic():
    from core.shared_context import answer_contract

    for question in ("", "What is the average age for each sex?", "How many patients died?", "Is age related to BMI?"):
        assert answer_contract(question) == ""
    assert answer_contract(Q_COMPARE) == answer_contract(Q_COMPARE)


def test_the_contract_names_no_columns_and_stays_short():
    from core.shared_context import answer_contract

    for question in (Q_BANDS, Q_COMPARE):
        text = answer_contract(question)
        assert not re.search(r"[a-z]+_[a-z]+", text.split("\n", 1)[1].replace("in-hospital", ""))  # no snake_case names
        assert len(text.split()) < 140


def test_the_contract_reaches_the_writers_request():
    from sql_agent.prefetched_context import build_generator_user_message

    message = build_generator_user_message(question=Q_BANDS)
    assert "Answer contract" in message and message.index("Answer contract") < message.index("Latest user message:")
    assert "Answer contract" not in build_generator_user_message(question="What is the average age for each sex?")

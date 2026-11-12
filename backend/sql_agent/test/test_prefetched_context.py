import json

from sql_agent.prefetched_context import (
    build_prefetched_context,
    build_generator_user_message,
    columns_relevant_to_question,
)


def test_columns_relevant_to_question_matches_aliases():
    names = ["patient_id", "sex", "age_years", "bmi", "race"]
    matched = columns_relevant_to_question(
        "How many obese patients by gender?",
        names,
    )
    assert "bmi" in matched
    assert "sex" in matched


def test_columns_relevant_to_question_matches_dictionary_language():
    matched = columns_relevant_to_question(
        "How many patients died in hospital?",
        ["patient_id", "sex", "in_hospital_death", "icu_discharge_location"],
        [
            {"name": "in_hospital_death", "description": "1 if the patient died in hospital."},
            {"name": "icu_discharge_location", "description": "Disposition when leaving the hospital."},
        ],
    )
    assert "in_hospital_death" in matched


def test_prefetch_sends_only_relevant_dictionary_entries_and_no_profiles():
    text = build_prefetched_context("average age by sex")
    payload = json.loads(text.split("<prefetched_context>\n", 1)[1].split("\n</prefetched_context>", 1)[0])

    dictionary_names = {entry["name"] for entry in payload["data_dictionary"]["columns"]}
    assert {"age_years", "sex"}.issubset(dictionary_names)
    assert len(dictionary_names) < 10
    assert "column_profiles" not in payload


def test_prefetch_reads_dictionary_once_and_filters_it_locally(monkeypatch):
    import sql_agent.prefetched_context as context

    calls = []

    class DictionaryTool:
        def invoke(self, args):
            calls.append(args)
            return {
                "table_name": "patients",
                "columns": [
                    {"name": "age_years", "description": "Age in years"},
                    {"name": "sex", "description": "Sex"},
                    {"name": "unit", "description": "Hospital unit"},
                ],
            }

    monkeypatch.setattr(
        context,
        "_load_schema",
        lambda: {
            "table_name": "patients",
            "columns": [
                {"name": "age_years", "type": "INTEGER"},
                {"name": "sex", "type": "VARCHAR"},
                {"name": "unit", "type": "VARCHAR"},
            ],
        },
    )
    monkeypatch.setattr(context, "get_data_dictionary", DictionaryTool())

    text = context.build_prefetched_context("average age")
    payload = json.loads(
        text.split("<prefetched_context>\n", 1)[1].split("\n</prefetched_context>", 1)[0]
    )

    assert calls == [{}]
    assert [entry["name"] for entry in payload["data_dictionary"]["columns"]] == [
        "age_years"
    ]


def test_prefetched_context_includes_schema_and_dictionary():
    text = build_prefetched_context("average age by sex")
    assert "<prefetched_context>" in text
    assert '"table_name":"patients"' in text or '"table_name": "patients"' in text
    assert "data_dictionary" in text


def test_generator_user_message_wraps_question():
    message = build_generator_user_message(question="count patients")
    assert "<prefetched_context>" in message
    assert "Latest user message:" in message
    assert "count patients" in message


def test_generator_user_message_includes_prior_conversation():
    message = build_generator_user_message(
        question="Use 10-year bins instead",
        conversation_history=[
            {"role": "user", "content": "BMI by age bucket"},
            {"role": "assistant", "content": "SQL: SELECT ... CASE WHEN age < 40 ..."},
        ],
    )
    assert "<prior_conversation>" in message
    assert "BMI by age bucket" in message
    assert "Latest user message:" in message
    assert "10-year bins" in message

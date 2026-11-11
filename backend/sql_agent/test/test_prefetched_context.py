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
    assert "User question:" in message
    assert "count patients" in message


def _payload(text):
    return json.loads(text.split("<prefetched_context>\n", 1)[1].split("\n</prefetched_context>", 1)[0])


def test_grain_note_states_rows_per_patient_from_the_data():
    note = _payload(build_prefetched_context("how many patients were ventilated"))["grain_note"]
    assert "413 rows for 100 patients" in note
    assert "Each row is one patient on one ICU day" in note
    assert "Never count rows as patients" in note


def test_grain_note_for_one_row_per_patient_data():
    import pandas as pd
    from sql_agent.tools.database import DATA_DESCRIPTION_PATH, DB_PATH, use_dataset

    one_per_patient = pd.read_csv(DB_PATH).drop_duplicates("patient_id")
    with use_dataset(one_per_patient, pd.read_csv(DATA_DESCRIPTION_PATH)):
        note = _payload(build_prefetched_context("how many patients"))["grain_note"]
    assert "Each row is one patient." in note
    assert "Never count rows" not in note


def test_payload_lists_patient_level_columns():
    payload = _payload(build_prefetched_context("average age of ventilated patients"))
    assert "age_years" in payload["patient_level_columns"]
    assert "lowest_gcs" not in payload["patient_level_columns"]
    assert "icu_length_of_stay_days" in payload["visit_level_columns"]
    assert "icu_length_of_stay_days" not in payload["patient_level_columns"]


def test_level_lists_only_name_columns_in_the_data():
    import pandas as pd
    from sql_agent.tools.database import DATA_DESCRIPTION_PATH, DB_PATH, use_dataset

    dictionary = pd.read_csv(DATA_DESCRIPTION_PATH)
    extra = pd.DataFrame([{"variable": "not_in_data", "level": "Patient", "type": "integer",
                           "units_or_values": "", "description": "x", "pct_missing": 0}])
    with use_dataset(pd.read_csv(DB_PATH), pd.concat([dictionary, extra], ignore_index=True)):
        payload = _payload(build_prefetched_context("average age"))
    assert "not_in_data" not in payload["patient_level_columns"]


def test_payload_includes_notes_when_configured(tmp_path, monkeypatch):
    notes = tmp_path / "notes.txt"
    notes.write_text("CarpeDiem paper summary.")
    monkeypatch.setenv("DATASET_NOTES_PATH", str(notes))
    assert _payload(build_prefetched_context("how many patients"))["dataset_notes"] == "CarpeDiem paper summary."


def test_payload_has_no_notes_when_unset(monkeypatch):
    monkeypatch.delenv("DATASET_NOTES_PATH", raising=False)
    assert "dataset_notes" not in _payload(build_prefetched_context("how many patients"))

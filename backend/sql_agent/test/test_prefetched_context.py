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


def test_both_agents_are_told_strictly_that_a_row_is_an_icu_day_not_a_person():
    from pathlib import Path

    from llm_checker.agent import COUNTING_RULES, GENERATE, REVIEW, build_checker_context
    from shared_context import COUNTING_RULES as SQL_RULES

    note = _payload(build_prefetched_context("how many patients"))["grain_note"]
    assert "STRICT RULE" in note and "a row is never a person" in note
    assert "5 ICU days" in note and "not 5 different people" in note
    assert "COUNT(DISTINCT patient_id)" in note and "one row per patient" in note
    from sql_agent.agent import build_system_prompt

    prompt = build_system_prompt()
    assert "{{COUNTING_RULES}}" not in prompt
    assert SQL_RULES.strip() in prompt
    assert COUNTING_RULES.strip() not in prompt  # the checker has its own, differently worded rules
    assert "Each row is one day\nin the ICU for one patient" in prompt
    assert "a row is never a person" in prompt and "not 5 different people" in prompt
    assert "never use COUNT(*) to count" in prompt
    for text in (GENERATE, REVIEW):
        assert "never a person" in text and "DISTINCT" in text
    assert "SELECT DISTINCT patient_id" in COUNTING_RULES and COUNTING_RULES != SQL_RULES
    grain = json.loads(build_checker_context())["row_grain"]
    assert "never a person" in grain and "DISTINCT" in grain


def test_both_agents_get_the_same_conversation_and_scope():
    import json as _json
    from llm_checker.agent import check_question
    from shared_context import format_conversation
    from sql_agent.prefetched_context import _format_conversation_history

    history = [{"role": "user", "content": "age bins"}, {"role": "assistant", "content": "SELECT 1"}]
    assert _format_conversation_history(history) == format_conversation(history)

    seen = []

    def model(system, user):
        seen.append(_json.loads(user))
        return _json.dumps({"analysis": "x", "status": "cannot_answer"})

    check_question("use 10-year bins", model, max_attempts=1, conversation_history=history, scope_note="one patient only")
    assert "age bins" in seen[0]["prior_conversation"]
    assert seen[0]["scope"] == "one patient only"


def test_token_trims_keep_what_the_models_need():
    import json as _json
    from llm_checker.agent import checker_context, review_context
    from shared_context import TURN_CHARS, format_conversation
    from sql_agent.agent import build_system_prompt
    from sql_agent.prefetched_context import build_generator_user_message

    # Survival and forest rules ride on the question, not on every call.
    assert "Greenwood" not in build_system_prompt()
    assert "Greenwood" in build_generator_user_message(question="Kaplan-Meier survival by sex")
    assert "Greenwood" not in build_generator_user_message(question="how many patients")
    assert "confidence-limit" in build_generator_user_message(question="forest plot of subgroup effects")

    # Checker context: levels and labels for every column, descriptions only where the question looks.
    full = checker_context()
    narrow = checker_context("what is the average age")
    by_name = {e["variable"]: e for e in narrow["dictionary"]}
    assert len(narrow["dictionary"]) == len(full["dictionary"])
    assert "age_years" in narrow["column_notes"] and "sex" not in narrow["column_notes"]
    assert by_name["sex"].get("units_or_values")
    assert list(narrow)[-1] == "column_notes"  # the question-dependent part comes last
    assert len(_json.dumps(narrow)) < len(_json.dumps(full))

    # The review gets only the columns the SQL uses, with no descriptions.
    used = review_context(full, "SELECT AVG(age_years) FROM patients")
    assert [e["variable"] for e in used["dictionary"]] == ["age_years"]
    assert used["row_grain"] and "column_notes" not in used

    # Long earlier replies are clipped.
    text = format_conversation([{"role": "assistant", "content": "x" * 5000}])
    assert len(text) < TURN_CHARS + 120


def test_stable_parts_come_first_for_prompt_caching(monkeypatch):
    import json as _json
    from sql_agent.agent import _prompt_cache_options
    from sql_agent.prefetched_context import build_generator_user_message

    a = build_generator_user_message(question="what is the average age")
    b = build_generator_user_message(question="how many patients were on ventilation")
    # Same dataset, different questions: the messages share a long identical start (task text, schema, grain,
    # column levels) and only differ later, where the question-dependent dictionary entries begin.
    shared = 0
    for x, y in zip(a, b):
        if x != y:
            break
        shared += 1
    assert shared > 0.5 * min(len(a), len(b))
    keys = list(_payload(a[a.index("<prefetched_context>"):]).keys())
    assert keys.index("schema") < keys.index("grain_note") < keys.index("data_dictionary")
    assert a.rstrip().endswith("what is the average age")

    monkeypatch.delenv("SECUREQUERY_PROMPT_CACHE_KEY", raising=False)
    assert _prompt_cache_options() == {}
    monkeypatch.setenv("SECUREQUERY_PROMPT_CACHE_KEY", "securequery")
    assert _prompt_cache_options() == {"model_kwargs": {"prompt_cache_key": "securequery"}}


def test_usage_logger_reports_cached_tokens(caplog):
    import logging
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, LLMResult
    from sql_agent.callbacks import UsageLogger

    message = AIMessage(content="x", usage_metadata={
        "input_tokens": 5000, "output_tokens": 120, "total_tokens": 5120,
        "input_token_details": {"cache_read": 4608}, "output_token_details": {"reasoning": 40},
    })
    with caplog.at_level(logging.INFO):
        UsageLogger().on_llm_end(LLMResult(generations=[[ChatGeneration(message=message)]]))
    assert any("in=5000 cached=4608 out=120 reasoning=40" in r.getMessage() for r in caplog.records)


def test_a_retry_message_starts_with_the_first_message_so_the_provider_cache_applies():
    from sql_agent.prefetched_context import build_generator_user_message

    first = build_generator_user_message(question="what is the average age")
    retry = build_generator_user_message(
        question="what is the average age",
        retry_body="DuckDB execution failed.\nError: Binder Error\n\nPrevious SQL candidate:\nSELECT 1",
    )
    stable = first[: first.index("\n\nLatest user message:")]
    assert retry.startswith(stable)  # schema, grain, dictionary and examples are not re-ordered or re-worded
    assert len(retry) - len(stable) < 400  # only the failure details are new


def test_both_agents_open_with_row_is_icu_day_statement():
    from shared_context import CHECKER_ROW_GRAIN, ROW_GRAIN
    from llm_checker import agent as checker
    assert "ONE DAY in the ICU for ONE patient" in ROW_GRAIN and "NOT a person" in ROW_GRAIN
    assert "SELECT DISTINCT patient_id" in ROW_GRAIN
    assert ROW_GRAIN != CHECKER_ROW_GRAIN  # the two agents are worded independently
    assert checker.GENERATE.startswith(CHECKER_ROW_GRAIN) and checker.REVIEW.startswith(CHECKER_ROW_GRAIN)
    from sql_agent import agent as sql
    text = sql.PROMPT_PATH.read_text(encoding="utf-8")
    assert "{{ROW_GRAIN}}" in text


def test_prompts_steer_away_from_nested_aggregates():
    from llm_checker.agent import COUNTING_RULES
    from sql_agent.agent import build_system_prompt

    assert "CORR(x, y)" in build_system_prompt() and "BinderException" in build_system_prompt()
    assert "CORR(x, y)" in COUNTING_RULES


def test_both_prompts_forbid_inventing_a_breakdown():
    from llm_checker.agent import COUNTING_RULES
    from sql_agent.agent import build_system_prompt

    assert "Do not invent a breakdown" in build_system_prompt()
    assert "no grouping the user did not request" in COUNTING_RULES


def test_answer_shape_by_question_type():
    from shared_context import answer_shape

    assert answer_shape("Is age related to bmi?") == "single"
    assert answer_shape("How many patients are there?") == "single"
    assert answer_shape("What is the average BMI?") == "single"
    assert answer_shape("What is the average BMI by sex?") == "grouped"
    assert answer_shape("Which sex has the highest mortality?") == "ranked"
    assert answer_shape("Show average heart rate by ICU day") == "trend"
    assert answer_shape("List the patients on a ventilator") is None


def test_both_agents_get_an_output_format_for_the_question():
    from llm_checker.agent import check_question
    from sql_agent.prefetched_context import build_generator_user_message

    message = build_generator_user_message(question="What is the average BMI by sex?")
    assert "OUTPUT FORMAT" in message and "Do NOT add a count" in message
    seen = []

    def model(system, user):
        seen.append(user)
        raise RuntimeError("stop")

    try:
        check_question("What is the average BMI by sex?", model=model)
    except Exception:
        pass
    assert any("answer_format" in u for u in seen)

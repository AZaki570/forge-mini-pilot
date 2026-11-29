"""Tests for the prefetched context: schema and dictionary only, filtered to relevant columns, no data profiles."""
import json

from sql_agent.prefetched_context import (
    build_prefetched_context,
    build_generator_user_message,
    columns_relevant_to_question,
)


def test_columns_relevant_to_question_matches_everyday_words_through_the_dictionary_roles():
    names = ["patient_id", "sex", "age_years", "bmi", "race"]
    matched = columns_relevant_to_question(
        "How many patients by gender?",
        names,
    )
    assert "sex" in matched  # "gender" points at the sex role, which the dictionary says is `sex` here
    described = columns_relevant_to_question(
        "average body mass index",
        names,
        [{"name": "bmi", "description": "Body mass index (kg/m2)."}],
    )
    assert "bmi" in described  # a concept with no alias is found from the dictionary's description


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
    assert "Each row is one patient in one ICU day" in note
    assert "Never count rows as patients" in note
    assert "identifier `patient_id`" in note and "day index `icu_day`" in note  # names come from the dictionary


def test_grain_note_for_one_row_per_patient_data():
    import pandas as pd
    from sql_agent.tools.database import DATA_DESCRIPTION_PATH, DB_PATH, use_dataset

    one_per_patient = pd.read_csv(DB_PATH).drop_duplicates("patient_id")
    with use_dataset(one_per_patient, pd.read_csv(DATA_DESCRIPTION_PATH)):
        note = _payload(build_prefetched_context("how many patients"))["grain_note"]
    assert "413 rows" not in note and "100 rows for 100 patients" in note
    assert "about 1.0 rows per patient" in note  # a fact about the data; what a row means comes from the dictionary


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
    from core.shared_context import COUNTING_RULES as SQL_RULES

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
    assert "SELECT DISTINCT <patient id column>" in COUNTING_RULES and COUNTING_RULES != SQL_RULES
    grain = json.loads(build_checker_context())["row_grain"]
    assert "never a person" in grain and "DISTINCT" in grain


def test_both_agents_get_the_same_conversation_and_scope():
    import json as _json
    from llm_checker.agent import check_question
    from core.shared_context import format_conversation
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
    from core.shared_context import TURN_CHARS, format_conversation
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
    from core.shared_context import CHECKER_ROW_GRAIN, ROW_GRAIN
    from llm_checker import agent as checker
    assert "ONE DAY in the ICU for ONE patient" in ROW_GRAIN and "NOT a person" in ROW_GRAIN
    assert "SELECT DISTINCT <patient id column>" in ROW_GRAIN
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
    from core.shared_context import answer_shape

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
    assert "OUTPUT FORMAT" in message and "only for a grouped mean, median or percent" in message
    seen = []

    def model(system, user):
        seen.append(user)
        raise RuntimeError("stop")

    try:
        check_question("What is the average BMI by sex?", model=model)
    except Exception:
        pass
    assert any("answer_format" in u for u in seen)


def test_llama_cpp_reply_is_capped(monkeypatch):
    from sql_agent import agent

    monkeypatch.delenv("LLAMA_CPP_MAX_TOKENS", raising=False)
    assert agent._llama_cpp_max_tokens() is None  # off unless asked for
    monkeypatch.setenv("LLAMA_CPP_MAX_TOKENS", "1500")
    assert agent._llama_cpp_max_tokens() == 1500
    monkeypatch.setenv("LLAMA_CPP_MAX_TOKENS", "junk")
    assert agent._llama_cpp_max_tokens() is None


def test_llama_cpp_fast_mode_settings(monkeypatch):
    from sql_agent import agent

    monkeypatch.delenv("LLAMA_CPP_FAST", raising=False)
    assert agent._llama_cpp_fast()  # on by default
    monkeypatch.setenv("LLAMA_CPP_FAST", "off")
    assert agent._llama_cpp_fast_kwargs() == {}
    assert not agent._llama_cpp_fast()
    off = agent.create_chat_model("llama_cpp", shared=False)
    assert not (off.extra_body or {}).get("chat_template_kwargs")
    assert off.temperature != 0 or off.temperature is None

    for value in ("on", "1", "true", "YES"):
        monkeypatch.setenv("LLAMA_CPP_FAST", value)
        assert agent._llama_cpp_fast()
    monkeypatch.setenv("LLAMA_CPP_FAST", "off")
    assert agent._llama_cpp_fast_kwargs() == {}

    monkeypatch.setenv("LLAMA_CPP_FAST", "on")
    assert agent._llama_cpp_fast_kwargs() == {
        "temperature": 0,
        "extra_body": {"top_k": 1, "chat_template_kwargs": {"enable_thinking": False}},
    }
    on = agent.create_chat_model("llama_cpp", shared=False)
    assert on.temperature == 0
    assert on.extra_body == {"top_k": 1, "chat_template_kwargs": {"enable_thinking": False}}


def test_context_overflow_gets_an_actionable_message():
    from sql_agent.workflow import build_sql_workflow

    class Overflow:
        def invoke(self, _):
            raise RuntimeError("Error code: 500 - Context size has been exceeded.")

    from pathlib import Path

    import pandas as pd
    from sql_agent.agent import ask_agent

    data = Path(__file__).resolve().parents[3] / "data"
    out = ask_agent(build_sql_workflow(Overflow()), "How many patients?",
                    dataset=pd.read_csv(data / "icu_synthetic_patient_days.csv"),
                    data_dictionary=pd.read_csv(data / "data_dictionary.csv")).result
    assert "ctx-size" in (out.error or "")


def test_checker_tries_again_after_cannot_answer():
    from llm_checker.agent import check_question

    calls = []

    def model(system, user):
        if "Review the Checker" in system:
            return json.dumps({"approved": True, "feedback": ""})
        calls.append(user)
        if len(calls) == 1:
            return json.dumps({"analysis": "x", "status": "cannot_answer"})
        return json.dumps({"analysis": "count patients", "status": "candidate",
                           "sql": "SELECT COUNT(DISTINCT patient_id) AS n FROM patients",
                           "grain": "patient", "unit": "patients", "assumptions": []})

    result = check_question("How many patients are there?", model, max_attempts=2)
    assert result.status == "completed" and len(calls) >= 2
    assert "best read" in calls[1]


def test_sql_agent_gets_the_grain_check_while_a_retry_remains():
    from pathlib import Path

    import pandas as pd
    from sql_agent.tools.database import use_dataset
    from sql_agent.workflow import verify_node

    data = Path(__file__).resolve().parents[3] / "data"
    frame, dic = pd.read_csv(data / "icu_synthetic_patient_days.csv"), pd.read_csv(data / "data_dictionary.csv")
    # A plain average of a patient-level column is repaired in code, on every attempt. A cohort joined back to the
    # daily rows with an inner join on patient_id is repaired too (the join is dropped and the column read from the
    # per-patient step). A LEFT join is not repairable safely, so the grain check asks the model to rewrite it (while a
    # retry remains).
    inner = (
        "WITH q AS (SELECT DISTINCT patient_id, sex FROM patients WHERE age_years >= 65) "
        "SELECT q.sex, AVG(p.icu_length_of_stay_days) AS a FROM q JOIN patients AS p ON q.patient_id = p.patient_id GROUP BY q.sex"
    )
    repaired = verify_node({"question": "What is the average ICU length of stay by sex among patients aged 65 or older?",
                            "sql": inner, "attempts": 1, "dataset": frame, "data_dictionary": dic})
    assert repaired["validation"]["valid"] and "JOIN" not in repaired["sql"].upper()
    joined = inner.replace("FROM q JOIN patients", "FROM q LEFT JOIN patients")
    base = {"question": "What is the average ICU length of stay by sex among patients aged 65 or older?",
            "sql": joined, "dataset": frame, "data_dictionary": dic}
    early = verify_node({**base, "attempts": 1})["validation"]
    assert not early["valid"] and early["stage"] == "grain"
    last = verify_node({**base, "attempts": 3})["validation"]
    assert last["valid"]  # on the final attempt a heuristic never blocks the answer
    raw_average = "SELECT sex, AVG(age_years) AS a FROM patients GROUP BY sex"
    fixed = verify_node({"question": "What is the average age by sex?", "sql": raw_average, "attempts": 1,
                         "dataset": frame, "data_dictionary": dic})
    assert fixed["validation"]["valid"] and "DISTINCT" in fixed["sql"].upper()  # repaired, no retry needed


def test_percentages_are_zero_to_one_hundred_in_both_prompts():
    from llm_checker.agent import COUNTING_RULES as checker_rules
    from core.shared_context import COUNTING_RULES

    assert "0 to 100" in COUNTING_RULES and "0 to 100" in checker_rules


def test_understanding_runs_once_and_feeds_every_attempt():
    from question import understanding

    understanding._READINGS.clear()
    calls = []

    def call(system, user):
        calls.append(user)
        return "Population: patients"

    long_question = "Among patients aged 65 or older with high SOFA, who had ventilation and vasopressors on the same day, " \
                    "what is mortality, average stay and comorbidity by diagnosis category"
    first = understanding.understand_question(long_question, call, owner="t")
    again = understanding.understand_question(long_question, call, owner="t")
    assert first == again == "Population: patients"
    assert len(calls) == 1
    assert "Population: patients" in understanding.with_understanding("msg", first)
    assert understanding.understand_question("How many patients?", call, owner="t") is None


def test_understanding_failure_is_skipped():
    from question import understanding

    understanding._READINGS.clear()

    def boom(system, user):
        raise RuntimeError("down")

    assert understanding.understand_question("word " * 25, boom, owner="t2") is None


def test_both_prompts_forbid_aggregating_patient_columns_over_a_cohort_joined_back_to_daily_rows():
    from llm_checker.agent import COUNTING_RULES as CHECKER_RULES
    from core.shared_context import COUNTING_RULES as SQL_RULES

    assert "Repetition inflates sums" in SQL_RULES and "rate can pass 100 percent" in SQL_RULES
    assert "Watch for fan-out" in CHECKER_RULES and "rates can pass 100" in CHECKER_RULES
    assert SQL_RULES != CHECKER_RULES


_Q = ("Among patients aged 65 or older who had ventilation and vasopressors on the same day, "
      "compare their diagnosis categories")
_JOINED_BACK = """
WITH fp AS (SELECT DISTINCT patient_id, primary_diagnosis_category FROM patients WHERE age_years >= 65),
vv AS (SELECT DISTINCT patient_id FROM patients WHERE icu_day <= 3 AND mechanical_ventilation = 1),
cohort AS (SELECT fp.patient_id, fp.primary_diagnosis_category, p.icu_length_of_stay_days
           FROM fp JOIN vv ON fp.patient_id = vv.patient_id JOIN patients p ON fp.patient_id = p.patient_id)
SELECT primary_diagnosis_category, AVG(icu_length_of_stay_days), COUNT(patient_id) FROM cohort GROUP BY 1"""
_PER_PATIENT = """
WITH pc AS (SELECT patient_id, primary_diagnosis_category, in_hospital_death,
            MAX(CASE WHEN mechanical_ventilation = 1 THEN 1 ELSE 0 END) AS v
            FROM patients WHERE age_years >= 65 GROUP BY 1, 2, 3)
SELECT primary_diagnosis_category, 100.0 * AVG(in_hospital_death), COUNT(DISTINCT patient_id) FROM pc WHERE v = 1 GROUP BY 1"""


def test_grain_guard_flags_a_cohort_joined_back_to_the_daily_table():
    from llm_checker.agent import analytical_problem

    assert "COUNT(DISTINCT patient_id)" in (analytical_problem(_Q, _JOINED_BACK) or "")
    no_count = _JOINED_BACK.replace(", COUNT(patient_id)", "")
    assert "one row per" in (analytical_problem(_Q, no_count) or "")
    assert analytical_problem(_Q, _PER_PATIENT) is None


def test_both_prompts_say_to_use_group_by_all_for_one_row_per_patient():
    from llm_checker.agent import COUNTING_RULES as CHECKER_RULES
    from core.shared_context import COUNTING_RULES as SQL_RULES
    from sql_agent.agent import build_system_prompt

    assert "GROUP BY ALL" in SQL_RULES and "GROUP BY ALL" in CHECKER_RULES
    assert "GROUP BY ALL" in build_system_prompt()


def test_both_prompts_ask_for_clean_sql_in_their_own_words():
    from llm_checker.agent import COUNTING_RULES as CHECKER_RULES
    from core.shared_context import COUNTING_RULES as SQL_RULES

    assert "Write clean SQL" in SQL_RULES and "no SQL comments" in SQL_RULES
    assert "Keep the SQL tidy and short" in CHECKER_RULES and "skip SQL comments" in CHECKER_RULES


def test_unresolved_column_error_names_the_step_that_lost_it():
    from sql_agent.validator.semantic import validate_semantics

    sql = """
WITH a AS (SELECT DISTINCT patient_id, in_hospital_death FROM patients),
b AS (SELECT patient_id, MAX(CASE WHEN lowest_pao2_fio2_ratio < 100 THEN 1 ELSE 0 END) AS low FROM a GROUP BY patient_id)
SELECT AVG(low) FROM b"""
    result = validate_semantics(sql)
    assert not result["valid"]
    assert "could not be resolved" in result["error"]
    assert "The step `a` does not select `lowest_pao2_fio2_ratio`" in result["error"]
    assert "patient_id, in_hospital_death" in result["error"]


def test_hint_covers_a_qualified_column_missing_from_a_grouped_step():
    from sql_agent.validator.semantic import validate_semantics

    sql = """
WITH outcome_data AS (
  SELECT p.primary_diagnosis_category, p.in_hospital_death
  FROM patients AS p GROUP BY p.patient_id, p.primary_diagnosis_category, p.in_hospital_death
)
SELECT od.primary_diagnosis_category, COUNT(DISTINCT od.patient_id) AS patient_count
FROM outcome_data AS od GROUP BY od.primary_diagnosis_category"""
    result = validate_semantics(sql)
    assert not result["valid"]
    assert "The step `outcome_data` does not select `patient_id`" in result["error"]
    assert "does not make a column an output" in result["error"]


def test_validator_repairs_a_step_that_dropped_the_patient_id():
    from sql_agent.validator import validate_sql

    sql = """
WITH outcome_data AS (
  SELECT p.primary_diagnosis_category, p.in_hospital_death
  FROM patients AS p GROUP BY p.patient_id, p.primary_diagnosis_category, p.in_hospital_death
)
SELECT od.primary_diagnosis_category, COUNT(DISTINCT od.patient_id) AS patient_count
FROM outcome_data AS od GROUP BY od.primary_diagnosis_category"""
    result = validate_sql(sql)
    assert result["valid"] and result["repaired"]
    assert "p.patient_id" in result["sql"].split("FROM patients")[0]
    from sql_agent.tools.execution import run_sql

    assert run_sql(sql)["status"] == "success"


def test_validator_does_not_invent_a_daily_measure_and_hints_instead():
    from sql_agent.validator import validate_sql

    sql = """
WITH a AS (SELECT DISTINCT patient_id, in_hospital_death FROM patients),
b AS (SELECT patient_id, MAX(CASE WHEN lowest_pao2_fio2_ratio < 100 THEN 1 ELSE 0 END) AS low FROM a GROUP BY patient_id)
SELECT AVG(low) FROM b"""
    result = validate_sql(sql)
    assert not result["valid"]
    assert "The step `a` does not select `lowest_pao2_fio2_ratio`" in result["error"]


_UNGROUPED = """
WITH hrp AS (
  SELECT DISTINCT p.patient_id, p.primary_diagnosis_category, p.icu_length_of_stay_days,
         MAX(CASE WHEN p.mechanical_ventilation = 1 AND p.icu_day <= 3 THEN 1 ELSE 0 END) AS vent
  FROM patients AS p WHERE p.age_years >= 65
),
po AS (
  SELECT h.patient_id, h.primary_diagnosis_category, p.in_hospital_death,
         MAX(CASE WHEN p.lowest_pao2_fio2_ratio < 100 THEN 1 ELSE 0 END) AS sev
  FROM hrp AS h JOIN patients AS p ON h.patient_id = p.patient_id
  WHERE h.vent = 1
  GROUP BY h.patient_id, h.primary_diagnosis_category
)
SELECT primary_diagnosis_category, 100.0 * AVG(in_hospital_death) AS mortality, 100.0 * AVG(sev) AS severe
FROM po GROUP BY primary_diagnosis_category"""


def test_ungrouped_patient_level_columns_are_grouped_automatically():
    from sql_agent.tools.execution import run_sql
    from sql_agent.validator import validate_sql

    result = validate_sql(_UNGROUPED)
    assert result["valid"] and result["repaired"]
    outcome = run_sql(_UNGROUPED)
    assert outcome["status"] == "success", outcome
    assert outcome["row_count"] >= 1


def test_a_daily_measure_next_to_an_aggregate_is_not_regrouped():
    from sql_agent.validator.repair import fix_ungrouped

    sql = "SELECT patient_id, highest_lactate_mmol_l, MAX(icu_day) FROM patients"
    assert fix_ungrouped(sql) == sql
    already = "SELECT sex, COUNT(*) FROM patients GROUP BY sex"
    assert fix_ungrouped(already) == already


def test_binder_error_detail_reaches_the_retry_message_but_not_the_user_text():
    from sql_agent.tools.execution import run_sql
    from sql_agent.workflow import _build_regeneration_message

    # fix_ungrouped leaves a daily measure alone, so DuckDB's Binder error is what the model must be told
    sql = "SELECT patient_id, highest_lactate_mmol_l, MAX(icu_day) FROM patients"
    outcome = run_sql(sql)
    assert outcome["status"] == "error"
    assert outcome["error"] == "Query execution failed (BinderException)."
    assert "GROUP BY" in outcome["detail"]
    message = _build_regeneration_message({"question": "q", "sql": sql, "execution": outcome})
    assert "DuckDB says:" in message and "GROUP BY" in message


def test_regrouping_trusts_the_dictionary_not_the_data():
    import pandas as pd
    from sql_agent.tools.database import use_dataset
    from sql_agent.validator.repair import _constant_per_entity, fix_ungrouped

    frame = pd.DataFrame({"patient_id": ["a", "a", "b", "b"], "died": [1, 1, 0, 0], "hr": [80, 90, 70, 75]})

    def dictionary(died_level, hr_level):
        return pd.DataFrame({
            "variable": ["patient_id", "died", "hr"], "level": ["Patient", died_level, hr_level],
            "type": ["string", "binary", "numeric"],
            "description": ["Patient identifier", "1 if the patient died in hospital", "Heart rate"]})

    # the dictionary says what the columns are: Patient-level death, daily heart rate
    with use_dataset(frame, dictionary("Patient", "Day")):
        assert _constant_per_entity("died") and not _constant_per_entity("hr")
        sql = "SELECT patient_id, died, MAX(hr) AS top FROM patients"
        assert "GROUP BY" in fix_ungrouped(sql)
        assert fix_ungrouped("SELECT patient_id, hr, MAX(hr) FROM patients") == "SELECT patient_id, hr, MAX(hr) FROM patients"
    # a level the dictionary does not state is NOT guessed from the rows, even though `died` never changes in them
    with use_dataset(frame, dictionary("Whatever", "Day")):
        assert not _constant_per_entity("died")
    # and the data never overrides the dictionary: `hr` varies in the rows, the dictionary calls it a Patient column
    with use_dataset(frame, dictionary("Patient", "Patient")):
        assert _constant_per_entity("hr")


def test_grain_guard_accepts_count_over_a_per_patient_step_and_rejects_window_only_steps():
    from llm_checker.agent import analytical_problem

    question = ("Among patients aged 65 or older with SOFA at least 8 who had ventilation and vasopressors on the same "
                "day in their first three ICU days, compare mortality and percent severe by diagnosis category")
    checker_sql = """
WITH patient_cohort AS (
  SELECT patient_id, primary_diagnosis_category, in_hospital_death,
         MAX(CASE WHEN mechanical_ventilation = 1 AND vasopressor_use = 1 AND icu_day <= 3 THEN 1 ELSE 0 END) AS met
  FROM patients WHERE age_years >= 65 AND admission_sofa_score >= 8 GROUP BY patient_id, primary_diagnosis_category, in_hospital_death)
SELECT pc.primary_diagnosis_category, CAST(SUM(pc.in_hospital_death) AS DOUBLE) * 100.0 / COUNT(pc.patient_id) AS mortality
FROM patient_cohort AS pc WHERE pc.met = 1 GROUP BY 1"""
    assert analytical_problem(question, checker_sql) is None
    windowed = """
WITH q AS (SELECT DISTINCT patient_id, primary_diagnosis_category FROM patients WHERE icu_day <= 3 AND mechanical_ventilation = 1 AND admission_sofa_score >= 8 AND age_years >= 65),
pm AS (SELECT p.patient_id, p.primary_diagnosis_category, MAX(p.icu_length_of_stay_days) OVER (PARTITION BY p.patient_id) AS los
       FROM patients AS p INNER JOIN q ON p.patient_id = q.patient_id WHERE p.icu_day <= 3)
SELECT primary_diagnosis_category, AVG(los) FROM pm GROUP BY 1"""
    assert "one row per patient" in (analytical_problem(question, windowed) or "")


def test_grain_guard_flags_a_computed_condition_that_is_never_applied():
    from llm_checker.agent import analytical_problem

    question = ("Among patients aged 65 or older who had ventilation and vasopressors on the same day in their first "
                "three ICU days, compare mortality by diagnosis category")
    dropped = """
WITH fp AS (SELECT patient_id, primary_diagnosis_category, in_hospital_death,
            MAX(CASE WHEN mechanical_ventilation = 1 AND vasopressor_use = 1 AND icu_day <= 3 THEN 1 ELSE 0 END) AS met
            FROM patients WHERE age_years >= 65 GROUP BY patient_id, primary_diagnosis_category, in_hospital_death)
SELECT primary_diagnosis_category, 100.0 * SUM(in_hospital_death) / COUNT(patient_id) AS mortality FROM fp GROUP BY 1"""
    problem = analytical_problem(question, dropped) or ""
    assert "met is never used" in problem
    applied = dropped.replace("FROM fp GROUP BY 1", "FROM fp WHERE met = 1 GROUP BY 1")
    assert analytical_problem(question, applied) is None


def test_guard_flags_a_missing_mortality_column_and_category_only_grouping():
    from llm_checker.agent import analytical_problem

    question = ("Among patients aged 65 or older, compare in-hospital mortality, average ICU stay and percent severe "
                "oxygenation by diagnosis category")
    no_mortality = """
WITH q AS (SELECT DISTINCT patient_id, primary_diagnosis_category FROM patients WHERE age_years >= 65),
pm AS (SELECT q.primary_diagnosis_category, COUNT(DISTINCT q.patient_id) AS n,
              SUM(CASE WHEN p.in_hospital_death = 1 THEN 1 ELSE 0 END) AS total_deaths
       FROM q JOIN patients AS p ON q.patient_id = p.patient_id GROUP BY q.primary_diagnosis_category)
SELECT primary_diagnosis_category, n FROM pm"""
    assert "outputs nothing computed from in_hospital_death" in (analytical_problem(question, no_mortality) or "") \
        or "weights each patient" in (analytical_problem(question, no_mortality) or "")
    with_rate = no_mortality.replace("SELECT primary_diagnosis_category, n FROM pm", "SELECT primary_diagnosis_category, total_deaths FROM pm")
    assert "outputs nothing computed" not in (analytical_problem(question, with_rate) or "")
    fanout = """
WITH q AS (SELECT DISTINCT patient_id, primary_diagnosis_category FROM patients WHERE age_years >= 65)
SELECT q.primary_diagnosis_category, AVG(p.icu_length_of_stay_days) AS los
FROM q JOIN patients AS p ON q.patient_id = p.patient_id GROUP BY q.primary_diagnosis_category"""
    assert "weights each patient" in (analytical_problem("average ICU stay of patients by category", fanout) or "")


def test_coverage_guard_ignores_a_change_condition_on_a_column():
    from llm_checker.agent import _question_measures

    levels = {"highest_creatinine_mg_dl": "Day", "patient_id": "Patient"}
    condition = "patients whose highest creatinine increased by at least 0.3 mg/dl between day 1 and day 3"
    assert _question_measures(condition, levels) == []
    asked = "report the average highest creatinine for each group"
    assert [m[1] for m in _question_measures(asked, levels)] == [["highest_creatinine_mg_dl"]]


def test_unused_flag_guard_accepts_a_condition_applied_in_having_and_still_flags_a_forgotten_one():
    from llm_checker.agent import analytical_problem
    from sql_agent.validator.repair import apply_unused_flag

    question = "Among patients who stayed at least three days, compare mortality by diagnosis category"
    applied = """
WITH p AS (SELECT patient_id, primary_diagnosis_category, in_hospital_death,
           MAX(CASE WHEN icu_length_of_stay_days >= 3 THEN 1 ELSE 0 END) AS meets_los_criteria
           FROM patients GROUP BY patient_id, primary_diagnosis_category, in_hospital_death
           HAVING MAX(CASE WHEN icu_length_of_stay_days >= 3 THEN 1 ELSE 0 END) = 1)
SELECT primary_diagnosis_category, 100.0 * AVG(in_hospital_death) AS mortality FROM p GROUP BY 1"""
    assert "is never used" not in (analytical_problem(question, applied) or "")
    assert apply_unused_flag(applied, question) == applied

    forgotten = applied.replace(
        "HAVING MAX(CASE WHEN icu_length_of_stay_days >= 3 THEN 1 ELSE 0 END) = 1", "")
    forgotten = forgotten.replace("in_hospital_death\n           ", "in_hospital_death ")
    assert "meets_los_criteria is never used" in (analytical_problem(question, forgotten) or "")

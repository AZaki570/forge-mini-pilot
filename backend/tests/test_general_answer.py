"""Questions that are not about the data get a language-model answer, labelled as unchecked and made without any rows."""
import pandas as pd
import pytest

from question.general_answer import (
    CLASSIFY_SYSTEM, GENERAL_SYSTEM, answer_general, classify_with_model, dictionary_text, general_result, route_question,
)

GENERAL = [
    "Explain what that SQL does.",
    "Can you explain the query above in plain language?",
    "Why was this answer cross-checked twice?",
    "What does the chart show?",
    "How was this verified?",
    "Describe the methodology behind that result.",
]
ASK = ["What is SOFA?", "What does Charlson comorbidity index mean?", "Define in-hospital mortality.",
       "What's the sickest patient like?", "hello"]
DATA = [
    "What is the average age for each sex?", "How many patients were ventilated?", "Percent of patients who died.",
    "Show the SQL for average age by sex.", "Compare mortality by diagnosis.", "Which diagnosis has the highest mortality?",
    "What's the oldest patient's age?", "List the patients who died.", "Mean BMI in the first 3 ICU days",
]


@pytest.mark.parametrize("question", GENERAL)
def test_questions_about_the_analysis_are_answered_without_sql(question):
    assert route_question(question, has_history=True) == "general"


@pytest.mark.parametrize("question", ASK)
def test_unclear_questions_are_classified_by_the_model(question):
    assert route_question(question) == "ask"


@pytest.mark.parametrize("question", DATA)
def test_data_questions_never_leave_the_sql_pipeline(question):
    assert route_question(question, has_history=True) == "data"


def test_every_question_in_the_data_bank_stays_on_the_data_route():
    pytest.importorskip("question_bank")  # development suite, not in the repository
    from question_bank.bank import BANK

    for entry in BANK:
        if entry.kind in {"fits", "day_grain"}:
            assert route_question(entry.question) == "data", entry.question


def test_the_classifier_defaults_to_data_when_unsure_or_failing():
    assert classify_with_model("What is SOFA?", lambda s, u: "GENERAL") == "general"
    assert classify_with_model("What is SOFA?", lambda s, u: "general.") == "general"
    assert classify_with_model("avg age", lambda s, u: "DATA") == "data"
    assert classify_with_model("???", lambda s, u: "I am not sure") == "data"

    def broken(system, user):
        raise RuntimeError("model down")

    assert classify_with_model("What is SOFA?", broken) == "data"


def test_the_general_answer_sees_the_dictionary_and_the_conversation_but_no_rows():
    from sql_agent.tools.database import read_data, read_data_dictionary
    from core.shared_context import format_conversation

    seen = []

    def call(system, user):
        seen.append((system, user))
        return "It averages age by sex. Each row is one ICU day."

    history = [{"role": "user", "content": "What is the average age by sex?"},
               {"role": "assistant", "content": "Headline: Average age\\nSQL:\\nSELECT sex, AVG(age_years) FROM patients GROUP BY sex"}]
    text = answer_general("Explain what that SQL does.", format_conversation(history), dictionary_text(read_data_dictionary()), call)
    system, user = seen[0]
    assert system == GENERAL_SYSTEM and "SELECT sex, AVG(age_years)" in user and "age_years" in user
    frame = read_data()
    # the dictionary documents ranges (P0001-P0100); what must never reach the model is a row's own values
    for value in set(frame["icu_admit_date"].astype(str)) | set(frame["calendar_date"].astype(str)):
        assert value not in user and value not in system
    assert text.startswith("It averages")


def test_the_result_is_a_text_answer_labelled_as_unchecked():
    result = general_result("Explain that SQL.", "It groups by sex and averages age.")
    assert result.status == "success" and result.answer.type == "text" and result.data is None
    assert result.metadata.sql is None and result.metadata.verified is False
    cross = result.metadata.cross_check
    assert cross.status == "not_checked" and cross.category == "general_answer" and "not checked against the data" in cross.reason


def test_dictionary_text_is_short_lines_and_tolerates_odd_input():
    frame = pd.DataFrame({"variable": ["age_years", "sex"], "level": ["Patient", "Patient"],
                          "units_or_values": ["years", "Female; Male"], "description": ["Age", "Sex"]})
    text = dictionary_text(frame)
    assert "age_years (Patient; years): Age" in text and "sex (Patient; Female; Male): Sex" in text
    assert dictionary_text(None) == ""


def _request(question, history=()):
    from api.main import QueryRequest

    return QueryRequest(dataset_id="d", question=question,
                        conversation_history=[{"role": r, "content": c} for r, c in history])


def _mounted():
    from api.main import MountedDataset
    from sql_agent.tools.database import read_data, read_data_dictionary

    return MountedDataset(frame=read_data(), dictionary=read_data_dictionary(), columns={})


def test_the_api_answers_an_explain_question_without_running_sql(monkeypatch):
    import api.main as main

    asked = []

    def fake_call(provider):
        def call(system, user):
            asked.append(system)
            return "It averages age for each sex."
        return call

    monkeypatch.setattr(main, "_general_model_call", fake_call)
    history = [("user", "What is the average age by sex?"), ("assistant", "SQL:\nSELECT sex, AVG(age_years) FROM patients GROUP BY sex")]
    out = main._general_answer_if_not_a_data_question(_request("Explain what that SQL does.", history), _mounted(), "llama_cpp")
    assert out.answer.type == "text" and out.answer.summary == "It averages age for each sex."
    assert out.metadata.cross_check.category == "general_answer" and asked == [GENERAL_SYSTEM]  # one call, no classifier


def test_the_api_asks_the_model_to_classify_only_unclear_questions_and_data_stays_data(monkeypatch):
    import api.main as main

    calls = []

    def fake_call(provider):
        def call(system, user):
            calls.append(system)
            return "DATA" if system == CLASSIFY_SYSTEM else "unused"
        return call

    monkeypatch.setattr(main, "_general_model_call", fake_call)
    assert main._general_answer_if_not_a_data_question(_request("What is the average age by sex?"), _mounted(), "x") is None
    assert calls == []  # clear data wording: no model call at all
    assert main._general_answer_if_not_a_data_question(_request("What is SOFA?"), _mounted(), "x") is None
    assert calls == [CLASSIFY_SYSTEM]  # unclear: one tiny classification, which said DATA


def test_a_failing_model_falls_back_to_the_data_pipeline(monkeypatch):
    import api.main as main

    def broken(provider):
        def call(system, user):
            raise RuntimeError("down")
        return call

    monkeypatch.setattr(main, "_general_model_call", broken)
    assert main._general_answer_if_not_a_data_question(_request("Explain what that SQL does.", [("user", "q")]), _mounted(), "x") is None


def test_the_prompt_says_what_the_model_can_do_first_so_a_small_model_does_not_refuse_medical_questions():
    """A first version led with "use only the dictionary and the conversation" and a small model refused "what is sepsis?"."""
    assert "CAN and SHOULD explain medical" in GENERAL_SYSTEM
    assert GENERAL_SYSTEM.index("CAN and SHOULD") < GENERAL_SYSTEM.index("CANNOT see the patient data")
    assert "only the data dictionary" not in GENERAL_SYSTEM.lower()


def test_answer_shape_reads_in_each_and_day_to_day_wording():
    from core.shared_context import answer_shape

    assert answer_shape("How does the average lowest MAP change from one ICU day to the next?") == "trend"
    assert answer_shape("What is the average BMI in each ICU admission source?") == "grouped"
    assert answer_shape("What is the average length of stay for every diagnosis?") == "grouped"
    assert answer_shape("What is the average age?") == "single"


def test_a_mixed_question_is_classified_both_and_its_no_data_part_is_added_to_the_answer():
    from question.general_answer import answer_general_part
    from sql_agent.result_builder import build_success_final_result
    import api.main as main

    assert classify_with_model("If mortality is above 20%, explain why", lambda s, u: "BOTH") == "both"
    assert answer_general_part("q", "", "", lambda s, u: "NONE") == ""
    assert answer_general_part("q", "", "", lambda s, u: "If it is high, review sepsis care.") == "If it is high, review sepsis care."
    done = build_success_final_result(
        question="q", sql="SELECT 1", tables_used=["patients"],
        execution={"status": "success", "columns": ["a"], "rows": [{"a": 1}], "row_count": 1, "truncated": False},
        generation={"answer_title": "Answer", "counted_by": "value"})
    out = main._with_general_part(done, "If it is high, review sepsis care.")
    assert "not checked against the data" in out.answer.summary and out.answer.summary.endswith("review sepsis care.")
    assert main._with_general_part(done, None) is done


def test_a_question_about_which_columns_exist_is_answered_from_the_dictionary_not_by_a_query():
    from question.general_answer import route_question

    for q in ("What fields are available for HIV status, antiretroviral therapy or emphysema?",
              "Which columns are related to sepsis?", "Is there a column for race?", "Does the dataset include lactate?"):
        assert route_question(q) == "general", q
    for q in ("Which column has the most missing values?", "How many columns..." , "What is the average age by sex?",
              "How many patients have a variable called sepsis?"):
        assert route_question(q) != "general", q


def test_histogram_requests_are_data_questions():
    for q in (
        "Show the age distributions of the patient using an histogram please",
        "Make a histogram of length of stay",
        "Plot ages in bins of ten years",
    ):
        assert route_question(q, True) == "data", q

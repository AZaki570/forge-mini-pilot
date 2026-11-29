"""Plain-word explanation of agent failures (unit and denominator aliases, bad reply format): short and value-free."""

from forge.agents import parse_reply
from forge.contracts import AgentReply, Attempt, RunResult
from verification.explain import method_report


def reply_json(unit, **extra):
    import json
    body = {"code": "answer = 1", "unit": unit, "denominator": None, "key_columns": [], "n_column": None,
            "columns_used": [], "assumptions": [], "question_is_ambiguous": False, "interpretations": []}
    body.update(extra)
    return "```json\n" + json.dumps(body) + "\n```"


def test_a_measurement_unit_becomes_value():
    assert parse_reply(reply_json("years")).unit == "value"
    assert parse_reply(reply_json("mmHg")).unit == "value"
    assert parse_reply(reply_json("Mean Age")).unit == "value"


def test_common_names_map_to_the_allowed_units():
    assert parse_reply(reply_json("patient")).unit == "patients"
    assert parse_reply(reply_json("Patient Days")).unit == "days"
    assert parse_reply(reply_json("ICU stays")).unit == "icu_stays"
    assert parse_reply(reply_json("%")).unit == "percent"
    assert parse_reply(reply_json("percentage")).unit == "percent"


def test_allowed_units_are_untouched_and_a_bare_count_is_still_an_error():
    assert parse_reply(reply_json("patients")).unit == "patients"
    import pytest
    with pytest.raises(ValueError):
        parse_reply(reply_json("count"))


def test_denominator_aliases():
    reply = parse_reply(reply_json("percent", denominator="patient"))
    assert reply.denominator == "patients"


def _failed(error):
    return Attempt(agent="checker", reply=AgentReply(code="", unit="value"), run=RunResult(ok=False, error=error),
                   columns_in_code=[])


def test_a_bad_reply_format_is_explained_in_plain_words():
    raw = ("Agent error: ValueError: reply is missing or has bad fields: 1 validation error for AgentReply\n"
           "unit\n  Input should be 'patients', 'icu_stays' [type=literal_error, input_value='years', input_type=str]\n"
           "    For further information visit https://errors.pydantic.dev/2.13/v/literal_error")
    detail = method_report(_failed(raw), "pandas_check").detail
    assert detail == ("The checker's reply was not in the expected format (it labelled the answer's unit "
                      "\"years\", which the system does not recognise).")
    assert "pydantic" not in detail and "validation error" not in detail


def test_other_agent_errors_are_short_and_value_free():
    assert "not valid JSON" in method_report(_failed("Agent error: ValueError: reply JSON is malformed: x"), "pandas_check").detail
    assert method_report(_failed("Agent error: TimeoutError: slow"), "pandas_writer").detail == \
        "The model call for the writer failed (TimeoutError)."

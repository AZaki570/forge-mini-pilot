import json
from pathlib import Path

import pandas as pd
import pytest

from forge.agents import CHECKER_SYSTEM, REPLY_FORMAT, WRITER_SYSTEM, make_checker, make_writer, parse_reply, shaped
from forge.pipeline import ask

BENCHMARK = pd.read_csv(Path(__file__).resolve().parent.parent / "benchmark.csv").set_index("id")
Q01 = BENCHMARK.loc["Q01"]
Q01_REPLY = {"code": Q01.gold_code, "unit": "patients", "columns_used": ["mechanical_ventilation", "patient_id"]}


def fake_llm(text: str, calls: list | None = None):
    def llm(system: str, user: str) -> str:
        if calls is not None:
            calls.append((system, user))
        return text
    return llm


def test_parse_reply_from_fenced_json():
    text = "Here is my answer.\n```json\n" + json.dumps(Q01_REPLY) + "\n```\nDone."
    reply = parse_reply(text)
    assert reply.unit == "patients"
    assert reply.code == Q01.gold_code


def test_parse_reply_from_bare_object():
    reply = parse_reply("Sure: " + json.dumps({"code": "answer = 1", "unit": "days"}) + " hope that helps")
    assert reply.unit == "days"
    assert reply.columns_used == []


def test_parse_reply_handles_braces_inside_code():
    reply = parse_reply(json.dumps({"code": "answer = len({1, 2})", "unit": "value"}))
    assert reply.code == "answer = len({1, 2})"


@pytest.mark.parametrize("text", ["no json here", '{"code": "x"}', '{"code": "x", "unit": "furlongs"}', "{not json}"])
def test_parse_reply_rejects_garbage(text):
    with pytest.raises(ValueError):
        parse_reply(text)


def test_writer_and_checker_use_different_system_prompts():
    calls = []
    llm = fake_llm(json.dumps(Q01_REPLY), calls)
    make_writer(llm)("q", "brief", None)
    make_checker(llm)("q", "brief", None)
    assert calls[0][0] == WRITER_SYSTEM
    assert calls[1][0] == CHECKER_SYSTEM
    assert WRITER_SYSTEM != CHECKER_SYSTEM


@pytest.mark.parametrize("prompt", [WRITER_SYSTEM, CHECKER_SYSTEM], ids=["writer", "checker"])
def test_system_prompts_state_the_rules(prompt):
    for needed in ["code", "unit", "columns_used", "assumptions", "question_is_ambiguous", "interpretations",
                   "answer", "import"]:
        assert needed in prompt


def test_prompt_contains_brief_question_and_feedback():
    calls = []
    writer = make_writer(fake_llm(json.dumps(Q01_REPLY), calls))
    writer("How many?", "THE BRIEF", None)
    writer("How many?", "THE BRIEF", "answers differ")
    first, second = calls[0][1], calls[1][1]
    assert first == "DATASET BRIEF:\nTHE BRIEF\n\nQUESTION: How many?"
    assert second == first + "\n\nYour previous attempt was rejected: answers differ"


def test_full_pipeline_with_fake_llm(df, columns):
    llm = fake_llm("```json\n" + json.dumps(Q01_REPLY) + "\n```")
    result = ask(Q01.question, df, columns, make_writer(llm), make_checker(llm))
    assert result.status == "pass"
    assert result.answer == 40


def test_garbage_llm_reply_ends_in_cannot_verify(df, columns):
    llm = fake_llm("I am not sure, sorry.")
    result = ask(Q01.question, df, columns, make_writer(llm), make_checker(llm))
    assert result.status == "cannot_verify"


def test_reply_format_mentions_new_fields():
    for needed in ["denominator", "key_columns", "n_column", "icu_stays", "DataFrame"]:
        assert needed in REPLY_FORMAT


def test_parse_reply_reads_key_columns():
    reply = parse_reply(json.dumps({"code": "answer = 1", "unit": "percent", "denominator": "patients",
                                    "key_columns": ["sex"], "n_column": "n"}))
    assert reply.key_columns == ["sex"]
    assert reply.n_column == "n"
    assert reply.denominator == "patients"


@pytest.mark.parametrize("shape, line", [
    ("scalar", "Answer shape: a single value."),
    ("table", "Answer shape: a table, one row per group, with key_columns and n_column declared."),
])
def test_shaped_appends_shape_line(shape, line):
    seen = []

    def agent(question, brief, feedback):
        seen.append((question, brief, feedback))
        return parse_reply(json.dumps(Q01_REPLY))

    shaped(agent, shape)("How many?", "THE BRIEF", "fb")
    assert seen == [(f"How many?\n\n{line}", "THE BRIEF", "fb")]

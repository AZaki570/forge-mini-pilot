"""LLM-backed writer and checker. They see the dataset brief only, never patient rows."""
import json
import re
from typing import Callable, Literal

from pydantic import ValidationError

from forge.contracts import Agent, AgentReply
from forge.llm import call_llm

REPLY_FORMAT = """Reply with ONE JSON object, inside a ```json fenced block, with these fields:
- "code": pandas code. A DataFrame `df` and the module `pd` already exist. The code must set a variable named `answer` to a single number, a short string, or a small DataFrame (at most 100 rows, one row per group) when the answer is a table.
- "unit": what `answer` (or each value in the table) counts or measures. One of "patients", "icu_stays", "days" (patient-days), "percent", "value", "text".
- "denominator": for a percent, what it is out of: "patients", "icu_stays" or "days". Otherwise null.
- "key_columns": for a table, the names of the grouping columns in your DataFrame, in order. Otherwise an empty list.
- "n_column": for a table of means, medians or percents, the name of the per-group count column (see the COUNTING RULES). Otherwise null.
- "columns_used": list of the column names the code uses.
- "assumptions": list of short sentences, each one choice you made in reading the question.
- "question_is_ambiguous": true or false.
- "interpretations": if ambiguous, the possible meanings of the question; otherwise an empty list.

Rules for "code": do not import modules, and do not read or write any file. Work only with `df`, `pd` and `np`. Follow the COUNTING RULES in the brief."""

WRITER_SYSTEM = f"""You answer questions about an ICU dataset for clinicians.
Write code that answers the question using the dataset brief.

{REPLY_FORMAT}"""

CHECKER_SYSTEM = f"""You independently check answers to questions about an ICU dataset for clinicians.
Answer the same question yourself, from scratch, by a different route if one exists. Do not trust any earlier work. Re-check the counting rules in the brief. If the question can mean two things, set `question_is_ambiguous` true and list the meanings instead of guessing.

{REPLY_FORMAT}"""

FENCED_JSON = re.compile(r"```json\s*(.*?)```", re.DOTALL)


def _first_json_object(text: str) -> dict:
    fenced = FENCED_JSON.search(text)
    if fenced:
        return json.loads(fenced.group(1))
    decoder = json.JSONDecoder()
    for start in (i for i, char in enumerate(text) if char == "{"):
        try:
            value, _ = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    raise ValueError("no JSON object found in the reply")


def parse_reply(text: str) -> AgentReply:
    try:
        return AgentReply.model_validate(_first_json_object(text))
    except json.JSONDecodeError as exc:
        raise ValueError(f"reply JSON is malformed: {exc}") from exc
    except ValidationError as exc:
        raise ValueError(f"reply is missing or has bad fields: {exc}") from exc


SHAPE_LINES = {
    "scalar": "Answer shape: a single value.",
    "table": "Answer shape: a table, one row per group, with key_columns and n_column declared.",
}


def shaped(agent: Agent, shape: Literal["scalar", "table"]) -> Agent:
    """Tells an agent which answer shape to return, without showing it any other answer."""
    def shaped_agent(question: str, brief: str, feedback: str | None) -> AgentReply:
        return agent(f"{question}\n\n{SHAPE_LINES[shape]}", brief, feedback)
    return shaped_agent


def _make_agent(system: str, llm: Callable[[str, str], str]) -> Agent:
    def agent(question: str, brief: str, feedback: str | None) -> AgentReply:
        user = f"DATASET BRIEF:\n{brief}\n\nQUESTION: {question}"
        if feedback:
            user += f"\n\nYour previous attempt was rejected: {feedback}"
        return parse_reply(llm(system, user))
    return agent


def make_writer(llm: Callable[[str, str], str] = call_llm) -> Agent:
    return _make_agent(WRITER_SYSTEM, llm)


def make_checker(llm: Callable[[str, str], str] = call_llm) -> Agent:
    return _make_agent(CHECKER_SYSTEM, llm)

"""LLM-backed writer and checker. They see the dataset brief only, never patient rows."""
import json
import re
from typing import Callable, Literal

from pydantic import ValidationError

from forge.contracts import Agent, AgentReply
from forge.llm import call_llm

REPLY_FORMAT = """Reply with ONE JSON object, inside a ```json fenced block, with these fields:
- "code": pandas code. A DataFrame `df` and the module `pd` already exist. The code must set a variable named `answer` to a single number, a short string, or a small pandas DataFrame (at most 100 rows, one row per group) when the answer is a table. For a table, `answer` must be a DataFrame (for example `df.groupby('<group column>')['<numeric column>'].mean().reset_index()`), never a dict, list or transposed frame.
- "unit": what `answer` (or each value in the table) counts or measures. One of "patients", "icu_stays", "days" (patient-days), "percent", "value", "text". Use "value" for any measurement, such as an average age, a mean, a median, a rate or a score: never the measurement's own unit (not "years", "mmHg" or "kg").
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
Answer the same question yourself, from scratch, by a different route if one exists. Do not trust any earlier work. Re-check the counting rules in the brief. Whenever anything about the dataset is unclear (a column, its values, units, codes, what a row is), look it up in the data dictionary first and use what it says before you guess or ask. Decide yourself, and state it in assumptions, for simple details that do not change what the answer means: which supporting columns to include (demographic or other descriptive columns), mean or median for an average (mean unless the wording says median), rounding, sort order, column names. For anything that directly drives the result (the outcome, exposure, measure, population filter, denominator or grouping), first read the dictionary's description, level, type and units and use its definition. Only if the dictionary and the wording still leave it open, set `question_is_ambiguous` true and list the meanings.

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


UNITS = {"patients", "icu_stays", "days", "percent", "value", "text"}
DENOMINATORS = {"patients", "icu_stays", "days"}
# Natural ways a model names the unit. Anything else that is not a count word is a measurement, so "value".
UNIT_ALIASES = {
    "patient": "patients", "people": "patients", "persons": "patients", "person": "patients",
    "icu_stay": "icu_stays", "stay": "icu_stays", "stays": "icu_stays", "visit": "icu_stays", "visits": "icu_stays",
    "icu_visit": "icu_stays", "icu_visits": "icu_stays", "encounters": "icu_stays",
    "day": "days", "patient_day": "days", "patient_days": "days",
    "%": "percent", "percentage": "percent", "pct": "percent", "proportion": "percent",
    "string": "text", "category": "text", "label": "text",
}
# Words that mean the answer is a measurement ("years" for an average age, "mmHg" for a pressure): that is "value".
# Anything else unrecognised, including a bare "count" (which does not say what was counted), stays an error.
MEASURE_TOKENS = {
    "years", "year", "yrs", "yr", "age", "mean", "median", "average", "avg", "score", "points", "rate", "ratio",
    "index", "mmhg", "kg", "g", "mg", "mg_dl", "mmol", "mmol_l", "bpm", "hours", "hrs", "minutes", "min", "ml", "l",
    "kg_m2", "units", "measurement", "measure", "level", "concentration", "length", "duration",
}


def _normal(word: str) -> str:
    return re.sub(r"[\s-]+", "_", word.strip().lower())


def _day_unit_words() -> set[str]:
    """The name of the active dataset's day column (and its plural) also means "days" as a unit. It comes from the
    dictionary, not from a fixed list; nothing is added when the dictionary does not identify a day column."""
    try:
        from core.dataset_roles import current_roles

        day = current_roles()["day"]
    except Exception:  # no dataset bound, or the roles cannot be read: no extra words
        return set()
    return {_normal(day), _normal(day) + "s"} if day else set()


def _tidy_units(data: dict) -> dict:
    """Maps a loosely worded unit ("years", "patient", "%") onto the allowed ones. Never guesses a count."""
    unit = data.get("unit")
    if isinstance(unit, str) and unit not in UNITS:
        word = _normal(unit)
        if word in UNITS:
            data["unit"] = word
        elif word in UNIT_ALIASES or word in _day_unit_words():
            data["unit"] = UNIT_ALIASES.get(word, "days")
        elif any(token in MEASURE_TOKENS for token in re.split(r"[_/]+", word)):
            data["unit"] = "value"
    denominator = data.get("denominator")
    if isinstance(denominator, str) and denominator not in DENOMINATORS:
        word = _normal(denominator)
        mapped = word if word in DENOMINATORS else UNIT_ALIASES.get(word) or ("days" if word in _day_unit_words() else None)
        if mapped in DENOMINATORS:
            data["denominator"] = mapped
    return data


def parse_reply(text: str) -> AgentReply:
    try:
        return AgentReply.model_validate(_tidy_units(_first_json_object(text)))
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

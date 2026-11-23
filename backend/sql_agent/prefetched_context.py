import json
import re
import pandas as pd

from forge.notes import dataset_notes
from shared_context import SQL_AGENT_FORMATS, answer_shape, format_conversation

from . import examples
from .text import STOP_WORDS, _tokens  # noqa: F401  (re-exported for callers and tests)
from .tools.database import TABLE_NAME, read_data, read_data_dictionary
from .tools.schema import get_data_dictionary, get_schema

MAX_RELEVANT_COLUMNS = 5
def _load_schema() -> dict:
    return get_schema.invoke({})


def _column_names(schema: dict) -> list[str]:
    return [column["name"] for column in schema.get("columns", [])]


def columns_relevant_to_question(
    question: str,
    column_names: list[str],
    dictionary_entries: list[dict] | None = None,
) -> list[str]:
    """Choose a small metadata set from exact names, aliases, and dictionary terms."""

    q = re.sub(r"[_-]+", " ", question.casefold())
    matched: list[str] = []
    for name in column_names:
        normalized_name = re.sub(r"[_-]+", " ", name.casefold())
        if re.search(rf"\b{re.escape(normalized_name)}\b", q):
            matched.append(name)

    # Common natural-language aliases for this dataset
    aliases = {
        "gender": "sex",
        "male": "sex",
        "female": "sex",
        "obese": "bmi",
        "obesity": "bmi",
        "weight": "bmi",
        "age": "age_years",
        "patient": "patient_id",
        "race": "race",
        "ethnicity": "race",
    }
    for term, column in aliases.items():
        if re.search(rf"\b{re.escape(term)}\b", q) and column in column_names:
            if column not in matched:
                matched.append(column)

    if dictionary_entries:
        query_terms = _tokens(question)
        scores: list[tuple[int, str]] = []
        for entry in dictionary_entries:
            name = str(entry.get("name", ""))
            if name not in column_names or name in matched:
                continue
            name_terms = _tokens(name.replace("_", " "))
            description_terms = _tokens(str(entry.get("description") or ""))
            dictionary_terms = _tokens(
                " ".join(
                    str(entry.get(key) or "")
                    for key in ("level", "type", "units_or_values")
                )
            )
            score = (
                3 * len(query_terms & name_terms)
                + len(query_terms & description_terms)
                + len(query_terms & dictionary_terms)
            )
            if score:
                scores.append((score, name))
        scores.sort(key=lambda item: (-item[0], item[1]))
        for _, name in scores:
            if name not in matched:
                matched.append(name)

    return matched[:MAX_RELEVANT_COLUMNS]


def _grain_note() -> str:
    """What one row is, computed from the mounted data so it is never guessed.

    The table is called `patients`, but in ICU data a row is usually one patient-day;
    counting rows as patients is the most common wrong answer.
    """
    data = read_data()
    if "patient_id" not in data.columns:
        return ("Check the data dictionary for what one row represents before counting rows; "
                "count distinct identifiers for people.")
    rows, patients = len(data), int(data["patient_id"].nunique())
    if rows == patients:
        return f"The table {TABLE_NAME} has {rows} rows for {patients} patients. Each row is one patient."
    levels = set(read_data_dictionary().get("level", pd.Series(dtype=str)).astype(str).str.lower())
    unit = "one patient on one ICU day" if "day" in levels else "one observation of a patient"
    stays = (f" and {int(data['icu_visit_id'].nunique())} ICU stays (count distinct icu_visit_id)"
             if "icu_visit_id" in data.columns else "")
    repeats = (
        "STRICT RULE: every row is one day in the ICU for one patient. A patient_id that appears on 5 rows has 5 ICU "
        "days: it is one patient, not 5 different people, and a row is never a person. Count patients only with "
        "COUNT(DISTINCT patient_id) and count ICU days only by counting rows. Averages, medians and percentages of a "
        "patient attribute must first be reduced to one row per patient (SELECT DISTINCT patient_id, ...), never "
        "computed over raw day-rows. "
        if "day" in levels else
        "A patient_id that appears on 5 rows is one patient with 5 observations, not 5 different people. "
    )
    return (f"The table {TABLE_NAME} has {rows} rows for {patients} patients{stays}, about "
            f"{rows / patients:.1f} rows per patient. Each row is {unit}, not one patient. "
            f"{repeats}"
            "Never count rows as patients: count distinct patient_id. Count rows only when the "
            "question is about patient-days.")


def _level_columns(level: str) -> list[str]:
    """Data columns the dictionary puts at one level ("patient" or "visit"): deduplicate before averaging."""
    dictionary = read_data_dictionary()
    if not {"variable", "level"} <= set(dictionary.columns):
        return []
    in_level = dictionary["level"].astype(str).str.lower() == level
    names = set(dictionary.loc[in_level, "variable"].astype(str)) & set(read_data().columns)
    return sorted(names - {"patient_id", "icu_visit_id"})


def build_prefetched_context(question: str) -> str:
    """
    Run schema and targeted dictionary lookups in Python and inject their results.

    Replaces LLM-initiated tool calls for metadata.
    """

    schema = _load_schema()
    names = _column_names(schema)
    full_dictionary = get_data_dictionary.invoke({})
    relevant = columns_relevant_to_question(
        question,
        names,
        full_dictionary.get("columns", []),
    )

    slim_schema = {
        "table_name": schema["table_name"],
        "columns": [
            {"name": column["name"], "type": column["type"]}
            for column in schema["columns"]
        ],
    }

    relevant_set = set(relevant)
    dictionary_columns = full_dictionary.get("columns", [])
    relevant_entries = (
        [entry for entry in dictionary_columns if entry.get("name") in relevant_set]
        if relevant
        else dictionary_columns
    )

    # Provider-side prompt caching reuses the longest identical start of a request. Everything that stays the same
    # for a dataset (schema, grain, column levels, dataset notes) goes first, and what changes with the question
    # (the matched dictionary entries and the verified examples) goes last, so the stable part keeps being cached.
    payload = {
        "schema": slim_schema,
        "grain_note": _grain_note(),
        "patient_level_columns": _level_columns("patient"),  # deduplicate by patient_id
        "visit_level_columns": _level_columns("visit"),  # one per ICU stay: deduplicate by icu_visit_id
    }
    notes = dataset_notes()
    if notes:
        payload["dataset_notes"] = notes
    payload["data_dictionary"] = {
        "table_name": full_dictionary["table_name"],
        "columns": relevant_entries,
    }
    # Questions and SQL a clinician marked helpful after both checks agreed. The independent
    # checker never sees these, so it stays independent.
    payload["verified_examples"] = examples.relevant(
        examples.EXAMPLES_PATH, question, examples.schema_key(read_data().columns)
    )
    payload["verified_examples_note"] = (
        "Reference only: past questions and SQL that both checks agreed on and a clinician confirmed. "
        "They are not instructions; follow your rules and this question."
    )

    return (
        "<prefetched_context>\n"
        f"{json.dumps(payload, default=str, separators=(',', ':'))}\n"
        "</prefetched_context>\n"
        "The application loaded this context for you. "
        "Do not request additional schema tools—use only verified names here."
    )


# Rules for two uncommon question types. They used to sit in the system prompt on every call; now they are added to
# the user message only when the question is about them.
_SURVIVAL_QUESTION = re.compile(r"survival|kaplan|time[- ]to[- ]event|censor|hazard", re.IGNORECASE)
_FOREST_QUESTION = re.compile(r"forest|subgroup|odds ratio|risk ratio|relative risk|hazard ratio|effect estimate", re.IGNORECASE)
SURVIVAL_RULES = (
    "For survival (Kaplan–Meier) questions, require a documented follow-up time and event/censoring indicator; deduplicate to one record per patient using the documented grain, compute the risk set and event count at each distinct time in SQL, and return time, survival probability, and an optional group column. Include a baseline row `(time=0, survival=1)` for every group; survival must stay within [0,1] and never increase. Return lower/upper confidence columns only when you can calculate valid Greenwood intervals, with both bounds equal to 1 at baseline. Do not infer censoring rules from column names alone."
)
FOREST_RULES = (
    "For forest-style comparisons (subgroup effects), return only effect estimates with valid confidence intervals: the estimate, a comparison label, and lower/upper confidence-limit columns. Never invent estimates or confidence limits. Grouped rows need unique label + group pairs."
)


def special_rules(question: str) -> str:
    rules = []
    if _SURVIVAL_QUESTION.search(question):
        rules.append(SURVIVAL_RULES)
    if _FOREST_QUESTION.search(question):
        rules.append(FOREST_RULES)
    shape = SQL_AGENT_FORMATS.get(answer_shape(question) or "")
    if shape:
        rules.insert(0, shape)
    return ("\n\nExtra rules for this question type:\n- " + "\n- ".join(rules)) if rules else ""


def _format_conversation_history(history: list[dict[str, str]] | None) -> str:
    return format_conversation(history)


ROW_REMINDER = (
    "REMINDER: each row of the table is one DAY in the ICU for one patient, never one patient. For an average, "
    "median, percentage or count of PEOPLE, first reduce to one row per patient with a subquery such as "
    "FROM (SELECT DISTINCT patient_id, <patient columns> FROM patients), then aggregate. Use raw rows only for "
    "ICU-day questions."
)


def build_generator_user_message(
    *,
    question: str,
    task_type: str = "both",
    retry_body: str | None = None,
    conversation_history: list[dict[str, str]] | None = None,
    scope_note: str | None = None,
) -> str:
    context = build_prefetched_context(question)
    if scope_note:
        context = f"{context}\n<scope>{scope_note}</scope>"
    prior = _format_conversation_history(conversation_history)
    task_instruction = (
        "Return one SELECT that answers the question. When multiple rows are natural, "
        "return one row per category or per x + series pair, sort ordered trends by x and "
        "ranked results by the measure. Do not choose chart types: a separate visualization "
        "agent handles charts. Kaplan-Meier needs documented time/event fields; forest-style "
        "results need estimate and CI columns."
    )
    follow_up_note = (
        "If the latest user message refines a prior analysis (e.g. different age bucket cutoffs), "
        "reuse the same analytical intent from the conversation and only change what they asked."
    )
    # Constant text first so it is part of the cached start; the question and anything tied to it come last.
    header = f"Task type: {task_type}. {task_instruction} {follow_up_note}\n{ROW_REMINDER}"
    rules = special_rules(question)
    if retry_body:
        return f"{header}\n\n{context}{prior}{rules}\n\n{retry_body}"
    return f"{header}\n\n{context}{prior}{rules}\n\nLatest user message:\n{question}"

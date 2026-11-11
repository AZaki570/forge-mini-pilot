import json
import re
import pandas as pd

from .tools.database import TABLE_NAME, read_data, read_data_dictionary
from .tools.schema import get_data_dictionary, get_schema

MAX_RELEVANT_COLUMNS = 5
STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "by", "for", "from", "how",
    "in", "is", "it", "many", "of", "on", "or", "the", "to", "was",
    "were", "what", "which", "with", "patient", "patients", "cohort",
    "dataset", "average", "avg", "mean", "count", "number", "total",
    "highest", "lowest", "maximum", "minimum", "compare", "comparison",
    "distribution", "plot", "chart", "graph", "trend", "show", "values",
    "value", "rate", "percent", "percentage", "by", "per",
}


def _tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", text.casefold())
        if len(token) > 2 and token not in STOP_WORDS
    }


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
    return (f"The table {TABLE_NAME} has {rows} rows for {patients} patients{stays}, about "
            f"{rows / patients:.1f} rows per patient. Each row is {unit}, not one patient. "
            "Never count rows as patients: count distinct patient_id. Count rows only when the "
            "question is about patient-days.")


def _patient_level_columns() -> list[str]:
    """Columns that repeat on every row of a patient: deduplicate before averaging them."""
    dictionary = read_data_dictionary()
    if not {"variable", "level"} <= set(dictionary.columns):
        return []
    levels = dictionary["level"].astype(str).str.lower()
    names = dictionary.loc[levels.isin(["patient", "visit"]), "variable"].astype(str)
    return sorted(set(names) - {"patient_id", "icu_visit_id"})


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

    payload = {
        "schema": slim_schema,
        "data_dictionary": {
            "table_name": full_dictionary["table_name"],
            "columns": relevant_entries,
        },
        "grain_note": _grain_note(),
        "patient_level_columns": _patient_level_columns(),
    }

    return (
        "<prefetched_context>\n"
        f"{json.dumps(payload, default=str, separators=(',', ':'))}\n"
        "</prefetched_context>\n"
        "The application loaded this context for you. "
        "Do not request additional schema tools—use only verified names here."
    )


def build_generator_user_message(
    *,
    question: str,
    task_type: str = "sql_only",
    retry_body: str | None = None,
) -> str:
    context = build_prefetched_context(question)
    task_instruction = {
        "sql_only": "Return a correct SQL answer with its result data; do not request a chart.",
        "visualization_only": (
            "Prepare aggregated result rows and a chart specification. The application renders the chart."
        ),
        "both": (
            "Prepare the SQL answer and aggregated chart-ready result rows plus a chart specification. "
            "The application renders the chart."
        ),
    }.get(task_type, "Return a correct SQL answer with its result data.")
    if retry_body:
        return f"{context}\n\nTask type: {task_type}. {task_instruction}\n\n{retry_body}"
    return (
        f"{context}\n\nTask type: {task_type}. {task_instruction}\n\n"
        f"User question:\n{question}"
    )

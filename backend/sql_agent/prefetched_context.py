import json
import re
from functools import lru_cache

from .tools.schema import get_column_info, get_data_dictionary, get_schema

MAX_PROFILED_COLUMNS = 5


@lru_cache(maxsize=1)
def _load_schema() -> dict:
    return get_schema.invoke({})


def _column_names(schema: dict) -> list[str]:
    return [column["name"] for column in schema.get("columns", [])]


def columns_relevant_to_question(question: str, column_names: list[str]) -> list[str]:
    """Heuristic: column name or spaced label appears in the question."""

    q = question.lower()
    matched: list[str] = []
    for name in column_names:
        if name.lower() in q:
            matched.append(name)
            continue
        if name.replace("_", " ").lower() in q:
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

    return matched[:MAX_PROFILED_COLUMNS]


def build_prefetched_context(question: str) -> str:
    """
    Run schema/dictionary/profile lookups in Python and inject into the LLM turn.

    Replaces LLM-initiated tool calls for metadata.
    """

    schema = _load_schema()
    names = _column_names(schema)
    relevant = columns_relevant_to_question(question, names)

    slim_schema = {
        "table_name": schema["table_name"],
        "row_count": schema["row_count"],
        "column_count": schema["column_count"],
        "columns": [
            {"name": column["name"], "type": column["type"]}
            for column in schema["columns"]
        ],
    }

    if relevant:
        dictionary = get_data_dictionary.invoke(
            {"column_names": ",".join(relevant)}
        )
    else:
        dictionary = get_data_dictionary.invoke({})

    profiles: dict = {}
    for column in relevant:
        profiles[column] = get_column_info.invoke({"column_name": column})

    payload = {
        "schema": slim_schema,
        "data_dictionary": dictionary,
        "column_profiles": profiles,
        "grain_note": (
            "Rows are typically patient-day observations; use patient_id for "
            "patient-level counts unless the question requires patient-day analysis."
        ),
    }

    return (
        "<prefetched_context>\n"
        f"{json.dumps(payload, default=str, separators=(',', ':'))}\n"
        "</prefetched_context>\n"
        "The application loaded this context for you. "
        "Do not request additional schema tools—use only verified names here."
    )


def build_generator_user_message(*, question: str, retry_body: str | None = None) -> str:
    context = build_prefetched_context(question)
    if retry_body:
        return f"{context}\n\n{retry_body}"
    return f"{context}\n\nUser question:\n{question}"

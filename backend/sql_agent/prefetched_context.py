import json
import re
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


def _format_conversation_history(history: list[dict[str, str]] | None) -> str:
    if not history:
        return ""
    lines: list[str] = []
    for turn in history[-16:]:
        role = str(turn.get("role", "")).strip().lower()
        content = str(turn.get("content", "")).strip()
        if not content:
            continue
        label = "User" if role == "user" else "Assistant"
        lines.append(f"{label}:\n{content}")
    if not lines:
        return ""
    return (
        "<prior_conversation>\n"
        + "\n\n---\n\n".join(lines)
        + "\n</prior_conversation>\n\n"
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
    if retry_body:
        return (
            f"{context}{prior}\n\nTask type: {task_type}. {task_instruction} "
            f"{follow_up_note}\n\n{retry_body}"
        )
    return (
        f"{context}{prior}\n\nTask type: {task_type}. {task_instruction} {follow_up_note}\n\n"
        f"Latest user message:\n{question}"
    )

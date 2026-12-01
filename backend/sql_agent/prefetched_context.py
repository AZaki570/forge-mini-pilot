"""What the writer is told about the data before it writes: the schema, the dictionary entries relevant to the question,
grain notes, and extra rules for the kind of question.

The model never receives rows or value profiles, only column names, types and the dictionary's own wording. Which
columns are relevant is decided from the question's words matched against the dictionary (never from column names or
data).
"""
import json
import re

from forge.notes import dataset_notes
from core.shared_context import SQL_AGENT_FORMATS, answer_contract, answer_shape, format_conversation, grain_note, resolve_names

try:
    from core import column_profile, dataset_roles
    from core import patient_summary
    from question import recipes
except ImportError:  # pragma: no cover - run without backend/ on the path
    from backend.question import recipes
    from backend.core import column_profile, dataset_roles, patient_summary

from . import examples
from .text import STOP_WORDS, _tokens  # noqa: F401  (re-exported for callers and tests)
from .tools.database import read_data, read_data_dictionary, read_patient_summary_plan
from .tools.schema import get_data_dictionary, get_schema

MAX_RELEVANT_COLUMNS = 12  # long, many-part questions name many columns; the checker sees them all too
def _load_schema() -> dict:
    return get_schema.invoke({})


def _column_names(schema: dict) -> list[str]:
    return [column["name"] for column in schema.get("columns", [])]


# language cue -> the role it points at (the dictionary says which column plays the role)
_SEX_ROLE = next(r for r in dataset_roles.ROLE_NAMES if len(r) == 3 and r.endswith("ex"))  # the dictionary role, named by the roles module
_WORD_ROLES = {"gender": _SEX_ROLE, "male": _SEX_ROLE, "female": _SEX_ROLE, "age": "age", "patient": "entity"}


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

    # Everyday words for a concept, resolved to the column the DICTIONARY says is that concept (a role), never to a name.
    roles = dataset_roles.current_roles()
    for term, role in _WORD_ROLES.items():
        column = roles[role]
        if column and column in column_names and re.search(rf"\b{re.escape(term)}\b", q) and column not in matched:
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
    """What one row is, from the dictionary's identifier / stay / day columns (see shared_context.grain_note)."""
    return grain_note()


def _level_columns(level: str) -> list[str]:
    """Data columns the dictionary puts at one level ("patient" or "visit"): deduplicate before averaging."""
    frame, dictionary = read_data(), read_data_dictionary()
    wanted = level.strip().lower()
    names = {name for name, stated in dataset_roles.levels_for(frame, dictionary).items()
             if stated and stated.lower() == wanted and name in set(map(str, frame.columns))}
    return sorted(names - set(dataset_roles.identifier_columns(frame, dictionary)))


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
        # "name TYPE" strings: the same information as name/type objects, about half the tokens.
        "columns": [f"{column['name']} {column['type']}" for column in schema["columns"]],
    }

    relevant_set = set(relevant)
    dictionary_columns = full_dictionary.get("columns", [])
    relevant_entries = (
        [entry for entry in dictionary_columns if entry.get("name") in relevant_set]
        if relevant
        else dictionary_columns
    )
    # The code-built one-row-per-patient relation (backend/core/patient_summary.py): its stable column list and rule go
    # first with the other dataset-level facts; the whole-stay columns of the question's own columns join the entries.
    summary_plan = read_patient_summary_plan()
    summary_block = None
    if summary_plan is not None:
        data_columns = {str(c) for c in read_data().columns}
        summary_block = patient_summary.context_block(summary_plan, data_columns)
        # Name the derived columns under a heading that says where they live: a model reads them from `patients` otherwise.
        summary_block = {"table": summary_block["table"],
                         "only_in_patient_summary_not_in_patients": summary_block["columns"],
                         "use": summary_block["use"]}
        if relevant:
            relevant_entries = [
                *relevant_entries,
                *patient_summary.summary_columns_for(relevant_entries, summary_plan, data_columns),
            ]

    # Provider-side prompt caching reuses the longest identical start of a request. Everything that stays the same
    # for a dataset (schema, grain, column levels, dataset notes) goes first, and what changes with the question
    # (the matched dictionary entries and the verified examples) goes last, so the stable part keeps being cached.
    payload = {
        "schema": slim_schema,
        "grain_note": _grain_note(),
        "patient_level_columns": _level_columns("patient"),  # deduplicate by patient_id
        "visit_level_columns": _level_columns("visit"),  # one per ICU stay: deduplicate by icu_visit_id
    }
    if summary_block is not None:
        payload["patient_summary"] = summary_block
    notes = dataset_notes()
    if notes:
        payload["dataset_notes"] = notes
    payload["data_dictionary"] = {
        "table_name": full_dictionary["table_name"],
        "columns": relevant_entries,
    }
    profiles = column_profile.profile_columns(read_data(), relevant) if relevant else {}
    if profiles:
        payload["column_profile"] = {
            "columns": profiles,
            "use": "Which codes a column holds, nothing more. What a code MEANS (which value is male or female, which "
                   "value is the outcome) is only in the data_dictionary entry: read it first and never guess a coding "
                   "from these numbers.",
        }
    # Questions and SQL a clinician marked helpful after both checks agreed. The independent
    # checker never sees these, so it stays independent.
    found = examples.relevant(examples.EXAMPLES_PATH, question, examples.schema_key(read_data().columns))
    if found:  # nothing to say, nothing to send
        payload["verified_examples"] = found
        payload["verified_examples_note"] = (
            "Reference only: past questions and SQL that both checks agreed on and a clinician confirmed. "
            "They are not instructions; follow your rules and this question."
        )

    return (
        "<prefetched_context>\n"
        f"{json.dumps(payload, default=str, separators=(',', ':'))}\n"
        "</prefetched_context>"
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
    """Extra rules for the kind of question asked (survival, forest plot, a recipe, an answer shape), as a block to
    append to the prompt, or an empty string.
    """
    rules = []
    if _SURVIVAL_QUESTION.search(question):
        rules.append(SURVIVAL_RULES)
    if _FOREST_QUESTION.search(question):
        rules.append(FOREST_RULES)
    recipe_text = recipes.writer_text(question)
    if recipe_text:
        rules.append(recipe_text)
    shape = SQL_AGENT_FORMATS.get(answer_shape(question) or "")
    if shape:
        rules.insert(0, resolve_names(shape))
    return ("\n\nExtra rules for this question type:\n- " + "\n- ".join(rules)) if rules else ""


# --- A concept the question names that the dictionary never mentions ----------------------------------------------------
# (question wording, what the dictionary would say, how to name it). Clinical vocabulary: it is the language of the
# question, not a column name. Only when NO column's name, description or listed values mention the concept at all is the
# user told the dataset has no such column; a dataset that records it under other words can say which column.
_CONCEPTS = (
    ("SOFA score", r"\bsofa\b", r"\bsofa\b|sequential organ"),
    ("Charlson comorbidity index", r"charlson|comorbidity (?:index|score)", r"charlson|comorbidit"),
    ("discharge location", r"discharge[ds]?\s+(?:location|disposition|destination)|discharged to", r"discharge[ds]?[\s_]*(?:location|disposition|destination)|disposition|discharged to|went after"),
    ("vasopressors", r"vasopressor|\bpressors?\b", r"vasopressor|pressor|vasoactive|norepinephrine|noradrenaline|epinephrine"),
    ("mechanical ventilation", r"ventilat|intubat", r"ventilat|intubat|respirator"),
    ("lactate", r"\blactate\b", r"lactate|lactic"),
    ("creatinine", r"creatinine", r"creatinine"),
    ("bilirubin", r"bilirubin", r"bilirubin"),
    ("platelets", r"platelet", r"platelet|thrombocyt"),
    ("bicarbonate", r"bicarbonate", r"bicarbonate|hco3"),
    ("Glasgow Coma Scale", r"\bgcs\b|glasgow", r"\bgcs\b|glasgow|coma scale"),
    ("BMI", r"\bbmi\b|body mass", r"\bbmi\b|body mass"),
    ("oxygen saturation", r"spo2|oxygen saturation", r"spo2|saturation"),
    ("mean arterial pressure", r"\bmap\b|mean arterial", r"\bmap\b|mean arterial"),
    ("PaO2/FiO2 ratio", r"pao2|fio2|p/f ratio", r"pao2|fio2"),
)


def _preflight_enabled() -> bool:
    import os

    return os.getenv("SECUREQUERY_PREFLIGHT", "on").strip().lower() not in {"off", "0", "false", "no"}


def missing_concept_message(question: str) -> str | None:
    """A sentence saying the dataset has no column for a concept the question is about, or None. Deterministic and
    conservative: the question must name the concept AND nothing in the dictionary (any column's name, description or
    listed values) may mention it."""
    if not _preflight_enabled() or not question:
        return None
    try:
        dictionary = read_data_dictionary()
        frame = read_data()
    except Exception:
        return None
    text = " ".join(
        str(value) for column in ("variable", "description", "units_or_values")
        if column in dictionary.columns for value in dictionary[column].fillna("")
    ).lower() + " " + " ".join(map(str, frame.columns)).lower()
    absent = [label for label, asked, described in _CONCEPTS
              if re.search(asked, question, re.IGNORECASE) and not re.search(described, text, re.IGNORECASE)]
    if not absent:
        return None
    names = ", ".join(absent)
    return (f"This dataset has no column for {names}: neither the column names nor the data dictionary mention it. "
            "If it is recorded under other words, tell me which column holds it and I will use that.")


def _contract_block(question: str) -> str:
    text = answer_contract(question)
    return f"\n\n{text}" if text else ""


def _format_conversation_history(history: list[dict[str, str]] | None) -> str:
    return format_conversation(history)


def build_generator_user_message(
    *,
    question: str,
    task_type: str = "both",
    retry_body: str | None = None,
    conversation_history: list[dict[str, str]] | None = None,
    scope_note: str | None = None,
) -> str:
    """The user turn for the writer: the prefetched context, any conversation history and patient scope, and the question
    (or a retry message in its place).
    """
    context = build_prefetched_context(question)
    if scope_note:
        context = f"{context}\n<scope>{scope_note}</scope>"
    prior = _format_conversation_history(conversation_history)
    # Constant text first so it is part of the cached start; the question and anything tied to it come last. The
    # grain, counting and chart rules live in the system prompt and are not repeated here.
    header = (
        f"Task type: {task_type}. Return one SELECT that answers the question. If the latest user message "
        "refines a prior analysis, keep its intent and change only what was asked."
    )
    rules = special_rules(question) + _contract_block(question)
    if retry_body:
        return f"{header}\n\n{context}{prior}{rules}\n\n{retry_body}"
    return f"{header}\n\n{context}{prior}{rules}\n\nLatest user message:\n{question}"

"""Questions that are not about the data: explain that SQL, what a column or score means, how an answer was checked.

Everything else in the app runs SQL and cross-checks it. A question like "explain what that query does" has no SQL
answer, so forcing it through the pipeline only produces a refusal. Those questions get a plain language-model answer,
written from the data dictionary and the conversation so far (which already carries earlier answers and their SQL), and
are labelled as not checked against the data.

Privacy is unchanged: the model sees the question, the dictionary and the earlier conversation, never data rows.
"""
from __future__ import annotations

import re
from typing import Callable, Literal

from sql_agent.state import Answer, CrossCheck, FinalResult, Presentation, QueryMetadata

Route = Literal["data", "general", "ask"]
ModelCall = Callable[[str, str], str]

# Words that mean "compute something from the data".
_DATA_WORDS = re.compile(
    r"\b(average|mean|median|count|how many|number of|percent\w*|proportion|share|rate|total|sum|maximum|minimum|highest|"
    r"lowest|oldest|youngest|longest|shortest|most|least|compare|correlat\w*|distributions?|histograms?|bins?|binned|trend|top|rank\w*|per|by|each|"
    r"list|plot|find|which|who|how long|how old|at least|more than|fewer than|between)\b|\d",
    re.IGNORECASE)
# "what does X mean": "mean" asks for a meaning here, not an average
_MEANING = re.compile(r"\bwhat\b[^?.!]*\bmeans?\b|\bmeans?\s+what\b|\bmeaning of\b|\bstands? for\b", re.IGNORECASE)
# "explain / describe / what does ... mean / why ..." about something already shown or a concept.
_EXPLAIN = re.compile(
    r"^\s*(please\s+|can you\s+|could you\s+)?(explain|describe|define|clarify|summari[sz]e|walk me through|help me understand|"
    r"tell me (about|more)|what (does|do|is|are|was|were|did)\b|what'?s\b|why\b|how (does|do|is|was|did|come)\b|is (this|that|it)\b)",
    re.IGNORECASE)
# Talk about the analysis itself.
_ABOUT_THE_ANALYSIS = re.compile(
    r"\b(sql|query|queries|cte|join|group by|where clause|chart|graph|visuali[sz]ation|cross-?check|verified|verification|"
    r"methodology|that answer|this answer|the answer above|previous (answer|result|query)|that (query|result|chart))\b",
    re.IGNORECASE)


# A question about what the dataset contains (its columns, fields, variables or dictionary), not about the values in it.
_ABOUT_THE_DATASET = re.compile(
    r"\b(?:what|which)\s+(?:\w+\s+){0,2}(?:columns?|fields?|variables?)\b"
    r"|\b(?:columns?|fields?|variables?)\b[^?.!]*\b(?:available|exist|exists|related to|relevant|contain\w*|listed|in (?:the|this) (?:dataset|data|table|dictionary))\b"
    r"|\bdata dictionary\b|\bis there (?:a|an|any) (?:column|field|variable)\b|\bdo(?:es)? (?:we|the data|the dataset|the table) (?:have|include|contain)\b",
    re.IGNORECASE)
# Words that ask for a computed number even in a question that mentions columns.
_COMPUTES = re.compile(
    r"\b(average|mean|median|how many|number of|percent\w*|proportion|rate|total|sum|maximum|minimum|highest|lowest|"
    r"most|least|missing|null|distribution|correlat\w*)\b", re.IGNORECASE)


def route_question(question: str, has_history: bool = False) -> Route:
    """"data" (run the pipeline), "general" (answer without SQL) or "ask" (unclear: let the model classify).

    Decided from the wording, with no model: the cost of a wrong guess is a refusal on the data route or an unchecked
    answer on the general route, so only clear cases skip the classifier."""
    text = question or ""
    if _ABOUT_THE_DATASET.search(text) and not _COMPUTES.search(text):
        return "general"  # "which columns relate to HIV?" is answered from the dictionary, not by a query
    data_words = bool(_DATA_WORDS.search(_MEANING.sub(" ", text)))
    about_analysis = bool(_ABOUT_THE_ANALYSIS.search(text))
    explain = bool(_EXPLAIN.search(text))
    if about_analysis and (explain or has_history) and not data_words:
        return "general"
    if explain and not data_words:
        return "ask"  # "what is SOFA?" and "what's the oldest patient?" both look like this
    if about_analysis and data_words and explain:
        return "ask"
    return "data" if data_words else "ask"


CLASSIFY_SYSTEM = (
    "Decide whether a question needs a number or table computed from the patient data (DATA), or can be answered from "
    "general knowledge, the data dictionary or the earlier conversation without computing anything (GENERAL). Examples of "
    "GENERAL: explaining what a SQL query or chart does, what a column or score means, how an answer was checked. "
    "Examples of DATA: averages, counts, percentages, comparisons, lists of patients. A question can need both: a part "
    "computed from the data and a part that needs no data, typically \"if this is true, then explain or do that\". "
    "Reply with one word: DATA, GENERAL or BOTH."
)


def classify_with_model(question: str, call: ModelCall) -> Literal["data", "general", "both"]:
    """One-word classification. Any failure or unclear reply means DATA, the safe default."""
    try:
        reply = (call(CLASSIFY_SYSTEM, question) or "").strip().upper()
    except Exception:
        return "data"
    if reply.startswith("BOTH"):
        return "both"
    return "general" if reply.startswith("GENERAL") else "data"


# For a question with a data part and a part that needs no data ("if X is true, then explain Y"): the data part is
# computed and checked by the normal pipeline; this writes the other part, without ever saying whether X is true.
GENERAL_PART_SYSTEM = (
    "The question has a part that needs the patient data, which is computed and checked separately, and a part that "
    "needs no data. Answer ONLY the part that needs no data, from general knowledge, the data dictionary and the "
    "conversation, in plain language and under 120 words. You cannot see the data: never say whether a condition in the "
    "question is true and never state a number; word it as \"If <the condition>, then ...\". If nothing in the question "
    "can be answered without the data, reply with exactly NONE."
)


def answer_general_part(question: str, conversation: str, dictionary: str, call: ModelCall) -> str:
    """The no-data part of a mixed question, or an empty string when there is none."""
    context = f"<data_dictionary>\n{dictionary}\n</data_dictionary>\n\n{conversation}" if dictionary or conversation else ""
    text = (call(GENERAL_PART_SYSTEM, f"{context}Question: {question}") or "").strip()
    return "" if not text or text.upper().startswith("NONE") else text


GENERAL_SYSTEM = (
    "You are a clinical-data assistant helping a clinician who is not a programmer. You CAN and SHOULD explain medical "
    "conditions, treatments, lab values, clinical scores (SOFA, Charlson, GCS...), statistics and study-design ideas from "
    "your general knowledge, in plain language. You can also explain a SQL query or an earlier answer step by step using the "
    "conversation below, and say what a dataset column means using the data dictionary below (each row of the table is one "
    "ICU day for one patient). You CANNOT see the patient data, so never state a number as if it came from the data; if the "
    "question needs one, tell the person to ask it as a data question (for example: \"What is the average age by sex?\"). "
    "When the topic matches a column or value in the dictionary, add one short sentence saying so. Be concise (under 200 "
    "words) and plain. When the person asks for a table, or the answer is a list of things with attributes (columns and what "
    "they mean, options compared), reply with a Markdown table: a header row of clear column names, a separator row, and one "
    "short row per item, with the text before or after the table kept to a sentence. Only when the question is about a medical condition or treatment, end with one line that this is "
    "general information, not advice for a patient; do not add it for SQL, column or score explanations."
)


def dictionary_text(dictionary, limit: int = 4000) -> str:
    """The data dictionary as short lines: name (level; units or labels): description. Documentation only, no rows."""
    lines: list[str] = []
    try:
        for record in dictionary.fillna("").to_dict(orient="records"):
            name = str(record.get("variable", "")).strip()
            if not name:
                continue
            detail = "; ".join(x for x in (str(record.get("level", "")).strip(), str(record.get("units_or_values", "")).strip()) if x)
            description = str(record.get("description", "")).strip()
            lines.append(f"{name} ({detail}): {description}" if detail else f"{name}: {description}")
    except Exception:
        return ""
    return "\n".join(lines)[:limit]


def answer_general(question: str, conversation: str, dictionary: str, call: ModelCall) -> str:
    context = f"<data_dictionary>\n{dictionary}\n</data_dictionary>\n\n{conversation}" if dictionary or conversation else ""
    return (call(GENERAL_SYSTEM, f"{context}Question: {question}") or "").strip()


NOT_CHECKED_REASON = ("Answered by the language model without running any SQL, so it was not checked against the data.")


def general_result(question: str, text: str) -> FinalResult:
    """Wrap a plain-text reply (a question that is not about the data) as a FinalResult marked not checked."""
    return FinalResult(
        status="success", question=question, task_type="both",
        answer=Answer(type="text", title="Answer", summary=text, display_value=text[:200]),
        data=None, presentation=Presentation(type="text"), presentations=[],
        metadata=QueryMetadata(
            sql=None, verified=False,
            cross_check=CrossCheck(status="not_checked", category="general_answer", reason=NOT_CHECKED_REASON),
        ),
    )

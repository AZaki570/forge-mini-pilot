"""Text and formatting both SQL agents share, so they are told the same thing.

The SQL agent (sql_agent) and the independent SQL checker (llm_checker) keep separate prompts and separate
dataset context on purpose. Anything that defines what a row means, or what the user already said, lives here once.
"""
from __future__ import annotations

import re

# The SQL agent and the independent checker are deliberately given DIFFERENT wording (and different worked
# examples) for the same facts, so a misreading in one prompt is unlikely to be repeated in the other.
ROW_GRAIN = (
    "CRITICAL DATA SHAPE: every row in the table is ONE DAY in the ICU for ONE patient. A row is a day, NOT a person. "
    "The same patient_id repeats on many rows, one per ICU day. Because of this, any metric about PEOPLE must be "
    "computed over DISTINCT patients: reduce the rows to one per patient with SELECT DISTINCT patient_id, ... first, "
    "then aggregate. Use raw rows only when the question is about ICU days."
)

CHECKER_ROW_GRAIN = (
    "Fact about the data you are querying: a row is a patient-day (a single day of one patient's ICU stay), never a "
    "person. Many rows share one patient_id. Whenever the question is about patients, work from a patient-level "
    "relation built with DISTINCT (SELECT DISTINCT patient_id, <attributes>) and aggregate that; only questions "
    "about days or daily measurements may aggregate the raw rows."
)

COUNTING_RULES = """
These rules apply when the dataset context's row_grain says a row is one patient on one ICU day
(the ICU patient-day layout). For any other dataset follow row_grain and the dictionary, and treat
each row as one record when there is no patient identifier column.
STRICT RULE: this ICU dataset contains one row per patient-day. Each row is one day
in the ICU for one patient, and a row is never a person. If patient_id P0000 appears
on 5 rows, that is 5 ICU days for the same one patient, not 5 different people.
Count people only with COUNT(DISTINCT patient_id); never use COUNT(*) to count
patients. Count ICU days only by counting rows. Patient and visit attributes repeat
on every daily row, so any average, median or percentage of such an attribute must
first be reduced to one row per patient before aggregating, never computed over raw
daily rows. Use the documented column meanings and category labels.
- Patient counts: COUNT(DISTINCT patient_id) after the requested filters.
- Patient averages, medians and percentages: first form one record per patient,
  then aggregate. A SELECT DISTINCT patient_id, <needed patient attributes>
  subquery is appropriate for repeated patient-level attributes. AVG(DISTINCT age)
  is incorrect because different patients can have the same age.
- For percentages within a subgroup, numerator and denominator must both use
  that subgroup at the requested grain. For category-specific rates, compute a
  separate denominator within each category.
- Patient-day counts and daily measurement averages use the relevant daily rows.
- Never use COUNT(column) or SUM of a flag over raw rows to count patients.
- "Ever" or "at any point" means a qualifying observation on any recorded day.
  Filtering qualifying rows and counting distinct patient_id handles this.
  Add calendar boundaries only when the user requests a specific date window.
- "On day 1" means icu_day = 1. A clinical condition on a day is expressed by
  its column filter, such as mechanical_ventilation = 1.
- If the question does not make clear whether it is about people or ICU days, state the choice made in the
  assumptions (or ask for clarification) and do not default to counting rows.
- Preserve missing values. Aggregates skip NULL measurements; do not fill with 0.
- Do not invent columns, category labels, time boundaries or clinical definitions.
"""


CHECKER_COUNTING_RULES = """
How to count correctly in this ICU patient-day table (when the context's row_grain says so; otherwise follow
row_grain and the dictionary, treating a row as one record if there is no patient identifier).
1. Decide what the question counts: patients (people) or patient-days (rows).
2. People -> build a patient-level relation first:
   WITH p AS (SELECT DISTINCT patient_id, <the patient attributes needed> FROM patients) SELECT ... FROM p
   and compute the average, median, percentage or count on p. Counting people uses COUNT(DISTINCT patient_id).
3. Days -> aggregate the raw rows (COUNT(*) is the number of patient-days).
4. Never average, take a median of, or compute a percentage of a patient attribute (age, sex, BMI, outcome...)
   over raw rows: a patient with more ICU days would be counted more often. AVG(DISTINCT x) does not fix this.
5. A subgroup percentage needs numerator and denominator from the same subgroup and the same grain; a
   category-specific rate needs a denominator inside each category.
6. "Ever"/"at any point" = any recorded day qualifies: filter the daily rows, then count DISTINCT patient_id.
   "On day 1" = icu_day = 1. Add date windows only if the user asks.
7. Keep NULLs (aggregates skip them; no filling with 0). Use only columns and category labels from the dictionary.
8. If it is unclear whether the user means people or days, say which you chose in assumptions.
9. Return exactly the shape asked for and add no grouping the user did not request. "Is A related to B?" or
   "correlation between A and B" for two numeric columns is a single overall number: CORR(A, B) over the
   patient-level relation, with no GROUP BY. Group only for "by X", "per X" or "for each X".
10. DuckDB cannot nest aggregates (AVG inside SUM raises a BinderException). For correlation or spread use CORR(x, y),
   COVAR_SAMP, STDDEV_SAMP or MEDIAN directly on the patient-level relation, and group every non-aggregated column.
"""


# --- Output layout by question type -------------------------------------------------------------------------------
# Both agents are told, in plain code from the question's wording, what shape the result must have. Without this they
# add counts, extra groupings or extra columns on their own and the two results can no longer be compared.
_TREND = re.compile(r"\b(over time|trend|by (icu )?day|per (icu )?day|by week|by month|each day|day by day)\b", re.I)
_RANKED = re.compile(r"\b(top \d+|top|highest|lowest|most|least|rank(ed|ing)?|largest|smallest)\b", re.I)
_GROUPED = re.compile(r"\b(by|per|for each|across|within each|broken down by|split by|grouped by|stratified by|"
                      r"compared? (between|across)|differ(s|ence)? (between|by|across))\b", re.I)
_SINGLE = re.compile(r"^\s*(how many|how much|what (is|was|are) the (average|mean|median|total|overall|percentage|"
                     r"proportion|rate|correlation|number|count|maximum|minimum|max|min|sum|standard)|what percent|"
                     r"what proportion|is .{1,60}\b(related|associated|correlated)|are .{1,60}\b(related|associated|"
                     r"correlated)|(average|mean|median|total|count|percentage|correlation|max|min)\b)", re.I)


def answer_shape(question: str) -> str | None:
    """"trend", "ranked", "grouped", "single", or None when the question is free-form (list, show, describe...)."""
    q = question or ""
    if _TREND.search(q):
        return "trend"
    if _RANKED.search(q):
        return "ranked"
    if _GROUPED.search(q):
        return "grouped"
    if _SINGLE.search(q):
        return "single"
    return None


SQL_AGENT_FORMATS = {
    "single": "OUTPUT FORMAT: exactly ONE row and ONE column holding the number (no GROUP BY, no label column, no "
              "extra count column).",
    "grouped": "OUTPUT FORMAT: one row per group. Columns: the grouping column(s) the question names, then exactly ONE "
               "result column. Do NOT add a count, total, n or any other extra column, and do not group by anything "
               "the question did not name.",
    "ranked": "OUTPUT FORMAT: the category column then exactly ONE metric column, ORDER BY the metric (DESC for "
              "highest/most/top, ASC for lowest/least) and LIMIT to the number asked for (1 for 'the highest'). No "
              "extra columns.",
    "trend": "OUTPUT FORMAT: the time column (for example icu_day) first, then exactly ONE metric column, ordered by the "
             "time column ascending. No extra columns.",
}

CHECKER_FORMATS = {
    "single": "answer_format: return a one-row, one-column result containing only the requested number. Do not group "
              "and do not return supporting columns.",
    "grouped": "answer_format: return one row per requested group with the group column(s) followed by a single "
               "metric column. Supporting columns such as counts are not allowed; do not invent extra groupings.",
    "ranked": "answer_format: return the category and a single metric, sorted by that metric (descending for "
              "highest/most, ascending for lowest/least) and limited to the count requested. Nothing else.",
    "trend": "answer_format: return the time column then a single metric, sorted ascending by time. Nothing else.",
}

TURN_CHARS = 600


def _clip(text: str) -> str:
    """Long replies (usually the earlier SQL) are cut; the start says what was asked and answered."""
    return text if len(text) <= TURN_CHARS else text[:TURN_CHARS].rstrip() + " …"


def format_conversation(history: list[dict[str, str]] | None, limit: int = 16) -> str:
    """Earlier user questions and assistant replies, as one block. Empty when there are none."""
    if not history:
        return ""
    lines: list[str] = []
    for turn in history[-limit:]:
        role = str(turn.get("role", "")).strip().lower()
        content = str(turn.get("content", "")).strip()
        if not content:
            continue
        label = "User" if role == "user" else "Assistant"
        lines.append(f"{label}:\n{_clip(content)}")
    if not lines:
        return ""
    return "<prior_conversation>\n" + "\n\n---\n\n".join(lines) + "\n</prior_conversation>\n\n"

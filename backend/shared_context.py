"""Text and formatting both SQL agents share, so they are told the same thing.

The SQL agent (sql_agent) and the independent SQL checker (llm_checker) keep separate prompts and separate
dataset context on purpose. Anything that defines what a row means, or what the user already said, lives here once.
"""
from __future__ import annotations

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

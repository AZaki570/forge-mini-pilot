"""Builds the dataset brief both agents read. Describes the data; never includes patient rows."""
import pandas as pd

from forge.notes import dataset_notes
from forge.prep import ColumnInfo

try:  # the backend is on the path in the app and in the tests
    from core.dataset_roles import identifier_columns, roles_for
except ImportError:  # pragma: no cover
    from backend.core.dataset_roles import identifier_columns, roles_for

# The rules that name no column (shared by every dataset).
_TAIL_RULES = """- Per-group count (n_column) in a table of means, medians or percents: the number of units (patients, ICU stays or days, matching the answer's unit) in that group that have a recorded value for the measure.
- Age or value bands are labelled low-high, for example 18-29 and 30-49, and 65+ for an open-ended top band.
- "Which group has the most / least ...": answer with the group's label as a single value (unit "text").
- Whenever anything about the dataset is unclear (a column, its values, units, codes, what a row is), look it up in the data dictionary first and use what it says before you guess or ask.
- MANDATORY: never make up a column name. Use only the dataset's own columns, spelled exactly as listed, matched to the question through the dictionary; if none holds what the question needs, say so instead of inventing one.
- STRICT SCOPE: answer exactly what the question asks, nothing more: only the requested measures, groupings, groups and categories; no extra columns, groups, filters or overall rows, and nothing the question asked for left out. When the question is silent on a detail, take the plainest reading and state it.
- THE GRAIN: each row is one ICU day of one patient, never a new patient; a patient has one row per ICU day. Take one row per patient (or stay) when counting or averaging people or stays; do not de-duplicate when counting days or averaging a daily measurement.
- Choosing the dataset fields is your job, never the user's: work out which column holds a concept from the data dictionary and the schema, and never mark the question ambiguous just because you are unsure which column to use. Mark it ambiguous only when the user's own meaning (a threshold, a window, which population) is open.
- Decide yourself, and state it in the answer's assumptions, for simple details that do not change what the answer means: which supporting columns to include (demographic or other descriptive columns), mean or median for an average (mean unless the wording says median), rounding, sort order, column names. For anything that directly drives the result (the outcome, exposure, measure, population filter, denominator or grouping), first read the dictionary's description, level, type and units and use its definition. Only if the dictionary and the wording still leave it open, set question_is_ambiguous true and list the meanings.
- For a 0/1 column, the data dictionary says which value means what; if it does not, 0 is false (no, absent) and 1 is true (yes, present).
- For a 0/1 column, the data dictionary says which value means what; if it does not, 0 is false (no, absent) and 1 is true (yes, present).
"""

# Used when the data has no patient identifier column: the ICU rules above refer to columns it does not have.
GENERIC_COUNTING_RULES = """COUNTING RULES
- This dataset has no patient identifier column. Treat each row as one record and count rows, unless the data dictionary says another column identifies a person or event; then count distinct values of that column.
- Blank values mean no value was recorded. Never fill them with 0. Pandas mean/median skip them; state how many were excluded if it matters.
- Per-group count (n_column) in a table of means, medians or percents: the number of rows in that group that have a recorded value for the measure.
- Age or value bands are labelled low-high, for example 18-29 and 30-49, and 65+ for an open-ended top band.
- "Which group has the most / least ...": answer with the group's label as a single value (unit "text").
- Whenever anything about the dataset is unclear (a column, its values, units, codes, what a row is), look it up in the data dictionary first and use what it says before you guess or ask.
- Decide yourself, and state it in the answer's assumptions, for simple details that do not change what the answer means: which supporting columns to include (demographic or other descriptive columns), mean or median for an average (mean unless the wording says median), rounding, sort order, column names. For anything that directly drives the result (the outcome, exposure, measure, population filter, denominator or grouping), first read the dictionary's description, level, type and units and use its definition. Only if the dictionary and the wording still leave it open, set question_is_ambiguous true and list the meanings.
- For a 0/1 column, the data dictionary says which value means what; if it does not, 0 is false (no, absent) and 1 is true (yes, present).
- For a 0/1 column, the data dictionary says which value means what; if it does not, 0 is false (no, absent) and 1 is true (yes, present).
"""

def counting_rules(entity: str, stay: str | None, day: str | None) -> str:
    """The counting rules for a dataset whose patient identifier, ICU stay identifier and day index are `entity`, `stay`, `day`
    (named by the dictionary; a role the dictionary does not name drops the rule that needs it)."""
    lines = [
        "COUNTING RULES",
        f'- "How many patients" means count each patient once (nunique of {entity}, or group by {entity} first).',
        "- Only count rows when the question is explicitly about days or patient-days.",
    ]
    if stay:
        lines.append(f"- Patient-level averages and percentages: deduplicate by {entity} first. Visit-level ones (outcomes, length of stay): "
                     f"deduplicate by {stay}. Never average repeated rows.")
    else:
        lines.append(f"- Patient-level averages and percentages: deduplicate by {entity} first. Never average repeated rows.")
    lines.append('- "At any point" / "ever" means any day of the stay.' + (f' "On day N" means {day} == N.' if day else ""))
    lines.append("- Blank values mean the test was not drawn. Never fill them with 0. Pandas mean/median skip them; state how many were excluded if it matters.")
    if stay:
        lines.append(f'- "How many ICU stays" means count distinct {stay}. A patient readmitted to the ICU has several stays.')
    lines += _TAIL_RULES.splitlines()
    return "\n".join(lines) + "\n"


# A template for documentation and tests: the same rules with placeholders in place of the dataset's own columns.
COUNTING_RULES = counting_rules("<patient id column>", "<stay id column>", "<day column>")


def _has_patients(entity: str | None) -> bool:
    return entity is not None


def build_brief(df: pd.DataFrame, columns: dict[str, ColumnInfo]) -> str:
    roles = roles_for(df, columns)  # what the dictionary says identifies a patient, a stay and the day
    entity, stay, day = roles["entity"], roles["stay"], roles["day"]
    column_lines = []
    for name, info in columns.items():
        if name not in df.columns:
            continue
        missing_pct = round(100 * df[name].isna().mean(), 1)
        detail = f"{info.units_or_values}" if info.units_or_values != "nan" else ""
        column_lines.append(
            f"- {name} [{info.level}, {info.dtype}] {detail}. {info.description} (missing: {missing_pct}%)"
        )
    if _has_patients(entity):
        size = (
            f"DATASET SIZE: {len(df)} rows, {df[entity].nunique()} patients "
            f"(so a patient count can never exceed {df[entity].nunique()} "
            f"and a day count can never exceed {len(df)})."
        )
        base_rules = counting_rules(entity, stay, day)
    else:
        size = f"DATASET SIZE: {len(df)} rows (no patient identifier column was found)."
        base_rules = GENERIC_COUNTING_RULES
    rules = base_rules.replace("COUNTING RULES\n", f"COUNTING RULES\n{_grain_rule(df, columns, entity)}\n", 1)
    ids = identifier_columns(df, columns)
    groups = level_groups({name: info for name, info in columns.items() if name in df.columns}, ids)
    if not _has_patients(entity):
        levels = ""
    else:
        levels = ("PATIENT-LEVEL COLUMNS (same on every row of a patient; deduplicate by " + entity + " before averaging): "
                  + ", ".join(groups["patient"]))
        if stay:
            levels += ("\nVISIT-LEVEL COLUMNS (same on every row of an ICU stay; deduplicate by " + stay + " before averaging): "
                       + ", ".join(groups["visit"]))
        levels += "\nDAY-LEVEL COLUMNS (one value per ICU day): " + ", ".join(groups["day"])
    notes = dataset_notes()
    notes_block = f"\n\nDATASET NOTES (background written by the study team)\n{notes}" if notes else ""
    return f"{size}\n\n{rules}\n{levels}\n\nCOLUMNS\n" + "\n".join(column_lines) + notes_block


def level_groups(columns: dict[str, ColumnInfo], ids: set[str] | None = None) -> dict[str, list[str]]:
    """Columns by the level the dictionary states, identifier columns left out: "patient" (one value per patient),
    "visit" (one value per ICU stay; a readmitted patient has several) and "day". A level the dictionary does not state
    puts the column in no group."""
    groups = {"patient": [], "visit": [], "day": []}
    ids = ids if ids is not None else set()
    for name, info in columns.items():
        level = info.level.lower()
        if level in groups and name not in ids:
            groups[level].append(name)
    return {level: sorted(names) for level, names in groups.items()}


def _grain_rule(df: pd.DataFrame, columns: dict[str, ColumnInfo], entity: str | None) -> str:
    """What one row is: the dataset's rows against the patients the dictionary identifies, and whether the dictionary states a
    Day level."""
    rows = len(df)
    if not _has_patients(entity):
        return f"- This table has {rows} rows. With no patient identifier column, each row is one record."
    patients = df[entity].nunique()
    if rows == patients:
        return f"- This table has {rows} rows for {patients} patients. Each row is ONE patient."
    day_level = any(info.level.lower() == "day" for info in columns.values())
    unit = "ONE patient on ONE ICU day" if day_level else "ONE observation of a patient"
    return (f"- This table has {rows} rows for {patients} patients (about {rows / patients:.1f} rows per patient). "
            f"Each row is {unit}, not one patient. Never count rows as patients. "
            "Columns with level Patient or Visit repeat on every row of that patient.")


def dataset_facts(df: pd.DataFrame, columns: dict[str, ColumnInfo]) -> dict:
    """Numbers the referee uses for sanity checks."""
    roles = roles_for(df, columns)
    entity, stay = roles["entity"], roles["stay"]
    return {
        "n_rows": len(df),
        # Without those identifiers, a patient or stay count can be no larger than the number of rows.
        "n_patients": int(df[entity].nunique()) if _has_patients(entity) else len(df),
        "n_stays": int(df[stay].nunique()) if stay else len(df),
        "ranges": {name: info.valid_range for name, info in columns.items() if info.valid_range},
        "all_columns": list(df.columns),
        "id_columns": identifier_columns(df, columns),
        "blank_columns": {name for name in df.columns if df[name].isna().all()},
    }

"""Builds the dataset brief both agents read. Describes the data; never includes patient rows."""
import pandas as pd

from forge.notes import dataset_notes
from forge.prep import ColumnInfo, ID_COLUMNS

COUNTING_RULES = """COUNTING RULES
- "How many patients" means count each patient once (nunique of patient_id, or group by patient_id first).
- Only count rows when the question is explicitly about days or patient-days.
- Patient-level averages and percentages: deduplicate by patient_id first. Visit-level ones (outcomes, length of stay): deduplicate by icu_visit_id. Never average repeated rows.
- "At any point" / "ever" means any day of the stay. "On day N" means icu_day == N.
- Blank values mean the test was not drawn. Never fill them with 0. Pandas mean/median skip them; state how many were excluded if it matters.
- "How many ICU stays" means count distinct icu_visit_id. A patient readmitted to the ICU has several stays.
- Per-group count (n_column) in a table of means, medians or percents: the number of units (patients, ICU stays or days, matching the answer's unit) in that group that have a recorded value for the measure.
- Age or value bands are labelled low-high, for example 18-29 and 30-49, and 65+ for an open-ended top band.
- "Which group has the most / least ...": answer with the group's label as a single value (unit "text").
- If the question can mean two different things, set question_is_ambiguous true and list the meanings instead of guessing.
"""


# Used when the data has no patient identifier column: the ICU rules above refer to columns it does not have.
GENERIC_COUNTING_RULES = """COUNTING RULES
- This dataset has no patient identifier column. Treat each row as one record and count rows, unless the data dictionary says another column identifies a person or event; then count distinct values of that column.
- Blank values mean no value was recorded. Never fill them with 0. Pandas mean/median skip them; state how many were excluded if it matters.
- Per-group count (n_column) in a table of means, medians or percents: the number of rows in that group that have a recorded value for the measure.
- Age or value bands are labelled low-high, for example 18-29 and 30-49, and 65+ for an open-ended top band.
- "Which group has the most / least ...": answer with the group's label as a single value (unit "text").
- If the question can mean two different things, set question_is_ambiguous true and list the meanings instead of guessing.
"""

PATIENT_ID = "patient_id"


def _has_patients(df: pd.DataFrame) -> bool:
    return PATIENT_ID in df.columns


def build_brief(df: pd.DataFrame, columns: dict[str, ColumnInfo]) -> str:
    column_lines = []
    for name, info in columns.items():
        if name not in df.columns:
            continue
        missing_pct = round(100 * df[name].isna().mean(), 1)
        detail = f"{info.units_or_values}" if info.units_or_values != "nan" else ""
        column_lines.append(
            f"- {name} [{info.level}, {info.dtype}] {detail}. {info.description} (missing: {missing_pct}%)"
        )
    if _has_patients(df):
        size = (
            f"DATASET SIZE: {len(df)} rows, {df[PATIENT_ID].nunique()} patients "
            f"(so a patient count can never exceed {df[PATIENT_ID].nunique()} "
            f"and a day count can never exceed {len(df)})."
        )
        base_rules = COUNTING_RULES
    else:
        size = f"DATASET SIZE: {len(df)} rows (no patient identifier column was found)."
        base_rules = GENERIC_COUNTING_RULES
    rules = base_rules.replace("COUNTING RULES\n", f"COUNTING RULES\n{_grain_rule(df, columns)}\n", 1)
    groups = level_groups({name: info for name, info in columns.items() if name in df.columns})
    levels = "" if not _has_patients(df) else (
        "PATIENT-LEVEL COLUMNS (same on every row of a patient; deduplicate by patient_id before averaging): "
        + ", ".join(groups["patient"])
        + "\nVISIT-LEVEL COLUMNS (same on every row of an ICU stay; deduplicate by icu_visit_id before averaging): "
        + ", ".join(groups["visit"])
        + "\nDAY-LEVEL COLUMNS (one value per ICU day): " + ", ".join(groups["day"])
    )
    notes = dataset_notes()
    notes_block = f"\n\nDATASET NOTES (background written by the study team)\n{notes}" if notes else ""
    return f"{size}\n\n{rules}\n{levels}\n\nCOLUMNS\n" + "\n".join(column_lines) + notes_block


def level_groups(columns: dict[str, ColumnInfo]) -> dict[str, list[str]]:
    """Columns by dictionary level, ID columns left out: "patient" (one value per patient),
    "visit" (one value per ICU stay; a readmitted patient has several) and "day"."""
    groups = {"patient": [], "visit": [], "day": []}
    for name, info in columns.items():
        level = info.level.lower()
        if level in groups and name not in ID_COLUMNS:
            groups[level].append(name)
    return {level: sorted(names) for level, names in groups.items()}


def _grain_rule(df: pd.DataFrame, columns: dict[str, ColumnInfo]) -> str:
    """What one row is, computed from the data rather than assumed."""
    rows = len(df)
    if not _has_patients(df):
        return f"- This table has {rows} rows. With no patient identifier column, each row is one record."
    patients = df[PATIENT_ID].nunique()
    if rows == patients:
        return f"- This table has {rows} rows for {patients} patients. Each row is ONE patient."
    day_level = any(info.level.lower() == "day" for info in columns.values())
    unit = "ONE patient on ONE ICU day" if day_level else "ONE observation of a patient"
    return (f"- This table has {rows} rows for {patients} patients (about {rows / patients:.1f} rows per patient). "
            f"Each row is {unit}, not one patient. Never count rows as patients. "
            "Columns with level Patient or Visit repeat on every row of that patient.")


def dataset_facts(df: pd.DataFrame, columns: dict[str, ColumnInfo]) -> dict:
    """Numbers the referee uses for sanity checks."""
    return {
        "n_rows": len(df),
        # Without those identifiers, a patient or stay count can be no larger than the number of rows.
        "n_patients": int(df[PATIENT_ID].nunique()) if _has_patients(df) else len(df),
        "n_stays": int(df["icu_visit_id"].nunique()) if "icu_visit_id" in df.columns else len(df),
        "ranges": {name: info.valid_range for name, info in columns.items() if info.valid_range},
        "all_columns": list(df.columns),
        "id_columns": ID_COLUMNS,
        "blank_columns": {name for name in df.columns if df[name].isna().all()},
    }

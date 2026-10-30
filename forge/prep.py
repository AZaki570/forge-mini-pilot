"""Data prep: read the data dictionary, flag odd values in the data, apply the fixes a clinician confirms.

Everything here is plain code. No LLM reads or changes patient data.
"""
import re
from dataclasses import dataclass, field

import pandas as pd

SENTINELS = (999, -999, 9999, -9999, 99999)
RANGE_PATTERN = re.compile(r"(-?\d+(?:\.\d+)?)\s*-\s*(-?\d+(?:\.\d+)?)")
NUMERIC_TYPES = {"integer", "numeric"}
ID_COLUMNS = {"patient_id", "icu_visit_id"}


@dataclass
class ColumnInfo:
    name: str
    level: str
    dtype: str
    units_or_values: str
    description: str
    valid_range: tuple[float, float] | None = None
    allowed_values: list[str] | None = None


@dataclass
class Issue:
    id: str
    column: str
    question: str
    action: str  # "set_missing" or "rename"
    detail: dict = field(default_factory=dict)


def parse_dictionary(dictionary: pd.DataFrame) -> dict[str, ColumnInfo]:
    columns = {}
    for _, row in dictionary.iterrows():
        info = ColumnInfo(
            name=row["variable"],
            level=row["level"],
            dtype=row["type"],
            units_or_values=str(row["units_or_values"]),
            description=str(row["description"]),
        )
        if info.dtype in NUMERIC_TYPES:
            range_match = RANGE_PATTERN.search(info.units_or_values)
            if range_match:
                info.valid_range = (float(range_match.group(1)), float(range_match.group(2)))
        elif info.dtype == "categorical":
            info.allowed_values = [value.strip() for value in info.units_or_values.split(";")]
        columns[info.name] = info
    return columns


def find_issues(df: pd.DataFrame, columns: dict[str, ColumnInfo]) -> list[Issue]:
    """Flag values a clinician should confirm. Never changes the data."""
    issues = []
    for name, info in columns.items():
        if name not in df.columns:
            continue
        values = df[name]
        if info.dtype in NUMERIC_TYPES:
            sentinel_count = int(values.isin(SENTINELS).sum())
            if sentinel_count:
                issues.append(Issue(
                    id=f"{name}:sentinel",
                    column=name,
                    question=f'We found {sentinel_count} values like 999 in "{name}". '
                             f"This usually means unknown. Treat as missing?",
                    action="set_missing",
                    detail={"values": list(SENTINELS)},
                ))
            if info.valid_range:
                low, high = info.valid_range
                outside = values.notna() & ~values.isin(SENTINELS) & ((values < low) | (values > high))
                if outside.any():
                    issues.append(Issue(
                        id=f"{name}:range",
                        column=name,
                        question=f'We found {int(outside.sum())} values in "{name}" outside '
                                 f"the expected range {low:g}-{high:g}. Treat as missing?",
                        action="set_missing",
                        detail={"outside": (low, high)},
                    ))
        elif info.allowed_values:
            allowed_by_key = {value.lower(): value for value in info.allowed_values}
            present = values.dropna().astype(str).unique()
            for value in present:
                if value in info.allowed_values:
                    continue
                target = allowed_by_key.get(value.strip().lower())
                if target:
                    issues.append(Issue(
                        id=f"{name}:rename:{value}",
                        column=name,
                        question=f'"{value}" and "{target}" look like the same thing in "{name}". Combine them?',
                        action="rename",
                        detail={"from": value, "to": target},
                    ))
                else:
                    issues.append(Issue(
                        id=f"{name}:unknown:{value}",
                        column=name,
                        question=f'"{value}" in "{name}" is not one of the expected values '
                                 f'({", ".join(info.allowed_values)}). Treat as missing?',
                        action="set_missing",
                        detail={"values": [value]},
                    ))
    return issues


def apply_fixes(df: pd.DataFrame, issues: list[Issue], accepted_ids: set[str]) -> tuple[pd.DataFrame, list[str]]:
    """Apply only the confirmed fixes. Returns the cleaned copy and a log of every change."""
    cleaned = df.copy()
    log = []
    for issue in issues:
        if issue.id not in accepted_ids:
            continue
        column = cleaned[issue.column]
        if issue.action == "rename":
            changed = column == issue.detail["from"]
            cleaned.loc[changed, issue.column] = issue.detail["to"]
        else:
            if "outside" in issue.detail:
                low, high = issue.detail["outside"]
                changed = column.notna() & ~column.isin(SENTINELS) & ((column < low) | (column > high))
            else:
                changed = column.isin(issue.detail["values"])
            cleaned.loc[changed, issue.column] = pd.NA if column.dtype == object else float("nan")
        log.append(f"{issue.id}: changed {int(changed.sum())} rows")
    return cleaned, log

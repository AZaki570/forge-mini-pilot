"""Data prep: read the data dictionary, flag odd values in the data, apply only the fixes a clinician confirms.

Everything here is plain code. No LLM reads or changes patient data. Shared by the forge pipeline and the
backend API (one copy, so both apply the same checks).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

try:  # the backend is on the path in the app and in the tests
    from core.dictionary_import import stated_level, stated_type
except ImportError:  # pragma: no cover
    from backend.core.dictionary_import import stated_level, stated_type

SENTINELS = (999, -999, 9999, -9999, 99999)
NUMERIC_TYPES = {"integer", "numeric"}
# The identifier columns of a dataset are what its dictionary describes as identifiers: use
# dataset_roles.identifier_columns(frame, dictionary) (nothing is hard-coded here).
# Outliers: only for numeric columns with no dictionary range, enough values, and no negatives. Lab and output
# values are skewed, so the fence is on a log scale and only on the high side: entry errors (an extra zero,
# wrong units) are too high, while very low values are often real in ICU patients.
OUTLIER_IQR_MULTIPLIER = 3
OUTLIER_MIN_VALUES = 20
RANGE_PATTERN = re.compile(r"(-?\d+(?:\.\d+)?)\s*-\s*(-?\d+(?:\.\d+)?)")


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
    action: str
    detail: dict = field(default_factory=dict)


def parse_dictionary(dictionary: pd.DataFrame) -> dict[str, ColumnInfo]:
    """The dictionary's columns in the canonical vocabulary. Levels and types are the dictionary's own words translated
    (`static` -> Patient, `binary flag` -> binary); a level or type it does not state stays as written / Unspecified."""
    columns: dict[str, ColumnInfo] = {}
    for _, row in dictionary.iterrows():
        description = str(row.get("description", "") if "description" in row else "")
        info = ColumnInfo(
            name=str(row["variable"]),
            level=stated_level(row.get("level", ""), description) or "Unspecified",
            dtype=stated_type(row.get("type", ""), description) or str(row.get("type", "")),
            units_or_values=str(row.get("units_or_values", "")),
            description=description,
        )
        if info.dtype in NUMERIC_TYPES:
            match = RANGE_PATTERN.search(info.units_or_values)
            if match:
                info.valid_range = (float(match.group(1)), float(match.group(2)))
        elif info.dtype == "categorical":
            info.allowed_values = [
                value.strip()
                for value in info.units_or_values.split(";")
                if value.strip()
            ]
        columns[info.name] = info
    return columns


def _outlier_issue(name: str, numeric: pd.Series) -> Issue | None:
    values = numeric.dropna()
    if len(values) < OUTLIER_MIN_VALUES or values.nunique() < 5 or (values < 0).any():  # statistics, not meaning
        return None
    logged = np.log1p(values)
    q1, q3 = logged.quantile(0.25), logged.quantile(0.75)
    if q3 == q1:
        return None
    far = values[logged > q3 + OUTLIER_IQR_MULTIPLIER * (q3 - q1)]
    if far.empty:
        return None
    return Issue(
        id=f"{name}:outlier",
        column=name,
        question=(
            f'We found {len(far)} values in "{name}" far from the rest (for example {far.max():g}). '
            "Please check them. Treat them as missing?"
        ),
        action="set_missing",
        detail={"values": sorted(set(far.tolist()))},
    )


def find_issues(df: pd.DataFrame, columns: dict[str, ColumnInfo]) -> list[Issue]:
    issues: list[Issue] = []
    for name, info in columns.items():
        if name not in df.columns:
            continue
        values = df[name]
        if info.dtype in NUMERIC_TYPES:
            numeric = pd.to_numeric(values, errors="coerce")
            sentinel_count = int(numeric.isin(SENTINELS).sum())
            if sentinel_count:
                issues.append(Issue(
                    id=f"{name}:sentinel",
                    column=name,
                    question=(
                        f'We found {sentinel_count} values like 999 in "{name}". '
                        "This usually means unknown. Treat as missing?"
                    ),
                    action="set_missing",
                    detail={"values": list(SENTINELS)},
                ))
            if info.valid_range:
                low, high = info.valid_range
                outside = numeric.notna() & ~numeric.isin(SENTINELS) & (
                    (numeric < low) | (numeric > high)
                )
                if outside.any():
                    issues.append(Issue(
                        id=f"{name}:range",
                        column=name,
                        question=(
                            f'We found {int(outside.sum())} values in "{name}" outside '
                            f"the expected range {low:g}-{high:g}. Treat as missing?"
                        ),
                        action="set_missing",
                        detail={"outside": (low, high)},
                    ))
            else:
                outlier = _outlier_issue(name, numeric[~numeric.isin(SENTINELS)])
                if outlier:
                    issues.append(outlier)
        elif info.allowed_values:
            by_key = {value.casefold(): value for value in info.allowed_values}
            for value in values.dropna().astype(str).unique():
                if value in info.allowed_values:
                    continue
                target = by_key.get(value.strip().casefold())
                if target:
                    issues.append(Issue(
                        id=f"{name}:rename:{value}",
                        column=name,
                        question=f'"{value}" and "{target}" look alike in "{name}". Combine them?',
                        action="rename",
                        detail={"from": value, "to": target},
                    ))
                else:
                    issues.append(Issue(
                        id=f"{name}:unknown:{value}",
                        column=name,
                        question=(
                            f'"{value}" in "{name}" is not one of the expected values '
                            f"({', '.join(info.allowed_values)}). Treat as missing?"
                        ),
                        action="set_missing",
                        detail={"values": [value]},
                    ))
    return issues


def apply_fixes(
    df: pd.DataFrame,
    issues: list[Issue],
    accepted_ids: set[str],
) -> tuple[pd.DataFrame, list[str]]:
    cleaned = df.copy()
    log: list[str] = []
    for issue in issues:
        if issue.id not in accepted_ids:
            continue
        column = cleaned[issue.column]
        if issue.action == "rename":
            changed = column.astype(str) == str(issue.detail["from"])
            cleaned.loc[changed, issue.column] = issue.detail["to"]
        elif "outside" in issue.detail:
            numeric = pd.to_numeric(column, errors="coerce")
            low, high = issue.detail["outside"]
            changed = numeric.notna() & ~numeric.isin(SENTINELS) & (
                (numeric < low) | (numeric > high)
            )
            cleaned.loc[changed, issue.column] = float("nan")
        else:
            raw_values = issue.detail.get("values", [])
            changed = column.isin(raw_values) | pd.to_numeric(
                column, errors="coerce"
            ).isin(raw_values)
            cleaned.loc[changed, issue.column] = float("nan")
        log.append(f"{issue.id}: changed {int(changed.sum())} rows")
    return cleaned, log

"""A few aggregate facts about the columns a question needs, so a model can tell which codes a column holds.

Per column: how many distinct values it has, the range and mean of a numeric column, and, only when the column has few
distinct values (a coded flag or category), which codes occur. No counts per value, no rows, and never an identifier
column. This says WHICH codes exist; what a code MEANS (which value is male, which is the outcome) comes only from the
data dictionary, and the prompts say so. `SECUREQUERY_COLUMN_PROFILE=off` switches it off.
"""
from __future__ import annotations

import os

import pandas as pd

try:
    from core import dataset_roles
except ImportError:  # pragma: no cover - run without backend/ on the path
    from backend.core import dataset_roles

MAX_CODES = 10  # a column with more distinct values than this gets its count and range, not a list of values
MAX_CODE_LENGTH = 24


def enabled() -> bool:
    return os.getenv("SECUREQUERY_COLUMN_PROFILE", "on").strip().lower() not in {"off", "0", "false", "no"}


def profile_columns(frame: pd.DataFrame, names: list[str], dictionary=None) -> dict[str, dict]:
    """{column: facts} for the named columns that exist, are not identifiers and are not dates. Empty when switched off."""
    if not enabled() or frame is None:
        return {}
    try:
        skip = dataset_roles.identifier_columns(frame, dictionary)
    except Exception:  # noqa: BLE001 - a profile is a help, never a reason to fail a question
        skip = set()
    out: dict[str, dict] = {}
    for name in names:
        if name not in frame.columns or name in skip:
            continue
        series = frame[name].dropna()
        if pd.api.types.is_datetime64_any_dtype(series):
            continue
        facts: dict = {"distinct": int(series.nunique())}
        if pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series) and len(series):
            facts.update(min=_round(series.min()), max=_round(series.max()), mean=_round(series.mean()))
        if 0 < facts["distinct"] <= MAX_CODES:
            codes = sorted(series.unique().tolist(), key=lambda value: (str(type(value)), value))
            facts["codes"] = [_round(code) if not isinstance(code, str) else code[:MAX_CODE_LENGTH] for code in codes]
        out[name] = facts
    return out


def _round(value):
    number = float(value)
    return int(number) if number.is_integer() else round(number, 2)

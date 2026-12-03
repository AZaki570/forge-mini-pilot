"""Schema and dictionary lookups for the agent. Column profiles never return raw values or identifiers."""
import re
import duckdb
import pandas as pd
from langchain_core.tools import tool

from .database import (
    read_data,
    read_data_dictionary,
    TABLE_NAME,
)


def _quote_identifier(name: str) -> str:
    """Safely quote a DuckDB SQL identifier."""
    return '"' + name.replace('"', '""') + '"'


@tool
def get_schema() -> dict:
    """
    Full table schema (types, null flags). Call at most once per question if
    `<dataset_brief>` is insufficient.
    """
    data = read_data()
    table = _quote_identifier(TABLE_NAME)

    with duckdb.connect(":memory:") as conn:
        conn.register(TABLE_NAME, data)

        columns = conn.execute(
            f"DESCRIBE SELECT * FROM {table}"
        ).fetchall()

    return {
        "table_name": TABLE_NAME,
        "row_count": len(data),
        "column_count": len(columns),
        "columns": [
            {
                "name": row[0],
                "type": row[1],
                "has_null_values": bool(data[row[0]].isna().any()),
            }
            for row in columns
        ],
    }


@tool
def get_data_dictionary(column_names: str | None = None) -> dict:
    """
    Retrieve documented column meanings.

    Optional `column_names`: comma-separated list (e.g. "sex,bmi") to return
    only those entries and save tokens. Omit to return all documented columns.
    """
    data_dictionary = read_data_dictionary()
    data = read_data()

    required_columns = {"variable", "description"}

    if not required_columns.issubset(data_dictionary.columns):
        return {
            "error": (
                "Data dictionary must contain "
                "'variable' and 'description' columns."
            )
        }

    valid_columns = set(data.columns)

    entries = []
    for row in data_dictionary.to_dict(orient="records"):
        name = str(row.get("variable", ""))
        if name not in valid_columns:
            continue
        entry = {"name": name}
        for key in ("level", "type", "units_or_values", "description"):
            value = row.get(key)
            entry[key] = str(value) if pd.notna(value) else None
        entries.append(entry)

    wanted: set[str] | None = None
    if column_names:
        wanted = {
            name.strip()
            for name in column_names.split(",")
            if name.strip()
        }
        entries = [entry for entry in entries if entry["name"] in wanted]

    documented_columns = {
        entry["name"] for entry in entries
    }

    dictionary_columns = set(
        data_dictionary["variable"].dropna().astype(str)
    )

    result = {
        "table_name": TABLE_NAME,
        "columns": entries,
    }
    if wanted is not None:
        result["undocumented_columns"] = sorted(
            wanted & (valid_columns - documented_columns)
        )
        result["unknown_dictionary_columns"] = sorted(
            wanted & (dictionary_columns - valid_columns)
        )
    else:
        result["undocumented_columns"] = sorted(valid_columns - documented_columns)
        result["unknown_dictionary_columns"] = sorted(dictionary_columns - valid_columns)
    return result


_ID_WORDS = {"id", "ids", "mrn", "uid", "usubjid", "subjid", "pid", "ssn", "nhs"}


def _looks_like_identifier(name: str) -> bool:
    """Other datasets name their identifiers differently (subject_id, MRN, ...). Their values are never profiled."""
    words = re.split(r"[^a-z0-9]+", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name).lower())
    return bool(set(words) & _ID_WORDS)


def _dictionary_identifiers(data: pd.DataFrame) -> set[str]:
    try:
        from core.dataset_roles import identifier_columns
    except ImportError:  # pragma: no cover
        from backend.core.dataset_roles import identifier_columns
    try:
        return set(identifier_columns(data, read_data_dictionary()))
    except Exception:
        return set()


def _profile_column(column_name: str) -> dict:
    """Calculate a bounded statistical summary without returning raw rows."""
    data = read_data()

    if column_name not in data.columns:
        return {
            "error": f"Unknown column: {column_name}"
        }

    column = data[column_name]
    row_count = len(column)
    null_count = int(column.isna().sum())
    distinct_count = int(column.nunique(dropna=True))

    result = {
        "table_name": TABLE_NAME,
        "column": column_name,
        "data_type": str(column.dtype),
        "row_count": row_count,
        "null_count": null_count,
        "null_percentage": (
            round(null_count / row_count * 100, 2)
            if row_count else 0
        ),
        "distinct_count": distinct_count,
    }

    # Avoid returning raw identifier values. The dictionary says which columns identify a patient, stay or admission;
    # a name that merely looks like an identifier is withheld too (a privacy belt: it only ever hides values).
    identifier_columns = _dictionary_identifiers(data)

    if column_name in identifier_columns or _looks_like_identifier(column_name):
        result["profile_type"] = "identifier"
        return result

    is_numeric = pd.api.types.is_numeric_dtype(column)

    # Numerical statistics
    if is_numeric:
        stats = column.describe()

        result["statistics"] = {
            "min": (
                float(stats["min"])
                if pd.notna(stats["min"]) else None
            ),
            "max": (
                float(stats["max"])
                if pd.notna(stats["max"]) else None
            ),
            "mean": (
                float(stats["mean"])
                if pd.notna(stats["mean"]) else None
            ),
            "median": (
                float(stats["50%"])
                if pd.notna(stats["50%"]) else None
            ),
            "std": (
                float(stats["std"])
                if pd.notna(stats["std"]) else None
            ),
            "q1": (
                float(stats["25%"])
                if pd.notna(stats["25%"]) else None
            ),
            "q3": (
                float(stats["75%"])
                if pd.notna(stats["75%"]) else None
            ),
        }

    return result


@tool
def get_column_info(column_name: str) -> dict:
    """
    Return aggregate numeric stats and null/distinct counts without value samples.
    Call only for a specific numeric column whose scale or range needs checking.
    """
    return _profile_column(column_name)

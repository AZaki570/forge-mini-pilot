
import duckdb
import pandas as pd
from functools import lru_cache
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

    entries = [
        {
            "name": str(row.variable),
            "description": (
                str(row.description)
                if pd.notna(row.description)
                else None
            ),
        }
        for row in data_dictionary.itertuples(index=False)
        if str(row.variable) in valid_columns
    ]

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

    return {
        "table_name": TABLE_NAME,
        "columns": entries,
        "undocumented_columns": sorted(
            valid_columns - documented_columns
        ),
        "unknown_dictionary_columns": sorted(
            dictionary_columns - valid_columns
        ),
    }


@lru_cache(maxsize=128)
def _profile_column(column_name: str) -> dict:
    """
    Calculate and cache statistical information for a column.

    This function is separate from the LangChain tool so
    that lru_cache can cache results by column name.
    """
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

    # Avoid returning raw identifier values.
    identifier_columns = {
        "patient_id",
        "icu_visit_id",
    }

    if column_name in identifier_columns:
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

    # Low-cardinality columns also receive frequencies.
    if distinct_count <= 10:
        counts = column.value_counts(dropna=True)

        result["value_counts"] = [
            {
                "value": str(value),
                "count": int(count),
            }
            for value, count in counts.items()
        ]

    # High-cardinality non-numerical columns:
    # return only the most frequent values.
    elif not is_numeric:
        counts = column.value_counts(
            dropna=True
        ).head(10)

        result["top_values"] = [
            {
                "value": str(value),
                "count": int(count),
            }
            for value, count in counts.items()
        ]

    return result


@tool
def get_column_info(column_name: str) -> dict:
    """
    Profile one column (stats / top values). Call once per column needed for
    filters or categorical mappings—never profile every column.
    """
    return _profile_column(column_name)

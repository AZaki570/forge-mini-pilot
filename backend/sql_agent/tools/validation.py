"""The check_sql tool: runs the whole SQL validator (syntax, safety, meaning)."""
from langchain_core.tools import tool

from ..validator import validate_sql


@tool
def check_sql(sql: str) -> dict:
    """
    Validate a generated DuckDB SQL query.

    Checks SQL syntax, safety, and semantic correctness
    against the database schema.
    """
    return validate_sql(sql)

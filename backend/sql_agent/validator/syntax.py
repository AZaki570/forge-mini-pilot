"""Syntax stage: the text must be exactly one statement that sqlglot parses in the DuckDB dialect."""
import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError


def validate_syntax(sql: str) -> dict:
    """
    Parse SQL using the DuckDB dialect.

    Ensures:
    - Input is a nonempty string
    - Exactly one SQL statement is supplied
    - SQLGlot can parse the statement
    """

    if not isinstance(sql, str) or not sql.strip():
        return {
            "valid": False,
            "error": "SQL must be a nonempty string.",
        }

    try:
        statements = sqlglot.parse(
            sql,
            read="duckdb",
            error_level="RAISE",
        )

    except ParseError as exc:
        return {
            "valid": False,
            "error": f"SQL parsing failed: {exc}",
        }

    if len(statements) != 1 or statements[0] is None:
        return {
            "valid": False,
            "error": "Exactly one SQL statement is allowed.",
        }

    expression = statements[0]

    # Fail closed on unsupported parser output.
    if not isinstance(expression, exp.Expression):
        return {
            "valid": False,
            "error": "Unsupported SQL expression.",
        }

    return {
        "valid": True,
        "error": None,
    }
import sqlglot
from sqlglot import exp


# Approved scalar and aggregate functions.
# Extend deliberately as your analytical needs grow.
ALLOWED_FUNCTIONS = {
    "ABS",
    "AVG",
    "CAST",
    "CEIL",
    "CEILING",
    "COALESCE",
    "COUNT",
    "DATE_DIFF",
    "DATEDIFF",
    "DATE_PART",
    "DATE_TRUNC",
    "FLOOR",
    "GREATEST",
    "LEAST",
    "LOWER",
    "MAX",
    "MEDIAN",
    "MIN",
    "NULLIF",
    "QUANTILE_CONT",
    "ROUND",
    "STDDEV",
    "STDDEV_POP",
    "STDDEV_SAMP",
    "STRFTIME",
    "SUBSTRING",
    "SUM",
    "TRIM",
    "TRY_CAST",
    "UPPER",
    "VARIANCE",
    "VAR_POP",
    "VAR_SAMP",
}

# Nodes that should never occur in approved queries.
FORBIDDEN_NODES = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.Command,
    exp.Merge,
    exp.Copy,
)

MAX_SQL_LENGTH = 20_000
MAX_AST_NODES = 2_000
MAX_JOINS = 8


def validate_safety(sql: str) -> dict:
    """
    Apply structural safety policies.

    Permits:
    - A single SELECT query
    - CTEs, joins, filtering, grouping and aggregation
    - Approved SQL functions

    Rejects:
    - Data modification
    - Multiple statements
    - Unsupported statement types
    - External table functions
    - Unapproved function calls
    - Excessively complex query structures
    """

    if not isinstance(sql, str) or not sql.strip():
        return {
            "valid": False,
            "error": "SQL must be a nonempty string.",
        }

    if len(sql) > MAX_SQL_LENGTH:
        return {
            "valid": False,
            "error": "SQL exceeds the maximum allowed length.",
        }

    try:
        statements = sqlglot.parse(
            sql,
            read="duckdb",
            error_level="RAISE",
        )

        if len(statements) != 1 or statements[0] is None:
            return {
                "valid": False,
                "error": "Exactly one statement is allowed.",
            }

        expression = statements[0]

        # Only SELECT at the top level.
        if not isinstance(expression, exp.Select):
            return {
                "valid": False,
                "error": "Only SELECT statements are permitted.",
            }

        nodes = list(expression.walk())

        if len(nodes) > MAX_AST_NODES:
            return {
                "valid": False,
                "error": "SQL query is too complex.",
            }

        joins = sum(
            isinstance(node, exp.Join)
            for node in nodes
        )

        if joins > MAX_JOINS:
            return {
                "valid": False,
                "error": "Too many JOIN operations.",
            }

        for node in nodes:
            if isinstance(node, FORBIDDEN_NODES):
                return {
                    "valid": False,
                    "error": (
                        "SQL modification or administrative "
                        "operations are prohibited."
                    ),
                }

            # Reject table-valued functions such as
            # read_csv(), read_parquet(), and range().
            # This also blocks external data sources.
            if isinstance(node, exp.Table):
                if not isinstance(node.this, exp.Identifier):
                    return {
                        "valid": False,
                        "error": (
                            "Table functions are not allowed."
                        ),
                    }

            # Anonymous functions are not recognized
            # as dedicated SQLGlot function classes.
            if isinstance(node, exp.Anonymous):
                function_name = node.name.upper()

                # CASE ... WHEN ... END parses as Anonymous(CASE) in
                # some dialects; it is not a scalar function call.
                if function_name == "CASE":
                    continue

                if function_name not in ALLOWED_FUNCTIONS:
                    return {
                        "valid": False,
                        "error": (
                            f"Function not permitted: "
                            f"{function_name}"
                        ),
                    }

            # Dedicated function expressions also need
            # an allowlist. This includes built-in
            # aggregates and scalar functions.
            elif isinstance(node, exp.Case):
                # Standard CASE expression; inner branches are checked
                # when walked as separate nodes.
                continue

            elif isinstance(node, exp.Connector):
                # AND / OR join conditions; newer SQLGlot versions class them as
                # functions. Their operands are checked as separate nodes.
                continue

            elif isinstance(node, exp.If) and isinstance(node.parent, exp.Case):
                # Newer SQLGlot versions store each WHEN ... THEN branch as an
                # If node; it is part of the CASE, not an IF() function call.
                continue

            elif isinstance(node, exp.Func):
                function_name = node.sql_name().upper()

                if function_name not in ALLOWED_FUNCTIONS:
                    return {
                        "valid": False,
                        "error": (
                            f"Function not permitted: "
                            f"{function_name}"
                        ),
                    }

        return {
            "valid": True,
            "error": None,
        }

    except sqlglot.errors.SqlglotError as exc:
        return {
            "valid": False,
            "error": f"Safety validation failed: {exc}",
        }

    except Exception as exc:
        return {
            "valid": False,
            "error": f"Unable to validate query: {exc}",
        }
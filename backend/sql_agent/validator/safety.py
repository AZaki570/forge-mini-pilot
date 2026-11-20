import sqlglot
from sqlglot import exp


# Scalar/aggregate calls blocked explicitly (exfiltration, external data,
# extensions, or non-analytic side effects). Add entries as threats appear.
FORBIDDEN_FUNCTIONS = {
    "ATTACH",
    "DETACH",
    "CSV_SCAN",
    "JSON_SCAN",
    "PARQUET_SCAN",
    "POSTGRES_ATTACH",
    "POSTGRES_SCAN",
    "MYSQL_ATTACH",
    "SQLITE_SCAN",
    "SQLITE_ATTACH",
    "HTTP_GET",
    "HTTP_POST",
    "INSTALL",
    "LOAD",
    "LOAD_EXTENSION",
    "SNIFF_CSV",
    "GLOB",
}

# Uppercase function names starting with any of these prefixes are rejected
# (e.g. READ_CSV, READ_PARQUET, READ_JSON_AUTO).
FORBIDDEN_FUNCTION_PREFIXES = (
    "READ_",
    "HTTP_",
)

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


def _is_forbidden_function_name(name: str) -> bool:
    """Return True if this function name is denylisted."""
    function_name = name.upper()
    if function_name == "CASE":
        return False
    if function_name in FORBIDDEN_FUNCTIONS:
        return True
    return any(function_name.startswith(p) for p in FORBIDDEN_FUNCTION_PREFIXES)


def validate_safety(sql: str, *, allow_set_operations: bool = False) -> dict:
    """
    Apply structural safety policies.

    Permits:
    - A single SELECT query
    - CTEs, joins, filtering, grouping and aggregation
    - DuckDB analytic functions not on the denylist

    Rejects:
    - Data modification
    - Multiple statements
    - Unsupported statement types
    - External table functions
    - Denylisted function calls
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
        allowed_roots: tuple[type, ...] = (exp.Select,)
        if allow_set_operations:
            allowed_roots += (exp.SetOperation,)
        if not isinstance(expression, allowed_roots):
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

                if _is_forbidden_function_name(function_name):
                    return {
                        "valid": False,
                        "error": (
                            f"Function not permitted: "
                            f"{function_name}"
                        ),
                    }

            elif isinstance(node, exp.Case):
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

                if _is_forbidden_function_name(function_name):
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

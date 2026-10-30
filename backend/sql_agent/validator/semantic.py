import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError
from sqlglot.optimizer.qualify import qualify

from ..tools.database import read_data, TABLE_NAME


def validate_semantics(sql: str) -> dict:
    """
    Validate SQL references against the available dataset.

    Checks:
    - Only the configured table is referenced
    - Columns resolve against the dataset schema
    - Aliases and CTEs resolve correctly

    Does not prove analytical correctness.
    """

    try:
        expression = sqlglot.parse_one(
            sql,
            read="duckdb",
            error_level="RAISE",
        )

        data = read_data()

        schema = {
            TABLE_NAME: {
                str(column): "UNKNOWN"
                for column in data.columns
            }
        }

        qualified = qualify(
            expression.copy(),
            dialect="duckdb",
            schema=schema,
            validate_qualify_columns=True,
            identify=False,
        )

        from sqlglot.optimizer.scope import traverse_scope

        physical_tables = set()

        for scope in traverse_scope(qualified):
            for _, source in scope.sources.items():
                if isinstance(source, exp.Table):
                    physical_tables.add(source.name)

                    if source.name != TABLE_NAME:
                        return {
                            "valid": False,
                            "error": (
                                f"Unauthorized table: {source.name}"
                            ),
                        }

                    if source.db or source.catalog:
                        return {
                            "valid": False,
                            "error": (
                                "Schema-qualified or "
                                "catalog-qualified tables "
                                "are not allowed."
                            ),
                        }

        if not physical_tables:
            return {
                "valid": False,
                "error": (
                    "Query must reference the configured "
                    f"table: {TABLE_NAME}"
                ),
            }

        return {
            "valid": True,
            "error": None,
            "tables_used": sorted(physical_tables),
        }

    except (OptimizeError, sqlglot.errors.SqlglotError) as exc:
        return {
            "valid": False,
            "error": f"Semantic validation failed: {exc}",
        }

    except Exception as exc:
        return {
            "valid": False,
            "error": f"Unable to validate SQL: {exc}",
        }

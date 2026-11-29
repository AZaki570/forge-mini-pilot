"""Meaning checks against the dataset: every table and column exists, with hints (and a nearest-name suggestion) when one
does not.
"""
import re

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError
from sqlglot.optimizer.qualify import qualify

from ..tools.database import read_data, read_patient_summary, SUMMARY_TABLE, TABLE_NAME
from . import facts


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
        allowed_tables = {TABLE_NAME}
        if SUMMARY_TABLE in sql.lower():  # the code-built per-patient relation (only when a query reads it)
            summary = read_patient_summary()
            if summary is not None:
                schema[SUMMARY_TABLE] = {str(column): "UNKNOWN" for column in summary.frame.columns}
                allowed_tables.add(SUMMARY_TABLE)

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

                    if source.name not in allowed_tables:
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

        from .binder import structure_error

        problem = structure_error(sql)
        if problem:
            return {"valid": False, "error": f"Semantic validation failed: {problem}"}

        return {
            "valid": True,
            "error": None,
            "tables_used": sorted(physical_tables),
        }

    except (OptimizeError, sqlglot.errors.SqlglotError) as exc:
        return {
            "valid": False,
            "error": f"Semantic validation failed: {exc}{_unresolved_hint(sql, str(exc))}",
        }

    except Exception as exc:
        return {
            "valid": False,
            "error": f"Unable to validate SQL: {exc}",
        }


def _unresolved_hint(sql: str, message: str) -> str:
    """Say which WITH step lost a column and what that step does select.

    "Column 'x' could not be resolved" is true but not enough for a model that keeps repeating the mistake: the
    usual cause is a step that selected a subset of columns (often DISTINCT patient attributes) while a later step
    still reads a column it never carried forward. Naming the step and its real columns makes the fix mechanical.
    """
    from .repair import missing_column, out_of_range_group_hint

    if re.search(r"Unknown output column", message):
        return out_of_range_group_hint(sql)
    column = missing_column(message)
    if not column:
        duplicate = re.search(r"Alias already used: (\w+)", message)
        if duplicate:
            return f" Each table in FROM/JOIN needs its own alias; `{duplicate.group(1)}` is used twice, rename one."
        return ""
    from .binder import unknown_column_hint

    named = unknown_column_hint(sql, column)
    if named:
        return named
    if re.search(r"could not be resolved for table", message):
        return _alias_hint(sql, column, message)
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.SqlglotError:
        return ""
    steps = {
        cte.alias_or_name: [item.alias_or_name for item in cte.this.expressions if hasattr(cte.this, "expressions")]
        for cte in tree.find_all(exp.CTE)
    }
    real = {c.lower() for c in read_data().columns}
    ident = facts.entity() or "the patient identifier"  # the dataset's own identifier column, as its dictionary says
    for select in tree.find_all(exp.Select):
        mine = [c for c in select.find_all(exp.Column) if c.name == column and c.find_ancestor(exp.Select) is select]
        if not mine:
            continue
        # alias (or table name) -> the WITH step it points at
        sources: dict[str, str] = {}
        from_ = select.args.get("from") or select.args.get("from_")
        for source in ([from_.this] if from_ is not None else []) + [j.this for j in select.args.get("joins") or []]:
            if isinstance(source, exp.Table) and source.name in steps:
                sources[source.alias_or_name] = source.name
        if column.lower() in real:
            holders = [a for a, n in sources.items()] + [
                t.alias_or_name for t in select.find_all(exp.Table) if t.name == TABLE_NAME and t.find_ancestor(exp.Select) is select
            ]
            holders = sorted(set(holders))
            if len(holders) > 1 and any(not u.table for u in mine):
                return (
                    f" `{column}` exists in more than one source of this SELECT ({', '.join(holders)}), so the bare "
                    f"name is ambiguous: write it as `{holders[0]}.{column}` (or the alias you mean) everywhere it is used."
                )
        for use in mine:
            candidates = [sources[use.table]] if use.table in sources else (list(sources.values()) if not use.table else [])
            for name in candidates:
                if column not in steps[name]:
                    available = ", ".join(steps[name]) or "none"
                    head = f" The step `{name}` does not select `{column}` (it only has: {available})."
                    order = list(steps)
                    consumer = _consumer_step(tree, column, name)
                    limit = order.index(consumer) if consumer in order else len(order)
                    owners = [other for other, cols in steps.items()
                              if other != name and column in cols and order.index(other) < limit]
                    distinct_step = any(cte.alias_or_name == name and isinstance(cte.this, exp.Select)
                                        and cte.this.args.get("distinct") is not None for cte in tree.find_all(exp.CTE))
                    distinct_note = (
                        f" The DISTINCT step cannot carry `{column}` (it would split a patient into one row per value of "
                        f"it); select it with MIN/MAX per patient instead: `SELECT {ident}, MIN({column}) AS {column} "
                        f"FROM ... GROUP BY {ident}`."
                    ) if distinct_step else ""
                    if owners:
                        listed = ", ".join(f"`{o}`" for o in owners)
                        return (
                            f"{head} `{column}` is an output of {listed}: read it from there (join that step on "
                            f"{ident}) or add it to the SELECT list of `{name}`.{distinct_note}"
                        )
                    if column.lower() in real and _varies_by_day(column):
                        agg = _aggregate_for(tree, column)
                        how = (f"`{agg}({column}) AS {column}` per patient" if agg in ("MIN", "MAX") else
                               f"`MIN({column}) AS {column}` per patient (for 'below N at any point') or "
                               f"`MAX({column}) AS {column}` (for 'above N')")
                        return (
                            f"{head} `{column}` changes from day to day and `{name}` is already one row per patient, so "
                            f"it cannot be added there. Compute it inside the per-patient step that reads the table "
                            f"`{TABLE_NAME}` directly: {how}, or AVG/MIN/MAX(CASE WHEN <the days the question names> "
                            f"THEN {column} END) AS {column} for a measure taken only on certain days; carry that "
                            "column through every step, then compare it here."
                        )
                    if distinct_step:
                        return f"{head}{distinct_note}"
                    return (
                        f"{head} Being in a GROUP BY or a WHERE does not make a column an output of the step: add "
                        f"`{column}` to the SELECT list of `{name}` (grouped, or inside MAX/MIN), or read it from the "
                        f"table `{TABLE_NAME}` instead. A daily measurement cannot come from a step that already "
                        "reduced the data to one row per patient. " + facts.level_note([column])
                    ).rstrip()
    return ""


def _varies_by_day(column: str) -> bool:
    return facts.day_level(column) and not facts.binary_day_flag(column)


def _aggregate_for(tree: exp.Expression, column: str) -> str:
    """MIN when the query compares the column with "<", MAX with ">"; MIN or MAX when it does not say."""
    seen = set()
    for node in tree.find_all(exp.Column):
        if node.name != column:
            continue
        parent = node.parent
        while isinstance(parent, (exp.Paren, exp.Cast)):
            parent = parent.parent
        if isinstance(parent, (exp.LT, exp.LTE)):
            seen.add("MIN" if parent.this is node or parent.this.find(exp.Column) is node else "MAX")
        elif isinstance(parent, (exp.GT, exp.GTE)):
            seen.add("MAX" if parent.this is node or parent.this.find(exp.Column) is node else "MIN")
    return seen.pop() if len(seen) == 1 else "MIN or MAX"


def _alias_hint(sql: str, column: str, message: str) -> str:
    """For `x.col could not be resolved for table: 'x'`: say which aliases that SELECT really has."""
    named = re.search(r"for table: '([^']+)'", message)
    alias = named.group(1) if named else ""
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.SqlglotError:
        tree = None
    if tree is not None:
        for select in tree.find_all(exp.Select):
            uses = [c for c in select.find_all(exp.Column)
                    if c.name == column and c.table == alias and c.find_ancestor(exp.Select) is select]
            if not uses:
                continue
            from_ = select.args.get("from") or select.args.get("from_")
            nodes = ([from_.this] if from_ is not None else []) + [j.this for j in select.args.get("joins") or []]
            have = [f"{n.alias_or_name} ({n.name})" if isinstance(n, exp.Table) and n.alias and n.name != n.alias
                    else n.alias_or_name for n in nodes if n is not None]
            if alias in {n.alias_or_name for n in nodes if n is not None}:
                return (f" `{alias}` is a source of this SELECT but it does not output `{column}`: add `{column}` to the "
                        f"SELECT list of the step `{alias}` reads from, or read it from the source that has it.")
            if have:
                return (f" `{alias}` is not a source of this SELECT (its sources are: {', '.join(have)}). Read "
                        f"`{column}` through one of those, and make sure that step selects it.")
    return (f" `{column}` is read through a table alias that is not in scope there (or the table does not have it). "
            "Check the alias spelling and that the step you read from selects that column.")


def _consumer_step(tree: exp.Expression, column: str, source: str) -> str | None:
    """The WITH step whose SELECT reads `column` from the step `source` (so only earlier steps can supply it)."""
    for cte in tree.find_all(exp.CTE):
        for select in cte.find_all(exp.Select):
            reads = [c for c in select.find_all(exp.Column) if c.name == column and c.find_ancestor(exp.Select) is select]
            from_ = select.args.get("from") or select.args.get("from_")
            nodes = ([from_.this] if from_ is not None else []) + [j.this for j in select.args.get("joins") or []]
            if reads and any(isinstance(n, exp.Table) and n.name == source for n in nodes):
                return cte.alias_or_name
    return None

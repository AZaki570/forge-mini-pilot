"""SQL validation entry point: syntax, safety, then meaning checks, with automatic repairs. The repair rules are in
repair.py and repair_parts/.
"""
from .syntax import validate_syntax
from .semantic import validate_semantics
from .safety import validate_safety


def strip_sql_comments(sql: str) -> str:
    """The SQL without `--` and `/* */` comments, laid out by sqlglot; unchanged when there are none.

    The prompt asks for no comments, a small model writes them anyway, and a comment can hide a clause from a reader
    of the display. String literals are untouched because sqlglot tokenises them. Unparseable SQL comes back as is, so
    the syntax stage can report it.
    """
    import sqlglot

    try:
        if not any(token.comments for token in sqlglot.tokenize(sql, read="duckdb")):
            return sql
        return sqlglot.parse_one(sql, read="duckdb").sql(dialect="duckdb", pretty=True, comments=False)
    except sqlglot.errors.SqlglotError:
        return sql


def validate_sql(
    sql: str, *, allow_set_operations: bool = False, repair: bool = True, allow_identifiers: bool = False,
    _depth: int = 0
) -> dict:
    """
    Run all SQL validation stages.

    Returns immediately when a stage fails.
    """

    # Comments go first and do not count as a repair: nothing about the query changed.
    sql = strip_sql_comments(sql) if isinstance(sql, str) else sql
    original = sql
    if repair:
        # DuckDB's BinderException for an ungrouped select item is fixed here when it is provably safe.
        from .repair import fix_ungrouped

        from .binder import fix_window_where

        from .repair import (
            fix_aggregate_where, fix_extra_group_keys, fix_group_ordinals, fix_repeated_attributes,
            fix_distinct_identifier_count, fix_split_by_day_column, fix_summary_aggregate_columns,
        )

        sql = fix_distinct_identifier_count(fix_extra_group_keys(fix_ungrouped(fix_split_by_day_column(fix_repeated_attributes(
            fix_window_where(fix_aggregate_where(fix_summary_aggregate_columns(fix_group_ordinals(sql)))))))))
    checks = (
        ("syntax", validate_syntax),
        ("safety", lambda q: validate_safety(q, allow_set_operations=allow_set_operations,
                                             allow_identifiers=allow_identifiers)),
        ("semantic", validate_semantics),
    )

    for stage, validator in checks:
        result = validator(sql)

        if not result["valid"]:
            if repair and stage == "semantic":
                # A step that dropped a column a later step reads is fixed here instead of by another model try.
                from .binder import rename_unknown_column
                from .repair import missing_column, repair_missing_columns

                bad = missing_column(result.get("error"))
                renamed = rename_unknown_column(sql, bad) if bad and _depth < 4 else None
                if renamed:
                    # one unambiguous near match (highest_x -> lowest_x): rename, then validate the new query fully
                    fixed = validate_sql(
                        renamed[0], allow_set_operations=allow_set_operations, repair=True,
                        allow_identifiers=allow_identifiers, _depth=_depth + 1
                    )
                    if fixed.get("valid"):
                        return {**fixed, "repaired": True, "renamed": {bad: renamed[1]}}
                if bad:
                    fixed_sql, fixed = repair_missing_columns(
                        sql, lambda q: validate_sql(q, allow_set_operations=allow_set_operations, repair=False,
                                    allow_identifiers=allow_identifiers),
                        rename=rename_unknown_column,
                    )
                    if fixed.get("valid"):
                        return fixed
                    # Columns the repair could not restore (a daily measure a per-patient step dropped): the model is
                    # told about every one of them, not only the first the validator happened to report.
                    from .semantic import _unresolved_hint

                    others = [c for c in fixed.get("unrestored", []) if c != bad]
                    extra = "".join(_unresolved_hint(sql, f"Column '{c}' could not be resolved") for c in others)
                    if extra:
                        result = {**result, "error": f"{result['error']}{extra}"}
                    if fixed_sql != sql and fixed.get("error") and fixed.get("error") != result["error"]:
                        # Some columns were restored automatically but another problem remains. The model gets both,
                        # because its own query still needs the first fix too.
                        return {
                            "valid": False, "stage": stage,
                            "error": f"{result['error']} Also, once that is fixed: {fixed['error']}",
                        }
            return {
                "valid": False,
                "stage": stage,
                "error": result["error"],
            }

    return {
        "valid": True,
        "stage": "complete",
        "error": None,
        "sql": sql,
        **({"repaired": True} if sql != original else {}),
    }

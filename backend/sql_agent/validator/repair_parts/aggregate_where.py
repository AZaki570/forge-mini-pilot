"""Moves clear aggregate filters from WHERE into HAVING."""
from __future__ import annotations

import sqlglot
from sqlglot import exp

from .helpers import _group_keys, _unaliased
def fix_aggregate_where(sql: str) -> str:
    """A condition on an aggregate written in WHERE (`WHERE MAX(CASE WHEN ... END) = 1`) belongs in HAVING.

    DuckDB refuses an aggregate in WHERE. The author's meaning is clear: keep the groups for which the aggregate holds.
    The aggregate conjuncts move to HAVING. A SELECT DISTINCT step (or a plain list of columns) has no GROUP BY to put
    them on: it is grouped by its own columns, which gives the same rows as the DISTINCT it replaces. A select with
    aggregates and no GROUP BY is one group, where HAVING applies as it is. A WHERE that mixes the aggregate with a
    plain condition in one OR cannot be split and is left to the validator's error message.
    """
    from ..binder import _conjuncts

    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.SqlglotError:
        return sql
    changed = False
    for select in tree.find_all(exp.Select):
        where = select.args.get("where")
        if where is None:
            continue
        parts = _conjuncts(where.this)

        def has_aggregate(part: exp.Expression) -> bool:
            return any(a.find_ancestor(exp.Select) is select and a.find_ancestor(exp.Window) is None
                       for a in part.find_all(exp.AggFunc))

        aggregate_parts = [p for p in parts if has_aggregate(p)]
        if not aggregate_parts:
            continue
        group = select.args.get("group")
        bare = {c.name for part in aggregate_parts for c in part.find_all(exp.Column)
                if c.find_ancestor(exp.AggFunc) is None}
        allowed = (_group_keys(select) or set()) if group is not None else set()
        if bare - allowed:
            continue  # the condition also reads plain columns (an OR with a row condition): it cannot move to HAVING
        if group is not None and _group_keys(select) is None and not group.args.get("all"):
            continue  # ROLLUP, CUBE, GROUPING SETS
        plain_items = [item for item in select.expressions if not any(True for _ in item.find_all(exp.AggFunc))]
        if group is None:
            if len(plain_items) == len(select.expressions):  # no aggregate in the select list: group by the columns
                if not plain_items or any(isinstance(item, exp.Star) for item in plain_items):
                    continue
                select.set("distinct", None)
                select.set("group", exp.Group(expressions=[_unaliased(item) for item in plain_items]))
            elif select.args.get("distinct") is not None:
                continue
        condition = aggregate_parts[0].copy()
        for part in aggregate_parts[1:]:
            condition = exp.And(this=condition, expression=part.copy())
        existing = select.args.get("having")
        if existing is not None:
            condition = exp.And(this=existing.this.copy(), expression=exp.Paren(this=condition))
        select.set("having", exp.Having(this=condition))
        rest = [p for p in parts if p not in aggregate_parts]
        remaining = None
        for part in rest:
            remaining = part.copy() if remaining is None else exp.And(this=remaining, expression=part.copy())
        select.set("where", exp.Where(this=remaining) if remaining is not None else None)
        changed = True
    return tree.sql(dialect="duckdb", pretty=True) if changed else sql

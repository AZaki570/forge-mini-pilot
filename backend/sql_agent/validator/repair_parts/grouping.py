"""Repairs for GROUP BY ordinals and redundant grouping keys."""
from __future__ import annotations

import sqlglot
from sqlglot import exp

from .helpers import _GROUP_SHAPES, _constant_per_entity, _group_keys, _is_aggregate_item, _is_id

def _ordinal_group(select: exp.Select) -> list[int] | None:
    """The ordinals of a GROUP BY made only of numbers (1-based), or None when it is not a plain numbered list."""
    group = select.args.get("group")
    if group is None or not group.expressions or any(group.args.get(shape) for shape in _GROUP_SHAPES):
        return None
    ordinals = []
    for g in group.expressions:
        if not (isinstance(g, exp.Literal) and not g.is_string and g.name.isdigit()):
            return None
        ordinals.append(int(g.name))
    return ordinals

def fix_group_ordinals(sql: str) -> str:
    """Turn a numbered GROUP BY that points past the select list into GROUP BY ALL.

    A model counts columns wrong: `SELECT a, b, c, d, MAX(x) ... GROUP BY 1, 2, 4, 5, 6` has five items, so ordinal 6
    does not exist (and item 3 was left out). Asking it to retry rarely helps, and what it meant is clear: group by
    every select item that is not an aggregate, which is exactly GROUP BY ALL. Only a plain numbered list is touched;
    ROLLUP, CUBE and GROUPING SETS are left alone. A list whose ordinals all exist is not changed here (fix_ungrouped
    judges those, because adding a column to a group is only safe for a column that is constant per patient).
    """
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.SqlglotError:
        return sql
    changed = False
    for select in tree.find_all(exp.Select):
        ordinals = _ordinal_group(select)
        if ordinals is None:
            continue
        count = len(select.expressions)
        has_star = any(
            isinstance(item, exp.Star) or (isinstance(item, exp.Column) and isinstance(item.this, exp.Star))
            for item in select.expressions
        )
        if has_star:
            continue
        if any(o < 1 or o > count for o in ordinals):
            select.set("group", exp.Group(all=True))
            changed = True
            continue
        # An ordinal that names an aggregate (`SELECT age_band, COUNT(*) AS n ... GROUP BY 1, 2`): DuckDB says "GROUP BY
        # clause cannot contain aggregates". What was meant is to group by the other items, so the aggregate's number
        # simply leaves the list.
        aggregate_at = {o for o in ordinals if _is_aggregate_item(select, select.expressions[o - 1])}
        if aggregate_at:
            keep = [o for o in dict.fromkeys(ordinals) if o not in aggregate_at]
            if keep:
                select.set("group", exp.Group(expressions=[exp.Literal.number(o) for o in keep]))
            else:
                select.set("group", None)
            changed = True
    return tree.sql(dialect="duckdb", pretty=True) if changed else sql

def out_of_range_group_hint(sql: str) -> str:
    """One sentence naming the step and its columns when a numbered GROUP BY points past the select list ("" if none)."""
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.SqlglotError:
        return ""
    for select in tree.find_all(exp.Select):
        ordinals = _ordinal_group(select)
        count = len(select.expressions)
        bad = [o for o in (ordinals or []) if o < 1 or o > count]
        if not bad:
            continue
        cte = select.find_ancestor(exp.CTE)
        where = f"step `{cte.alias_or_name}`" if cte is not None else "the final SELECT"
        names = ", ".join(item.alias_or_name or item.sql(dialect="duckdb") for item in select.expressions)
        return (f" GROUP BY {', '.join(str(o) for o in bad)} in {where} is out of range: the SELECT has {count} "
                f"columns ({names}). Use GROUP BY ALL or name the columns.")
    return ""

def fix_extra_group_keys(sql: str) -> str:
    """Drop a GROUP BY column that is not selected when the other keys already name the displayed groups.

    `SELECT age_band, grp, COUNT(*) ... GROUP BY age_band, grp, age_years` returns one row per age, so the same
    label repeats. When the extra key is a patient or visit-level column (constant per patient) that no select item,
    HAVING or ORDER BY uses, dropping it merges the rows into the groups the query shows. Plain column keys only:
    ROLLUP, CUBE, GROUPING SETS, GROUP BY ALL, ordinals and steps with window functions are left alone.
    """
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.SqlglotError:
        return sql
    changed = False
    for select in tree.find_all(exp.Select):
        group = select.args.get("group")
        if group is None or _group_keys(select) is None or group.args.get("all"):
            continue
        if any(True for _ in select.find_all(exp.Window)):
            continue
        keys = list(group.expressions)
        if len(keys) < 2 or not all(isinstance(g, exp.Column) for g in keys):
            continue
        used = {c.name for item in select.expressions for c in item.find_all(exp.Column)
                if c.find_ancestor(exp.Select) is select}
        for part in (select.args.get("having"), select.args.get("order")):
            if part is not None:
                used |= {c.name for c in part.find_all(exp.Column)}
        aliases = {item.alias for item in select.expressions if isinstance(item, exp.Alias)}
        drop = [g for g in keys if g.name not in used and g.name not in aliases and not _is_id(g.name)
                and _constant_per_entity(g.name)]
        if not drop or len(drop) == len(keys):
            continue
        group.set("expressions", [g for g in keys if g not in drop])
        changed = True
    return tree.sql(dialect="duckdb", pretty=True) if changed else sql

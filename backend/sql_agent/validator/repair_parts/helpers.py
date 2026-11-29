"""Shared SQL and data-dictionary helpers for deterministic repairs."""
from __future__ import annotations

import logging

import sqlglot
from sqlglot import exp

from .. import facts

logger = logging.getLogger("sql_agent")

def _constant_per_entity(column: str) -> bool:
    """True when the data dictionary says the column never changes within a patient (an identifier, or a Patient or Visit
    level column), so grouping by it cannot split or merge rows. A column whose level the dictionary does not state is
    not assumed constant; nothing is inferred from the rows or the name."""
    return facts.constant_per_entity(column)

def _is_id(name: object) -> bool:
    """True for a column the dictionary describes as an identifier of a patient, stay or admission."""
    return facts.is_identifier(name)

_GROUP_SHAPES = ("all", "rollup", "cube", "grouping_sets", "totals")

def _group_keys(select: exp.Select) -> set[str] | None:
    """Names of the columns this SELECT groups by (ordinals and select aliases resolved), or None if not plain.

    None means the grouping is ALL, ROLLUP, CUBE or GROUPING SETS: adding to it would change which rows come out.
    """
    group = select.args.get("group")
    if group is None:
        return set()
    if any(group.args.get(shape) for shape in _GROUP_SHAPES) or any(
        isinstance(g, (exp.Rollup, exp.Cube, exp.GroupingSets)) for g in group.expressions
    ):
        return None
    items = select.expressions
    by_alias = {item.alias: item for item in items if isinstance(item, exp.Alias)}
    keys: set[str] = set()
    for g in group.expressions:
        target = g
        if isinstance(g, exp.Literal) and not g.is_string and g.name.isdigit():
            position = int(g.name) - 1
            if not 0 <= position < len(items):
                return None
            target = items[position]
        elif isinstance(g, exp.Column) and not g.table and g.name in by_alias:
            target = by_alias[g.name]
        keys.update(c.name for c in target.find_all(exp.Column))
    return keys

def _keeps_entity_grain(select: exp.Select, extra: str | None = None) -> bool:
    """True when adding an entity-constant column to this SELECT cannot split or merge its rows.

    A group that is coarser than the entity (by day, by diagnosis, one global row) would be split by a patient-level
    column, so the group must contain an identifier. Without a group, an aggregate collapses everything to one row
    (not safe), and DISTINCT is only safe when an identifier is already selected.
    """
    group = select.args.get("group")
    if group is not None and group.args.get("all") and not any(
        group.args.get(shape) for shape in _GROUP_SHAPES[1:]
    ):
        return any(_is_id(item.alias_or_name) for item in select.expressions)
    if group is not None:
        keys = _group_keys(select)
        return keys is not None and any(_is_id(k) for k in keys)
    if any(a.find_ancestor(exp.Select) is select and a.find_ancestor(exp.Window) is None
           for item in select.expressions for a in item.find_all(exp.AggFunc)):
        return False
    if select.args.get("distinct") is not None:
        return any(_is_id(item.alias_or_name) for item in select.expressions)
    return True

def _steps(tree: exp.Expression) -> dict[str, exp.CTE]:
    return {cte.alias_or_name: cte for cte in tree.find_all(exp.CTE)}

def _sources(select: exp.Select) -> list[exp.Table]:
    from_ = select.args.get("from") or select.args.get("from_")
    nodes = ([from_.this] if from_ is not None else []) + [join.this for join in select.args.get("joins") or []]
    return [node for node in nodes if isinstance(node, exp.Table)]

def _plain_projection(select: exp.Select) -> bool:
    """True for a SELECT that only picks and filters rows of one source: no grouping, aggregate, window, DISTINCT or join.

    Such a step emits one output row per input row, so selecting one more column of its source by name cannot change
    which rows come out, even when that column is itself an aggregate alias of an earlier step.
    """
    if select.args.get("group") is not None or select.args.get("distinct") is not None or select.args.get("having"):
        return False
    if select.args.get("joins") or select.args.get("qualify") is not None:
        return False
    if any(select.find_all(exp.Window)):
        return False
    return not any(a.find_ancestor(exp.Select) is select for item in select.expressions for a in item.find_all(exp.AggFunc))

def _alias_targets(tree: exp.Expression, steps: dict[str, exp.CTE]) -> dict[str, str]:
    """Alias -> WITH step it names, for an alias that names the same step everywhere it is declared."""
    found: dict[str, set[str]] = {}
    for select in tree.find_all(exp.Select):
        for table in _sources(select):
            if table.name in steps and table.alias:
                found.setdefault(table.alias, set()).add(table.name)
    return {alias: next(iter(names)) for alias, names in found.items() if len(names) == 1}

def _join_on_identifier(select: exp.Select) -> bool:
    for join in select.args.get("joins") or []:
        on = join.args.get("on")
        if on is None:
            continue
        for eq in on.find_all(exp.EQ):
            if (isinstance(eq.left, exp.Column) and isinstance(eq.right, exp.Column)
                    and eq.left.name == eq.right.name and _is_id(eq.left.name)):
                return True
    return False

def _bare_columns(select: exp.Select, item: exp.Expression) -> list[exp.Column]:
    """Columns of one select item that sit outside any aggregate, window, FILTER or WITHIN GROUP, in this scope."""
    out = []
    for column in item.find_all(exp.Column):
        if column.find_ancestor(exp.AggFunc, exp.Window, exp.Filter, exp.WithinGroup) is not None:
            continue
        if column.find_ancestor(exp.Select) is not select:  # inside a nested subquery
            continue
        out.append(column)
    return out

def _unaliased(item: exp.Expression) -> exp.Expression:
    return item.this.copy() if isinstance(item, exp.Alias) else item.copy()

def _one_row_per_entity(select: exp.Select) -> bool:
    """A step that holds one row per entity: grouped by an identifier, or SELECT DISTINCT with one."""
    keys = _group_keys(select)
    if keys is not None and select.args.get("group") is not None:
        return any(_is_id(k) for k in keys)
    group = select.args.get("group")
    if group is not None and group.args.get("all"):  # GROUP BY ALL groups by every non-aggregate select item
        return any(_is_id(item.alias_or_name) for item in select.expressions
                   if not any(True for _ in item.find_all(exp.AggFunc)))
    if select.args.get("distinct") is not None:
        return any(_is_id(item.alias_or_name) for item in select.expressions)
    return False

def _is_aggregate_item(select: exp.Select, item: exp.Expression) -> bool:
    """True when the select item is an aggregate of this SELECT (a window function over one is not)."""
    return any(a.find_ancestor(exp.Select) is select and a.find_ancestor(exp.Window) is None
               for a in item.find_all(exp.AggFunc))

def _column_facts() -> tuple[dict[str, str], dict[str, str]]:
    """(level, type) per column as the data dictionary states them: levels lower-cased ('patient', 'visit', 'day'), and
    kind 'binary' for the columns the dictionary declares as 0/1 flags. Columns the dictionary does not describe are
    absent. Empty when the dictionary says no levels at all."""
    try:
        levels = facts.levels()
        kinds = {name: "binary" for name in levels if facts.roles.is_binary(name, *facts._active()) is True}
        return levels, kinds
    except Exception:
        return {}, {}

def _day_level(column: str, levels: dict[str, str]) -> bool:
    """True for a column the dictionary says changes from day to day within a patient (a measurement, treatment or flag
    per day). Identifiers and the day index itself are not."""
    return levels.get(column) == "day" and not _is_id(column) and column != facts.day_index()

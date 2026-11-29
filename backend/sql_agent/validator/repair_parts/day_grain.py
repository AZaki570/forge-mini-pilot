"""Checks and repairs that preserve patient grain around day-level columns."""
from __future__ import annotations

import sqlglot
from sqlglot import exp

from .helpers import _GROUP_SHAPES, _column_facts, _day_level, _is_id

def _per_patient_aggregate(aggregate: exp.Expression) -> bool:
    """MAX/MIN, or a conditional SUM/COUNT/AVG over a CASE (a per-patient count of measured or abnormal days).

    COUNT(*), COUNT(1) and a plain SUM/COUNT of a column count rows (days per patient and status): those stay a real
    question and are never judged here."""
    if isinstance(aggregate, (exp.Max, exp.Min)):
        return True
    if isinstance(aggregate, (exp.Sum, exp.Count, exp.Avg)):
        return aggregate.find(exp.Case) is not None and aggregate.find(exp.Star) is None
    return False

def _split_columns(select: exp.Select, levels: dict[str, str]) -> list[tuple[int, exp.Column]]:
    """(select position, column) for bare day-level columns that a patient-level GROUP BY keeps as keys.

    Only a step that collapses to one row per patient (grouped by an identifier) with nothing but MAX/MIN/ANY-style
    aggregates is judged: counting days per patient and status (COUNT/SUM/AVG next to the day column) is a real
    question. Returns [] for ROLLUP, CUBE, GROUPING SETS and for steps without an identifier in the group.
    """
    group = select.args.get("group")
    if group is None or any(group.args.get(shape) for shape in _GROUP_SHAPES[1:]):
        return []
    if any(isinstance(g, (exp.Rollup, exp.Cube, exp.GroupingSets)) for g in group.expressions):
        return []
    items = select.expressions
    aggregates = [a for item in items for a in item.find_all(exp.AggFunc) if a.find_ancestor(exp.Select) is select]
    if not aggregates or not all(_per_patient_aggregate(a) for a in aggregates):
        return []
    if group.args.get("all"):
        keyed = [i for i, item in enumerate(items) if not any(True for _ in item.find_all(exp.AggFunc))]
    else:
        keyed = []
        for g in group.expressions:
            if isinstance(g, exp.Literal) and not g.is_string and g.name.isdigit():
                position = int(g.name) - 1
                if 0 <= position < len(items):
                    keyed.append(position)
            elif isinstance(g, exp.Column):
                for i, item in enumerate(items):
                    if (item.alias_or_name == g.name) or (not isinstance(item, exp.Alias) and isinstance(item, exp.Column)
                                                          and item.name == g.name):
                        keyed.append(i)
                        break
    if not any(_is_id(items[i].alias_or_name) for i in keyed):
        return []
    found = []
    for i in keyed:
        item = items[i]
        bare = item.this if isinstance(item, exp.Alias) else item
        if isinstance(bare, exp.Column) and _day_level(bare.name, levels):
            found.append((i, bare))
    return found

def day_columns_splitting_patients(sql: str) -> list[str]:
    """Names of day-level columns that a per-patient step groups by, so one patient comes out as several rows."""
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.SqlglotError:
        return []
    levels, _ = _column_facts()
    if not levels:
        return []
    return sorted({c.name for select in tree.find_all(exp.Select) for _, c in _split_columns(select, levels)})

def fix_split_by_day_column(sql: str) -> str:
    """A per-patient step that also groups by a 0/1 day-level flag: take the flag's MAX per patient instead.

    `SELECT patient_id, ..., mechanical_ventilation, MAX(CASE WHEN icu_day = 1 ...) ... GROUP BY 1, 2, ..., 6` makes a
    patient who was ventilated on some days and not others come out as two rows, so counts double and an average of
    the flag is a rate over those rows. For a binary dictionary column "ever" (MAX) is what a per-patient step means,
    so the column becomes MAX(col) AS col and leaves the GROUP BY. Not done when the column is used anywhere else in
    that SELECT (HAVING, ORDER BY, another item) or is not binary; those are reported by the grain guard instead.
    """
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.SqlglotError:
        return sql
    levels, kinds = _column_facts()
    if not levels:
        return sql
    changed = False
    for select in tree.find_all(exp.Select):
        for position, column in _split_columns(select, levels):
            if kinds.get(column.name) != "binary":
                continue
            own_scope = [c for c in select.find_all(exp.Column)
                         if c.name == column.name and c.find_ancestor(exp.Select) is select]
            group = select.args["group"]
            in_group = sum(1 for c in group.find_all(exp.Column) if c.name == column.name)
            if len(own_scope) - in_group != 1:
                continue  # also read in another item, HAVING or ORDER BY: leave it to the guard
            item = select.expressions[position]
            name = item.alias_or_name
            select.expressions[position] = exp.alias_(exp.Max(this=column.copy()), name)
            if not group.args.get("all"):
                kept = []
                for g in group.expressions:
                    if isinstance(g, exp.Literal) and not g.is_string and g.name.isdigit() and int(g.name) - 1 == position:
                        continue
                    if isinstance(g, exp.Column) and g.name == column.name:  # qualified or not
                        continue
                    kept.append(g)
                group.set("expressions", kept)
            changed = True
    return tree.sql(dialect="duckdb", pretty=True) if changed else sql

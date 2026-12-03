"""Strategies for safely restoring a dropped column to a query."""
from __future__ import annotations

import sqlglot
from sqlglot import exp

from ...tools.database import TABLE_NAME
from .. import facts
from .column_context import _Ctx, _binary_day_flag
from .helpers import (
    _constant_per_entity,
    _group_keys,
    _is_id,
    _keeps_entity_grain,
    _one_row_per_entity,
    _plain_projection,
    _unaliased,
)
def _add_column(body: exp.Select, column: str, ctx: _Ctx, depth: int = 0) -> bool:
    """Add `column` to a step's SELECT list when that cannot change its rows or their meaning; True when the step has it.

    Safe cases: a plain filter/projection of one source (rows unchanged, any column of that source, whatever its
    level); a step grouped by an identifier and a column that is constant per patient (it joins the GROUP BY); a
    per-patient step that groups by an identifier and a 0/1 day-level flag from the data table (MAX = "ever"). A source
    step that lacks the column gets it first (up to a few hops). A daily measurement is never added to a step that
    already reduced the data to one row per patient: the model gets a precise message instead.
    """
    known = ctx.outputs(body)
    if known is None:
        return False
    if column in known:
        return True
    if depth > 4:
        return False
    sources = ctx.sources(body)
    if not sources:
        return False
    plain = _plain_projection(body) and len(sources) == 1
    for src in sources:
        have = ctx.provides(src, column)
        if have is None:
            continue
        if not have and src["kind"] == "step":
            if not (plain or (_constant_per_entity(column) and _keeps_entity_grain(body))):
                continue
            if not _add_column(ctx.steps[src["key"]], column, ctx, depth + 1):
                continue
            have = True
        if not have:
            continue
        reference = exp.column(column, table=None if src["bare"] else src["alias"])
        if plain:
            body.append("expressions", reference)
            return True
        if _constant_per_entity(column) and _keeps_entity_grain(body):
            body.append("expressions", reference)
            group = body.args.get("group")
            if group is not None and not group.args.get("all"):
                ordinal = any(isinstance(g, exp.Literal) and not g.is_string for g in group.expressions)
                group.append("expressions", exp.Literal.number(len(body.expressions)) if ordinal else reference.copy())
            return True
        if src["kind"] == "step" and _distinct_to_group(body, ctx.steps[src["key"]], column, reference, len(sources)):
            return True
        group = body.args.get("group")
        if (src["kind"] == "raw" and group is not None and _binary_day_flag(column) and _group_keys(body) is not None
                and any(_is_id(k) for k in _group_keys(body))
                and any(a.find_ancestor(exp.Select) is body for item in body.expressions for a in item.find_all(exp.AggFunc))):
            body.append("expressions", exp.alias_(exp.Max(this=reference), column))
            return True
    return False

def _distinct_to_group(body: exp.Select, source: exp.Select, column: str, reference: exp.Expression, sources: int) -> bool:
    """Turn `SELECT DISTINCT patient_id FROM runs` into `SELECT patient_id, MIN(col) AS col FROM runs GROUP BY patient_id`.

    Adding a column to a DISTINCT list would split a patient into one row per value of it, so it is refused. When the
    source step defines the column as MIN or MAX (a first day, a peak), taking that same aggregate per patient gives the
    one value per patient the author meant, and the rows are exactly the ones DISTINCT produced.
    """
    if body.args.get("distinct") is None or body.args.get("group") is not None or sources != 1 or body.args.get("joins"):
        return False
    if body.args.get("having") or body.args.get("qualify") is not None or any(body.find_all(exp.Window)):
        return False
    if any(a.find_ancestor(exp.Select) is body for item in body.expressions for a in item.find_all(exp.AggFunc)):
        return False
    if not any(_is_id(item.alias_or_name) for item in body.expressions):
        return False
    kind = None
    for item in source.expressions:
        if item.alias_or_name == column:
            target = item.this if isinstance(item, exp.Alias) else item
            kind = type(target) if isinstance(target, (exp.Min, exp.Max)) else None
            break
    if kind is None:
        return False
    keys = [_unaliased(item).copy() for item in body.expressions]
    body.set("distinct", None)
    body.append("expressions", exp.alias_(kind(this=reference.copy()), column))
    body.set("group", exp.Group(expressions=keys))
    return True

def _lookup_join(tree: exp.Expression, select: exp.Select, users: list[exp.Column], src: dict, column: str,
                 ctx: _Ctx) -> bool:
    """Read a patient or visit-level column through a one-row-per-patient lookup joined on the identifier.

    A step that carries only `patient_id` cannot be given the column when its own sources lack it. The lookup
    `SELECT patient_id, MAX(col) AS col FROM patients GROUP BY patient_id` has one row per patient, so a LEFT JOIN to it
    keeps every row the SELECT had and only adds the value (the column is constant within a patient).
    """
    if src["bare"] or column not in ctx.raw or not _constant_per_entity(column):
        return False
    entity = facts.entity()
    if entity is None or column == entity or ctx.provides(src, entity) is not True:
        return False
    taken = {t.alias_or_name for t in tree.find_all(exp.Table)} | {str(a.alias) for a in tree.find_all(exp.Subquery)}
    alias = f"lookup_{column}"
    while alias in taken:
        alias += "_"
    join = sqlglot.parse_one(
        f"SELECT 1 FROM x LEFT JOIN (SELECT {entity}, MAX({column}) AS {column} FROM {TABLE_NAME} GROUP BY {entity}) "
        f"AS {alias} ON {alias}.{entity} = {src['alias']}.{entity}", read="duckdb"
    ).args["joins"][0]
    select.append("joins", join)
    for use in users:
        if use.table == src["alias"] or not use.table:
            use.set("table", exp.to_identifier(alias))
    return True

def _join_patient_step(tree: exp.Expression, select: exp.Select, users: list[exp.Column], column: str, ctx: _Ctx,
                       sources: list[dict]) -> bool:
    """Bring in a column that another one-row-per-patient step outputs, by joining that step on the patient identifier.

    `cohort AS (SELECT patient_id, received_ventilation FROM patients ...)` reads a column the table does not have; an
    earlier step `patient_ventilation_status` (one row per patient, built from the same table) outputs it. A LEFT JOIN
    to that step on the identifier keeps every row this SELECT had (the step has one row per patient) and only adds
    the value, which is constant within a patient. Only when exactly one earlier step outputs the column, the step reads
    only the data table, and this SELECT is itself at one row per patient (or groups by the identifier).
    """
    entity = facts.entity()
    if entity is None or column == entity or not sources:
        return False
    holders = [s for s in sources if ctx.provides(s, entity) is True and not s["bare"]]
    if not holders:
        return False
    names = [name for name in ctx.steps if not name.startswith("@")]
    cte = select.find_ancestor(exp.CTE)
    limit = names.index(cte.alias_or_name) if cte is not None and cte.alias_or_name in names else len(names)
    found = []
    for name in names[:limit]:
        body = ctx.steps[name]
        known = ctx.outputs(body)
        if known is None or column not in known or entity not in known or not _one_row_per_entity(body):
            continue
        its = ctx.sources(body)
        if its and all(src["kind"] == "raw" for src in its):
            found.append(name)
    if len(found) != 1:
        return False
    if not (_one_row_per_entity(select) or _keeps_entity_grain(select)):
        return False
    taken = {t.alias_or_name for t in tree.find_all(exp.Table)} | {str(a.alias) for a in tree.find_all(exp.Subquery)}
    alias = f"link_{found[0]}"
    while alias in taken:
        alias += "_"
    holder = holders[0]
    join = sqlglot.parse_one(
        f"SELECT 1 FROM x LEFT JOIN {found[0]} AS {alias} ON {alias}.{entity} = {holder['alias']}.{entity}", read="duckdb"
    ).args["joins"][0]
    select.append("joins", join)
    reference = exp.column(column, table=alias)
    for use in users:
        use.replace(reference.copy())
    group = select.args.get("group")
    if group is not None and not group.args.get("all"):  # a bare select item next to the grouped identifier: constant per patient
        ordinal = any(isinstance(g, exp.Literal) and not g.is_string for g in group.expressions)
        if ordinal:
            for position, item in enumerate(select.expressions):
                target = item.this if isinstance(item, exp.Alias) else item
                if isinstance(target, exp.Column) and target.table == alias and target.name == column:
                    group.append("expressions", exp.Literal.number(position + 1))
                    break
        elif any(isinstance(item.this if isinstance(item, exp.Alias) else item, exp.Column)
                 and (item.this if isinstance(item, exp.Alias) else item).table == alias for item in select.expressions):
            group.append("expressions", reference.copy())
    return True

"""Repairs for columns dropped by an earlier query step."""
from __future__ import annotations

import re
from typing import Callable

import sqlglot
from sqlglot import exp

from ...tools.database import TABLE_NAME
from .. import facts
from .column_context import _Ctx, _join_equates, _own_columns
from .column_restoration import _add_column, _join_patient_step, _lookup_join
from .helpers import (
    _alias_targets,
    _constant_per_entity,
    _group_keys,
    _is_id,
    _join_on_identifier,
    _one_row_per_entity,
    _keeps_entity_grain,
    _plain_projection,
    _sources,
)
MAX_REPAIRS = 12

_MISSING = (
    re.compile(r"Column '([^']+)' could not be resolved"),
    re.compile(r"Unknown column: ([A-Za-z_][\w]*)"),
)

def missing_column(error: str | None) -> str | None:
    for pattern in _MISSING:
        found = pattern.search(error or "")
        if found:
            return found.group(1).split(".")[-1]
    return None

def _repair_once(tree: exp.Expression, column: str) -> bool:
    ctx = _Ctx(tree)
    steps = {name: body for name, body in ctx.steps.items() if not name.startswith("@")}
    elsewhere = _alias_targets(tree, {name: None for name in steps})
    for select in tree.find_all(exp.Select):
        users = _own_columns(select, column)
        if not users:
            continue
        sources = ctx.sources(select)
        by_alias = {src["alias"]: src for src in sources}
        declared = {t.alias_or_name for t in _sources(select)}
        moved = False
        remap: dict[str, dict] = {}
        for use in users:
            if use.table:
                src = by_alias.get(use.table)
                if src is not None and ctx.provides(src, column) is not False:
                    continue
                if src is None and use.table not in declared:
                    # an alias this SELECT never declares (`t1.x` where t1 names the same step elsewhere)
                    step = elsewhere.get(use.table)
                    here = [s["alias"] for s in sources if step and s["kind"] == "step" and s["key"] == step]
                    if len(here) == 1:
                        use.set("table", exp.to_identifier(here[0]))
                        moved = True
                        continue
                # read through an alias that is undeclared or does not hold the column: use the one source that does
                providers = [s for s in sources if s is not src and ctx.provides(s, column) is True]
                if len(providers) == 1 and not providers[0]["bare"]:
                    if src is None and use.table not in declared:
                        remap[use.table] = providers[0]
                    use.set("table", exp.to_identifier(providers[0]["alias"]))
                    moved = True
            else:
                providers = [s for s in sources if ctx.provides(s, column) is True]
                # sources joined on the patient identifier hold the same value of a per-patient column: either one is right
                steady = _join_on_identifier(select) and _constant_per_entity(column)
                providers.sort(key=lambda s: s["kind"] == "raw")  # prefer a step over the raw table
                self_join = sum(1 for s in providers if s["kind"] == "raw") > 1  # a daily table joined to itself: leave the hint
                if len(providers) > 1 and not self_join and (_join_equates(select, column) or steady) \
                        and not providers[0]["bare"]:
                    use.set("table", exp.to_identifier(providers[0]["alias"]))  # the join says they are equal
                    moved = True
        if remap:
            # an invented alias that stands for one real source here: every other column read through it goes there too
            for other in select.find_all(exp.Column):
                if other.table in remap and other.find_ancestor(exp.Select) is select \
                        and ctx.provides(remap[other.table], other.name) is True:
                    other.set("table", exp.to_identifier(remap[other.table]["alias"]))
        if moved:
            return True
        targets = []
        for use in users:
            if use.table and use.table in by_alias:
                targets.append(by_alias[use.table])
            elif not use.table:
                targets.extend(s for s in sources if s["kind"] == "step")
        for src in targets:
            if src["kind"] == "step" and ctx.provides(src, column) is False and _add_column(ctx.steps[src["key"]], column, ctx):
                return True
        for src in targets:
            if src["kind"] == "step" and ctx.provides(src, column) is False and _lookup_join(tree, select, users, src, column, ctx):
                return True
        if sources and not any(ctx.provides(s, column) is True for s in sources) \
                and _join_patient_step(tree, select, users, column, ctx, sources):
            return True
    return False

def _other_missing_columns(tree: exp.Expression, skip: set[str]) -> list[str]:
    """Columns that some SELECT reads from a WITH step (or derived table) that does not output them, in query order.

    The validator reports one unresolved column at a time. When that one cannot be restored safely, the others the
    query is also missing are still found here, so a column that can be restored is not left behind with it.
    """
    ctx = _Ctx(tree)
    found: list[str] = []
    for select in tree.find_all(exp.Select):
        sources = ctx.sources(select)
        by_alias = {src["alias"]: src for src in sources}
        for use in select.find_all(exp.Column):
            if use.find_ancestor(exp.Select) is not select or isinstance(use.this, exp.Star):
                continue
            name = use.name
            if name in skip or name in found:
                continue
            if use.table:
                src = by_alias.get(use.table)
                candidates = [src] if src is not None else []
            else:
                candidates = [s for s in sources if s["kind"] == "step"]
            if candidates and all(c["kind"] == "step" and ctx.provides(c, name) is False for c in candidates) \
                    and not any(s is not c and ctx.provides(s, name) is True for s in sources for c in candidates):
                found.append(name)
    return found

def repair_missing_columns(sql: str, validate: Callable[[str], dict], rename: Callable | None = None) -> tuple[str, dict]:
    """Return (sql, validation) after as many safe fixes as possible.

    Each pass handles one unresolved column: a step that dropped it gets it back, or, for a name that does not exist in
    the data, `rename` swaps in the one unambiguous real column. When something unfixable remains, the SQL and the
    error returned are the furthest point reached, so the model is told the problem that is actually left.
    """
    result = validate(sql)
    current = sql
    stuck: set[str] = set()  # columns that cannot be restored safely (a daily measure a per-patient step dropped)
    for _ in range(MAX_REPAIRS):
        column = missing_column(result.get("error")) if not result.get("valid") else None
        if column is None:
            break
        try:
            tree = sqlglot.parse_one(current, read="duckdb")
        except sqlglot.errors.SqlglotError:
            break
        if _repair_once(tree, column):
            candidate = tree.sql(dialect="duckdb", pretty=True)
        else:
            renamed = rename(current, column) if rename else None
            if renamed:
                candidate = renamed[0]
            else:
                # This one cannot be restored. Others the query is also missing may still be, so they are not left
                # behind with it; the unrestorable one stays in the error the model gets.
                stuck.add(column)
                candidate = None
                for other in _other_missing_columns(tree, stuck):
                    if _repair_once(tree, other):
                        candidate = tree.sql(dialect="duckdb", pretty=True)
                        break
                    stuck.add(other)
                if candidate is None:
                    break
        checked = validate(candidate)
        if checked.get("valid") or candidate != current:
            current, result = candidate, checked  # fixed, or one more place fixed (another column or another use of this one)
        else:
            break
    if result.get("valid") and current != sql:
        result = {**result, "sql": current, "repaired": True}
    elif stuck and not result.get("valid"):
        result = {**result, "unrestored": sorted(stuck)}
    return current, result

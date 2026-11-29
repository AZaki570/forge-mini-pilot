"""Repairs that read or aggregate generated patient-summary columns."""
from __future__ import annotations

import sqlglot
from sqlglot import exp

from ...tools.database import TABLE_NAME, read_data
from .. import facts
from .helpers import _bare_columns, _group_keys, _is_id, _join_on_identifier, _sources, _unaliased
def fix_summary_source(sql: str) -> str:
    """Read `patient_summary` when a SELECT needs columns that only it has and nothing that only `patients` has.

    The writer is given a code-built one-row-per-patient relation. A small model reads its columns (`ever_<flag>`,
    `stay_max_<col>`, `n_icu_days`) from `patients`, where they do not exist, or joins the two for no reason. When every
    column the SELECT reads is in patient_summary (so it needs no daily column of `patients`), the table it reads is
    swapped, or the pointless join dropped; nothing else changes. Applied to the SQL agent's queries only: the checker
    does not use this relation. Returns the SQL unchanged when the relation is off or any daily column is needed.
    """
    from ...tools.database import SUMMARY_TABLE, read_patient_summary

    try:
        summary = read_patient_summary()
    except Exception:
        return sql
    if summary is None:
        return sql
    summary_cols = {str(c) for c in summary.frame.columns}
    summary_only = summary_cols - {str(c) for c in read_data().columns}
    if not summary_only:
        return sql
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.SqlglotError:
        return sql
    changed = False
    for select in tree.find_all(exp.Select):
        tables = _sources(select)
        raw = [t for t in tables if t.name == TABLE_NAME and not t.args.get("db")]
        summ = [t for t in tables if t.name == SUMMARY_TABLE]
        others = [t for t in tables if t not in raw and t not in summ]
        if len(raw) != 1 or len(summ) > 1:
            continue
        raw_alias = raw[0].alias_or_name
        defined = {item.alias for item in select.expressions if isinstance(item, exp.Alias)}
        own = [c for c in select.find_all(exp.Column)
               if c.find_ancestor(exp.Select) is select and not isinstance(c.this, exp.Star)]
        reading = [c for c in own if not c.table or c.table in {raw_alias, *(t.alias_or_name for t in summ)}]
        if any(isinstance(item, exp.Star) or (isinstance(item, exp.Column) and isinstance(item.this, exp.Star))
               for item in select.expressions):
            continue
        needed = {c.name for c in reading if c.name not in defined or c.name in summary_cols}
        mine = {c.name for c in reading if c.table or not others}
        if not (needed & summary_only):
            continue  # nothing here needs the summary
        if not all(name in summary_cols for name in mine if name not in defined):
            continue  # a daily column of `patients` is read: the raw table is needed
        if summ:
            if not _join_on_identifier(select):
                continue
            sum_alias = summ[0].alias_or_name
            for c in own:
                if c.table == raw_alias:
                    c.set("table", exp.to_identifier(sum_alias))
            from_ = select.args.get("from") or select.args.get("from_")
            if from_ is not None and from_.this is raw[0]:
                from_.set("this", summ[0].copy())
                select.set("joins", [j for j in select.args.get("joins") or [] if j.this is not summ[0]])
            else:
                select.set("joins", [j for j in select.args.get("joins") or [] if j.this is not raw[0]])
        else:
            raw[0].set("this", exp.to_identifier(SUMMARY_TABLE))
        changed = True
    return tree.sql(dialect="duckdb", pretty=True) if changed else sql

_SUMMARY_PREFIXES = {"ever_": "MAX", "days_": "SUM"}

def summary_flag_expression(name: str) -> tuple[str, str] | None:
    """For `ever_<flag>` / `days_<flag>` (columns that exist only in patient_summary): (aggregate, flag column) when the
    flag is a daily 0/1 column of the daily table by the dictionary, else None. ever_ is MAX of the flag, days_ is SUM."""
    for prefix, aggregate in _SUMMARY_PREFIXES.items():
        if name.startswith(prefix):
            flag = name[len(prefix):]
            break
    else:
        return None
    raw = {str(c) for c in read_data().columns}
    if name in raw or flag not in raw or not facts.binary_day_flag(flag):
        return None
    return aggregate, flag

def fix_summary_aggregate_columns(sql: str) -> str:
    """`ever_<flag>` / `days_<flag>` read as plain columns of `patients` in a step grouped by the patient.

    Those columns belong to patient_summary. The model reads them from the daily table next to its own per-patient
    pivots, where they do not exist. In a step that already groups by the identifier the meaning is exact: ever_<flag>
    is MAX(flag) and days_<flag> is SUM(flag) per patient. The column is turned into that aggregate (keeping its name for
    the steps that read it) and leaves the GROUP BY. A column also used in WHERE, HAVING or ORDER BY of the same SELECT
    is left alone: the model gets the right expression in the error message instead.
    """
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.SqlglotError:
        return sql
    changed = False
    for select in tree.find_all(exp.Select):
        keys = _group_keys(select)
        group = select.args.get("group")
        if group is None or not keys or not any(_is_id(k) for k in keys):
            continue
        if not any(t.name == TABLE_NAME and not t.args.get("db") for t in _sources(select)):
            continue
        uses = [c for item in select.expressions for c in _bare_columns(select, item)]
        outside = {c.name for key in ("where", "having", "order", "qualify") if select.args.get(key) is not None
                   for c in select.args[key].find_all(exp.Column) if c.find_ancestor(exp.Select) is select}
        for name in sorted({c.name for c in uses}):
            facts = summary_flag_expression(name)
            if facts is None or name in outside:
                continue
            aggregate, flag = facts
            # the column leaves the GROUP BY: by name, or by the ordinal of the item that held it
            kept = []
            for g in group.expressions:
                if isinstance(g, exp.Column) and g.name == name:
                    continue
                if isinstance(g, exp.Literal) and not g.is_string and g.name.isdigit():
                    position = int(g.name) - 1
                    if 0 <= position < len(select.expressions):
                        target = _unaliased(select.expressions[position])
                        if isinstance(target, exp.Column) and target.name == name:
                            continue
                kept.append(g)
            if not kept:
                continue
            for item in list(select.expressions):
                for column in _bare_columns(select, item):
                    if column.name != name:
                        continue
                    call = exp.Max if aggregate == "MAX" else exp.Sum
                    replacement = call(this=exp.column(flag, table=column.table or None))
                    if item is column:  # a bare select item keeps its output name
                        position = select.expressions.index(item)
                        select.expressions[position] = exp.alias_(replacement, name)
                    else:
                        column.replace(replacement)
            group.set("expressions", kept)
            changed = True
    return tree.sql(dialect="duckdb", pretty=True) if changed else sql

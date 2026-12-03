"""Repairs for cohort flags and repeated patient-level attributes."""
from __future__ import annotations

import sqlglot
from sqlglot import exp

from ...tools.database import TABLE_NAME
from .. import facts
from .helpers import _sources, _steps

def _is_zero_one_flag(expression: exp.Expression) -> bool:
    """MAX/MIN(CASE WHEN ... THEN 1 ELSE 0 END), the per-entity 0/1 flag."""
    if not isinstance(expression, (exp.Max, exp.Min)):
        return False
    case = expression.find(exp.Case)
    if case is None or len(case.args.get("ifs") or []) != 1:
        return False
    then = case.args["ifs"][0].args.get("true")
    other = case.args.get("default")
    return isinstance(then, exp.Literal) and then.name == "1" and isinstance(other, exp.Literal) and other.name == "0"

def condition_is_applied(tree: exp.Expression, expression: exp.Expression, own_alias: str | None = None) -> bool:
    """True when `expression` (a flag's defining MAX/MIN(CASE ...)) is itself written in a WHERE, HAVING or JOIN ON.

    A step can apply its flag without naming the alias: `... AS met ... HAVING MAX(CASE WHEN ... END) = 1`. The
    condition is then used, so the flag is not "computed and forgotten".
    """
    target = expression.sql(dialect="duckdb")
    inner = _case_condition(expression)
    for clause in tree.find_all(exp.Where, exp.Having, exp.Join):
        part = clause.args.get("on") if isinstance(clause, exp.Join) else clause.this
        if part is None:
            continue
        for node in part.find_all(type(expression)):
            if node.sql(dialect="duckdb") == target:
                return True
        if inner is not None and _tests_same_condition(part, inner):
            return True
    return False

def _case_condition(expression: exp.Expression) -> str | None:
    """The condition of an aggregate's single-branch CASE (`MAX(CASE WHEN c THEN 1 ELSE 0 END)` gives c), else None."""
    case = expression.find(exp.Case)
    if case is None or len(case.args.get("ifs") or []) != 1:
        return None
    return case.args["ifs"][0].this.sql(dialect="duckdb")

_EVER_HELD = {exp.GT: {"0"}, exp.GTE: {"1"}, exp.EQ: {"1"}, exp.NEQ: {"0"}}

_EVER_HELD_FLIPPED = {exp.LT: {"0"}, exp.LTE: {"1"}, exp.EQ: {"1"}, exp.NEQ: {"0"}}

def _tests_same_condition(part: exp.Expression, condition: str) -> bool:
    """True when `part` holds `<aggregate over CASE WHEN condition ...> > 0` (or >= 1, = 1, <> 0), whichever aggregate.

    `HAVING SUM(CASE WHEN ventilated THEN 1 ELSE 0 END) > 0` applies the same cohort as the flag
    `MAX(CASE WHEN ventilated THEN 1 ELSE 0 END)`: both keep the patients for whom the condition held on some day.
    """
    for aggregate in part.find_all(exp.AggFunc):
        if aggregate.find_ancestor(exp.Window) is not None or _case_condition(aggregate) != condition:
            continue
        parent = aggregate.parent
        while isinstance(parent, exp.Paren):
            aggregate, parent = parent, parent.parent
        for table, flipped in ((_EVER_HELD, False), (_EVER_HELD_FLIPPED, True)):
            for kind, literals in table.items():
                if not isinstance(parent, kind):
                    continue
                own, other = (parent.expression, parent.this) if flipped else (parent.this, parent.expression)
                if own is aggregate and isinstance(other, exp.Literal) and not other.is_string and other.name in literals:
                    return True
    return False

def apply_unused_flag(sql: str, question: str | None = None) -> str:
    """Filter on a 0/1 cohort flag that a WITH step computes and nothing reads.

    The model writes the condition into a flag, then forgets `WHERE flag = 1`, so the answer covers everyone. The only
    reason to compute a flag nobody reads is to apply it, so the step that reads that WITH step gets the filter.

    Not done when the flag could instead be a MEASURE the question asks for (for example "percent with a ratio below
    100"): filtering on a measure would turn the percentage into 100. A cohort flag combines several conditions; a flag
    that tests a single column, or reads a column the question asks to report, is left to the grain guard. Without a
    question nothing is changed.
    """
    if not question:
        return sql
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
        from llm_checker.agent import _question_measures
    except (sqlglot.errors.SqlglotError, ImportError):
        return sql
    if any(isinstance(star, exp.Star) and star.find_ancestor(exp.Count) is None for star in tree.find_all(exp.Star)):
        return sql
    try:
        levels = {name: lvl for name, lvl in facts.roles.levels_for(*facts._active()).items() if lvl}
        measure_columns = {c for _, columns, _alt, _end in _question_measures(question.lower(), levels) for c in columns}
    except Exception:
        return sql
    read = {column.name for column in tree.find_all(exp.Column)}
    changed = False
    for name, cte in _steps(tree).items():
        body = cte.this
        if not isinstance(body, exp.Select):
            continue
        for item in body.expressions:
            if not (isinstance(item, exp.Alias) and _is_zero_one_flag(item.this)) or item.alias in read:
                continue
            if condition_is_applied(tree, item.this):
                continue
            used = {c.name for c in item.this.find_all(exp.Column)}
            if len(used) < 2 or used & measure_columns:
                continue
            readers = [
                select for select in tree.find_all(exp.Select)
                if any(isinstance(src, exp.Table) and src.name == name for src in _sources(select))
            ]
            if len(readers) != 1:
                continue
            reader = readers[0]
            source = next(src for src in _sources(reader) if src.name == name)
            condition = exp.EQ(this=exp.column(item.alias, table=source.alias_or_name), expression=exp.Literal.number(1))
            where = reader.args.get("where")
            reader.set("where", exp.Where(this=exp.and_(where.this, condition) if where is not None else condition))
            changed = True
    return tree.sql(dialect="duckdb", pretty=True) if changed else sql

_AVERAGING = (exp.Avg, exp.Sum, exp.Median, exp.Stddev, exp.Variance, exp.Quantile, exp.Min, exp.Max)

def _constant_set() -> tuple[str | None, set[str]]:
    """The identifier column and every column the dictionary says never changes within a patient (Patient or Visit level,
    plus identifiers). Nothing is inferred from the rows."""
    entity = facts.entity()
    if entity is None:
        return None, set()
    constant = {name for name, lvl in facts.levels().items() if lvl in {"patient", "visit"}} | set(facts.identifiers())
    return entity, constant

def fix_repeated_attributes(sql: str) -> str:
    """Average (or sum, median, spread) of patient-level columns straight off the daily table: one row per patient first.

    With one row per day, `SELECT sex, AVG(age_years) FROM patients GROUP BY sex` weights every patient by the number
    of days they stayed. When a SELECT reads the raw table directly, aggregates only with AVG/SUM/MEDIAN/..., and every
    column it uses never changes within a patient, the table is wrapped in
    `(SELECT DISTINCT patient_id, <those columns> FROM patients)`. Nothing else changes, so the result is exactly the
    one-row-per-patient average that was meant. A select that counts rows, uses a daily column, joins another source or
    already reduces to one row per patient is left alone.
    """
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
        entity, constant = _constant_set()
    except sqlglot.errors.SqlglotError:
        return sql
    except Exception:
        return sql
    if entity is None:
        return sql
    changed = False
    for select in list(tree.find_all(exp.Select)):
        if select.args.get("distinct") or select.args.get("joins"):
            continue
        from_ = select.args.get("from") or select.args.get("from_")
        table = from_.this if from_ is not None else None
        if not (isinstance(table, exp.Table) and table.name == TABLE_NAME and not table.args.get("db")):
            continue
        group = select.args.get("group")
        if group is not None and any(c.name == entity for c in group.find_all(exp.Column)):
            continue  # already one row per patient
        aggregates = [a for a in select.find_all(exp.AggFunc) if a.find_ancestor(exp.Select) is select]

        def counts_patients(a: exp.Expression) -> bool:
            """COUNT(DISTINCT patient_id): the same number before and after the wrapper, so it may sit beside the averages."""
            return (isinstance(a, exp.Count) and isinstance(a.this, exp.Distinct)
                    and {c.name for c in a.find_all(exp.Column)} == {entity})

        if not aggregates or not all(isinstance(a, _AVERAGING) or counts_patients(a) for a in aggregates):
            continue  # COUNT(*) or anything else may legitimately count days
        if not any(isinstance(a, _AVERAGING) for a in aggregates):
            continue  # only a distinct count of patients: nothing to weight
        if any(isinstance(w, exp.Window) and w.find_ancestor(exp.Select) is select for w in select.find_all(exp.Window)):
            continue
        used = {c.name for c in select.find_all(exp.Column) if c.find_ancestor(exp.Select) is select}
        # ORDER BY / HAVING may name an output alias (`ORDER BY average_x DESC`): that is not a column of the table
        aliases = {e.alias for e in select.expressions if isinstance(e, exp.Alias)} - (constant | {entity})
        used -= aliases
        if not used or not used <= (constant | {entity}):
            continue  # a daily column (or an unknown one) is involved: not a pure patient-level summary
        # nested subqueries inside this select are handled on their own turn
        columns = [entity] + sorted(used - {entity})
        inner = sqlglot.parse_one(f"SELECT DISTINCT {', '.join(columns)} FROM {TABLE_NAME}", read="duckdb")
        alias = table.alias or table.name
        table.replace(exp.Subquery(this=inner, alias=exp.TableAlias(this=exp.to_identifier(alias))))
        changed = True
    return tree.sql(dialect="duckdb", pretty=True) if changed else sql

"""Repairs for aggregate expressions that violate patient grain or grouping rules."""
from __future__ import annotations

import sqlglot
from sqlglot import exp

from .helpers import (
    _bare_columns,
    _column_facts,
    _constant_per_entity,
    _day_level,
    _is_aggregate_item,
    _group_keys,
    _is_id,
    _keeps_entity_grain,
    _one_row_per_entity,
    _sources,
    _steps,
    _unaliased,
    logger,
)
def _step_constant_columns(select: exp.Select, tree: exp.Expression, grouped: set[str]) -> set[str]:
    """Columns that cannot vary inside this SELECT's groups because their step is already grouped by those groups.

    A step grouped by K holds one row per K, so each of its other columns has one value per K. A SELECT that reads
    that step and groups by K (or by more) therefore sees a single value of every such column in each of its groups,
    and listing the column in the GROUP BY changes no row. A step with aggregates and no GROUP BY holds one row, so all
    its columns are constant. A step that only passes columns on from such a step (a plain projection) keeps them
    constant. ROLLUP, CUBE, GROUPING SETS and GROUP BY ALL steps are not judged.
    """
    steps = _steps(tree)
    found: set[str] = set()
    for src in _sources(select):
        step = steps.get(src.name)
        body = step.this if step is not None else None
        if isinstance(body, exp.Select):
            found |= _constant_outputs(body, tree, steps, grouped, 0)
    return found

def _constant_outputs(body: exp.Select, tree: exp.Expression, steps: dict, grouped: set[str], depth: int) -> set[str]:
    keys = _group_keys(body)
    if keys is None:
        return set()
    aggregated = any(a.find_ancestor(exp.Select) is body and a.find_ancestor(exp.Window) is None
                     for item in body.expressions for a in item.find_all(exp.AggFunc))
    if not keys:
        if aggregated and body.args.get("group") is None:  # one row in all
            return {item.alias_or_name for item in body.expressions}
        return _passed_through(body, tree, steps, grouped, depth)
    key_outputs = [item.alias_or_name for item in body.expressions
                   if not any(True for _ in item.find_all(exp.AggFunc))
                   and {c.name for c in item.find_all(exp.Column)} <= keys]
    represented = {c.name for item in body.expressions if item.alias_or_name in key_outputs
                   for c in item.find_all(exp.Column)}
    if not key_outputs or not keys <= represented:
        return set()  # a group key that is not selected: the step's rows are not one per visible key
    # Grouping by the identifier alone is as fine as grouping by it plus the patient-level columns the step also
    # grouped by (the usual `GROUP BY patient_id, in_hospital_death, hospital_length_of_stay_days`): one row per
    # patient either way, so every other output of the step (an aggregate alias such as flag_days included) has one
    # value per patient.
    identifiers = [name for name in key_outputs if _is_id(name)]
    by_identifier = bool(identifiers) and set(identifiers) <= grouped and all(
        _constant_per_entity(name) for name in key_outputs if name not in identifiers)
    if set(key_outputs) <= grouped or by_identifier:
        return {item.alias_or_name for item in body.expressions}
    return set()

def _passed_through(body: exp.Select, tree: exp.Expression, steps: dict, grouped: set[str], depth: int) -> set[str]:
    """Outputs of a plain projection (no grouping, aggregate, DISTINCT or join) that are columns of the one step it reads,
    and that are constant there: they stay constant here, under the name they are selected as."""
    if depth >= 6 or body.args.get("distinct") or body.args.get("joins") or body.args.get("group") is not None:
        return set()
    sources = _sources(body)
    if len(sources) != 1 or sources[0].name not in steps:
        return set()
    upstream = steps[sources[0].name].this
    if not isinstance(upstream, exp.Select):
        return set()
    inner = _constant_outputs(upstream, tree, steps, grouped, depth + 1)
    if not inner:
        return set()
    passed: set[str] = set()
    for item in body.expressions:
        target = item.this if isinstance(item, exp.Alias) else item
        if isinstance(target, exp.Column) and target.name in inner:
            passed.add(item.alias_or_name)
    return passed

def _drop_unused_items(select: exp.Select, tree: exp.Expression, varying: set[str]) -> bool:
    """Drop select items of a WITH step (or derived table) that vary within a patient and that nothing reads.

    A per-patient step sometimes selects daily flags it never uses (`CASE WHEN lactate > 4 ... AS abnormal_lactate`):
    they cannot be grouped, and DuckDB rejects the step. Nothing downstream reads them, so the step is as meant
    without them. Never done for the final SELECT (its columns are the answer), when a later step uses `*`, or when the
    item's output name is read anywhere else (including the same SELECT's HAVING / ORDER BY / QUALIFY).
    Ordinals in a numbered GROUP BY are renumbered for the items that moved up.
    """
    if select.find_ancestor(exp.CTE) is None and select.find_ancestor(exp.Subquery) is None:
        return False
    if any(isinstance(star, exp.Star) and star.find_ancestor(exp.Count) is None for star in tree.find_all(exp.Star)):
        return False
    read: set[str] = set()
    for column in tree.find_all(exp.Column):
        if column.find_ancestor(exp.Select) is not select:
            read.add(column.name)
    for key in ("having", "order", "qualify"):
        part = select.args.get(key)
        if part is not None:
            read.update(c.name for c in part.find_all(exp.Column))
    group = select.args.get("group")
    ordinals = []
    if group is not None:
        for g in group.expressions:
            if isinstance(g, exp.Literal) and not g.is_string and g.name.isdigit():
                ordinals.append(int(g.name))
            else:
                read.update(c.name for c in g.find_all(exp.Column))
    doomed = []
    for position, item in enumerate(select.expressions):
        names = {c.name for c in _bare_columns(select, item)}
        if not names & varying or (position + 1) in ordinals:
            continue
        if item.alias_or_name in read or _is_aggregate_item(select, item):
            continue
        doomed.append(position)
    if not doomed or len(doomed) >= len(select.expressions):
        return False
    gone = set(doomed)
    select.set("expressions", [item for position, item in enumerate(select.expressions) if position not in gone])
    if ordinals and group is not None:
        group.set("expressions", [
            exp.Literal.number(int(g.name) - sum(1 for d in doomed if d + 1 < int(g.name)))
            if isinstance(g, exp.Literal) and not g.is_string and g.name.isdigit() else g
            for g in group.expressions
        ])
    return True

def fix_ungrouped(sql: str, _again: bool = True) -> str:
    """Group every bare select item next to an aggregate, but only when that cannot change the rows.

    DuckDB rejects `SELECT patient_id, MAX(x) FROM t` and `SELECT a, b, MAX(x) ... GROUP BY a`. When every bare
    column is constant for the entity (an identifier or a patient or visit-level column) and the step is grouped by an
    identifier, adding the column to the GROUP BY is exactly what the author meant. Anything else (a daily measure, a
    group coarser than one patient, ROLLUP, CUBE, GROUPING SETS, GROUP BY ALL) is left alone.
    """
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.SqlglotError:
        return sql
    changed = dropped = False
    for select in tree.find_all(exp.Select):
        items = select.expressions
        aggregated = any(
            a.find_ancestor(exp.Select) is select and a.find_ancestor(exp.Window) is None
            for item in items for a in item.find_all(exp.AggFunc)
        )
        group = select.args.get("group")
        if not aggregated and group is None:
            continue
        if group is not None and _group_keys(select) is None:
            continue  # ALL, ROLLUP, CUBE or GROUPING SETS: adding items would change the rows
        bare = [(i, _bare_columns(select, item)) for i, item in enumerate(items)]
        bare = [(i, cols) for i, cols in bare if cols]
        if not bare:
            continue
        grouped_sql: set[str] = set()
        grouped_names: set[str] = set()
        ordinal = False
        for g in (group.expressions if group is not None else []):
            if isinstance(g, exp.Literal) and not g.is_string and g.name.isdigit():
                ordinal = True
                position = int(g.name) - 1
                if 0 <= position < len(items):
                    target = _unaliased(items[position])
                    grouped_sql.add(target.sql(dialect="duckdb"))
                    grouped_names.update(c.name for c in target.find_all(exp.Column))
            else:
                grouped_sql.add(g.sql(dialect="duckdb"))
                if isinstance(g, exp.Column):
                    grouped_names.add(g.name)
        # A per-patient step that selects a 0/1 day-level flag (ventilated on a day) beside its patient columns means
        # "ever": take MAX per patient instead of refusing the whole step because the flag varies by day.
        levels, kinds = _column_facts()
        if group is not None and levels and any(_is_id(k) for k in (_group_keys(select) or ())):
            for i, item in enumerate(list(items)):
                target = item.this if isinstance(item, exp.Alias) else item
                if not isinstance(target, exp.Column) or kinds.get(target.name) != "binary" or not _day_level(target.name, levels):
                    continue
                if _unaliased(item).sql(dialect="duckdb") in grouped_sql or target.name in grouped_names:
                    continue
                elsewhere = [c for part in (select.args.get("having"), select.args.get("order")) if part is not None
                             for c in part.find_all(exp.Column) if c.name == target.name]
                if elsewhere:
                    continue
                select.expressions[i] = exp.alias_(exp.Max(this=target.copy()), item.alias_or_name)
                changed = True
            items = select.expressions
            bare = [(i, _bare_columns(select, item)) for i, item in enumerate(items)]
            bare = [(i, cols) for i, cols in bare if cols]
        missing = [
            (i, cols) for i, cols in bare
            if _unaliased(items[i]).sql(dialect="duckdb") not in grouped_sql
            and not all(c.name in grouped_names for c in cols)
        ]
        if not missing:
            continue
        # Columns of a step that is itself grouped by the key this SELECT groups by are constant in every group.
        candidate = grouped_names | ({c.name for _, cols in bare for c in cols} if group is None else set())
        from_steps = _step_constant_columns(select, tree, candidate)
        unsafe = sorted({c.name for _, cols in missing for c in cols
                         if c.name not in from_steps and not _constant_per_entity(c.name)})
        all_from_steps = all(c.name in from_steps for _, cols in missing for c in cols)
        if unsafe:
            if _again and group is not None and _drop_unused_items(select, tree, set(unsafe)):
                logger.info("REPAIR | dropped unused select items that vary within a patient: %s", ", ".join(unsafe))
                changed = dropped = True
                continue
            logger.info("REPAIR | left ungrouped, these columns vary within a patient: %s", ", ".join(unsafe))
            continue
        if all_from_steps:
            pass  # functionally dependent on the group (or the step's own key): adding it cannot change a row
        elif group is None:
            # The new GROUP BY is made of the bare items: safe when an identifier is among them, or when the step
            # reads only steps that already hold one row per patient (grouping them by a patient column is the point).
            steps = _steps(tree)
            reads_patient_rows = bool(_sources(select)) and all(
                src.name in steps and isinstance(steps[src.name].this, exp.Select) and _one_row_per_entity(steps[src.name].this)
                for src in _sources(select)
            )
            if not reads_patient_rows and not any(_is_id(c.name) for _, cols in bare for c in cols):
                continue
        elif not _keeps_entity_grain(select):
            continue
        new = [exp.Literal.number(i + 1) if ordinal else _unaliased(items[i]) for i, _ in missing]
        if group is None:
            select.set("group", exp.Group(expressions=new))
        else:
            for expression in new:
                group.append("expressions", expression)
        changed = True
    if not changed:
        return sql
    rewritten = tree.sql(dialect="duckdb", pretty=True)
    # What was left after dropping the unused items still needs its patient-level columns grouped: judge it again.
    return fix_ungrouped(rewritten, _again=False) if dropped else rewritten

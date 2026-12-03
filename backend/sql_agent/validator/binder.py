"""Names and binder-level mistakes small models make, and what to tell them (or fix) about each.

Three things live here:
- a did-you-mean for a column that is not in the dataset (`suggest_columns`), and the one rename that is safe to do
  automatically (`rename_unknown_column`),
- structural errors DuckDB would raise at execution (window or aggregate in WHERE, nested aggregates) reported at
  validation time with the fix spelled out (`structure_error`), and the one of them that has a meaning-preserving fix
  (`fix_window_where`: a WHERE made only of window predicates is a QUALIFY),
- plain-language advice for DuckDB's own Binder/Catalog messages (`duckdb_hint`).
"""
from __future__ import annotations

import difflib
import re

import sqlglot
from sqlglot import exp

from ..tools.database import TABLE_NAME, read_data

_PREFIXES = ("highest", "lowest", "max", "min", "maximum", "minimum", "peak", "worst", "top", "bottom")
_REAL_HEADS = ("highest", "lowest")
AUTO_RATIO = 0.9


def _split(name: str) -> tuple[str, str]:
    head, _, rest = name.lower().partition("_")
    return head, rest


def real_columns() -> list[str]:
    return [str(c) for c in read_data().columns]


_UNIT_TOKENS = {"mmhg", "mg", "dl", "ml", "pct", "mmol", "l", "k", "ul", "bpm", "c", "g", "per", "min", "days", "day"}


def _edit_distance(a: str, b: str, limit: int = 2) -> int:
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def exact_variant(name: str, columns: list[str]) -> str | None:
    """The one real column an invented name is a mechanical slip of, or None when there is none or more than one.

    Slips covered: a repeated trailing token (x_mmhg_mmhg), highest_ and lowest_ swapped, a unit suffix left off or added,
    singular for plural, and a one or two letter typo in a long name. Every rule has to point at the same single column.
    """
    by_lower = {c.lower(): c for c in columns}
    low = name.lower()
    if low in by_lower:
        return None
    tokens = low.split("_")
    found: set[str] = set()

    def hit(candidate: str) -> None:
        if candidate in by_lower and candidate != low:
            found.add(by_lower[candidate])

    collapsed = [t for i, t in enumerate(tokens) if i == 0 or t != tokens[i - 1]]
    hit("_".join(collapsed))
    for size in (2, 3):  # a repeated unit phrase: x_mg_dl_mg_dl
        if len(tokens) > 2 * size and tokens[-size:] == tokens[-2 * size:-size]:
            hit("_".join(tokens[:-size]))
    swap = {"highest": "lowest", "lowest": "highest"}
    if tokens[0] in swap:
        hit("_".join([swap[tokens[0]], *tokens[1:]]))
        hit("_".join([swap[tokens[0]], *collapsed[1:]]))
    if tokens[-1] in _UNIT_TOKENS and len(tokens) > 2:
        hit("_".join(tokens[:-1]))
    longer = [c for c in by_lower if c.startswith(low + "_") and set(c[len(low) + 1:].split("_")) <= _UNIT_TOKENS | {"mmol", "k"}]
    if len(longer) == 1:
        found.add(by_lower[longer[0]])
    if low.endswith("s"):
        hit(low[:-1])
    else:
        hit(low + "s")
    if len(low) >= 8:
        close = [c for c in by_lower if _edit_distance(low, c) <= 2 and len(c.split("_")) == len(tokens)]
        if len(close) == 1:
            found.add(by_lower[close[0]])
    return next(iter(found)) if len(found) == 1 else None


def suggest_columns(name: str, columns: list[str] | None = None) -> tuple[list[str], str | None]:
    """(suggestions, auto) for a column that does not exist. `auto` is set only for an unambiguous near match.

    Unambiguous means: exactly one real column with an identical, specific (8+ characters) suffix after a
    highest_/lowest_/max_/min_ style prefix swap, or the same prefix and a near-identical name (similarity >= 0.9). Anything else is a hint.
    """
    columns = columns if columns is not None else real_columns()
    by_lower = {c.lower(): c for c in columns}
    low = name.lower()
    if low in by_lower:
        return [], None
    head, rest = _split(low)
    out: list[str] = []
    auto: str | None = exact_variant(low, columns)
    if auto:
        out.append(auto)
    if rest and head in _PREFIXES:
        same_suffix = [c for c in columns if _split(c)[1] == rest and _split(c)[0] in _REAL_HEADS]
        out += same_suffix
        # the suffix is identical (similarity 1.0) and long enough to be specific; highest_ vs lowest_ alone scores ~0.85
        if len(same_suffix) == 1 and len(rest) >= 8:
            auto = same_suffix[0]
    close = [by_lower[c] for c in difflib.get_close_matches(low, list(by_lower), n=3, cutoff=0.75)]
    if auto is None:
        strong = [c for c in close if difflib.SequenceMatcher(None, low, c.lower()).ratio() >= AUTO_RATIO]
        if len(strong) == 1 and _split(strong[0])[0] == head and not out:
            auto = strong[0]
    out += close
    if len(rest) >= 4:
        out += [c for c in columns if rest in c.lower()][:3]
    seen: set[str] = set()
    ordered = [c for c in out if not (c in seen or seen.add(c))]
    return ordered[:4], auto


def defined_names(tree: exp.Expression) -> set[str]:
    """Every name the query itself defines (select aliases, WITH steps, table/subquery aliases and their columns)."""
    names: set[str] = set()
    for node in tree.find_all(exp.Alias):
        names.add(node.alias.lower())
    for node in tree.find_all(exp.CTE):
        names.add(node.alias_or_name.lower())
    for node in tree.find_all(exp.TableAlias):
        names.add(node.name.lower())
        names.update(c.name.lower() for c in node.columns)
    return names


def unknown_column_hint(sql: str, column: str) -> str | None:
    """Did-you-mean text when `column` is neither a dataset column nor defined by the query, else None."""
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.SqlglotError:
        return None
    if column.lower() in {c.lower() for c in real_columns()} or column.lower() in defined_names(tree):
        return None
    from .repair import summary_flag_expression

    summary = summary_flag_expression(column)
    if summary is not None:
        aggregate, flag = summary
        return (
            f" `{column}` is a column of the one-row-per-patient relation `patient_summary`, not of `{TABLE_NAME}`. "
            f"From `{TABLE_NAME}`, in a step grouped by patient_id, write `{aggregate}({flag}) AS {column}` "
            f"({'any day' if aggregate == 'MAX' else 'number of days'} the flag was 1), or read `{column}` from "
            "patient_summary when the query needs no daily column."
        )
    suggestions, auto = suggest_columns(column)
    if suggestions:
        listed = ", ".join(f"`{s}`" for s in suggestions)
        return (
            f" `{column}` is not a column of `{TABLE_NAME}`. Did you mean {listed}? Use only real column names "
            "(extremes are named by direction, e.g. lowest_* for minimums and highest_* for maximums; there is no "
            "max_* or min_* column)."
        )
    return (
        f" `{column}` is not a column of `{TABLE_NAME}` and nothing similar exists. Pick the closest real column from "
        "the dictionary instead of inventing one, or say the data cannot answer it."
    )


def rename_unknown_column(sql: str, column: str) -> tuple[str, str] | None:
    """Rename every use of an unknown column to its one unambiguous near match. (new_sql, real_name) or None."""
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.SqlglotError:
        return None
    if column.lower() in {c.lower() for c in real_columns()} or column.lower() in defined_names(tree):
        return None  # the query defines that name itself, so it is not a typo for a dataset column
    _, auto = suggest_columns(column)
    if auto is None:
        return None
    for select in tree.find_all(exp.Select):
        names = [item.alias_or_name.lower() for item in select.expressions]
        if auto.lower() in names and column.lower() in {c.name.lower() for item in select.expressions for c in item.find_all(exp.Column)}:
            return None  # the real column is already selected here: renaming would make two outputs with one name
        for item in select.expressions:
            used = {c.name.lower() for c in item.find_all(exp.Column)}
            if column.lower() in used and auto.lower() in used:
                return None  # `highest_x - lowest_x` would become `highest_x - highest_x`, a silent zero
    hit = False
    for node in tree.find_all(exp.Column):
        if node.name.lower() == column.lower():
            node.set("this", exp.to_identifier(auto))
            hit = True
    return (tree.sql(dialect="duckdb", pretty=True), auto) if hit else None


# --- structural errors --------------------------------------------------------------------------------------


def _own(node: exp.Expression, select: exp.Select) -> bool:
    return node.find_ancestor(exp.Select) is select


def _conjuncts(cond: exp.Expression) -> list[exp.Expression]:
    if isinstance(cond, exp.Paren) and isinstance(cond.this, exp.And):
        return _conjuncts(cond.this)
    if isinstance(cond, exp.And):
        return _conjuncts(cond.left) + _conjuncts(cond.right)
    return [cond]


def _windows_in(node: exp.Expression, select: exp.Select) -> list[exp.Window]:
    return [w for w in node.find_all(exp.Window) if _own(w, select)]


def structure_error(sql: str) -> str | None:
    """A message for the errors DuckDB raises at execution that are visible in the syntax tree, else None."""
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.SqlglotError:
        return None
    for select in tree.find_all(exp.Select):
        where = select.args.get("where")
        if where is not None:
            if _windows_in(where, select):
                return (
                    "A window function (OVER) cannot be used in WHERE. Compute it in a WITH step or subquery and "
                    "filter in the outer query, or put the condition in QUALIFY (e.g. `QUALIFY ROW_NUMBER() OVER "
                    "(PARTITION BY patient_id ORDER BY icu_day) = 1`)."
                )
            if any(_own(a, select) and a.find_ancestor(exp.Window) is None for a in where.find_all(exp.AggFunc)):
                return (
                    "An aggregate (SUM/AVG/COUNT/MAX/...) cannot be used in WHERE. Filter groups with HAVING, or "
                    "compute the aggregate in a WITH step (one row per patient or group) and join/filter on it."
                )
        for agg in select.find_all(exp.AggFunc):
            if not _own(agg, select):
                continue
            outer = agg.find_ancestor(exp.AggFunc, exp.Select)
            # `SUM(COUNT(*)) OVER ()` is a window function over an aggregate (the usual "share of the total" idiom):
            # DuckDB runs it, so only a plain aggregate inside an aggregate is an error.
            if isinstance(outer, exp.AggFunc) and isinstance(outer.parent, exp.Window) and outer.parent.this is outer:
                continue
            if isinstance(outer, exp.AggFunc) and _own(outer, select):
                return (
                    f"Aggregates cannot be nested ({outer.sql(dialect='duckdb')[:60]}). Compute the inner aggregate "
                    "in a WITH step (e.g. one row per patient), then aggregate that step's column."
                )
        for window in select.find_all(exp.Window):
            if not _own(window, select):
                continue
            outer = window.find_ancestor(exp.AggFunc, exp.Select)
            if isinstance(outer, exp.AggFunc) and _own(outer, select):
                return (
                    "A window function cannot be inside an aggregate. Compute the window in a WITH step first, then "
                    "aggregate its output column in the next step."
                )
    return None


def fix_window_where(sql: str) -> str:
    """WHERE made only of window predicates becomes QUALIFY (same rows; windows are computed before QUALIFY).

    A WHERE that mixes plain and window predicates is left alone: filtering before or after the window is a choice
    the author has to make (it changes the window's frame of rows), so it only gets an error message.
    """
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.SqlglotError:
        return sql
    changed = False
    for select in tree.find_all(exp.Select):
        where = select.args.get("where")
        if where is None or select.args.get("group") is not None or select.args.get("having") is not None:
            continue
        parts = _conjuncts(where.this)
        if not all(_windows_in(p, select) for p in parts):
            continue
        if any(a for a in where.find_all(exp.AggFunc) if _own(a, select) and a.find_ancestor(exp.Window) is None):
            continue
        cond = where.this.copy()
        existing = select.args.get("qualify")
        if existing is not None:
            cond = exp.And(this=existing.this.copy(), expression=exp.Paren(this=cond))
        select.set("where", None)
        select.set("qualify", exp.Qualify(this=cond))
        changed = True
    return tree.sql(dialect="duckdb", pretty=True) if changed else sql


# --- hints for DuckDB's own messages ------------------------------------------------------------------------

_RULES: tuple[tuple[re.Pattern, str], ...] = tuple(
    (re.compile(p, re.I), h)
    for p, h in (
        (r"WHERE clause cannot contain window", "Put the window function in a WITH step and filter in the outer query, or use QUALIFY."),
        (r"WHERE clause cannot contain aggregates", "Use HAVING for conditions on aggregates, or compute the aggregate in a WITH step first."),
        (r"GROUP BY clause cannot contain aggregates", "Group by the raw column; aggregate in the select list, or compute the aggregate in a WITH step first."),
        (r"aggregate function calls cannot be nested", "Compute the inner aggregate in a WITH step (one row per patient), then aggregate its column."),
        (r"aggregate function calls cannot contain window", "Compute the window function in a WITH step first, then aggregate its output column."),
        (r"Ambiguous reference to column name", "Qualify the column with its table alias (a.col) everywhere it appears after a JOIN or a self-join."),
        (r"duplicate alias", "Each table in FROM/JOIN needs its own alias; rename one of them and update its references."),
        (r"must appear in the GROUP BY clause", "Add that column to GROUP BY, or wrap it in an aggregate (MAX/MIN/ANY_VALUE). With HAVING and no GROUP BY every select item must be an aggregate."),
        (r"aliases cannot be used as part of an expression in the GROUP BY", "Repeat the full expression in GROUP BY (or group by the alias alone, or by ordinal)."),
        (r"at least one window function must appear", "QUALIFY needs a window function; use WHERE/HAVING for plain conditions."),
        (r"Table with name \S+ does not exist", f"The only table is `{TABLE_NAME}`; a WITH step must be defined before it is read."),
    )
)


def duckdb_hint(message: str) -> str | None:
    """A plain hint for a DuckDB error message (a known pattern, or the nearest column names for an unknown one), or
    None.
    """
    for pattern, hint in _RULES:
        if pattern.search(message):
            return hint
    found = re.search(r'(?:column|Column)[^"\']*["\']([A-Za-z_]\w*)["\'] not found', message) or re.search(
        r'column "([A-Za-z_]\w*)"', message
    )
    if found and re.search(r"not found|does not exist|Candidate bindings", message):
        suggestions, _ = suggest_columns(found.group(1))
        if suggestions:
            return "Did you mean " + ", ".join(f"`{s}`" for s in suggestions) + "?"
    return None

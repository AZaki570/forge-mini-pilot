"""A plain-language account of how an answer was computed: the steps, the columns used, and the assumptions made.

Built in code from what the pipeline already has (the compiled form, or the executed SQL, the dictionary and the
assumptions the agents stated). No model call, and no data values: only column names, the dictionary's own descriptions,
and the numbers and labels the question itself gave. The result goes into `metadata.how_computed`:

    {"method": "form" | "sql", "summary": str, "steps": [str], "columns": [{"name", "meaning", "level", "used_for"}],
     "assumptions": [str], "checked_by": str | None}

`used_for` is one of: filter, group, measure, outcome, window, identifier-not-shown.
"""
from __future__ import annotations

import logging
import re
from typing import Any

import pandas as pd

logger = logging.getLogger("forge.sql_agent")

MAX_STEPS = 8
_USES = ("outcome", "measure", "group", "window", "filter", "identifier-not-shown")  # priority when a column has several
_OP_WORDS = {"=": "is", "!=": "is not", ">": "is above", ">=": "is at least", "<": "is below", "<=": "is at most"}
_NO_DESCRIPTION = "The dictionary gives no description for this column."

# One sentence for each wording rule that changed what the model wrote (see `question.query_spec._logged`).
HINT_NOTES = {
    "operator-words": "Comparison words in the question were read literally (\"at least three days\" means 3 or more).",
    "change-between-days": "The change between two days was read from the question's wording: which days, which direction, how much.",
    "compare-with-those-who-did-not-meet": "Patients meeting the criteria were compared with everyone else, as the question asks.",
    "age-groups-listed": "The groups were taken from the ranges the question lists.",
    "stay-limit": "The stay-length limit in the question decides who is included.",
    "consecutive-days": "A run of days was read from the question: the conditions must hold together on each day in a row.",
    "run-columns": "The columns for the run were chosen from the measure words in the question.",
    "measures-listed-in-the-sentence": "The measures were taken from the question's own list, in the order it gives them.",
    "run-measures": "The measures were taken from the question's own list, in the order it gives them.",
    "share-of-subset": "A share was read as each group's part of the whole subset, so the shares add up to 100.",
    "listed-categories-are-the-group": "The categories the question lists were used as the groups.",
    "count-of-criteria": "The group is how many of the listed findings each patient met.",
    "first-days-window": "A first-days window in the question limits which days are looked at.",
    "rank-by": "Results are ranked the way the question asks.",
    "patient-days": "The question counts ICU days, not patients.",
    "grouping-wording": "Groups follow the question's grouping words (by, per, each).",
    "unnamed-groups": "Groups follow the question's grouping words (by, per, each).",
    "junk-values": "A condition value was taken from the number the question gives for that column.",
    "order-limit-minimum": "The minimum group size, sort order and top-N were kept only where the question states them.",
}


# --- the dictionary, asked through the roles module ---------------------------------------------------------------


class _Dictionary:
    """What the dictionary says about the columns of one dataset (never inferred)."""

    def __init__(self, frame: pd.DataFrame | None, dictionary: Any):
        from core import dataset_roles

        self._roles, self.frame, self.dictionary = dataset_roles, frame, dictionary
        self.entity = None
        try:
            self.entity = dataset_roles.entity_column(frame, dictionary) if frame is not None else None
        except Exception:
            self.entity = None
        self._known = {str(c).lower(): str(c) for c in (frame.columns if frame is not None else [])}

    def resolve(self, name: str) -> str | None:
        return self._known.get(str(name).lower())

    def info(self, name: str) -> dict:
        try:
            return self._roles.column_info(name, self.frame, self.dictionary)
        except Exception:
            return {"level": None, "description": None, "role": None}

    def words(self, name: str) -> str:
        """The column name as words (`mechanical_ventilation` -> `mechanical ventilation`)."""
        return re.sub(r"[_\s]+", " ", str(name)).strip().lower()

    def label(self, name: str) -> str:
        """`lowest mean arterial pressure (column_name)` from the dictionary's own description; the name as words when the
        description is missing, a coding note ("1 if ...") or too long to read in a sentence."""
        text = (self.info(name).get("description") or "").strip()
        text = re.split(r"[.;]", text, maxsplit=1)[0].strip() if text else ""
        text = re.sub(r"\s+(?:on|in|of|during|for)?\s*(?:that|the) day$", "", text, flags=re.I)
        if not text or len(text) > 70 or text[0].isdigit():
            return f"{self.words(name)} ({name})"
        return f"{text[0].lower() + text[1:] if text[1:2].islower() else text} ({name})"

    def column(self, name: str, used_for: str) -> dict:
        info = self.info(name)
        return {"name": name, "meaning": info.get("description") or _NO_DESCRIPTION, "level": info.get("level"),
                "used_for": used_for}


class _Columns:
    """Columns used, each with one `used_for` (the strongest use when it has several)."""

    def __init__(self, dictionary: _Dictionary):
        self.dictionary, self.uses = dictionary, {}

    def add(self, name: str | None, used_for: str) -> None:
        real = self.dictionary.resolve(name) if name else None
        if real is None:
            return
        if real != self.dictionary.entity and self.dictionary.info(real).get("role") == "outcome_death" and used_for == "measure":
            used_for = "outcome"
        if used_for not in _USES:
            return
        old = self.uses.get(real)
        if old is None or _USES.index(used_for) < _USES.index(old):
            self.uses[real] = used_for

    def rows(self) -> list[dict]:
        order = {name: i for i, name in enumerate(_USES)}
        return [self.dictionary.column(n, u) for n, u in sorted(self.uses.items(), key=lambda kv: (order[kv[1]], kv[0]))]


# --- the form route -----------------------------------------------------------------------------------------------


def _condition(d: _Dictionary, cols: _Columns, condition, used_for: str = "filter") -> str:
    name = d.resolve(condition.column) or condition.column
    cols.add(name, used_for)
    label = d.label(name) if d.resolve(name) else name
    value = str(condition.value).strip()
    from core import dataset_roles

    try:
        flag = dataset_roles.is_binary(name, d.frame, d.dictionary)
    except Exception:
        flag = None
    if flag and condition.op == "=" and value in {"1", "1.0", "True", "true"}:
        return f"{d.words(name)} is yes"
    if flag and condition.op == "=" and value in {"0", "0.0", "False", "false"}:
        return f"{d.words(name)} is no"
    return f"{label} {_OP_WORDS.get(condition.op, condition.op)} {value}"


def _measure_text(d: _Dictionary, cols: _Columns, measure) -> str:
    kind, name = measure.kind, (d.resolve(measure.column) if measure.column else None)
    cols.add(name, "measure")
    col = d.label(name) if name else "the value"
    conditions = " and ".join(_condition(d, cols, c, "outcome" if _is_outcome(d, c.column) else "filter") for c in measure.conditions)
    window = f" within the first {measure.first_days} ICU days" if measure.first_days else ""
    text = {
        "percent_patients": f"the percentage of patients where {conditions or 'the condition holds'}{window} (0 to 100)",
        "mean_patient": f"the average {col} across patients, each patient counted once",
        "median_patient": f"the median {col} across patients",
        "min_patient": f"the lowest {col} among patients",
        "max_patient": f"the highest {col} among patients",
        "stddev_patient": f"the spread (standard deviation) of {col} across patients",
        "mean_of_patient_max": f"the average of each patient's highest {col}{window}",
        "mean_of_patient_min": f"the average of each patient's lowest {col}{window}",
        "mean_change": f"the average change in {col} from each patient's first to last day",
        "count_patients": "the number of patients",
        "share_of_subset": f"each group's share of the {conditions or 'subset'} (the shares add up to 100)",
        "recovery_rate": "the recovery rate (percentage of qualifying patients who recovered)",
        "mean_days_to_recovery": "the average days from the first unstable day to the start of recovery, among recovered patients",
        "percent_among_recovered": f"the percentage among recovered patients where {conditions or 'the outcome holds'}",
        "percent_among_not_recovered": f"the percentage among patients who did not recover where {conditions or 'the outcome holds'}",
        "criteria_coverage": "for each listed column, the share of patients with at least one recorded value in the window",
        "mean_daily": f"the average {col} over ICU days",
        "median_daily": f"the median {col} over ICU days",
        "max_daily": f"the highest daily {col}",
        "min_daily": f"the lowest daily {col}",
        "percent_days": f"the percentage of ICU days where {conditions or 'the condition holds'}",
        "count_days": f"the number of ICU days where {conditions or 'the condition holds'}",
    }.get(kind, kind.replace("_", " "))
    return text


def _is_outcome(d: _Dictionary, name: str) -> bool:
    real = d.resolve(name)
    return bool(real) and d.info(real).get("role") == "outcome_death"


def explain_form(spec, frame: pd.DataFrame, dictionary=None, notes: list[str] | None = None,
                 assumptions: list[str] | None = None) -> dict:
    """The explanation of an answer compiled from the structured form."""
    d = _Dictionary(frame, dictionary)
    cols = _Columns(d)
    steps: list[str] = []
    cols.add(d.entity, "identifier-not-shown")

    cohort = [_condition(d, cols, c) for c in spec.cohort]
    if cohort:
        window = f", looking only at the first {spec.cohort_first_days} ICU days" if spec.cohort_first_days else ""
        steps.append("Keep patients where " + " and ".join(cohort) + window + ".")
    for change in spec.changes:
        name = d.resolve(change.column) or change.column
        cols.add(name, "window")
        steps.append(f"Take each patient's {d.label(name)} on ICU day {change.from_day} and day {change.to_day}; "
                     f"keep those where it {'fell' if change.direction == 'fall' else 'rose'} by at least {change.at_least:g}.")
    if spec.consecutive is not None:
        run = " and ".join(_condition(d, cols, c, "window") for c in spec.consecutive.conditions)
        steps.append(f"Find runs of at least {spec.consecutive.min_days} ICU days in a row where {run} hold on the same day.")
    if spec.recovery is not None:
        back = " and ".join(_condition(d, cols, c, "window") for c in spec.recovery.conditions)
        steps.append(f"Count a patient as recovered when {back} hold for {spec.recovery.min_days} days in a row after the first unstable day.")
    if spec.criteria:
        listed = "; ".join(_condition(d, cols, c, "window") for c in spec.criteria)
        window = f" in the first {spec.criteria_first_days} ICU days" if spec.criteria_first_days else ""
        steps.append(f"For each patient, count how many of these findings occurred{window}: {listed}. That count is the group.")
    groups = []
    for name in spec.group_by:
        real = d.resolve(name) or name
        cols.add(real, "group")
        groups.append(d.label(real))
    if spec.group_by_bands is not None:
        real = d.resolve(spec.group_by_bands.column) or spec.group_by_bands.column
        cols.add(real, "group")
        groups.append(f"bands of {d.label(real)} ({', '.join(spec.group_by_bands.labels)})")
    if spec.compare_to_rest:
        groups.append(f"\"{spec.met_label}\" against \"{spec.rest_label}\"")
    if groups:
        steps.append("Group the patients by " + " and ".join(groups) + ".")
    measures = [_measure_text(d, cols, m) for m in spec.measures]
    if measures:
        steps.append("In each group, compute " + "; ".join(measures) + ".")
    tail = []
    if spec.min_patients:
        tail.append(f"keep groups with at least {spec.min_patients} patients")
    if spec.order:
        tail.append(f"sort {'high to low' if spec.order == 'desc' else 'low to high'}")
    if spec.limit:
        tail.append(f"show the top {spec.limit}")
    if tail:
        steps.append("Then " + ", ".join(tail) + ".")

    stated = [*(notes or []), *(assumptions or [])]
    fixed = ["Each patient is counted once: daily rows are reduced to one value per patient before any average.",
             "A missing value never meets a condition."]
    if any(m.kind.startswith(("percent", "share", "recovery")) for m in spec.measures):
        fixed.append("Percentages are on a 0 to 100 scale.")
    count = len(spec.measures)
    where = "split them into groups and " if groups else ""
    summary = (f"Found the patients the question describes, {where}computed {count} measure{'s' if count != 1 else ''}"
               f"{' for each group' if groups else ''} with code, from the question's structured form.")
    return _result("form", summary, steps, cols, _unique([*stated, *fixed]))


# --- the free-SQL route -------------------------------------------------------------------------------------------


def explain_sql(sql: str, frame: pd.DataFrame, dictionary=None, assumptions: list[str] | None = None,
                explanation: str | None = None) -> dict:
    """The explanation of an answer written as SQL by the model: read from the executed SQL with sqlglot."""
    import sqlglot
    from sqlglot import exp

    d = _Dictionary(frame, dictionary)
    cols = _Columns(d)
    cols.add(d.entity, "identifier-not-shown")
    tree = sqlglot.parse_one(sql, read="duckdb")

    def real(node) -> str | None:
        return d.resolve(node.name) if isinstance(node, exp.Column) else None

    steps: list[str] = []
    entity_names = {d.entity} if d.entity else set()
    collapses = any(
        isinstance(s, exp.Select) and (s.args.get("distinct") or any(
            isinstance(g, exp.Column) and g.name in entity_names for g in (s.args.get("group").expressions if s.args.get("group") else [])))
        for s in tree.find_all(exp.Select))
    if collapses:
        steps.append("Reduce the daily rows to one row per patient first, so each patient counts once.")

    filters: list[str] = []
    for node in [*tree.find_all(exp.Where), *tree.find_all(exp.Having)]:
        for cmp in node.find_all(exp.Binary):
            if isinstance(cmp, (exp.And, exp.Or)):
                continue
            column = next((c for c in cmp.find_all(exp.Column) if real(c)), None)
            if column is None:
                continue
            name = real(column)
            used = "window" if d.info(name).get("role") == "day" else "filter"
            cols.add(name, used)
            op = {exp.EQ: "=", exp.NEQ: "!=", exp.GT: ">", exp.GTE: ">=", exp.LT: "<", exp.LTE: "<="}.get(type(cmp))
            constant = next((lit for lit in cmp.find_all(exp.Literal)), None)
            if op and constant is not None and not list(cmp.find_all(exp.Func)):
                filters.append(f"{d.label(name)} {_OP_WORDS[op]} {constant.name}")
            else:
                filters.append(f"a filter on {d.label(name)}")
    if filters:
        steps.append("Keep rows where " + " and ".join(_unique(filters)[:4]) + ".")

    group_cols: list[str] = []
    for node in tree.find_all(exp.Group):
        for g in node.expressions:
            for c in g.find_all(exp.Column):
                name = real(c)
                if name and name != d.entity:
                    cols.add(name, "group")
                    group_cols.append(d.label(name))
    if group_cols:
        steps.append("Group by " + " and ".join(_unique(group_cols)) + ".")

    aggregates: list[str] = []
    for agg in tree.find_all(exp.AggFunc):
        used = [real(c) for c in agg.find_all(exp.Column) if real(c)]
        for name in used:
            cols.add(name, "window" if d.info(name).get("role") == "day" and name != used[0] and len(used) > 1 else "measure")
        target = d.label(used[0]) if used else "rows"
        word = {"Avg": "the average of", "Sum": "the total of", "Min": "the lowest", "Max": "the highest",
                "Count": "the number of", "Median": "the median of"}.get(type(agg).__name__, type(agg).__name__.lower() + " of")
        aggregates.append(f"{word} {target}")
    if aggregates:
        steps.append("Compute " + "; ".join(_unique(aggregates)[:5]) + ".")
    if any(isinstance(n, exp.Order) for n in tree.find_all(exp.Order)):
        steps.append("Sort the result as the question asks.")

    stated = list(assumptions or [])
    fixed = ["Each patient is counted once: daily rows are reduced to one value per patient before any average."] if collapses else []
    summary = (explanation or "The model wrote a query for this question; it was checked and run on the data.").strip()
    return _result("sql", summary, steps, cols, _unique([*stated, *fixed]))


# --- shared pieces ------------------------------------------------------------------------------------------------


def _unique(items: list[str]) -> list[str]:
    seen, out = set(), []
    for item in items:
        text = " ".join(str(item).split())
        if text and text.lower() not in seen:
            seen.add(text.lower())
            out.append(text)
    return out


def _result(method: str, summary: str, steps: list[str], cols: _Columns, assumptions: list[str]) -> dict:
    steps = [s for s in steps if s]
    if len(steps) > MAX_STEPS:  # the last steps are merged, never dropped
        steps = [*steps[:MAX_STEPS - 1], " ".join(steps[MAX_STEPS - 1:])]
    if len(steps) < 3:
        steps = [*steps, "Show the result table."] if steps else ["Read the columns the question needs.", "Compute the result.", "Show the result table."]
        while len(steps) < 3:
            steps.insert(-1, "Compute the result.")
    return {"method": method, "summary": summary, "steps": steps, "columns": cols.rows(),
            "assumptions": assumptions, "checked_by": None}


def checked_by_phrase(cross_check) -> str | None:
    """A short plain phrase about the independent check, or None when nothing was verified."""
    status = getattr(cross_check, "status", None)
    category = getattr(cross_check, "category", None)
    if status == "not_checked":
        return "Not cross-checked: cross-checking is switched off on this server." if category == "switched_off" else None
    if status != "agreed":
        return None
    kinds = {getattr(m, "kind", None) for m in (getattr(cross_check, "methods", None) or [])}
    if kinds & {"pandas_check", "pandas_writer"}:
        return "The result was recomputed independently with pandas and matched."
    return "The result was recomputed independently by a second method and matched."


def with_checked_by(how: dict | None, cross_check) -> dict | None:
    """The explanation with the check filled in; a result that was not verified has no explanation."""
    if how is None:
        return None
    if getattr(cross_check, "status", None) == "disagreed":
        return None
    return {**how, "checked_by": checked_by_phrase(cross_check)}


def explain_answer(question: str | None, sql: str | None, spec, dictionary, assumptions: list[str] | None,
                   explanation: str | None, cross_check=None, frame: pd.DataFrame | None = None,
                   notes: list[str] | None = None) -> dict | None:
    """The `how_computed` record for one answer, or None. Never raises: an explanation is never worth losing an answer."""
    try:
        if frame is None:
            from sql_agent.tools.database import read_data

            frame = read_data()
        if dictionary is None:
            from sql_agent.tools.database import read_data_dictionary

            dictionary = read_data_dictionary()
        if spec is not None:
            how = explain_form(spec, frame, dictionary, notes if notes is not None else getattr(spec, "_notes", []),
                               assumptions)
        elif sql:
            how = explain_sql(sql, frame, dictionary, assumptions, explanation)
        else:
            return None
        return with_checked_by(how, cross_check) if cross_check is not None else how
    except Exception:  # noqa: BLE001
        logger.warning("EXPLANATION FAILED | the answer is shown without its explanation", exc_info=True)
        return None

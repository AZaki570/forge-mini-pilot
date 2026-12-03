"""Runs a Spec with pandas instead of SQL: the independent second computation for the same structured form.

`compile_spec` turns a Spec into SQL. If the same compiler also produced the checker's answer, a bug in it could make
both sides agree on a wrong number. This module computes the same meaning with different code (grouping, masks and
aggregates in pandas), so the two only agree when both are right about what the form says.

It shares the form and its checks (`_Compiler`, `normalize_spec`) with the compiler, which are about reading the form,
not about computing it; the arithmetic is separate.
"""
from __future__ import annotations

import operator

import numpy as np
import pandas as pd

from question.query_spec import DAY_KINDS, RECOVERY_KINDS, Condition, Spec, _Compiler, _order_index, compile_spec, normalize_spec

_OPS = {"=": operator.eq, "!=": operator.ne, ">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le}


def run_spec_pandas(spec: Spec, frame: pd.DataFrame) -> pd.DataFrame:
    compiled = compile_spec(spec, frame)  # validates the form and fixes the output column names
    c = _Compiler(frame)
    spec = normalize_spec(spec, c)
    entity, day = c.entity, c.day
    day_mode = bool({m.kind for m in spec.measures} & DAY_KINDS)

    def value_of(column: str, text: str):
        series = frame[column]
        if pd.api.types.is_numeric_dtype(series):
            return float(text)
        return {str(v).lower(): v for v in series.dropna().unique()}[text.strip().lower()]

    def holds(df: pd.DataFrame, conditions: list[Condition], first_days: int | None) -> pd.Series:
        mask = pd.Series(True, index=df.index)
        for condition in conditions:
            column = c.column(condition.column)
            mask &= _OPS[condition.op](df[column], value_of(column, condition.value)) & df[column].notna()
        if first_days is not None:
            mask &= df[day] <= first_days
        return mask

    if spec.consecutive is not None or spec.recovery is not None or any(m.kind in RECOVERY_KINDS for m in spec.measures):
        return _run_consecutive(spec, c, compiled, frame, holds)
    constant = [cond for cond in spec.cohort if c.column(cond.column) in c.constant]
    daily = [cond for cond in spec.cohort if c.column(cond.column) not in c.constant]
    rows = frame
    for condition in constant:
        rows = rows[holds(rows, [condition], None)]
    if day_mode:
        return _run_day(spec, c, compiled, rows, daily, holds)
    patients = rows.groupby(entity, sort=False).first()
    if daily:
        qualifies = holds(rows, daily, spec.cohort_first_days).groupby(rows[entity]).any()
        patients = patients[qualifies.reindex(patients.index).fillna(False).astype(bool)]

    groups = [c.column(name) for name in spec.group_by]
    # changes between two days, the comparison with everyone else, and bands: one value per patient
    patient_columns: dict[str, pd.Series] = {}
    if spec.changes:
        meets = pd.Series(True, index=patients.index)
        for change in spec.changes:
            column = c.column(change.column)
            earlier = rows[rows[day] == change.from_day].groupby(entity, sort=False)[column].max().reindex(patients.index)
            later = rows[rows[day] == change.to_day].groupby(entity, sort=False)[column].max().reindex(patients.index)
            moved = (earlier - later) if change.direction == "fall" else (later - earlier)
            meets &= (moved >= change.at_least) & earlier.notna() & later.notna()
        if spec.compare_to_rest:
            patient_columns["comparison_group"] = meets.map({True: spec.met_label or "Met both", False: spec.rest_label or "Did not meet both"})
        else:
            patients = patients[meets.reindex(patients.index).fillna(False).astype(bool)]
    if spec.group_by_bands is not None:
        bands = spec.group_by_bands
        values = patients[c.column(bands.column)].astype(float)
        index = np.searchsorted(np.asarray(bands.edges, dtype=float), values.to_numpy(), side="right")
        labelled = pd.Series([bands.labels[i] if not np.isnan(v) else None for i, v in zip(index, values.to_numpy())], index=patients.index)
        patient_columns[compiled.key_columns[-1]] = labelled
    if spec.compare_to_rest:
        patient_columns["comparison_group"] = patient_columns["comparison_group"].reindex(patients.index)
    seen: dict[int, pd.Series] = {}
    if spec.criteria:
        # how many of the criteria each patient met on any day in the window (no value means not met), and whether the
        # patient has any recorded value of the criterion's column in that window
        window = spec.criteria_first_days
        inside = rows if window is None else rows[rows[day] <= window]
        met = pd.Series(0, index=patients.index)
        for i, criterion in enumerate(spec.criteria):
            column = c.column(criterion.column)
            hit = holds(inside, [criterion], None).groupby(inside[entity]).any()
            met = met + hit.reindex(patients.index).fillna(False).astype(int)
            seen[i] = inside[column].notna().groupby(inside[entity]).any().reindex(patients.index).fillna(False)
        patient_columns[compiled.key_columns[0]] = met
    groups = [*([compiled.key_columns[0]] if spec.criteria else []), *(["comparison_group"] if spec.compare_to_rest else []),
              *groups, *([compiled.key_columns[-1]] if spec.group_by_bands is not None else [])]
    if any(m.kind == "share_of_subset" for m in spec.measures):
        return _run_share(spec, c, compiled, rows, patients, groups)
    measures: dict[str, pd.Series] = {}
    names_of = compiled.measure_columns or [[compiled.columns[len(groups) + i]] for i in range(len(spec.measures))]
    for index, measure in enumerate(spec.measures):
        name = names_of[index][0]
        if measure.kind == "criteria_coverage":
            for i, column_name in enumerate(names_of[index]):  # one overall figure per criterion, shown on every row
                measures[column_name] = pd.Series(100.0 * float(seen[i].mean()), index=patients.index)
            continue
        if measure.kind == "count_patients":
            measures[name] = pd.Series(1.0, index=patients.index)
        elif measure.kind == "percent_patients":
            flag = holds(rows, measure.conditions, measure.first_days).groupby(rows[entity]).any()
            measures[name] = flag.reindex(patients.index).fillna(False).astype(float) * 100.0
        elif measure.kind in {"mean_patient", "median_patient", "min_patient", "max_patient", "stddev_patient"}:
            measures[name] = patients[c.column(measure.column)].astype(float)
        elif measure.kind == "mean_change":
            column = c.column(measure.column)
            recorded = rows.dropna(subset=[column]).sort_values([entity, day])
            by_patient = recorded.groupby(entity, sort=False)[column]
            measures[name] = (by_patient.last() - by_patient.first()).reindex(patients.index)
        else:  # mean_of_patient_max / mean_of_patient_min
            column = c.column(measure.column)
            values = rows[column].where(rows[day] <= measure.first_days) if measure.first_days is not None else rows[column]
            by_patient = values.groupby(rows[entity], sort=False)
            picked = by_patient.max() if measure.kind == "mean_of_patient_max" else by_patient.min()
            measures[name] = picked.reindex(patients.index)

    table = pd.DataFrame(measures, index=patients.index)
    for name in groups:
        table[name] = patient_columns[name] if name in patient_columns else patients[name]
    kinds = {}
    for i, m in enumerate(spec.measures):
        for column_name in names_of[i]:
            kinds[column_name] = m.kind

    def summarise(part: pd.DataFrame) -> dict:
        out = {}
        for name, kind in kinds.items():
            if kind == "count_patients":
                out[name] = float(len(part))
            elif kind == "median_patient":
                out[name] = part[name].median()
            elif kind == "min_patient":
                out[name] = part[name].min()
            elif kind == "max_patient":
                out[name] = part[name].max()
            elif kind == "stddev_patient":
                out[name] = part[name].std(ddof=1)
            else:
                out[name] = part[name].mean()
        if compiled.n_column:
            out[compiled.n_column] = float(len(part))
        return out

    if groups:
        table = pd.DataFrame(
            [{**dict(zip(groups, key if isinstance(key, tuple) else (key,))), **summarise(part)}
             for key, part in table.groupby(groups, sort=False, dropna=False)],
            columns=compiled.columns,
        )
        if spec.min_patients and spec.min_patients > 1:
            count = compiled.n_column or next((n for n, k in kinds.items() if k == "count_patients"), None)
            table = table[table[count] >= spec.min_patients] if count else table
        if spec.order:
            first = names_of[_order_index(spec)][0]
            table = table.sort_values(first, ascending=spec.order == "asc", kind="stable")
        else:
            table = table.sort_values(groups, kind="stable")
        if spec.limit:
            table = table.head(int(spec.limit))
    else:
        table = pd.DataFrame([summarise(table)], columns=compiled.columns)
    return table.reset_index(drop=True)


def _runs(days: list[int], minimum: int) -> list[tuple[int, int]]:
    """(first day, length) of every unbroken stretch of consecutive day numbers that is at least `minimum` long."""
    found, start, length, previous = [], None, 0, None
    for day in sorted(set(days)):
        if previous is not None and day == previous + 1:
            length += 1
        else:
            if start is not None and length >= minimum:
                found.append((start, length))
            start, length = day, 1
        previous = day
    if start is not None and length >= minimum:
        found.append((start, length))
    return found


def _run_consecutive(spec: Spec, c: "_Compiler", compiled, frame: pd.DataFrame, holds) -> pd.DataFrame:
    """Patients with a run of consecutive ICU days, and whether they recovered: the days are walked in plain Python
    (the SQL numbers the flagged days and subtracts), so the two only agree when the meaning is the same."""
    entity, day = c.entity, c.day
    rows = frame
    for condition in spec.cohort:
        rows = rows[holds(rows, [condition], None)]
    cons, recovery = spec.consecutive, spec.recovery
    unstable = rows[holds(rows, cons.conditions, None)]
    stable = rows[holds(rows, recovery.conditions, None)] if recovery is not None else rows.iloc[0:0]
    unstable_days = unstable.groupby(entity, sort=False)[day].apply(list)
    stable_days = stable.groupby(entity, sort=False)[day].apply(list)
    people = rows.groupby(entity, sort=False).first()
    record: dict[str, dict] = {}
    for patient, days in unstable_days.items():
        runs = _runs([int(d) for d in days], cons.min_days)
        if not runs:
            continue
        first = min(start for start, _ in runs)
        started = None
        if recovery is not None and patient in stable_days.index:
            later = [start for start, _ in _runs([int(d) for d in stable_days[patient]], recovery.min_days) if start > first]
            started = min(later) if later else None
        record[patient] = {"first": first, "longest": max(length for _, length in runs), "recovery": started}
    qualifying = people.loc[[p for p in people.index if p in record]]
    groups = [c.column(name) for name in spec.group_by]

    def hit(part: pd.DataFrame, conditions: list[Condition]) -> pd.Series:
        mask = pd.Series(True, index=part.index)
        for condition in conditions:
            column = c.column(condition.column)
            series = part[column]
            value = float(condition.value) if pd.api.types.is_numeric_dtype(series) else {str(v).lower(): v for v in series.dropna().unique()}[condition.value.strip().lower()]
            mask &= _OPS[condition.op](series, value) & series.notna()
        return mask

    def summarise(part: pd.DataFrame) -> dict:
        recovered = part.index.map(lambda p: record[p]["recovery"] is not None).to_numpy(dtype=bool)
        out = {}
        for position, measure in enumerate(spec.measures):
            name = compiled.columns[len(groups) + position]
            if measure.kind == "count_patients":
                out[name] = float(len(part))
            elif measure.kind == "recovery_rate":
                out[name] = 100.0 * float(recovered.mean()) if len(part) else float("nan")
            elif measure.kind == "mean_days_to_recovery":
                gaps = [record[p]["recovery"] - record[p]["first"] for p in part.index if record[p]["recovery"] is not None]
                out[name] = float(np.mean(gaps)) if gaps else float("nan")
            elif measure.kind in {"percent_among_recovered", "percent_among_not_recovered"}:
                chosen = recovered if measure.kind == "percent_among_recovered" else ~recovered
                inside = hit(part, measure.conditions)[chosen]
                out[name] = 100.0 * float(inside.mean()) if len(inside) else float("nan")
            elif measure.kind == "percent_patients":
                out[name] = 100.0 * float(hit(part, measure.conditions).mean())
            else:
                values = part[c.column(measure.column)].astype(float)
                out[name] = {"mean_patient": values.mean, "median_patient": values.median, "min_patient": values.min,
                             "max_patient": values.max, "stddev_patient": lambda: values.std(ddof=1)}[measure.kind]()
        if compiled.n_column:
            out[compiled.n_column] = float(len(part))
        return out

    if groups:
        table = pd.DataFrame(
            [{**dict(zip(groups, key if isinstance(key, tuple) else (key,))), **summarise(part)}
             for key, part in qualifying.groupby(groups, sort=False, dropna=False)], columns=compiled.columns)
        if spec.min_patients and spec.min_patients > 1:
            count = compiled.n_column or next((compiled.columns[len(groups) + i] for i, m in enumerate(spec.measures) if m.kind == "count_patients"), None)
            table = table[table[count] >= spec.min_patients] if count else table
        if spec.order:
            table = table.sort_values(compiled.columns[len(groups) + _order_index(spec)], ascending=spec.order == "asc", kind="stable")
        else:
            table = table.sort_values(groups, kind="stable")
        if spec.limit:
            table = table.head(int(spec.limit))
        return table.reset_index(drop=True)
    return pd.DataFrame([summarise(qualifying)], columns=compiled.columns)


def _run_share(spec: Spec, c: "_Compiler", compiled, rows: pd.DataFrame, patients: pd.DataFrame, groups: list[str]) -> pd.DataFrame:
    """Each group's share of all the patients who meet the subset's conditions (shares add up to 100)."""
    entity, day = c.entity, c.day
    measure = spec.measures[0]

    def value_of(column: str, text: str):
        series = c.frame[column]
        return float(text) if pd.api.types.is_numeric_dtype(series) else {str(v).lower(): v for v in series.dropna().unique()}[text.strip().lower()]

    mask = pd.Series(True, index=rows.index)
    for condition in measure.conditions:
        column = c.column(condition.column)
        mask &= _OPS[condition.op](rows[column], value_of(column, condition.value)) & rows[column].notna()
    if measure.first_days is not None:
        mask &= rows[day] <= measure.first_days
    in_subset = mask.groupby(rows[entity]).any().reindex(patients.index).fillna(False).astype(bool)
    members = patients[in_subset]
    counts = members.groupby(groups[0], sort=False, dropna=False).size()
    if spec.min_patients and spec.min_patients > 1:
        counts = counts[counts >= spec.min_patients]
    table = pd.DataFrame({groups[0]: counts.index, compiled.columns[1]: 100.0 * counts.to_numpy() / counts.sum(),
                          compiled.n_column: counts.to_numpy().astype(float)})
    if spec.order:
        table = table.sort_values(compiled.columns[1], ascending=spec.order == "asc", kind="stable")
    else:
        table = table.sort_values(groups[0], kind="stable")
    if spec.limit:
        table = table.head(int(spec.limit))
    return table[compiled.columns].reset_index(drop=True)


def _run_day(spec: Spec, c: "_Compiler", compiled, rows: pd.DataFrame, daily, holds) -> pd.DataFrame:
    """Measures over ICU days: every day of the cohort's patients is one observation."""
    entity, day = c.entity, c.day
    day_rows = [cond for cond in daily if c.column(cond.column) == day]  # conditions on the day number itself
    daily = [cond for cond in daily if c.column(cond.column) != day]
    if daily:
        event = holds(rows, daily, spec.cohort_first_days).groupby(rows[entity]).any()
        rows = rows[rows[entity].isin(event[event].index)]
    elif spec.cohort_first_days:
        rows = rows[rows[day] <= spec.cohort_first_days]
    for condition in day_rows:
        rows = rows[holds(rows, [condition], None)]
    groups = [c.column(name) for name in spec.group_by]
    kinds = {compiled.columns[len(groups) + i]: m for i, m in enumerate(spec.measures)}

    def summarise(part: pd.DataFrame) -> dict:
        out = {}
        for name, measure in kinds.items():
            inside = part[part[day] <= measure.first_days] if measure.first_days is not None else part
            if measure.kind == "count_days":
                out[name] = float(holds(inside, measure.conditions, None).sum()) if measure.conditions else float(len(inside))
            elif measure.kind == "percent_days":
                out[name] = 100.0 * holds(inside, measure.conditions, None).astype(float).mean() if len(inside) else float("nan")
            else:
                values = inside[c.column(measure.column)].astype(float)
                out[name] = {"mean_daily": values.mean, "median_daily": values.median,
                             "max_daily": values.max, "min_daily": values.min}[measure.kind]()
        if compiled.n_column:
            out[compiled.n_column] = float(len(part))
        return out

    if groups:
        table = pd.DataFrame(
            [{**dict(zip(groups, key if isinstance(key, tuple) else (key,))), **summarise(part), "_patients": part[entity].nunique()}
             for key, part in rows.groupby(groups, sort=False, dropna=False)],
            columns=[*compiled.columns, "_patients"],
        )
        if spec.min_patients and spec.min_patients > 1:
            table = table[table["_patients"] >= spec.min_patients]
        if spec.order:
            table = table.sort_values(compiled.columns[len(groups)], ascending=spec.order == "asc", kind="stable")
        else:
            table = table.sort_values(groups, kind="stable")
        if spec.limit:
            table = table.head(int(spec.limit))
        return table[compiled.columns].reset_index(drop=True)
    return pd.DataFrame([summarise(rows)], columns=compiled.columns)

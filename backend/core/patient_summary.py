"""`patient_summary`: a one-row-per-patient relation built by code, for the SQL writer.

In ICU data the table `patients` has one row per ICU DAY. Most "how many patients ..." questions then need a first step
that collapses the days, and that step is where a small model drops a column, joins the days back, or counts days
as people. This module builds that step once, in code: every patient and visit attribute, an ever/days pair for each
0/1 daily flag, the number of ICU days, and whole-stay summaries of the daily numbers. The writer reads it like any
table; the independent checker is NOT told about it and keeps the raw table, so a bug here cannot be shared by both
methods.

Names are fixed and described in generated dictionary entries:
  n_icu_days                  number of ICU days (rows) the patient has
  ever_<flag>, days_<flag>    0/1 daily flag: any day / number of days
  stay_min_/stay_max_/stay_mean_<col>, first_<col>, last_<col>
                              whole-stay summaries of a numeric daily column; first/last are the first / last
                              recorded value of the stay. They are WHOLE-STAY values and never answer a question
                              about a window ("first three days", "day 1 vs day 3").

Switch: SECUREQUERY_PATIENT_SUMMARY (default on; off hides it everywhere).
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field

import pandas as pd

try:
    from core.dataset_roles import column_type, is_binary, levels_for, roles_for
except ImportError:  # pragma: no cover - run without backend/ on the path
    from backend.core.dataset_roles import column_type, is_binary, levels_for, roles_for

SUMMARY_TABLE = "patient_summary"
_NUMERIC_TYPES = {"integer", "numeric", "float", "number", "int", "double", "decimal"}
_OFF = {"off", "0", "false", "no", "disabled"}


def enabled() -> bool:
    return os.getenv("SECUREQUERY_PATIENT_SUMMARY", "on").strip().lower() not in _OFF


@dataclass
class Plan:
    """What the summary of one dataset contains (decided from the dictionary and the dtypes, no row scan)."""

    entity: str
    day: str
    attributes: list[str]  # Patient/Visit-level columns present in the data, entity first
    binary_day: list[str]
    numeric_day: list[str]

    def stable_columns(self, frame_columns: set[str] | None = None) -> list[str]:
        names = ["n_icu_days"]
        for col in self.binary_day:
            names += [f"ever_{col}", f"days_{col}"]
        return _free(names, frame_columns)


@dataclass
class PatientSummary:
    """The one-row-per-patient table built from the daily data, the plan that built it, and the columns left out because
    they change within a patient.
    """
    frame: pd.DataFrame
    plan: Plan
    skipped: list[str] = field(default_factory=list)  # attribute columns that change within a patient: left out


def _free(names: list[str], taken: set[str] | None) -> list[str]:
    return [n for n in names if not taken or n not in taken]


_plan_cache: dict[int, tuple[pd.DataFrame, pd.DataFrame, Plan | None]] = {}
_summary_cache: dict[int, tuple[pd.DataFrame, pd.DataFrame, PatientSummary | None]] = {}
_lock = threading.Lock()
_CACHE_SIZE = 4


def _remember(cache: dict, frame, dictionary, value):
    if len(cache) >= _CACHE_SIZE:
        cache.pop(next(iter(cache)))
    cache[id(frame)] = (frame, dictionary, value)
    return value


def plan_for(frame: pd.DataFrame, dictionary: pd.DataFrame) -> Plan | None:
    """The summary plan, or None when this dataset has no patient identifier, no day column or no dictionary levels
    (then the feature is simply absent)."""
    with _lock:
        hit = _plan_cache.get(id(frame))
        if hit and hit[0] is frame and hit[1] is dictionary:
            return hit[2]
    plan = _make_plan(frame, dictionary)
    with _lock:
        return _remember(_plan_cache, frame, dictionary, plan)


def _make_plan(frame: pd.DataFrame, dictionary: pd.DataFrame) -> Plan | None:
    """Everything here comes from the dictionary: the entity and day columns by what they are described as, each column's
    level as the dictionary states it, flags as the dictionary says they are flags. A column whose level the dictionary does
    not state is left out (unknown), and with no patient identifier, no day column or no stated levels there is no summary."""
    if frame is None or frame.empty:
        return None
    roles = roles_for(frame, dictionary)
    entity, day = roles["entity"], roles["day"]
    levels = levels_for(frame, dictionary)
    if entity is None or day is None or not any(levels.values()):
        return None
    attributes = [entity]
    binary_day: list[str] = []
    numeric_day: list[str] = []
    for column in map(str, frame.columns):
        level = levels.get(column)
        if column in (entity, day) or level is None:
            continue
        kind, _source = column_type(column, frame, dictionary)
        if level in {"Patient", "Visit"}:
            attributes.append(column)
        elif level == "Day":
            if kind in {"date", "string", "categorical"} or not pd.api.types.is_numeric_dtype(frame[column]):
                continue
            if is_binary(column, frame, dictionary):
                binary_day.append(column)
            elif kind in _NUMERIC_TYPES:
                numeric_day.append(column)
    return Plan(entity=entity, day=day, attributes=attributes, binary_day=binary_day, numeric_day=numeric_day)


def derived_names(plan: Plan, numeric: list[str] | None, frame_columns: set[str] | None = None) -> list[str]:
    """Derived column names: the stable ones, plus whole-stay summaries of the chosen numeric daily columns
    (None = every numeric daily column)."""
    names = plan.stable_columns(frame_columns)
    for col in plan.numeric_day if numeric is None else [c for c in numeric if c in plan.numeric_day]:
        names += _free([f"stay_min_{col}", f"stay_max_{col}", f"stay_mean_{col}", f"first_{col}", f"last_{col}"],
                       frame_columns)
    return names


def build_patient_summary(frame: pd.DataFrame, dictionary: pd.DataFrame) -> PatientSummary | None:
    """One row per patient. Every numeric daily column is summarised (the prompt only shows the relevant ones)."""
    plan = plan_for(frame, dictionary)
    if plan is None:
        return None
    entity, day = plan.entity, plan.day
    taken = {str(c) for c in frame.columns}
    grouped = frame.groupby(entity, sort=True)
    columns: dict[str, pd.Series] = {}
    skipped: list[str] = []

    others = [c for c in plan.attributes if c != entity]
    for column in others:  # the dictionary says these are patient/visit-level: one value per patient (the first)
        columns[column] = grouped[column].first()

    columns["n_icu_days"] = grouped.size().astype(int)
    for column in plan.binary_day:
        peak = grouped[column].max()
        columns[f"ever_{column}"] = peak.astype(int) if not peak.isna().any() else peak
        columns[f"days_{column}"] = grouped[column].sum().astype(int)

    ordered = frame.sort_values([entity, day], kind="stable").groupby(entity, sort=True)
    for column in plan.numeric_day:
        low, high, mean = grouped[column].min(), grouped[column].max(), grouped[column].mean()
        first, last = ordered[column].first(), ordered[column].last()  # the first / last day with a recorded value
        for name, series in ((f"stay_min_{column}", low), (f"stay_max_{column}", high), (f"stay_mean_{column}", mean),
                             (f"first_{column}", first), (f"last_{column}", last)):
            if name not in taken:
                columns[name] = series
    result = pd.DataFrame(columns, index=grouped.size().index).rename_axis(entity).reset_index()
    return PatientSummary(frame=result, plan=plan, skipped=skipped)


def summary_for(frame: pd.DataFrame, dictionary: pd.DataFrame) -> PatientSummary | None:
    """The built summary, cached per mounted dataset (built on first use)."""
    with _lock:
        hit = _summary_cache.get(id(frame))
        if hit and hit[0] is frame and hit[1] is dictionary:
            return hit[2]
    built = build_patient_summary(frame, dictionary)
    with _lock:
        return _remember(_summary_cache, frame, dictionary, built)


# --- text the model sees ----------------------------------------------------------------------------------------


def _entry(name: str, kind: str, units: str, description: str) -> dict:
    entry = {"name": name, "level": "Patient", "type": kind, "description": description}
    if units:
        entry["units_or_values"] = units
    return entry


def derived_entries(plan: Plan, numeric: list[str] | None = None, frame_columns: set[str] | None = None) -> list[dict]:
    """Generated dictionary entries for the derived columns shown to the model."""
    entries = [_entry("n_icu_days", "integer", "days", "ICU days (rows in `patients`).")]
    for col in plan.binary_day:
        entries.append(_entry(f"ever_{col}", "binary", "0 or 1", f"1 if `{col}` was 1 on any ICU day."))
        entries.append(_entry(f"days_{col}", "integer", "days", f"ICU days with `{col}` = 1."))
    for col in plan.numeric_day if numeric is None else [c for c in numeric if c in plan.numeric_day]:
        entries += [
            _entry(f"stay_min_{col}", "numeric", "", f"Lowest `{col}` over the WHOLE stay (not a window)."),
            _entry(f"stay_max_{col}", "numeric", "", f"Highest `{col}` over the WHOLE stay (not a window)."),
            _entry(f"stay_mean_{col}", "numeric", "", f"Mean `{col}` over the WHOLE stay (not a window)."),
            _entry(f"first_{col}", "numeric", "", f"`{col}` on the first ICU day that has a value."),
            _entry(f"last_{col}", "numeric", "", f"`{col}` on the last ICU day that has a value."),
        ]
    taken = frame_columns or set()
    return [e for e in entries if e["name"] not in taken]


def summary_columns_for(relevant_entries: list[dict], plan: Plan, frame_columns: set[str] | None = None) -> list[dict]:
    """Dictionary entries for the derived columns of the numeric daily columns the question's matched entries name,
    plus the always-present ever/days/n_icu_days entries of the flags the question names."""
    relevant = {str(e.get("name")) for e in relevant_entries}
    numeric = [c for c in plan.numeric_day if c in relevant]
    flags = {c for c in plan.binary_day if c in relevant}
    entries = derived_entries(plan, numeric, frame_columns)
    keep = []
    for entry in entries:
        name = entry["name"]
        if name.startswith(("stay_", "first_", "last_")):
            keep.append(entry)
        elif name.startswith(("ever_", "days_")) and name.split("_", 1)[1] in flags:
            keep.append(entry)
    # n_icu_days comes along only when the question already brings a derived column (it is also in the stable list)
    return [e for e in entries if e["name"] == "n_icu_days"] + keep if keep else []


USE_NOTE = (
    "One row per patient: the patient/visit columns above, n_icu_days, ever_<flag> and days_<flag> for 0/1 daily flags, "
    "and stay_min_/stay_max_/stay_mean_/first_/last_<col> for the daily columns in the dictionary. Use it for "
    "whole-stay or ever/days questions about people: no DISTINCT or GROUP BY, COUNT(*) counts patients. Use `patients` "
    "(one row per ICU day) for a day window, a specific day, same-day conditions, trends or consecutive days; "
    "stay_*/first_/last_ are whole-stay values, never for a window."
)


def context_block(plan: Plan, frame_columns: set[str]) -> dict:
    """The compact `patient_summary` entry of the prefetched context (the stable part; per-question columns are
    added to the dictionary entries)."""
    return {"table": SUMMARY_TABLE, "columns": plan.stable_columns(frame_columns), "use": USE_NOTE}

"""A small structured form for the question family that small models keep getting wrong, and a compiler for it.

Long cohort questions ("among patients aged 65 or older who had X and Y on the same day in their first three ICU
days, compare mortality, mean stay and percent with Z, by diagnosis") need a per-patient step and a per-group step.
Written freely, a small model drops filters, sums repeated columns over daily rows or loses columns between steps.

Here the model only fills in a Spec (who is included, what to group by, which measures). Code checks every field
against the real data and writes the SQL in one fixed, correct shape:

    WITH per_patient AS (one row per patient: group columns, patient columns, 0/1 flags and daily extremes)
    SELECT group columns, measures FROM per_patient [WHERE qualifies = 1] GROUP BY ... ORDER BY ... LIMIT ...

Anything the form cannot say (ratios, trends, patient-day counts, daily means) sets fits = false, and the normal SQL
writer takes over. Nothing here talks to a model; `compile_spec` is plain code and is tested against pandas.
"""
from __future__ import annotations

import enum
import functools
import logging
import re
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal

import pandas as pd
from pydantic import BaseModel, Field, PrivateAttr, create_model, field_validator

try:  # what a column MEANS comes from the data dictionary, through this one module
    from core import dataset_roles as _dr
except ImportError:  # pragma: no cover - imported as backend.query_spec
    from backend.core import dataset_roles as _dr

logger = logging.getLogger("forge.sql_agent")  # the app's own log: the `HINT |` lines land in agent.log

OPERATORS = {"=": "=", "!=": "<>", ">": ">", ">=": ">=", "<": "<", "<=": "<="}
MAX_GROUPS = 2
MAX_MEASURES = 8
MAX_CRITERIA = 8


# Layout of this file (search for the `# ---` headers):
#   1. the form itself (Condition ... Spec), the DoesNotFit refusal, and the form limited to the dataset's own column
#   names
#   2. facts about the data, read from the dictionary (core/dataset_roles.py), never from column names
#   3. the compiler: one fixed SQL shape built from the form
#   4. concepts the question's words name, found in the dictionary
#   5. one section per shape the form can express: changes between days, compare-to-rest, bands, listed measures,
#      comparison words, consecutive runs and recovery, criteria counts
#   6. recover, don't refuse: fixes for what a small model leaves in the form that the wording settles
#   7. asking the model to fill the form (prompt and structured call)
# The pandas twin that checks the SQL lives in query_spec_pandas.py.
class Condition(BaseModel):
    # One test on a column: `column op value`. The value is text, the column is checked against the dataset later.
    # (a comment, not a docstring: a docstring would be sent to the model in the schema)
    column: str
    op: Literal["=", "!=", ">", ">=", "<", "<="]
    value: str = Field(description="The number or exact category label, written as text.")


class Change(BaseModel):
    # A patient-level change between two ICU days that must hold (e.g. lowest MAP fell by at least 10 from day 1 to day 3).
    # (a comment, not a docstring: a docstring would be sent to the model in the schema)
    # a patient-level change between two ICU days that must hold ("lowest MAP fell by at least 10 between day 1 and 3")
    column: str
    from_day: int
    to_day: int
    direction: Literal["fall", "rise"] = Field(description="fall: earlier minus later; rise: later minus earlier.")
    at_least: float


class Consecutive(BaseModel):
    # At least `min_days` ICU days in a row on which all the conditions hold together.
    # (a comment, not a docstring: a docstring would be sent to the model in the schema)
    # "at least two consecutive ICU days on which <conditions> all hold" (the conditions hold together on each day)
    conditions: list[Condition] = Field(default_factory=list, description="Hold together on each day.")
    min_days: int = Field(default=2, description="Days in a row.")


class Recovery(BaseModel):
    # Recovered: the conditions hold for `min_days` days in a row after the first run (the instability) began.
    # (a comment, not a docstring: a docstring would be sent to the model in the schema)
    # "recovered: <conditions> on N consecutive days after the first instability"
    conditions: list[Condition] = Field(default_factory=list, description="Hold together on each day.")
    min_days: int = Field(default=2, description="Days in a row.")


class Bands(BaseModel):
    # Groups made by cutting a patient-level number at `edges` and naming the pieces with `labels` (age groups).
    # (a comment, not a docstring: a docstring would be sent to the model in the schema)
    # groups made from a patient-level number: edges [40, 65] with labels ['under 40', '40-64', '65 or older']
    column: str
    edges: list[float] = Field(description="Ascending cut points.")
    labels: list[str] = Field(description="One more than edges, as the question words them.")


RECOVERY_KINDS = {"recovery_rate", "mean_days_to_recovery", "percent_among_recovered", "percent_among_not_recovered"}
DAY_KINDS = {"mean_daily", "median_daily", "max_daily", "min_daily", "percent_days", "count_days"}


class Measure(BaseModel):
    # One number to report per group: its kind (patient-level or per-day), the column it reads and the conditions it counts.
    # (a comment, not a docstring: a docstring would be sent to the model in the schema)
    kind: Literal["percent_patients", "mean_patient", "median_patient", "min_patient", "max_patient", "stddev_patient",
                  "mean_of_patient_max", "mean_of_patient_min", "mean_change", "count_patients", "share_of_subset",
                  "recovery_rate", "mean_days_to_recovery", "percent_among_recovered", "percent_among_not_recovered",
                  "criteria_coverage", "mean_daily", "median_daily", "max_daily", "min_daily", "percent_days", "count_days"] = Field(
        description=(
            "PATIENT kinds (one value per patient first): percent_patients (share of patients meeting ALL conditions on one "
            "day; an outcome such as death is true for the patient), mean/median/min/max/stddev_patient (a patient-level "
            "column), mean_of_patient_max/min (mean of each patient's highest/lowest daily value), mean_change (mean of last "
            "minus first daily value), count_patients, share_of_subset (each group's share of the patients meeting the "
            "conditions, adds to 100; one group_by column). With `consecutive`: recovery_rate, mean_days_to_recovery, "
            "percent_among_recovered / _not_recovered. With `criteria`: criteria_coverage. DAY kinds (every ICU day is one "
            "observation): mean/median/max/min_daily, percent_days, count_days. Never mix patient and day kinds."
        ))
    column: str | None = Field(default=None, description="The column for the mean / median / max / min kinds.")
    conditions: list[Condition] = Field(default_factory=list, description="For percent_patients.")
    first_days: int | None = Field(default=None, description="Only look at the first N ICU days for this measure.")
    label: str = Field(default="", description="Short snake_case name for the result column.")


class Spec(BaseModel):
    # The form the model fills: who is included, how to group, which measures to report. Everything else is decided in code. Fields are checked against the dataset's columns before any SQL is written.
    # (a comment, not a docstring: a docstring would be sent to the model in the schema)
    fits: bool = Field(default=True, description="False when the question needs something this form cannot say; never pick a nearby column.")
    cohort: list[Condition] = Field(
        default_factory=list,
        description="Who is included. Patient attributes filter directly. Daily conditions (for example two treatment "
                    "flags) must hold on the SAME day. Empty means all patients.")
    cohort_first_days: int | None = Field(default=None, description="Daily cohort conditions only within the first N ICU days.")
    group_by: list[str] = Field(default_factory=list, description="Patient-level columns to group by (at most two).")
    changes: list[Change] = Field(default_factory=list, description="Changes between two ICU days that must all hold.")
    compare_to_rest: bool = Field(default=False, description="With changes: the patients meeting them and everyone else as two groups.")
    met_label: str = Field(default="Met both", description="Group label for patients meeting the changes.")
    rest_label: str = Field(default="Did not meet both", description="Group label for the others.")
    group_by_bands: Bands | None = Field(default=None, description="Ranges the question lists (age groups) as an extra group.")
    consecutive: Consecutive | None = Field(default=None, description="Cohort: N or more consecutive ICU days meeting the conditions.")
    recovery: Recovery | None = Field(default=None, description="With consecutive: recovered = N consecutive days meeting these, after the first run starts.")
    criteria: list[Condition] = Field(default_factory=list, description="Findings counted per patient ('any of the following abnormalities'): the group is how many each patient met.")
    criteria_first_days: int | None = Field(default=None, description="Criteria are met on any day in the first N ICU days.")
    criteria_label: str = Field(default="", description="Name of what is counted, e.g. abnormalities.")
    order_by: str = Field(default="", description="Label of the measure to rank by when not the first.")
    measures: list[Measure] = Field(default_factory=list)
    min_patients: int | None = Field(default=None, description="Smallest group to keep ('at least five patients' is 5).")
    order: Literal["desc", "asc"] | None = Field(default=None, description="Only when the question says rank, sort, order or top; sorts by the first measure.")
    limit: int | None = Field(default=None, description="Top N rows, only for a top-N question.")
    title: str = Field(default="", description="At most 8 words.")

    # Plain sentences about the wording rules that changed this form (not part of the schema the model sees).
    _notes: list[str] = PrivateAttr(default_factory=list)

    # Forms built per dataset hold plain strings where the schema says "enum"; dumping them is correct, so keep the log
    # free of pydantic's serializer warning about it.
    def model_dump(self, **kwargs):
        kwargs.setdefault("warnings", False)
        return super().model_dump(**kwargs)

    def model_dump_json(self, **kwargs):
        kwargs.setdefault("warnings", False)
        return super().model_dump_json(**kwargs)



def _clip_title(text: str | None, limit: int = 80) -> str:
    """A title of at most `limit` characters, cut at a word boundary (with an ellipsis), never inside a word."""
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    if text[limit - 1] != " " and " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:-\u2013\u2014(") + "\u2026"

class DoesNotFit(Exception):
    """The spec cannot be compiled safely; the normal SQL writer should be used instead.

    `form` holds the refused form as JSON (column names, operators and the numbers or labels of the question; no data) so
    the code that logs the refusal can say what the model wrote."""

    form: str | None = None


def _refused(exc: "DoesNotFit", spec: "Spec") -> "DoesNotFit":
    """The same refusal with the form the model wrote attached to its text."""
    if exc.form is not None:
        return exc
    try:
        text = spec.model_dump_json(exclude_defaults=True)
    except Exception:  # a refusal must never turn into another error
        return exc
    refused = DoesNotFit(f"{exc} [form: {text}]")
    refused.form = text
    return refused


# --- the form with the dataset's own column names as the only allowed values ---------------------------------------
# A structured-output request can pin a field to a list of values. Giving it the dictionary's column names means the
# model cannot write a column that does not exist; whatever it cannot say it signals with fits = false. The enum is an
# extra: every field is still checked against the data by the code below. Whether a provider enforces it while
# decoding depends on how the request is sent (strict JSON schema does; plain function calling only lists the values).

MAX_ENUM_COLUMNS = 400  # beyond this the schema gets too large to be worth it: the plain form is used

_spec_columns: ContextVar[tuple[str, ...] | None] = ContextVar("spec_columns", default=None)
_spec_question: ContextVar[str | None] = ContextVar("spec_question", default=None)


def _plain(value):
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value.value if isinstance(value, enum.Enum) else value


@functools.lru_cache(maxsize=16)
def _spec_model(columns: tuple[str, ...]) -> type[Spec]:
    column = enum.Enum("Column", [(f"c{i}", name) for i, name in enumerate(columns)], type=str)
    plain = classmethod(lambda cls, value: _plain(value))

    def derive(base, name, fields, validated):
        validators = {"_plain": field_validator(*validated, mode="after")(plain)} if validated else {}
        return create_model(name, __base__=base, __validators__=validators, **fields)

    condition = derive(Condition, "Condition", {"column": (column, ...)}, ["column"])
    change = derive(Change, "Change", {"column": (column, ...)}, ["column"])
    bands = derive(Bands, "Bands", {"column": (column, ...)}, ["column"])
    consecutive = derive(Consecutive, "Consecutive", {"conditions": (list[condition], Field(default_factory=list, description=Consecutive.model_fields["conditions"].description))}, [])
    recovery = derive(Recovery, "Recovery", {"conditions": (list[condition], Field(default_factory=list, description=Recovery.model_fields["conditions"].description))}, [])
    measure = derive(Measure, "Measure", {"column": (column | None, None), "conditions": (list[condition], Field(default_factory=list, description="For percent_patients and share_of_subset."))}, ["column"])
    return derive(Spec, "Spec", {
        "cohort": (list[condition], Field(default_factory=list, description=Spec.model_fields["cohort"].description)),
        "group_by": (list[column], Field(default_factory=list, description=Spec.model_fields["group_by"].description)),
        "changes": (list[change], Field(default_factory=list, description=Spec.model_fields["changes"].description)),
        "group_by_bands": (bands | None, Field(default=None, description=Spec.model_fields["group_by_bands"].description)),
        "criteria": (list[condition], Field(default_factory=list, description=Spec.model_fields["criteria"].description)),
        "consecutive": (consecutive | None, Field(default=None, description=Spec.model_fields["consecutive"].description)),
        "recovery": (recovery | None, Field(default=None, description=Spec.model_fields["recovery"].description)),
        "measures": (list[measure], Field(default_factory=list)),
    }, ["group_by"])


# --- only the fields a question's wording can use ---------------------------------------------------------------------
# Most questions need none of the change / run / criteria / share fields, yet the form used to offer all of them (about 700
# tokens of schema) and the hint rules then cleared whatever a small model wrote in them. Now the form offered to the
# model leaves a group out unless the question contains the wording that group's hint rule reads. The cues are the hint
# rules' own patterns, so a group is never missing when a rule would fill it from the wording. SECUREQUERY_SPEC_TRIM=off
# offers everything again.

_FIELD_GROUPS = {
    "changes": ("changes", "compare_to_rest", "met_label", "rest_label"),
    "bands": ("group_by_bands",),
    "run": ("consecutive", "recovery"),
    "criteria": ("criteria", "criteria_first_days", "criteria_label"),
}
_KIND_GROUPS = {"run": tuple(sorted(RECOVERY_KINDS)), "criteria": ("criteria_coverage",), "share": ("share_of_subset",)}
_ALL_GROUPS = frozenset(_FIELD_GROUPS) | {"share"}


def cue_groups(question: str | None) -> frozenset[str]:
    """The field groups this question's wording can use. No question (or trimming off) means all of them."""
    import os

    if question is None or os.getenv("SECUREQUERY_SPEC_TRIM", "on").strip().lower() in {"off", "0", "false", "no"}:
        return _ALL_GROUPS
    text = question
    groups: set[str] = set()
    if _CHANGE_PHRASE.search(text) or _CHANGE_NOUN.search(text) or _DAY_RANGE.search(text) or _COMPARE_NOT_MEET.search(text) \
            or _COMPARE_REST.search(text):
        groups.add("changes")
    if _BAND_CONTEXT.search(text):
        groups.add("bands")
    if _CONSECUTIVE.search(text) or re.search(r"\brecover", text, re.IGNORECASE):
        groups.add("run")
    if _criteria_wording(text) or _COUNT_OF_CRITERIA.search(text) or _LIST_OF_THRESHOLDS.search(text):
        groups.add("criteria")
    if _SHARE_WORDING.search(text) or re.search(r"\b(?:share|distribution|breakdown) of\b|\bsurviv\w*", text, re.IGNORECASE):
        groups.add("share")
    return frozenset(groups)


def _references(node, found: set[str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref":
                found.add(str(value).split("/")[-1])
            else:
                _references(value, found)
    elif isinstance(node, list):
        for value in node:
            _references(value, found)


def _trimmed_schema(schema: dict, groups: frozenset[str]) -> dict:
    """The JSON schema without the properties, definitions and measure kinds of the groups that are left out."""
    import copy

    schema = copy.deepcopy(schema)
    for group, fields in _FIELD_GROUPS.items():
        if group not in groups:
            for field in fields:
                schema.get("properties", {}).pop(field, None)
    definitions = schema.get("$defs", {})
    kind = definitions.get("Measure", {}).get("properties", {}).get("kind")
    if kind is not None:
        left_out = {name for group, names in _KIND_GROUPS.items() if group not in groups for name in names}
        if kind.get("enum"):
            kind["enum"] = [name for name in kind["enum"] if name not in left_out]
        text = kind.get("description", "")
        for phrase, group in ((" share_of_subset (each group's share of the patients meeting the conditions, adds to 100; one group_by column).", "share"),
                              (" With `consecutive`: recovery_rate, mean_days_to_recovery, percent_among_recovered / _not_recovered.", "run"),
                              (" With `criteria`: criteria_coverage.", "criteria")):
            if group not in groups:
                text = text.replace(phrase, "")
        if "share" not in groups:
            text = text.replace(" count_patients, share_of_subset (each group's share of the patients meeting the conditions, adds to 100; one group_by column).", " count_patients.")
        kind["description"] = text
    reachable: set[str] = set()
    _references(schema.get("properties", {}), reachable)
    grown = True
    while grown:
        grown = False
        for name in list(reachable):
            inner: set[str] = set()
            _references(definitions.get(name, {}), inner)
            if not inner <= reachable:
                reachable |= inner
                grown = True
    for name in [n for n in definitions if n not in reachable]:
        definitions.pop(name)
    return schema


@functools.lru_cache(maxsize=64)
def _trimmed_model(base: type[Spec], groups: frozenset[str]) -> type[Spec]:
    """`base` offering only `groups` to the model. It is still a `Spec`: a reply that carries a field the schema did not
    list is read like any other, the schema is only what the model is shown."""
    def model_json_schema(cls, *args, **kwargs):
        return _trimmed_schema(base.model_json_schema(*args, **kwargs), groups)

    return type(base.__name__, (base,), {"model_json_schema": classmethod(model_json_schema), "__module__": base.__module__})


def spec_model_for(columns, question: str | None = None) -> type[Spec]:
    """The form with `columns` as the only allowed column names (the plain form when there are none or too many), and,
    given the `question`, only the fields its wording can use."""
    names = tuple(dict.fromkeys(str(name) for name in columns))
    model = _spec_model(names) if 0 < len(names) <= MAX_ENUM_COLUMNS else Spec
    groups = cue_groups(question)
    return model if groups == _ALL_GROUPS else _trimmed_model(model, groups)


@contextmanager
def use_spec_columns(columns, question: str | None = None):
    """Columns (and the question) the form's model calls should be built for, for the code that makes the call but does
    not know the dataset."""
    token = _spec_columns.set(tuple(dict.fromkeys(str(name) for name in columns)))
    asked = _spec_question.set(question)
    try:
        yield
    finally:
        _spec_question.reset(asked)
        _spec_columns.reset(token)


def model_gave_up(spec: Spec, question: str | None = None) -> bool:
    """True when the model said the form cannot express the question (fits = false). With the column names pinned to the
    dictionary it can no longer signal a misfit by writing an unknown column, so this is that signal.
    SECUREQUERY_SPEC_HONOUR_FITS=off ignores it (a small local model sets it unreliably).

    A small model also sets fits = false on questions the form does express. It is not the last word when the question's
    own wording is one the form handles (a change between two days, a run of consecutive days, a comparison with those
    who did not meet, a share of a subset), or, when the question is not at hand, when the form itself uses one of those
    shapes: the hints and the compiler still refuse a form that does not fit."""
    import os

    if os.getenv("SECUREQUERY_SPEC_HONOUR_FITS", "on").strip().lower() in {"off", "0", "false", "no"}:
        return False
    if spec.fits is not False:
        return False
    if question is not None and form_handles_wording(question):
        return False
    if spec.changes or spec.consecutive is not None or spec.recovery is not None or spec.compare_to_rest \
            or spec.group_by_bands is not None or any(m.kind == "share_of_subset" or m.kind in RECOVERY_KINDS for m in spec.measures):
        return False
    return True


# Only the distribution wording: "the percentage of surviving patients discharged to each location", "what share of the
# survivors went to each". "The percentage of ventilated patients in each unit" is a rate per group, not a share of a subset.
_SHARE_WORDING = re.compile(
    r"\bpercentage of (?:the )?surviv\w+(?:\s+\w+){0,2}?\s+patients?\b[^.]{0,80}\b(?:to|in|at) each\b|"
    r"\bpercentage of (?:the )?(?:\w+\s+)?patients? discharged\b[^.]{0,80}\b(?:to|in|at) each\b|"
    r"\bshare of (?:the )?(?:surviv\w+|discharged)\b[^.]{0,60}\b(?:by|across|for each|to each)\b|\bwhat (?:percentage|share) of (?:the )?surviv\w+", re.IGNORECASE)


def form_handles_wording(question: str) -> bool:
    """True when the question uses wording that one of the form's own shapes is built for."""
    text = question or ""
    return bool(_CHANGE_PHRASE.search(text) and _DAY_RANGE.search(text)) or bool(_CONSEC_RUN.search(text)) \
        or bool(_COMPARE_NOT_MEET.search(text)) or bool(_SHARE_WORDING.search(text)) or _criteria_wording(text)


def spec_schema() -> type[Spec]:
    """The form to ask the model for right now: the enum version when `use_spec_columns` is active."""
    columns, question = _spec_columns.get(), _spec_question.get()
    return spec_model_for(columns or (), question) if (columns or question is not None) else Spec


class Compiled(BaseModel):
    """What compile_spec returns: the SQL, a title and explanation, what the answer counts, and the output columns in
    order.
    """
    sql: str
    title: str
    explanation: str
    counted_by: Literal["patients", "icu_stays", "patient_days", "percent", "value", "text"]
    denominator: Literal["patients", "patient_days"] | None = None
    key_columns: list[str]
    n_column: str | None = None
    assumptions: list[str] = Field(default_factory=list)
    columns: list[str] = Field(default_factory=list, description="Output columns in order: groups, measures, count.")
    measure_columns: list[list[str]] = Field(default_factory=list, description="The output columns of each measure, in order (a coverage measure has one per criterion).")
    how_computed: dict | None = Field(default=None, description="Plain-language steps, columns and assumptions (`question.answer_explanation`).")


# --- facts about the data ---------------------------------------------------------------------------------------


def _dictionary():
    """The dictionary of the dataset this request runs on (None when there is none)."""
    try:
        from sql_agent.tools.database import read_data_dictionary

        return read_data_dictionary()
    except Exception:
        return None


def _roles(frame: pd.DataFrame):
    return _dr.roles_for(frame, _dictionary())


def entity_column(frame: pd.DataFrame) -> str | None:
    """The column that identifies one patient, as the dictionary describes it. A dataset with one row per ICU stay (the
    dictionary describes a stay identifier and no patient identifier) has the stay as its entity."""
    roles = _roles(frame)
    return roles["entity"] or roles["stay"]


def day_column(frame: pd.DataFrame) -> str | None:
    """The day number of a daily row, as the dictionary describes it. An HOURLY index is not a day number: the day-based
    shapes need whole days, so they get no day column and refuse (`day_unit`)."""
    roles = _roles(frame)
    return None if roles.day_unit == "hour" else roles["day"]


def day_unit(frame: pd.DataFrame) -> str | None:
    return _roles(frame).day_unit


def _levels(frame: pd.DataFrame) -> dict[str, str | None]:
    return {str(k): v for k, v in _dr.levels_for(frame, _dictionary()).items()}


def one_row_per_stay(frame: pd.DataFrame) -> bool:
    """The dictionary describes a stay identifier, no patient identifier and no day number: each row is one stay."""
    roles = _roles(frame)
    return roles["entity"] is None and roles["stay"] is not None and roles["day"] is None


def constant_columns(frame: pd.DataFrame, entity: str) -> set[str]:
    """The patient-level columns: the ones the dictionary says are Patient or Visit level (one value per entity). In a
    dataset the dictionary describes as one row per stay, a column whose level it leaves unstated is per stay as well."""
    per_stay = one_row_per_stay(frame)
    return {name for name, level in _levels(frame).items()
            if name != entity and (level in {"Patient", "Visit"} or (per_stay and level is None))}


def daily_columns(frame: pd.DataFrame) -> set[str]:
    """The columns the dictionary says are Day level (one value per ICU day)."""
    return {name for name, level in _levels(frame).items() if level == "Day"}


def _is_flag(frame: pd.DataFrame, column: str) -> bool:
    """A two-valued 0/1 column, as the dictionary says (declared type binary, or a stated 0/1 coding). False when the
    dictionary does not say."""
    return _dr.is_binary(str(column), frame, _dictionary()) is True


def _snake(text: str) -> str:
    cleaned = re.sub(r"[^0-9a-zA-Z]+", "_", text or "").strip("_").lower()
    return cleaned if cleaned and not cleaned[0].isdigit() else f"m_{cleaned}" if cleaned else ""


# --- compiler ---------------------------------------------------------------------------------------------------


class _Compiler:
    def __init__(self, frame: pd.DataFrame):
        self.frame = frame
        self.entity = entity_column(frame)
        if self.entity is None:
            raise DoesNotFit("the dictionary does not say which column identifies a patient (or an ICU stay)")
        self.day = day_column(frame)
        self.hourly = day_unit(frame) == "hour"
        self.constant = constant_columns(frame, self.entity)
        self.daily = daily_columns(frame)
        # the dictionary does not say whether these are per patient or per day: a form cannot use them
        self.unknown = {str(c) for c in frame.columns} - self.constant - self.daily - {self.entity, self.day}
        self.lookup = {str(c).lower(): str(c) for c in frame.columns}

    def column(self, name: str | None) -> str:
        real = self.lookup.get((name or "").strip().lower())
        if real is None:
            raise DoesNotFit(f"unknown column {name!r}")
        if real in self.unknown:
            raise DoesNotFit(f"the dictionary does not say whether {real} is per patient or per day")
        return real

    def literal(self, column: str, raw: str) -> str:
        series = self.frame[column]
        text = (raw or "").strip()
        if pd.api.types.is_numeric_dtype(series):
            try:
                number = float(text)
            except ValueError as exc:
                raise DoesNotFit(f"{column} is numeric but the value is {text!r}") from exc
            return repr(int(number)) if number.is_integer() else repr(number)
        labels = {str(v).lower(): str(v) for v in series.dropna().unique()}
        if text.lower() not in labels:
            raise DoesNotFit(f"{text!r} is not a label of {column}")
        return "'" + labels[text.lower()].replace("'", "''") + "'"

    def test(self, condition: Condition) -> str:
        column = self.column(condition.column)
        return f"{column} {OPERATORS[condition.op]} {self.literal(column, condition.value)}"

    def window(self, first_days: int | None) -> str | None:
        if first_days is None:
            return None
        if self.hourly:
            raise DoesNotFit("the dictionary describes an hourly index, not a day number: a first-N-days window needs whole days")
        if self.day is None or first_days < 1:
            raise DoesNotFit("a first-N-days window needs a day column the dictionary describes")
        return f"{self.day} <= {int(first_days)}"


# --- concepts the question's words name, found in the DICTIONARY (names, descriptions, types): never by a literal column name ---

_DIED_CONCEPT = re.compile(r"deat|died|dying|mortal|expir|decease|\bdead\b|fatal", re.IGNORECASE)
_SURVIVED_CONCEPT = re.compile(r"surviv|\balive\b", re.IGNORECASE)


def _death_flag(frame: pd.DataFrame) -> tuple[str, str]:
    """(column, the value that means the patient died), from the dictionary: the column it describes as the in-hospital
    death flag; a column it describes as survival (survived, alive) means died when it is 0. Refuses when the dictionary
    describes no single such column."""
    roles = _roles(frame)
    column = roles["outcome_death"]
    dictionary = _dictionary()
    if column is None:  # a survival flag ("survived: 1 = alive") is the death flag read the other way round
        survival = [
            name for name in map(str, frame.columns)
            if _dr.is_binary(name, frame, dictionary) and _dr.level_of(name, frame, dictionary) in {"Patient", "Visit"}
            and _SURVIVED_CONCEPT.search(str(_dr.column_info(name, frame, dictionary)["description"] or ""))
            and not _DIED_CONCEPT.search(str(_dr.column_info(name, frame, dictionary)["description"] or ""))]
        if len(survival) != 1:
            raise DoesNotFit(roles.notes.get("outcome_death") or "the dictionary has no single column for in-hospital death")
        return survival[0], "0"
    info = _dr.column_info(column, frame, dictionary)
    text = f"{info['description'] or ''} {info['units_or_values'] or ''}"
    died, survived = len(_DIED_CONCEPT.findall(text)), len(_SURVIVED_CONCEPT.findall(text))
    return column, "1" if died >= survived else "0"


def _stay_length_columns(frame: pd.DataFrame, where: str) -> list[str]:
    """The patient-level number the dictionary describes as the length of the ICU ('icu') or hospital ('hospital') stay."""
    column = _roles(frame)["icu_los" if where == "icu" else "hospital_los"]
    return [column] if column else []


_YES = {"yes", "true", "y", "present", "positive", "1"}
_NO = {"no", "false", "n", "absent", "negative", "0"}


_OP_IN_VALUE = re.compile(r"^\s*(>=|<=|!=|<>|==|>|<|=)\s*(.+?)\s*$")
_PLACEHOLDER = re.compile(r"(all|any|every|none|null|nan|n/?a|%.*|\{.*\}|<.*>)?", re.IGNORECASE)
_USES_CONDITIONS = {"percent_patients", "percent_days", "count_days", "share_of_subset", "percent_among_recovered",
                    "percent_among_not_recovered"}
_DAY_TO_PATIENT = {"mean_patient": "mean_daily", "median_patient": "median_daily", "percent_patients": "percent_days",
                   "count_patients": "count_days"}


def _clean_condition(cond: Condition, c: "_Compiler") -> Condition | None:
    """A comparison written inside the value (">=8") is the operator; a placeholder ("all", "%s") is no condition; a
    bound the day number always meets ("icu_day >= 1") says nothing."""
    value, op = (cond.value or "").strip(), cond.op
    if _PLACEHOLDER.fullmatch(value):
        return None
    found = _OP_IN_VALUE.match(value)
    if found:
        op = {"==": "=", "<>": "!="}.get(found.group(1), found.group(1))
        value = found.group(2).strip().strip("'\"")
        if _PLACEHOLDER.fullmatch(value):
            return None
    real = c.lookup.get(cond.column.strip().lower())
    if real is not None and real == c.day:
        try:
            bound, first = float(value), float(c.frame[real].min())
        except ValueError:
            bound = first = None
        if bound is not None and ((op == ">=" and bound <= first) or (op == ">" and bound < first)):
            return None
    if real is not None and _is_flag(c.frame, real):
        try:
            number = float(value)
        except ValueError:
            number = None
        # on a 0/1 flag ">0", ">=1" and "!=0" all mean "is 1"; "<1", "<=0" and "!=1" mean "is 0"
        if number is not None and ((op == ">" and number == 0) or (op == ">=" and number == 1) or (op == "!=" and number == 0)):
            op, value = "=", "1"
        elif number is not None and ((op == "<" and number == 1) or (op == "<=" and number == 0) or (op == "!=" and number == 1)):
            op, value = "=", "0"
    return Condition(column=cond.column, op=op, value=value)


def _consistent(conditions: list[Condition], c: "_Compiler", groups: set[str]) -> list[Condition]:
    """Two different equalities on one column can never both hold. When that column is a group, the model was listing
    the groups: drop them. Otherwise the form contradicts itself and must not be run."""
    values: dict[str, set[str]] = {}
    for cond in conditions:
        real = c.lookup.get(cond.column.strip().lower())
        if cond.op == "=" and real is not None:
            values.setdefault(real, set()).add(cond.value.strip().lower())
    clashing = {real for real, seen in values.items() if len(seen) > 1}
    kept = []
    for cond in conditions:
        real = c.lookup.get(cond.column.strip().lower())
        if real in clashing:
            if real in groups:
                continue
            raise DoesNotFit(f"contradictory conditions on {real}")
        kept.append(cond)
    return kept


def _interval(op: str, value: float):
    inf = float("inf")
    return {">": (value, inf, False, False), ">=": (value, inf, True, False), "<": (-inf, value, False, False),
            "<=": (-inf, value, False, True), "=": (value, value, True, True)}.get(op)


def _cannot_both_hold(a: Condition, b: Condition, c: "_Compiler") -> bool:
    """True when no value of one column can satisfy both conditions (">150" and "<150", "= 1" and "= 0")."""
    column = c.lookup.get(a.column.strip().lower())
    if column is None or column != c.lookup.get(b.column.strip().lower()):
        return False
    left, right = (a.value or "").strip().strip("'\"").lower(), (b.value or "").strip().strip("'\"").lower()
    if not pd.api.types.is_numeric_dtype(c.frame[column]):
        return (a.op == "=" and b.op == "=" and left != right) or (
            {a.op, b.op} == {"=", "!="} and left == right)
    try:
        x, y = float(left), float(right)
    except ValueError:
        return False
    if {a.op, b.op} == {"=", "!="}:
        return x == y
    first, second = _interval(a.op, x), _interval(b.op, y)
    if first is None or second is None:
        return False
    low_a, high_a, lo_closed_a, hi_closed_a = first
    low_b, high_b, lo_closed_b, hi_closed_b = second
    if high_a < low_b or high_b < low_a:
        return True
    if high_a == low_b:
        return not (hi_closed_a and lo_closed_b)
    if high_b == low_a:
        return not (hi_closed_b and lo_closed_a)
    return False


def _condition_key(cond: Condition, c: "_Compiler") -> tuple:
    return (c.lookup.get(cond.column.strip().lower()), cond.op, cond.value.strip().lower())


def _cleaned(spec: Spec, c: "_Compiler") -> Spec:
    groups = {c.lookup[g.strip().lower()] for g in spec.group_by if g.strip().lower() in c.lookup}
    share = any(m.kind == "share_of_subset" for m in spec.measures)

    def off_group(conditions: list[Condition]) -> list[Condition]:
        # A share is taken over every category of the group column. A model that lists the categories as conditions
        # ("location = Home", "location = Hospice") contradicts itself and would drop categories: they are not conditions.
        return [x for x in conditions if not (share and c.lookup.get(x.column.strip().lower()) in groups)]

    cohort = _consistent([k for k in (_clean_condition(x, c) for x in off_group(spec.cohort)) if k], c, groups)
    measures = []
    for measure in spec.measures:
        column = c.lookup.get((measure.column or "").strip().lower())
        # Only some kinds use conditions. A small model writes meaningless ones next to means ("icu_length_of_stay_days =
        # 1"): they are dropped before anything is validated. The exception: a mean of a DAILY column with conditions is
        # a share of patients meeting them, which `normalize_spec` turns into a percent below.
        daily_mean = measure.kind in {"mean_patient", "median_patient"} and column is not None and column not in c.constant \
            and not re.search(r"\b(change|difference|delta|first and last)\b", (measure.label or "").lower())
        if measure.kind not in _USES_CONDITIONS and not daily_mean:
            measures.append(measure.model_copy(update={"conditions": []}))
            continue
        conditions = _consistent([k for k in (_clean_condition(x, c) for x in off_group(measure.conditions)) if k], c, set())
        measures.append(measure.model_copy(update={"conditions": conditions}))
    # A percent over a cohort that is already restricted to ALL the same conditions is always 100: it was meant as the
    # measure, so the copies leave the cohort. A percent with more conditions than the cohort shares keeps the shared
    # ones in both places ("stayed three days" limits who is counted AND is part of "ventilated and stayed three days").
    percent_kinds = {"percent_patients", "percent_days"}
    cohort_keys = {_condition_key(x, c) for x in cohort}
    trivial: set = set()
    for m in measures:
        if m.kind in percent_kinds and m.conditions:
            keys = {_condition_key(x, c) for x in m.conditions}
            if keys <= cohort_keys:
                trivial |= keys
    if trivial:
        cohort = [x for x in cohort if _condition_key(x, c) not in trivial]
    # Only a cohort condition and a percent condition that cannot both hold are a form that contradicts itself.
    for m in measures:
        if m.kind in percent_kinds:
            for measured in m.conditions:
                if any(_cannot_both_hold(kept, measured, c) for kept in cohort):
                    raise DoesNotFit("the cohort and the percent ask for the same column in ways that cannot both hold")
    unique, seen = [], set()
    for m in measures:  # the same measure twice is one measure
        key = (m.kind, (m.column or "").lower(), tuple(_condition_key(x, c) for x in m.conditions), m.first_days)
        if key not in seen:
            seen.add(key)
            unique.append(m)
    # A "first N days" window with no same-day event to apply it to would be silently ignored: it belongs on the daily
    # measures. (Day-grain forms keep it: there it limits which days are summarised.)
    window = spec.cohort_first_days
    day_form = any(m.kind in DAY_KINDS for m in unique) or any(g not in c.constant and g != c.entity for g in groups)
    event = any(c.lookup.get(x.column.strip().lower()) not in c.constant and c.lookup.get(x.column.strip().lower()) != c.day
                for x in cohort if c.lookup.get(x.column.strip().lower()))
    if window and not event and not day_form:
        unique = [m.model_copy(update={"first_days": m.first_days or window})
                  if m.kind in {"mean_of_patient_max", "mean_of_patient_min", "mean_change"}
                  or (m.kind == "percent_patients" and any(c.lookup.get(x.column.strip().lower()) not in c.constant for x in m.conditions))
                  else m for m in unique]
        spec = spec.model_copy(update={"cohort_first_days": None})
    # grouping by a daily column (the day number) is a question about days: patient measures become their day versions
    if any(g not in c.constant and g != c.entity for g in groups):
        unique = [m.model_copy(update={"kind": _DAY_TO_PATIENT.get(m.kind, m.kind)}) for m in unique]
    update = {"cohort": cohort, "measures": unique}
    if spec.criteria:
        update["criteria"] = [k for k in (_clean_condition(x, c) for x in spec.criteria) if k]
    for field in ("consecutive", "recovery"):
        part = getattr(spec, field)
        if part is not None:
            update[field] = part.model_copy(update={"conditions": _consistent(
                [k for k in (_clean_condition(x, c) for x in part.conditions) if k], c, set())})
    return spec.model_copy(update=update)


def normalize_spec(spec: Spec, c: "_Compiler") -> Spec:
    """Repair the slips a small model makes while filling the form, using the data to decide what it meant.

    - "yes"/"no"/"true" for a 0/1 column becomes 1/0.
    - A condition on the day column in the cohort (icu_day <= 3) is the cohort's first-days window.
    - A mean of a 0/1 flag ("mean in_hospital_death") is a rate, so it becomes a percent of patients.
    """
    spec = _cleaned(spec, c)
    binary = {str(col) for col in c.frame.columns if _is_flag(c.frame, col)}

    def fix(condition: Condition) -> Condition:
        real = c.lookup.get(condition.column.strip().lower())
        word = condition.value.strip().lower()
        if real in binary and word in _YES | _NO:
            return condition.model_copy(update={"value": "1" if word in _YES else "0"})
        return condition

    cohort, first_days = [], spec.cohort_first_days
    for condition in map(fix, spec.cohort):
        real = c.lookup.get(condition.column.strip().lower())
        if real is not None and real == c.day and condition.op in {"<=", "<"}:
            try:
                bound = int(float(condition.value)) - (1 if condition.op == "<" else 0)
            except ValueError:
                raise DoesNotFit("the day bound is not a number")
            first_days = bound if first_days is None else min(first_days, bound)
            continue
        cohort.append(condition)

    measures = []
    for measure in spec.measures:
        column = c.lookup.get((measure.column or "").strip().lower())
        daily_column = column is not None and column not in c.constant
        label = (measure.label or "").lower()
        says_change = bool(re.search(r"\b(change|difference|delta|first and last)\b", label))
        if daily_column and says_change and measure.kind in {
            "mean_patient", "median_patient", "mean_of_patient_max", "mean_of_patient_min"
        }:
            # "Average change between the first and last day" is a change over the stay, whatever kind was picked
            # (a mean of the peak, or of the column itself, answers a different question).
            measure = Measure(kind="mean_change", column=column, label=measure.label)
        elif measure.kind in {"mean_patient", "median_patient"} and daily_column:
            # A daily column cannot be a patient column: a share of patients meeting the conditions written next to it,
            # otherwise a plain daily mean ("average heart rate by sex" is over ICU days).
            if not measure.conditions:
                measure = Measure(kind="mean_daily" if measure.kind == "mean_patient" else "median_daily",
                                  column=column, first_days=measure.first_days, label=measure.label)
            elif measure.conditions:
                measure = Measure(kind="percent_patients", conditions=measure.conditions, first_days=measure.first_days,
                                  label=measure.label)
        elif measure.kind == "mean_patient" and column in binary and column in c.constant:
            measure = Measure(kind="percent_patients", label=measure.label,
                              conditions=[Condition(column=column, op="=", value="1")])
        elif measure.kind == "percent_patients":
            measure = measure.model_copy(update={"conditions": [fix(cond) for cond in measure.conditions]})
        measures.append(measure)
    extra = {field: getattr(spec, field).model_copy(update={"conditions": [fix(x) for x in getattr(spec, field).conditions]})
             for field in ("consecutive", "recovery") if getattr(spec, field) is not None}
    return spec.model_copy(update={
        "cohort": cohort, "cohort_first_days": first_days, "measures": measures, **extra,
    })


_ORDER_WORDS = re.compile(r"\b(rank|ranked|ranking|order|sort|sorted|top|highest|lowest|descending|ascending|"
                          r"most|least|largest|smallest)\b", re.IGNORECASE)
_AT_BOUND = re.compile(r"\bat\s+(?:least|most)\b", re.IGNORECASE)  # "at least 6" is a threshold, not a sort
_EXPLICIT_ORDER = re.compile(r"\b(rank|ranked|ranking|order|ordered|sort|sorted|descending|ascending|top)\b", re.IGNORECASE)


def _asks_for_order(question: str, explicit_only: bool = False) -> bool:
    """The question asks for a sort. "At least" / "at most" are thresholds. A question that counts criteria names measures
    ("highest creatinine") that are not a ranking, so only the plain ranking words count there."""
    text = _AT_BOUND.sub(" ", question or "")
    return bool((_EXPLICIT_ORDER if explicit_only else _ORDER_WORDS).search(text))


_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
                 "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
                 "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
                 "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100}
_NUMBER = r"(?:\d+|" + "|".join(_NUMBER_WORDS) + r")"
# "the first three ICU days", "within 48 hours": a time window, not a count of rows
_WINDOW = re.compile(rf"\b{_NUMBER}\s+(?:\w+\s+)?(?:days?|weeks?|months?|hours?|years?|visits?)\b", re.IGNORECASE)
_N_TOP = re.compile(
    r"\b(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|twelve|fifteen|twenty)\s+(?:\w+\s+){0,2}?"
    r"(?:highest|lowest|top|best|worst|largest|smallest|most|least)\b", re.IGNORECASE)
_TOP_N = re.compile(
    rf"\b(?:top|first|best|worst|highest|lowest)\s+({_NUMBER})\b(?!\s+(?:\w+\s+)?(?:days?|weeks?|months?|hours?|years?|visits?)\b)",
    re.IGNORECASE)


def _as_int(token: str) -> int | None:
    token = token.lower()
    return int(token) if token.isdigit() else _NUMBER_WORDS.get(token)


def _numbers_outside_windows(question: str) -> set[int]:
    """Every whole number the question states, except those that belong to a time window ("first three ICU days")."""
    text = _WINDOW.sub(" ", question or "")
    found = (_as_int(m.group(0)) for m in re.finditer(rf"\b{_NUMBER}\b", text, re.IGNORECASE))
    return {n for n in found if n is not None}


_GROUPING = re.compile(
    r"\b(by|per|each|every|across|between|split|stratif\w*|broken down|breakdown|group(?:ed|s)?|compar\w*|versus|vs|"
    r"which|top|rank\w*|highest|lowest|most|least|distribution)\b", re.IGNORECASE)
_PATIENT_DAYS = re.compile(r"\bpatient[- ]days?\b|\bhow many (?:icu |hospital )?days\b|\bnumber of (?:icu |hospital )?days\b", re.IGNORECASE)


def _numbers_stated(question: str) -> list[float]:
    """Every number the question gives, as digits (1,000 and 2.5 too) or as a number word."""
    text = question or ""
    found = [float(m.group(0).replace(",", "")) for m in re.finditer(r"\d[\d,]*(?:\.\d+)?", text)]
    found += [float(n) for m in re.finditer(rf"\b{_NUMBER}\b", text, re.IGNORECASE) if (n := _as_int(m.group(0))) is not None]
    return found


def _stated(value: float, numbers: list[float]) -> bool:
    return any(abs(value - n) < 1e-9 for n in numbers)


def _drop_unnamed_group_categories(spec: Spec, question: str, frame: pd.DataFrame) -> Spec:
    """`sex = Female` as a condition while the question groups by sex and never says female: the group is the breakdown,
    the condition is the model's invention."""
    c = _Compiler(frame)
    groups = {c.lookup.get(g.strip().lower()) for g in spec.group_by}
    lowered = (question or "").lower()

    def keep(conditions: list[Condition]) -> list[Condition]:
        out = []
        for x in conditions:
            real = c.lookup.get(x.column.strip().lower())
            if real in groups and real is not None and not pd.api.types.is_numeric_dtype(frame[real]) and x.op == "=" \
                    and not any(t.lower() in lowered for t in re.findall(r"[A-Za-z]{3,}", x.value)):
                continue
            out.append(x)
        return out

    return _map_conditions(spec, keep)


def _checked_against_question(spec: Spec, question: str, frame: pd.DataFrame) -> Spec:
    """Everything the form says must come from the question: a number the question never gave, or a category it never
    mentions, is the model inventing a cohort, and is refused rather than run."""
    c = _Compiler(frame)
    numbers, lowered = _numbers_stated(question), (question or "").lower()
    for cond in _all_conditions(spec):
        real = c.lookup.get(cond.column.strip().lower())
        if real is None:
            continue
        series = frame[real]
        if pd.api.types.is_numeric_dtype(series):
            try:
                number = float(cond.value)
            except ValueError as exc:
                raise DoesNotFit(f"{real} is numeric but the value is {cond.value!r}") from exc
            flag = _is_flag(frame, real)
            if not (flag and number in (0, 1)) and not _stated(number, numbers):
                raise DoesNotFit(f"{cond.value} is not a number the question gives")
        elif not any(token.lower() in lowered for token in re.findall(r"[A-Za-z]{3,}", cond.value)):
            raise DoesNotFit(f"{cond.value!r} is not mentioned in the question")
    windows = {
        "cohort_first_days": spec.cohort_first_days if spec.cohort_first_days is None or _stated(spec.cohort_first_days, numbers) else None
    }
    measures = [m.model_copy(update={"first_days": m.first_days if m.first_days is None or _stated(m.first_days, numbers) else None})
                for m in spec.measures]
    return spec.model_copy(update={**windows, "measures": measures})


_EXTREME = re.compile(
    r"(?:\btheir|\beach patient'?s|\bper patient|\bpatient'?s)\s+(?:\w+\s+){0,2}?(lowest|minimum|min|highest|maximum|max|peak|worst)\b", re.IGNORECASE)
_LOW_WORDS = {"lowest", "minimum", "min", "worst"}
_FILLER_STEMS = {"the", "and", "for", "with", "that", "this", "from", "their", "over", "per", "each", "any", "was", "are", "has", "who", "not"}


def _extremes_from_wording(spec: Spec, question: str, frame: pd.DataFrame) -> Spec:
    """"the mean of their lowest MAP" is the mean over patients of each patient's lowest value, not a mean over days."""
    c = _Compiler(frame)
    text = question or ""
    described = _descriptions()
    measures = []
    for m in spec.measures:
        column = c.lookup.get((m.column or "").strip().lower())
        # "their lowest MAP" is about the column whose words follow it; "average heart rate for patients with their highest
        # lactate above 4" is not about the heart rate
        own = _own_words(column or "", described)
        found = next((f for f in _EXTREME.finditer(text) if (own - _FILLER_STEMS) & _stems(text[f.end():f.end() + 40])), None)
        word = (found.group(1) if found else None) or next(
            (w for w in ("lowest", "highest", "peak", "minimum", "maximum") if w in (m.label or "").lower()), None)
        if m.kind in {"mean_patient", "mean_daily"} and column is not None and column not in c.constant and word:
            m = m.model_copy(update={"kind": "mean_of_patient_min" if word.lower() in _LOW_WORDS else "mean_of_patient_max"})
        measures.append(m)
    return spec.model_copy(update={"measures": measures})


_BREAKDOWN = re.compile(r"\b(?:by|per|for each|each|across|split by|grouped by|broken down by|stratified by)\s+((?:\w+\s+){0,3}\w+)", re.IGNORECASE)
_TREND = re.compile(r"\b(trend|trajectory|over time|moves?|varies|vary|evolves?|each day|per day|day by day|by day)\b", re.IGNORECASE)
# words that name the same thing in a question; each group is one string of synonyms (language, not dataset columns)
_SYNONYM_GROUPS = [set(group.split()) for group in ("dx diagnosis", "gender sex", "pts patients")]


def _with_synonyms(word: str) -> set[str]:
    """The word and the words that mean the same, whichever of them the dictionary's labels use."""
    lowered = word.lower()
    for group in _SYNONYM_GROUPS:
        if lowered in group:
            return set(group)
    return {lowered}


def _require_named_breakdown(spec: Spec, question: str, frame: pd.DataFrame) -> None:
    """If the wording names a breakdown ("split by sex", "per admission source", "how does X move over the days") and the
    form has no group, the form is incomplete, and answering one overall number would be silently wrong."""
    if spec.group_by or spec.group_by_bands is not None or spec.criteria:
        return
    c = _Compiler(frame)
    entity_words = {w for w in re.split(r"[_\W]+", c.entity.lower()) if w}
    named = set()
    for column in frame.columns:
        if column == c.entity or (column not in c.constant and column != c.day):
            continue
        named |= {w for w in re.split(r"[_\W]+", str(column).lower()) if len(w) >= 3 and w not in {"icu", "id", "days", "the"}}
    for phrase in _BREAKDOWN.findall(question or ""):
        words = {f for w in re.findall(r"[A-Za-z]+", phrase) for f in _with_synonyms(w)}
        if (words & named) and not (words & entity_words):
            raise DoesNotFit("the question names a breakdown that the form does not have")
    if _TREND.search(question or "") and c.day is not None:
        raise DoesNotFit("the question asks how something changes day by day, but the form has no group by day")


_WINDOW_PHRASE = re.compile(rf"\b(?:first|within the first|during the first|over the first)\s+({_NUMBER})\s+(?:icu\s+|hospital\s+)?days?\b", re.IGNORECASE)
_DAILY_BASED = {"percent_patients", "mean_of_patient_max", "mean_of_patient_min", "mean_change", "mean_daily", "median_daily",
                "max_daily", "min_daily", "percent_days", "count_days"}


def _window_from_wording(spec: Spec, question: str, frame: pd.DataFrame) -> Spec:
    """A "first N days" the question states and the form left out: the same-day event's window when there is such an
    event, otherwise the window of the daily measures."""
    found = _WINDOW_PHRASE.search(question or "")
    n = _as_int(found.group(1)) if found else None
    if spec.criteria:  # "during their first three ICU days" belongs to the criteria, not to the measures
        return spec
    if not n or spec.cohort_first_days is not None or any(m.first_days is not None for m in spec.measures):
        return spec
    c = _Compiler(frame)
    if any(c.lookup.get(x.column.strip().lower()) not in c.constant and c.lookup.get(x.column.strip().lower()) != c.day
           for x in spec.cohort if c.lookup.get(x.column.strip().lower())):
        return spec.model_copy(update={"cohort_first_days": n})
    measures = [m.model_copy(update={"first_days": n}) if m.kind in _DAILY_BASED and m.kind != "percent_patients" or (
        m.kind == "percent_patients" and any(c.lookup.get(x.column.strip().lower()) not in c.constant for x in m.conditions)) else m
        for m in spec.measures]
    return spec.model_copy(update={"measures": measures})


# --- changes between two days, comparison groups and bands ---------------------------------------------------------

_FALL_VERBS = r"decreas\w*|fell|fall\w*|drop\w*|declin\w*|reduc\w*|lower\w*|went down|dipped"
_RISE_VERBS = r"increas\w*|rose|ris(?:es|en|ing|e)|elevat\w*|grew|grow\w*|climb\w*|went up|gained|jumped"
# "improve" and "worsen" have no direction of their own: it depends on whether a higher value of that column is better
_BETTER_VERBS = r"improv\w*"
_WORSE_VERBS = r"worsen\w*|deteriorat\w*"
# language cues about clinical concepts (what a higher value means), matched against the DICTIONARY description, not column names
_HIGHER_IS_BETTER = re.compile(r"gcs|glasgow|spo2|oxygen|map\b|arterial|systolic|pao2|platelet|hemoglobin|bicarbonate|urine|albumin", re.IGNORECASE)
_LOWER_IS_BETTER = re.compile(r"lactate|creatinine|bilirubin|\bbun\b|urea|sofa", re.IGNORECASE)


def _direction_of(verb: str, column: str) -> str:
    """fall or rise. `improve` / `worsen` need the column: a higher GCS is better, a higher lactate is worse; any other
    column has no clear better direction, and guessing it would answer the opposite question."""
    if re.fullmatch(_FALL_VERBS, verb, re.IGNORECASE):
        return "fall"
    if re.fullmatch(_RISE_VERBS, verb, re.IGNORECASE):
        return "rise"
    better = bool(re.fullmatch(_BETTER_VERBS, verb, re.IGNORECASE))
    words = _descriptions().get(column) or column.replace("_", " ")  # what the dictionary says the column is; the name only without a description
    up_is_good = True if _HIGHER_IS_BETTER.search(words) else (False if _LOWER_IS_BETTER.search(words) else None)
    if up_is_good is None:
        raise DoesNotFit(f"'{verb}' has no clear direction for {column}")
    return "rise" if better == up_is_good else "fall"


_CHANGE_PHRASE = re.compile(
    rf"\b(?P<verb>{_FALL_VERBS}|{_RISE_VERBS}|{_BETTER_VERBS}|{_WORSE_VERBS})\s+(?:by\s+(?:at least|more than|over|no less than|>=|\u2265)?|(?:at least|more than|over|no less than|>=|\u2265))\s*(?P<num>\d+(?:\.\d+)?)", re.IGNORECASE)
_DAY_RANGE = re.compile(r"\bbetween\s+(?:icu\s+)?day\s+(\d+)\s+and\s+(?:icu\s+)?day\s+(\d+)\b|\bfrom\s+(?:icu\s+)?day\s+(\d+)\s+to\s+(?:icu\s+)?day\s+(\d+)\b", re.IGNORECASE)
_COMPARE_REST = re.compile(
    r"\b(?:compar\w+|against|versus|vs\.?|relative to)\b[^.]{0,120}?\b(?:did not|do not|don'?t|didn'?t|not)\s+meet\b|"
    r"\b(?:everyone else|the rest(?!\s+of\b)|all other patients|remaining patients)\b|"
    # "compare them with the other patients", "compared with patients who did not, for each sex": the others are the rest
    r"\bcompar\w+\b[^.]{0,80}?\b(?:with|to|against)\s+(?:the\s+)?(?:other|remaining)\s+patients\b|"
    r"\bcompar\w+\b[^.]{0,80}?\b(?:with|to|against)\s+(?:the\s+)?(?:patients|those|ones)\s+(?:who\s+)?(?:did not|do not|don'?t|didn'?t)\b",
    re.IGNORECASE)
_BAND_CONTEXT = re.compile(
    r"\bage\s+(?:group|band|range|categor|bracket)\w*|\bby\s+age\b|\bstratif\w*[^.]{0,40}\bage\b|"
    # "by BMI group (under 25, 25 to 29.9, 30 or higher)": the words before group / band name the column
    r"\b(?:by|into|per)\s+(?:the\s+)?[A-Za-z][A-Za-z ]{1,30}?\s+(?:groups?|bands?|ranges?|categories|brackets?)\b", re.IGNORECASE)
_BAND_WORDS = re.compile(r"\b(?:by|into|per)\s+(?:the\s+)?(?P<what>[A-Za-z][A-Za-z ]{1,30}?)\s+(?:groups?|bands?|ranges?|categories|brackets?)\b", re.IGNORECASE)


def _num(text: str) -> float:
    return float(text.replace(",", ""))


_CLAUSE_BREAK = re.compile(r"\b(?:whose|who|whom|with|and|or|their|the|that|patients?|those|identify|among)\b|[,;:()]", re.IGNORECASE)
_NAME_NOISE = {"mg", "dl", "mmhg", "pct", "per", "min", "bpm", "ul", "mmol", "ml", "of", "the", "day", "days", "year", "years", "score", "that"}


def _label_words(column: str, drop: set[str] | None = None, minimum: int = 3) -> set[str]:
    """The word stems of a column's variable label (its name in the dictionary). The question's words are matched with these
    to find which column the question is talking about; what the column MEANS (level, type, role) is never read from them."""
    return {w[:4] for w in re.split(r"_+", column.lower()) if len(w) >= minimum and w not in _NAME_NOISE and w not in (drop or set())}


def _own_words(column: str, described: dict[str, str] | None = None) -> set[str]:
    """The word stems of a dictionary ROW: the variable label plus the description, as the person reading the dictionary sees them."""
    described = _descriptions() if described is None else described
    return _stems(" ".join(w for w in re.split(r"_+", column.lower()) if w not in _NAME_NOISE)) | _stems(described.get(column, ""))


def _stems(text: str) -> set[str]:
    return {w[:4] for w in re.findall(r"[a-z]{3,}", (text or "").lower())}


def _descriptions() -> dict[str, str]:
    """The data dictionary's one-line descriptions (documentation, not data), by column; empty when there is none."""
    try:
        from sql_agent.tools.database import read_data_dictionary

        table = read_data_dictionary().fillna("")
        return {str(r.get("variable", "")): str(r.get("description", "")) for r in table.to_dict(orient="records")}
    except Exception:
        return {}


# measure phrases that name something the dictionary gives a role to: the role's column answers them
_CONCEPT_WORDS = (  # language cues, not column names
    ("hospital_los", re.compile(r"\bhospital\s+(?:length\s+of\s+stay|los|stay)\b", re.IGNORECASE)),
    ("icu_los", re.compile(r"\b(?:icu|intensive\s+care)\s+(?:length\s+of\s+stay|los|stay)\b|\blength\s+of\s+(?:the\s+)?icu\s+stay\b", re.IGNORECASE)),
    ("severity_score", re.compile(r"\bsofa\b|\bseverity\s+score\b|\bapache\b|\bsaps\b", re.IGNORECASE)),
    ("comorbidity_index", re.compile(r"\bcharlson\b|\bcomorbidity\b|\belixhauser\b", re.IGNORECASE)),
    ("age", re.compile(r"\bage\b", re.IGNORECASE)),
)


def _column_from_words(words: str, frame: pd.DataFrame, daily: bool, minimum: int = 2, prefer: str | None = None) -> str | None:
    """The one numeric column the measure words ("lowest mean arterial pressure") name, or None when it is not clear.
    A measure the dictionary has a ROLE for (stay length, age, a severity score, a comorbidity index) is that role's column.
    Any other measure is matched word by word against the dictionary's descriptions; a tie is not a match. `minimum` is how
    many words must match (a single distinctive word such as "lactate" is enough where the caller says so)."""
    c = _Compiler(frame)
    wanted = _stems(words) - {"that"}
    if not wanted:
        return None
    if not daily:
        roles = _roles(frame)
        for role, pattern in _CONCEPT_WORDS:
            if pattern.search(words or ""):
                column = roles[role]
                if column and column not in c.unknown and pd.api.types.is_numeric_dtype(frame[column]):
                    return column
    described = _descriptions()
    scores: dict[str, int] = {}
    for name in map(str, frame.columns):
        series = frame[name]
        if name == c.entity or name == c.day or not pd.api.types.is_numeric_dtype(series):
            continue
        if (name not in c.constant) != daily or name in c.unknown or _is_flag(frame, name):
            continue
        have = _own_words(name, described)
        matched = len(wanted & have)
        # (score, words matched): a tie on the score goes to the column that matches more of the words themselves
        # a word of the column's own NAME counts once more than one of its description: its first word ("age_years") or its
        # last informative one ("anchor_age", "heart_rate")
        informative = [w for w in name.split("_") if w and w not in _NAME_NOISE]
        named = bool(wanted & _stems(name.split("_")[0])) or (len(informative) <= 2 and bool(informative and wanted & _stems(informative[-1])))
        scores[name] = (matched + (1 if named else 0), matched)
    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    if not ranked or ranked[0][1][0] < minimum:
        return None
    tied = [name for name, score in ranked if score == ranked[0][1]]
    if len(tied) > 1:
        # "temperature above 38" has a highest_ and a lowest_ column: the direction of the cut-off says which one is meant
        picked = [name for name in tied if prefer and (described.get(name) or name.replace("_", " ")).strip().lower().startswith(prefer)]
        return picked[0] if len(picked) == 1 else None
    return ranked[0][0]


_CHANGE_NOUN = re.compile(r"\b(?:change[ds]?|increase[ds]?|decrease[ds]?|difference|delta|improv\w+|deteriorat\w+)\b", re.IGNORECASE)


def _changes_from_wording(spec: Spec, question: str, frame: pd.DataFrame) -> Spec:
    """The question settles everything about a change: the column its words name, the days, the direction, the size.

    - No change wording: whatever `changes` the model wrote (a threshold read as a change size) is cleared.
    - Change wording and a form with none: the changes are filled in from the words.
    - The level conditions a small model writes for the same words ("pressure >= 10") are dropped."""
    text = question or ""
    found = list(_CHANGE_PHRASE.finditer(text))
    if not found:
        if not (spec.changes or spec.compare_to_rest):
            return spec
        if spec.changes and (_DAY_RANGE.search(text) or _CHANGE_NOUN.search(text)):
            # The model found a change that this wording check does not recognise. Dropping it would silently answer a
            # different question; the normal writer and the independent checker take the question instead.
            raise DoesNotFit("the question seems to describe a change between days in words the form does not read")
        defaults = {name: Spec.model_fields[name].default for name in ("met_label", "rest_label")}
        return spec.model_copy(update={"changes": [], "compare_to_rest": False, **defaults})
    days = _DAY_RANGE.search(text)
    if days is None:
        raise DoesNotFit("the question describes a change but not between which ICU days")
    first, second = (days.group(1), days.group(2)) if days.group(1) else (days.group(3), days.group(4))
    for change in spec.changes:  # a size of change the question never states is the model inventing one
        if not any(abs(_num(m.group("num")) - change.at_least) < 1e-9 for m in found):
            raise DoesNotFit(f"{change.at_least} is not a size of change the question gives")
    built, previous_end = [], 0
    for match in found:
        size = _num(match.group("num"))
        before = text[max(previous_end, match.start() - 90):match.start()]
        column = _column_from_words(_CLAUSE_BREAK.split(before)[-1], frame, daily=True)
        modelled = next((x for x in spec.changes if abs(x.at_least - size) < 1e-9), None)
        column = column or (modelled.column if modelled else None)
        if column is None:
            raise DoesNotFit("the question's change does not name a column the dictionary has")
        direction = _direction_of(match.group("verb"), column)
        built.append(Change(column=column, from_day=int(first), to_day=int(second), direction=direction, at_least=size))
        previous_end = match.end()
    sizes = {change.at_least for change in built}
    c = _Compiler(frame)

    def invented(cond: Condition) -> bool:  # "pressure >= 10" where 10 is the size of a change, not a level
        real = c.lookup.get(cond.column.strip().lower())
        try:
            return real is not None and real not in c.constant and real != c.day and float(cond.value) in sizes
        except ValueError:
            return False

    numbers = _numbers_stated(text)

    def restated(cond: Condition) -> bool:
        """A level condition on a daily measurement next to a change, with a number the question never gives
        ("pressure < 80", "creatinine >= 1.3"): the model restating the change in its own numbers. The question's own
        wording of the change is `changes`; the invented level is dropped, not refused."""
        real = c.lookup.get(cond.column.strip().lower())
        found = _OP_IN_VALUE.match((cond.value or "").strip())
        try:
            number = float(found.group(2)) if found else float(cond.value)
        except ValueError:
            return False
        if real is None or real in c.constant or real == c.day or not pd.api.types.is_numeric_dtype(frame[real]):
            return False
        if _is_flag(frame, real):
            return False
        return not _stated(number, numbers)

    def drop(x: Condition) -> bool:
        return invented(x) or restated(x)

    measures = [m.model_copy(update={"conditions": [x for x in m.conditions if not drop(x)]}) for m in spec.measures]
    return spec.model_copy(update={"changes": built, "cohort": [x for x in spec.cohort if not drop(x)], "measures": measures})


_COMPARE_NOT_MEET = re.compile(r"\b(?:compar\w+|against|versus|vs\.?)\b[^.]{0,120}?\b(?:did not|do not|don'?t|didn'?t|not)\s+meet\b", re.IGNORECASE)


_NOT_MEET = re.compile(r"\b(?:did not|do not|don'?t|didn'?t|not)\s+meet\s+(?P<which>both|either|any|all|every|the)?", re.IGNORECASE)


def _labels_from_wording(question: str, n_changes: int) -> dict[str, str]:
    """"patients who did not meet both deterioration criteria" names the two groups "Met both" / "Did not meet both"."""
    found = _NOT_MEET.search(question or "")
    which = (found.group("which") or "").lower() if found else ""
    if which in {"both", "all"}:
        word = which
    elif which in {"either", "any"}:
        word = ""
    else:
        word = "both" if n_changes >= 2 else ""
    met, rest = (f"Met {word}", f"Did not meet {word}") if word else ("Met", "Did not meet")
    return {"met_label": met, "rest_label": rest}


def _compare_from_wording(spec: Spec, question: str, frame: pd.DataFrame | None = None) -> Spec:
    """Comparing the patients who met the changes with those who did not is stated, never assumed. A comparison with
    "patients who did not meet" that the form cannot express would answer one group only: the normal writer takes it.
    The two group labels must differ from each other and must not be the name of a column or a measure (a small model
    writes `in_hospital_death` for both): then they are the defaults."""
    if not spec.changes:
        if _COMPARE_NOT_MEET.search(question or ""):
            raise DoesNotFit("the question compares with the patients who did not meet a criterion the form cannot state")
        return spec.model_copy(update={"compare_to_rest": False})
    update: dict = {"compare_to_rest": bool(_COMPARE_REST.search(question or ""))}
    if update["compare_to_rest"]:
        # The group names come from the question's words only, never from the model: the writer and the checker read the
        # same question, so their groups must carry the same names (the referee compares them).
        update.update(_labels_from_wording(question, len(spec.changes)))
    return spec.model_copy(update=update)


# --- the measures a sentence lists ("calculate the in-hospital mortality rate, average ..., and percentage of ...") ------

_MEASURE_SENTENCE = re.compile(r"\b(?:calculate|compute|report|determine|show|give|find)\b(?P<list>[^.]{12,600})(?:\.|$)", re.IGNORECASE)
# "Compare them with the other patients on in-hospital mortality, average age and ..." lists the measures too
_COMPARE_ON = re.compile(r"\bcompar\w+\b[^.]{0,200}?\s(?:on|in terms of)\s+(?P<list>(?:the\s+)?(?:in-hospital|mortality|average|mean|median|percent|number)[^.]{8,600})(?:\.|$)", re.IGNORECASE)
_COUNT_ITEM = re.compile(r"^(?:the\s+)?(?:number of (?:\w+\s+){0,2}?patients|patient count|count of patients|how many patients)\b", re.IGNORECASE)
_ITEM_SPLIT = re.compile(
    r",\s*(?:and\s+)?|\s+and\s+(?=(?:the\s+|their\s+)?(?:average|mean|median|percent|percentage|proportion|share|in-hospital|mortality))",
    re.IGNORECASE)
_AFTER_THE_LIST = re.compile(r"\s*,?\s*\b(?:ordered|sorted|ranked|order|sort|rank|keep only|only include|only keep|restricted to|limited to)\b.*$", re.IGNORECASE | re.DOTALL)
_MORTALITY_ITEM = re.compile(r"\b(?:mortality|death rate|fatality)\b", re.IGNORECASE)
_MEAN_ITEM = re.compile(r"^(?:the\s+)?(?P<kind>average|mean|median)\s+(?P<what>.+)$", re.IGNORECASE)
_PERCENT_ITEM = re.compile(r"^(?:the\s+)?(?:percent(?:age)?|proportion|share)\s+(?:of\s+)?(?:\w+\s+)?(?:patients?\s+)?(?P<what>.+)$", re.IGNORECASE)
_PERCENT_VERB = re.compile(
    r"^(?:(?:who|that)\s+)?(?:(?:also|ever)\s+)?(?:required|received|had|needed|underwent|were\s+on|were\s+given|experienced)\s+(?P<what>.+?)"
    r"(?P<tail>\s+(?:at least once|ever|at any point|at any time|on at least one (?:icu )?day|on any day|on any ICU day|during|in)\b.*)?$", re.IGNORECASE)
# What may follow "required X": the whole stay ("at any point during their stay"), never a window or a second condition.
_EVER_TAIL = re.compile(
    r"^\s+(?:at least once|ever|at any point|at any time|on at least one (?:icu )?day|on any (?:icu )?day)?(?:\s*(?:during|in|of|over)\s+(?:their|the|his or her)\s+(?:entire\s+|whole\s+)?(?:icu\s+|hospital\s+)?(?:stay|admission|visit))?\s*$",
    re.IGNORECASE)
# A qualifier on a listed measure ("mortality within 48 hours", "average stay among survivors", "during the first three days")
# changes what is measured; rebuilding the item without it would answer a different question.
_ITEM_QUALIFIER = re.compile(
    r"\b(?:among|within|during|after|before|since|until|excluding|including|only|who|whose|while|when)\b|\bfor\s+(?:those|patients?|survivors?|each|the\s+(?:first|last))\b|"
    r"\b(?:first|last)\s+(?:\w+\s+)?(?:icu\s+)?(?:days?|hours?)\b|\bon\s+(?:icu\s+)?day\b|\bday\s+\d", re.IGNORECASE)


def _measures_from_sentence(question: str, frame: pd.DataFrame, with_count: bool = False) -> list[Measure] | None:
    """The measures the question's own sentence lists, in its order, or None when any item is not one the form knows
    (then the model's measures stay as they are). mortality is the death flag, average / median X a patient-level
    column the words name, "percentage of patients who required X" the flag the words name, ever."""
    for sentence in [*_MEASURE_SENTENCE.finditer(question or ""), *_COMPARE_ON.finditer(question or "")]:
        items = [x.strip() for x in _ITEM_SPLIT.split(_AFTER_THE_LIST.sub("", sentence.group("list"))) if x and x.strip()]
        items = [re.sub(r"^(?:and|the|their)\s+", "", x, flags=re.IGNORECASE).strip() for x in items]
        if len(items) < 2:
            continue
        built: list[Measure] = []
        for item in items:
            if _COUNT_ITEM.match(item):
                if with_count:
                    built.append(Measure(kind="count_patients", label="patients"))
                continue  # the compiler adds the patient count itself
            if _MORTALITY_ITEM.search(item) and not _MEAN_ITEM.match(item):
                if _ITEM_QUALIFIER.search(item):
                    built = []
                    break
                built.append(Measure(kind="percent_patients", conditions=[_death_condition(frame)], label="mortality_rate"))
                continue
            mean = _MEAN_ITEM.match(item)
            if mean:
                column = None if _ITEM_QUALIFIER.search(mean.group("what")) else _column_from_words(mean.group("what"), frame, daily=False)
                if column is None:
                    built = []
                    break
                kind = "median_patient" if mean.group("kind").lower() == "median" else "mean_patient"
                prefix = "median" if kind == "median_patient" else "avg"
                built.append(Measure(kind=kind, column=column, label=f"{prefix}_{re.sub(r'_days?$', '', _snake(column))}"))
                continue
            percent = _PERCENT_ITEM.match(item)
            if percent:
                words = percent.group("what").strip()
                verb = _PERCENT_VERB.match(words)
                if (verb and verb.group("tail") and not _EVER_TAIL.match(verb.group("tail"))) or _ITEM_QUALIFIER.search(
                        verb.group("what") if verb else words):
                    built = []
                    break
                flag = _flag_column_from_words(verb.group("what") if verb else words, frame, constant=False)
                if flag is None:
                    built = []
                    break
                built.append(Measure(kind="percent_patients", conditions=[Condition(column=flag, op="=", value="1")],
                                     label=f"pct_{_snake(flag)}"))
                continue
            built = []
            break
        if len(built) >= 2:
            return built
    return None


def _measures_from_wording(spec: Spec, question: str, frame: pd.DataFrame) -> Spec:
    """A comparison of patients who met changes lists what to compare in one sentence. The measures are that sentence's,
    in its order, with its names (mortality_rate, avg_admission_sofa_score ...): a small model leaves some out, gives a
    percent the wrong conditions (the stay limit instead of the flag it names) or labels one after a column
    (`in_hospital_death_2`). The patient count is added by the compiler."""
    if not spec.changes:
        return spec
    built = _measures_from_sentence(question, frame)
    if built is None:
        return spec
    return spec.model_copy(update={"measures": built})


_UNDER = re.compile(r"\b(?:under|below|less than|younger than)\s+(\d+(?:\.\d+)?)", re.IGNORECASE)
_RANGE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:-|\u2013|\u2014|to)\s*(\d+(?:\.\d+)?)\b", re.IGNORECASE)
_OVER = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:\+|or\s+(?:older|more|above|over|higher|greater|larger)|and\s+(?:older|above|over|up|higher))|\b(?:over|above|older than|at least)\s+(\d+(?:\.\d+)?)", re.IGNORECASE)


def _bands_in(question: str):
    """(edges, labels) written in the sentence that names the age groups, or None."""
    context = _BAND_CONTEXT.search(question or "")
    if not context:
        return None
    sentence = re.split(r"(?<=[.!?])\s", question[context.start():], maxsplit=1)[0]
    tokens = []
    for kind, pattern in (("under", _UNDER), ("range", _RANGE), ("over", _OVER)):
        for m in pattern.finditer(sentence):
            if kind == "range" and any(t[1] <= m.start() < t[2] for t in tokens):
                continue
            tokens.append((kind, m.start(), m.end(), m))
    tokens = sorted([(k, a, b, m) for k, a, b, m in tokens], key=lambda t: t[1])
    # a number inside a longer match ("under 40" also contains the range pattern's digits) is not a second band
    kept = []
    for token in tokens:
        if not any(o[1] <= token[1] < o[2] and o is not token and (o[2] - o[1]) > (token[2] - token[1]) for o in tokens):
            kept.append(token)
    if len(kept) < 2:
        return None
    edges, labels = [], []
    for kind, start, end, m in kept:
        labels.append(sentence[start:end].strip())
        if kind == "under":
            edges.append(_num(m.group(1)))
        elif kind == "range":
            low, high = _num(m.group(1)), _num(m.group(2))
            if not edges or edges[-1] != low:
                edges.append(low)
        else:
            edges.append(_num(m.group(1) or m.group(2)))
    ordered = all(x < y for x, y in zip(edges, edges[1:]))
    return (edges, labels) if ordered and len(labels) == len(edges) + 1 else None


def _age_column(frame: pd.DataFrame) -> str | None:
    """The patient's age, as the dictionary describes it (a number, one value per patient)."""
    column = _roles(frame)["age"]
    if column is not None and pd.api.types.is_numeric_dtype(frame[column]) and column in constant_columns(frame, entity_column(frame) or ""):
        return column
    return None


def _bands_from_wording(spec: Spec, question: str, frame: pd.DataFrame) -> Spec:
    """Age groups named in the question ("under 40, 40-64, 65 or older") become bands with exactly those labels."""
    written = _bands_in(question)
    if written is None:
        # a form that cuts a number into bands for a question that lists no bands is the model inventing them
        return spec.model_copy(update={"group_by_bands": None}) if spec.group_by_bands is not None else spec
    words = _BAND_WORDS.search(question or "")
    named = None
    if words and not re.search(r"\bage\b", words.group("what"), re.IGNORECASE):
        named = _column_from_words(words.group("what"), frame, daily=False, minimum=1)
        if named is None:
            raise DoesNotFit(f"the bands are cut from '{words.group('what').strip()}', which is not one patient-level number")
    column = named or (spec.group_by_bands.column if spec.group_by_bands else _age_column(frame))
    if column is None:
        return spec
    edges, labels = written
    keep = [g for g in spec.group_by if g.strip().lower() != column.strip().lower()]  # raw age is not a group of its own
    return spec.model_copy(update={"group_by_bands": Bands(column=column, edges=edges, labels=labels), "group_by": keep})


_STAY = re.compile(
    rf"\bstay(?:ed|s)?\s+(?:in\s+(?:the\s+)?)?(?P<where>icu|hospital)?\s*(?:for\s+)?(?P<op>at least|more than|over|under|less than|fewer than|at most)\s+(?P<n>{_NUMBER})\s+days?\b",
    re.IGNORECASE)


def _stay_limit_from_wording(spec: Spec, question: str, frame: pd.DataFrame) -> Spec:
    """"Among patients who stayed in the ICU for at least three days" limits the population (a WHERE), not a flag."""
    found = _STAY.search(question or "")
    if not found:
        return spec
    c = _Compiler(frame)
    where = (found.group("where") or "icu").lower()
    options = _stay_length_columns(frame, where)
    if not options or any(c.lookup.get(x.column.strip().lower()) == options[0] for x in spec.cohort):
        return spec
    op = {"at least": ">=", "more than": ">", "over": ">", "under": "<", "less than": "<", "fewer than": "<", "at most": "<="}[found.group("op").lower()]
    n = _as_int(found.group("n"))
    return spec if n is None else spec.model_copy(update={"cohort": [*spec.cohort, Condition(column=options[0], op=op, value=str(n))]})



# --- the comparison words next to a number settle the operator ----------------------------------------------------------

_OP_BEFORE = (
    (">=", r"(?:greater than or equal to|more than or equal to|at least|no (?:fewer|less) than|not (?:fewer|less) than|minimum of|min\.? of|>=|\u2265)"),
    ("<=", r"(?:less than or equal to|at most|no more than|not more than|maximum of|max\.? of|up to|<=|\u2264)"),
    (">", r"(?:greater than|more than|higher than|older than|longer than|exceeding|exceeds|exceed|over|above|beyond|>)"),
    ("<", r"(?:fewer than|less than|lower than|younger than|shorter than|under|below|<)"),
)
_OP_AFTER = (
    (">=", r"^\s*(?:\+|(?:\w+\s+){0,2}?(?:or|and)\s+(?:more|longer|higher|greater|older|above|over|up|upwards)\b)"),
    ("<=", r"^\s*(?:(?:\w+\s+){0,2}?(?:or|and)\s+(?:less|fewer|shorter|lower|younger|below|under)\b)"),
)
_NUMBER_AT = re.compile(rf"(?<![\w.]){_NUMBER}(?:\.\d+)?(?![\w])", re.IGNORECASE)


def _operator_near(text: str, start: int, end: int) -> str | None:
    before = text[max(0, start - 40):start].rstrip().lower()
    for op, pattern in _OP_BEFORE:
        if re.search(rf"{pattern}\s*(?:of\s+|about\s+|than\s+)?$", before):
            return op
    after = text[end:end + 40].lower()
    for op, pattern in _OP_AFTER:
        if re.match(pattern, after):
            return op
    return None


def _operators_for(text: str, value: float, own_stems: set[str], only_use: bool = False) -> set[str]:
    """The operators the question puts on `value` where the words around it are about this column (or, when the form has
    no other condition with this number, wherever it is: "under 40" needs no mention of age)."""
    found: set[str] = set()
    for match in _NUMBER_AT.finditer(text):
        raw = match.group(0)
        number = float(raw) if re.fullmatch(r"\d+(?:\.\d+)?", raw) else _as_int(raw)
        if number is None or abs(number - value) > 1e-9:
            continue
        around = _stems(text[max(0, match.start() - 80):match.end() + 40])
        # "age" and "aged" are the same word here: stems are compared up to the shorter one (three letters at least)
        if not only_use and not any(a[:n] == b[:n] for a in own_stems for b in around if (n := min(len(a), len(b))) >= 3):
            continue
        op = _operator_near(text, match.start(), match.end())
        if op:
            found.add(op)
    return found


def _all_conditions(spec: Spec):
    yield from spec.cohort
    yield from spec.criteria
    for measure in spec.measures:
        yield from measure.conditions
    if spec.consecutive is not None:
        yield from spec.consecutive.conditions
    if spec.recovery is not None:
        yield from spec.recovery.conditions


def _operators_from_wording(spec: Spec, question: str, frame: pd.DataFrame) -> Spec:
    """"stayed at least three days" is >= 3, whatever operator the model wrote. The words next to the number decide, but
    only when they are about this column and say one thing; otherwise the model's operator stays."""
    c = _Compiler(frame)
    text = question or ""
    uses: dict[float, int] = {}
    for cond in _all_conditions(spec):
        found = _OP_IN_VALUE.match((cond.value or "").strip())
        try:
            number = float(found.group(2)) if found else float(cond.value)
            uses[number] = uses.get(number, 0) + 1
        except ValueError:
            pass

    def fix(cond: Condition) -> Condition:
        real = c.lookup.get(cond.column.strip().lower())
        if real is None or real == c.day or not pd.api.types.is_numeric_dtype(frame[real]) or _is_flag(frame, real):
            return cond
        try:
            value = float(cond.value)
        except ValueError:
            return cond
        own = _label_words(real)
        ops = _operators_for(text, value, own, only_use=uses.get(value, 0) == 1)
        if len(ops) == 1 and cond.op != next(iter(ops)):
            return cond.model_copy(update={"op": next(iter(ops))})
        return cond

    def unwrapped(cond: Condition) -> Condition:  # ">3" in the value is the operator ">" and the value 3
        found = _OP_IN_VALUE.match((cond.value or "").strip())
        if not found:
            return cond
        op = {"==": "=", "<>": "!="}.get(found.group(1), found.group(1))
        return cond.model_copy(update={"op": op, "value": found.group(2).strip().strip("'\"")})

    def fixed(conditions: list[Condition]) -> list[Condition]:
        return [fix(unwrapped(x)) for x in conditions]

    update: dict = {"cohort": fixed(spec.cohort), "measures": [m.model_copy(update={"conditions": fixed(m.conditions)}) for m in spec.measures]}
    if spec.consecutive is not None:
        update["consecutive"] = spec.consecutive.model_copy(update={"conditions": fixed(spec.consecutive.conditions)})
    if spec.recovery is not None:
        update["recovery"] = spec.recovery.model_copy(update={"conditions": fixed(spec.recovery.conditions)})
    return spec.model_copy(update=update)



# --- consecutive days, recovery, and the measure a ranking uses ----------------------------------------------------------

_RECOVER = re.compile(rf"\brecover\w*[^.]{{0,200}}?(?P<n>{_NUMBER})\s+consecutive\s+(?:icu\s+|hospital\s+)?days?", re.IGNORECASE)
_RANK_BY = re.compile(
    r"\b(?:rank(?:ed|ing)?|sort(?:ed)?|order(?:ed)?)\s+(?:them\s+|these\s+|the\s+\w+\s+)?by\s+(?P<what>[a-z][a-z \-]{2,40}?)(?=\s+(?:in|from|and|descending|ascending|highest|lowest)\b|[,.;]|$)",
    re.IGNORECASE)


def _same_condition_key(cond: Condition, c: "_Compiler") -> tuple:
    """A condition as (column, operator, value) with numbers compared as numbers ("65" is "65.0")."""
    value = (cond.value or "").strip().strip("'\"").lower()
    try:
        value = repr(float(value))
    except ValueError:
        pass
    return (c.lookup.get(cond.column.strip().lower()), (cond.op or "").strip(), value)


_SURVIVORS = re.compile(r"\bsurviv\w*|\balive\b|\bdischarged alive\b", re.IGNORECASE)
_DIED = re.compile(r"\b(?:died|dead|death|deaths|mortality|non[- ]?survivors?|fatal\w*)\b", re.IGNORECASE)
_RECEIVED = re.compile(
    r"\bamong\s+(?:\w+\s+){0,2}?(?:patients?|people)\s+(?:who|that)\s+(?:received|required|had|underwent|needed|were\s+on|were\s+given)\s+"
    r"(?P<what>[a-z][a-z \-]{3,60}?)\s+(?:at least once|ever|at any point|on any day|on any ICU day|during)\b", re.IGNORECASE)


def _flag_column_from_words(words: str, frame: pd.DataFrame, constant: bool) -> str | None:
    """The one 0/1 column the words name ("mechanical ventilation" -> mechanical_ventilation), or None when not clear."""
    c = _Compiler(frame)
    wanted = _stems(words) - {"that"}
    if not wanted:
        return None
    described = _descriptions()
    scores: dict[str, int] = {}
    for name in map(str, frame.columns):
        series = frame[name]
        if name == c.entity or name == c.day or not pd.api.types.is_numeric_dtype(series):
            continue
        if (name in c.constant) != constant or not _is_flag(frame, name):
            continue
        have = _own_words(name, described)
        scores[name] = len(wanted & have)
    ranked = sorted(scores.items(), key=lambda item: -item[1])
    if not ranked or ranked[0][1] < 1 or (len(ranked) > 1 and ranked[1][1] == ranked[0][1]):
        return None
    return ranked[0][0]


def _share_from_wording(spec: Spec, question: str, frame: pd.DataFrame) -> Spec:
    """A share of a subset ("the percentage of surviving patients discharged to each location, among patients who were
    ventilated at least once"): the subset is what the words say. Survivors are the patients with the death flag 0, and
    "received X at least once" is the patient-level "ever X" condition. The model's own conditions on the group column
    are dropped (see `_cleaned`); the ones the wording gives are added when the model left them out."""
    share_at = [i for i, m in enumerate(spec.measures) if m.kind == "share_of_subset"]
    if len(share_at) != 1:
        return spec
    c = _Compiler(frame)
    measure = spec.measures[share_at[0]]
    groups = {c.lookup[g.strip().lower()] for g in spec.group_by if g.strip().lower() in c.lookup}
    text = question or ""
    conditions = [x for x in measure.conditions if c.lookup.get(x.column.strip().lower()) not in groups]
    cohort = [x for x in spec.cohort if c.lookup.get(x.column.strip().lower()) not in groups]
    if re.search(r"\bnot\s+surviv\w*|\bnon[- ]?survivors?\b|\bdid(?:n'?t| not)\s+surviv", text, re.IGNORECASE):
        raise DoesNotFit("the question is about patients who did not survive: the form's share is of survivors only")
    try:
        death, died_value = _death_flag(frame)
    except DoesNotFit:
        death, died_value = None, "1"
    survivors, died = bool(_SURVIVORS.search(text)), bool(_DIED.search(_SURVIVORS.sub(" ", text)))
    if death and (survivors != died):  # exactly one of the two is the subset the question names
        conditions = [x for x in conditions if c.lookup.get(x.column.strip().lower()) != death]
        cohort = [x for x in cohort if c.lookup.get(x.column.strip().lower()) != death]
        alive_value = "0" if died_value == "1" else "1"
        conditions.append(Condition(column=death, op="=", value=alive_value if survivors else died_value))
    elif death and not survivors and not died:
        # nothing in the question says survivors or deaths: a death condition is the model's invention
        conditions = [x for x in conditions if c.lookup.get(x.column.strip().lower()) != death]
        cohort = [x for x in cohort if c.lookup.get(x.column.strip().lower()) != death]
    found = _RECEIVED.search(text)
    if found:
        flag = _flag_column_from_words(found.group("what"), frame, constant=False)
        if flag and not any(c.lookup.get(x.column.strip().lower()) == flag for x in cohort):
            cohort.append(Condition(column=flag, op="=", value="1"))
    measures = list(spec.measures)
    measures[share_at[0]] = measure.model_copy(update={"conditions": conditions})
    return spec.model_copy(update={"cohort": cohort, "measures": measures})


def _consecutive_from_wording(spec: Spec, question: str, frame: pd.DataFrame) -> Spec:
    """"at least two consecutive ICU days during which ..." is a run of days, "recovered ... two consecutive ICU days" the
    run that ends it. The numbers come from the words; the conditions of a run are the model's, checked against the
    question later. A run the question does not describe is not run."""
    text = question or ""
    c = _Compiler(frame)
    recovery_phrase = _RECOVER.search(text)
    runs = [m for m in _CONSEC_RUN.finditer(text) if not (recovery_phrase and m.start("n") == recovery_phrase.start("n"))]
    uses_recovery = any(m.kind in RECOVERY_KINDS for m in spec.measures)
    if not runs:
        if spec.consecutive is not None or spec.recovery is not None or uses_recovery:
            raise DoesNotFit("the form has consecutive days that the question does not state")
        return spec
    n = _as_int(runs[0].group("n"))
    if not _WINDOW_PHRASE.search(text):
        # no "first N days" in the question: a window or a day condition on the cohort is the model restating the run
        spec = spec.model_copy(update={"cohort_first_days": None,
                                       "cohort": [x for x in spec.cohort if c.lookup.get(x.column.strip().lower()) != c.day],
                                       "measures": [m.model_copy(update={"first_days": None}) for m in spec.measures]})
    if n is None or n < 2 or spec.cohort_first_days is not None:
        raise DoesNotFit("a run of days needs two or more days and cannot be limited to the first days")
    daily = [x for x in spec.cohort if c.lookup.get(x.column.strip().lower()) not in c.constant]
    cohort = [x for x in spec.cohort if x not in daily]
    consecutive = spec.consecutive
    if consecutive is None:
        if not daily:
            raise DoesNotFit("a run of days needs the conditions that hold on each day")
        consecutive = Consecutive(conditions=daily, min_days=n)
    else:
        # A model naturally writes the run's conditions twice, as `consecutive` and again in the cohort. Those copies are
        # dropped once the run's columns are settled (`_drop_run_duplicates`): until then they wait in the cohort.
        cohort = cohort + daily
    recovery = spec.recovery
    if recovery_phrase:
        m = _as_int(recovery_phrase.group("n"))
        if recovery is None:
            if uses_recovery:
                raise DoesNotFit("the question defines recovery but the form has none")
        elif m is not None:
            recovery = recovery.model_copy(update={"min_days": m})
    elif recovery is not None or uses_recovery:
        raise DoesNotFit("the form has a recovery the question does not define")
    return spec.model_copy(update={"cohort": cohort, "consecutive": consecutive.model_copy(update={"min_days": n}), "recovery": recovery})


_ID_NAME = re.compile(r"(^|_)(id|ref|key|mrn|uid|pid)$", re.IGNORECASE)


def _drop_identifier_measures(spec: Spec, frame: pd.DataFrame) -> Spec:
    """A mean, median or extreme of an identifier ("average icu_visit_id") is nonsense a small model sometimes writes."""
    c = _Compiler(frame)
    kept = []
    for measure in spec.measures:
        real = c.lookup.get((measure.column or "").strip().lower())
        if real is not None and (real == c.entity or _ID_NAME.search(real)):
            continue
        kept.append(measure)
    return spec.model_copy(update={"measures": kept}) if len(kept) != len(spec.measures) else spec


def _group_size_wording(question: str, number: int) -> bool:
    """The number stands next to words about how many patients a group needs ("at least 5 patients", "5 or more cases",
    "minimum of 5")."""
    words = [w for w, v in _NUMBER_WORDS.items() if v == number]
    n = "(?:" + "|".join([re.escape(str(number)), *map(re.escape, words)]) + ")"
    return bool(re.search(
        rf"(?:at least|minimum(?: of)?|no fewer than|not fewer than|min\.?)\s+{n}\b|\b{n}\s+(?:or more\s+)?(?:\w+\s+){{0,2}}(?:patients|subjects|people|cases|admissions)\b",
        question or "", re.IGNORECASE))


def _group_from_listed_categories(spec: Spec, question: str, frame: pd.DataFrame) -> Spec:
    """"... discharged to each discharge location": a model that writes the locations as conditions (location = Home,
    location = Hospice ...) and leaves group_by empty was listing the groups. When the question says "each / by / per"
    followed by the words of that patient-level category column, the conditions go and the column becomes the group."""
    c = _Compiler(frame)
    listed: dict[str, set[str]] = {}

    def scan(conditions: list[Condition]) -> None:
        for x in conditions:
            real = c.lookup.get(x.column.strip().lower())
            if real is not None and x.op == "=" and real in c.constant and not pd.api.types.is_numeric_dtype(frame[real]):
                listed.setdefault(real, set()).add(x.value.strip().lower())

    scan(spec.cohort)
    for measure in spec.measures:
        scan(measure.conditions)
    phrases = [{f[:4] for w in re.findall(r"[A-Za-z]{3,}", p) for f in _with_synonyms(w)} for p in _BREAKDOWN.findall(question or "")]
    grouped = {c.lookup.get(g.strip().lower()) for g in spec.group_by}
    for column, values in listed.items():
        if len(values) < 2 or (column not in grouped and len(spec.group_by) >= MAX_GROUPS):
            continue
        own = _label_words(column, {"icu"})
        if not own or not any(len(own & phrase) >= min(2, len(own)) for phrase in phrases):
            continue
        keep = lambda conditions: [x for x in conditions if c.lookup.get(x.column.strip().lower()) != column]  # noqa: E731
        return spec.model_copy(update={
            "cohort": keep(spec.cohort),
            "measures": [m.model_copy(update={"conditions": keep(m.conditions)}) for m in spec.measures],
            "group_by": list(spec.group_by) if column in grouped else [*spec.group_by, column]})
    return spec


# --- a run of days: the columns come from the words, the measures from the list the question gives ----------------------

_RUN_MEASURE_PHRASES = (
    (re.compile(r"\bnumber of (?:qualifying )?patients\b|\bpatient count\b|\bhow many patients\b", re.IGNORECASE), "count_patients", "qualifying_patients"),
    (re.compile(r"\brecovery rate\b", re.IGNORECASE), "recovery_rate", "recovery_rate"),
    (re.compile(r"\b(?:average|mean)\s+time\b[^.]{0,100}?\brecover\w*", re.IGNORECASE), "mean_days_to_recovery", "avg_days_to_recovery"),
    (re.compile(r"\bmortality(?:\s+rate)?\s+among\s+(?:the\s+)?recovered\b", re.IGNORECASE), "percent_among_recovered", "mortality_recovered"),
    (re.compile(r"\bmortality(?:\s+rate)?\s+among\s+(?:the\s+)?(?:non[- ]?recovered|not\s+recovered|(?:patients|those|ones)\s+who\s+(?:did\s+not|didn'?t)\s+recover)", re.IGNORECASE),
     "percent_among_not_recovered", "mortality_not_recovered"),
)


def _death_condition(frame: pd.DataFrame) -> Condition:
    column, died = _death_flag(frame)
    return Condition(column=column, op="=", value=died)


def _run_columns_from_wording(spec: Spec, question: str, frame: pd.DataFrame) -> Spec:
    """The condition columns of a run and of a recovery are the ones the words name: "lowest mean arterial pressure below
    65" is lowest_map_mmhg, whatever pressure the model picked. A 0/1 flag the question never mentions is refused."""
    if spec.consecutive is None and spec.recovery is None:
        return spec
    c = _Compiler(frame)
    text = question or ""
    mentioned = _stems(text)

    def fix(cond: Condition) -> Condition:
        real = c.lookup.get(cond.column.strip().lower())
        if real is None or real in c.constant or real == c.day:
            return cond
        series = frame[real]
        if _is_flag(frame, real):
            own = _label_words(real)
            if not any(a[:n] == b[:n] for a in own for b in mentioned if (n := min(len(a), len(b))) >= 3):
                raise DoesNotFit(f"{real} is not something the question states")
            return cond
        try:
            number = float(cond.value)
        except ValueError:
            return cond
        pattern = rf"(?<![\w.]){re.escape(_literal_number(number))}(?:\.0+)?(?![\w.])"
        for found in re.finditer(pattern, text):
            tail = _CLAUSE_BREAK.split(text[max(0, found.start() - 90):found.start()])[-1]
            named = _column_from_words(tail, frame, daily=True)
            if named is not None:
                return cond.model_copy(update={"column": named}) if named != real else cond
        return cond

    update = {}
    for field in ("consecutive", "recovery"):
        part = getattr(spec, field)
        if part is not None:
            update[field] = part.model_copy(update={"conditions": [fix(x) for x in part.conditions]})
    # the same condition twice is one; a recovery condition written inside the run ("below 12" and "at least 13" on the
    # same days can never both hold) belongs to the recovery
    for field in ("consecutive", "recovery"):
        part = update.get(field, getattr(spec, field))
        if part is None:
            continue
        seen, unique = set(), []
        for x in part.conditions:
            key = _same_condition_key(x, c)
            if key not in seen:
                seen.add(key)
                unique.append(x)
        update[field] = part.model_copy(update={"conditions": unique})
    rec, run = update.get("recovery", spec.recovery), update.get("consecutive", spec.consecutive)
    if rec is not None and run is not None and len(run.conditions) > 1:
        rec_keys = {_same_condition_key(x, c) for x in rec.conditions}
        kept = [x for x in run.conditions if _same_condition_key(x, c) not in rec_keys]
        if kept:
            update["consecutive"] = run.model_copy(update={"conditions": kept})
    return spec.model_copy(update=update)


_LEADING_OPERATOR = re.compile(r"^\s*(?:>=|<=|==|!=|=|>|<)\s*")


def _drop_run_duplicates(spec: Spec, question: str, frame: pd.DataFrame) -> Spec:
    """`consecutive` defines the daily conditions of the cohort, so a daily cohort condition the model wrote on top of it
    is the same words twice: on a column the run (or the recovery) uses, or written with the wrong column and a garbled
    value (">=65") for a number the question puts next to a run column's words. Those are dropped. A daily condition that
    is about something else is a form that contradicts itself."""
    if spec.consecutive is None:
        return spec
    c = _Compiler(frame)
    text = question or ""
    used = {c.lookup.get(x.column.strip().lower()) for part in (spec.consecutive, spec.recovery) if part is not None for x in part.conditions}

    def duplicate(cond: Condition) -> bool:
        real = c.lookup.get(cond.column.strip().lower())
        if real is not None and real in used:
            return True
        try:
            number = float(_LEADING_OPERATOR.sub("", cond.value or "").strip().strip("'\""))
        except ValueError:
            return False
        pattern = rf"(?<![\w.]){re.escape(_literal_number(number))}(?:\.0+)?(?![\w.])"
        for found in re.finditer(pattern, text):
            tail = _CLAUSE_BREAK.split(text[max(0, found.start() - 90):found.start()])[-1]
            if _column_from_words(tail, frame, daily=True) in used:
                return True
        return False

    cohort, leftover = [], []
    for cond in spec.cohort:
        real = c.lookup.get(cond.column.strip().lower())
        if real in c.constant:
            cohort.append(cond)
        elif not duplicate(cond):
            leftover.append(cond)
    if leftover:
        raise DoesNotFit("daily conditions are given twice")
    return spec.model_copy(update={"cohort": cohort}) if len(cohort) != len(spec.cohort) else spec


def _run_measures_from_wording(spec: Spec, question: str, frame: pd.DataFrame) -> Spec:
    """The measures a run question lists (how many patients, the recovery rate, the time to recovery, the mortality among
    those who recovered and those who did not) come from the sentence, in its order: a model that leaves one out or adds
    one nobody asked for does not change what is answered."""
    if spec.consecutive is None:
        return spec
    text = question or ""
    found = sorted(((m.start(), kind, label) for pattern, kind, label in _RUN_MEASURE_PHRASES if (m := pattern.search(text))))
    if len(found) < 2:
        listed = _measures_from_sentence(text, frame, with_count=True)
        return spec.model_copy(update={"measures": listed}) if listed else spec
    if any(kind in RECOVERY_KINDS for _, kind, _ in found) and spec.recovery is None:
        raise DoesNotFit("the question names a recovery measure but the form has no recovery")
    measures = []
    for _, kind, label in found:  # nothing is carried over from the model's measure: its column, window and label are junk
        if kind in {"percent_among_recovered", "percent_among_not_recovered"}:
            measures.append(Measure(kind=kind, conditions=[_death_condition(frame)], label=label))
        else:
            measures.append(Measure(kind=kind, label=label))
    return spec.model_copy(update={"measures": measures})


# --- a count of criteria met ("any of the following abnormalities ... group by the number of distinct abnormalities") ---

_COUNT_NOUN = r"abnormalit\w*|criteria|findings?|conditions|events|risk factors|abnormal (?:labs?|findings|values)"
_COUNT_OF_CRITERIA = re.compile(
    rf"\bnumber of (?:distinct |different )?(?P<noun>{_COUNT_NOUN})\b|"
    rf"\bhow many (?:of\s+(?:these|the|those)\s+(?:\w+\s+)?|(?:distinct |different )?)(?P<noun2>{_COUNT_NOUN})\b|"
    r"\bgroup\w*\s+(?:the\s+)?patients?\s+by\s+(?:the\s+)?(?:number|count)\b|"
    r"\bnumber of (?:these|them|those)\b|\bhow many of (?:these|them|those)\b|\bcount how many\b", re.IGNORECASE)
_COUNT_NOUN_PHRASE = re.compile(
    rf"\bnumber of (?:distinct |different )?(?P<noun>{_COUNT_NOUN})\b|"
    rf"\bhow many (?:of\s+(?:these|the|those)\s+(?:\w+\s+)?|(?:distinct |different )?)(?P<noun2>{_COUNT_NOUN})\b", re.IGNORECASE)
_THRESHOLD_OPS = (
    (">=", r"greater than or equal to|more than or equal to|at least|no less than"),
    ("<=", r"less than or equal to|at most|no more than"),
    (">", r"greater than|more than|higher than|exceeds?|exceeding|above|over"),
    ("<", r"less than|lower than|fewer than|below|under"),
)
_THRESHOLD_WORDS = "|".join(sorted((w for _, group in _THRESHOLD_OPS for w in group.split("|")), key=len, reverse=True))
_THRESHOLD_ITEM = re.compile(
    rf"(?P<what>[A-Za-z][A-Za-z /\-]{{2,40}}?)\s+(?P<op>{_THRESHOLD_WORDS})\s+(?P<num>\d+(?:\.\d+)?)", re.IGNORECASE)


def _threshold_items(text: str) -> list[tuple[str, str, str]]:
    """(what, operator, number) of every "<name> greater than 4 <unit>" item: the bulleted lines when the question has them,
    otherwise the comma-separated list after "following:"."""
    def op_of(word: str) -> str:
        return next(op for op, group in _THRESHOLD_OPS if word.lower() in group.split("|"))

    def items(pieces: list[str]) -> list[tuple[str, str, str]]:
        out = []
        for piece in pieces:
            found = _THRESHOLD_ITEM.search(piece)
            if found:
                what = re.sub(r"^(?:and|or|the|any|a|an)\s+", "", found.group("what").strip(), flags=re.IGNORECASE)
                out.append((what, op_of(found.group("op")), found.group("num")))
        return out

    bullets = [re.sub(r"^\s*(?:[-*\u2022\u2013]|\d+[.)])\s*", "", line) for line in (text or "").splitlines()
               if re.match(r"\s*(?:[-*\u2022\u2013]|\d+[.)])\s+\S", line)]
    found = items(bullets)
    if len(found) >= 2:
        return found
    listed = re.search(r"(?:following|these\s+(?:\w+\s+)?(?:findings|abnormalities|criteria|conditions|tests|signs))[^:.]*:(?P<list>[^.]+)", text or "", re.IGNORECASE)
    return items(re.split(r"[;,]|\bor\b|\band\b", listed.group("list"))) if listed else []


def _criteria_wording(text: str) -> bool:
    """The question counts how many of a listed set of findings each patient has."""
    return bool(_COUNT_OF_CRITERIA.search(text or "")) and len(_threshold_items(text)) >= 2


_CRITERIA_MEASURE_PHRASES = (
    (re.compile(r"\bpatient count\b|\bnumber of patients\b|\bhow many patients\b", re.IGNORECASE), "count"),
    (re.compile(r"\bmortality(?:\s+rate)?\b|\bdeath rate\b", re.IGNORECASE), "death"),
    (re.compile(r"\baverage\s+(?P<what>[A-Za-z][A-Za-z \-]{2,50}?)(?=\s*[,.;]|\s+and\b|$)", re.IGNORECASE), "mean"),
    (re.compile(r"\bpercent(?:age)?\s+(?:of\s+patients\s+)?(?:who\s+)?(?:were\s+)?(?:also\s+|ever\s+)*(?:requiring|required|needing|receiving|on|with|received|given)\s+"
                r"(?P<what>[a-z][a-z \-]{2,40}?)(?=\s*[,.;]|\s+and\b|\s+(?:at any|at least|on any|during)\b|$)", re.IGNORECASE), "flag"),
    (re.compile(r"\bmeasurement coverage\b|\bcoverage\b|\bat least one measurement\b|\bhad each measurement recorded\b|\bmeasurements? recorded\b", re.IGNORECASE), "coverage"),
)


def _criteria_measures_from_wording(question: str, frame: pd.DataFrame) -> list[Measure]:
    text = question or ""
    found = []
    for pattern, kind in _CRITERIA_MEASURE_PHRASES:
        for m in pattern.finditer(text):
            found.append((m.start(), kind, m.groupdict().get("what")))
    measures = []
    for _, kind, what in sorted(found, key=lambda item: item[0]):
        if kind == "count":
            measures.append(Measure(kind="count_patients", label="patient_count"))
        elif kind == "death":
            measures.append(Measure(kind="percent_patients", conditions=[_death_condition(frame)], label="mortality_rate"))
        elif kind == "mean":
            column = _column_from_words(what, frame, daily=False)
            if column is None:
                raise DoesNotFit(f"{what!r} does not name a patient-level number")
            measures.append(Measure(kind="mean_patient", column=column, label=f"avg_{_snake(column)}"))
        elif kind == "flag":
            column = _flag_column_from_words(what, frame, constant=False) or _flag_column_from_words(what, frame, constant=True)
            if column is None:
                raise DoesNotFit(f"{what!r} does not name a 0/1 column")
            measures.append(Measure(kind="percent_patients", conditions=[Condition(column=column, op="=", value="1")],
                                    label=f"pct_{_snake(column)}"))
        else:
            measures.append(Measure(kind="criteria_coverage", label="coverage"))
    return measures


def _without_day_conditions(conditions: list[Condition], c: "_Compiler") -> list[Condition]:
    return [x for x in conditions if c.lookup.get(x.column.strip().lower()) != c.day]


def _without_stray_criteria(spec: Spec, frame: pd.DataFrame) -> Spec:
    """A small model fills the "count of criteria" fields for questions that count nothing (the thresholds it invents come
    from other words of the question). They are cleared, together with the coverage measure and the measure conditions
    that only repeat them: the rest of the form is judged on its own."""
    stray = spec.criteria or spec.criteria_first_days is not None or spec.criteria_label or any(m.kind == "criteria_coverage" for m in spec.measures)
    if not stray:
        return spec
    c = _Compiler(frame)
    keys = {_same_condition_key(x, c) for x in spec.criteria}
    measures = []
    for measure in spec.measures:
        if measure.kind == "criteria_coverage":
            continue
        kept = [x for x in measure.conditions if _same_condition_key(x, c) not in keys]
        if measure.kind in {"percent_patients", "percent_days"} and measure.conditions and not kept:
            continue
        measures.append(measure.model_copy(update={"conditions": kept}) if len(kept) != len(measure.conditions) else measure)
    return spec.model_copy(update={"criteria": [], "criteria_first_days": None, "criteria_label": "", "measures": measures})


def _criteria_from_wording(spec: Spec, question: str, frame: pd.DataFrame) -> Spec:
    """A count of findings is read from the question's own list: each item's column, operator and number, the window of the
    first ICU days, and the measures it names. The model's version of any of that is replaced; a form that counts
    criteria for a question that lists none is refused."""
    text = question or ""
    if not _criteria_wording(text):
        return _without_stray_criteria(spec, frame)
    c = _Compiler(frame)
    built = []
    for what, op, number in _threshold_items(text):
        column = _column_from_words(what, frame, daily=True, minimum=1, prefer="highest" if op in {">", ">="} else "lowest")
        if column is None:
            raise DoesNotFit(f"{what!r} does not name one daily column")
        built.append(Condition(column=column, op=op, value=number))
    if len({x.column for x in built}) != len(built):
        raise DoesNotFit("two criteria name the same column")
    window = _WINDOW_PHRASE.search(text)
    first_days = _as_int(window.group(1)) if window else None

    def is_criterion(cond: Condition) -> bool:
        real = c.lookup.get(cond.column.strip().lower())
        try:
            return any(real == x.column and abs(float(cond.value) - float(x.value)) < 1e-9 for x in built)
        except ValueError:
            return False

    named = _COUNT_NOUN_PHRASE.search(text)
    noun = (named.group("noun") or named.group("noun2")) if named else None
    # a condition on the day number is the model restating the window ("first three ICU days"), which belongs to the criteria
    cohort = _without_day_conditions([x for x in spec.cohort if not is_criterion(x)], c)
    kept = [m for m in spec.measures if not (m.kind == "percent_patients" and m.conditions and all(is_criterion(x) for x in m.conditions))]
    named = _criteria_measures_from_wording(text, frame)
    measures = named if len(named) >= 3 else kept
    measures = [m.model_copy(update={"first_days": None, "conditions": _without_day_conditions(m.conditions, c)}) for m in measures]
    measures = [m for m in measures if not (m.kind == "percent_patients" and not m.conditions)]
    return spec.model_copy(update={
        "criteria": built, "criteria_first_days": first_days, "criteria_label": _snake(noun or "") or "criteria_met",
        "cohort": cohort, "cohort_first_days": None, "group_by": [], "changes": [], "compare_to_rest": False,
        "group_by_bands": None, "measures": measures})


def _order_by_from_wording(spec: Spec, question: str) -> Spec:
    """"rank them by recovery rate" ranks by that measure, not by the first one listed."""
    found = _RANK_BY.search(question or "")
    text = question or ""
    stated = "asc" if re.search(r"\bascending\b|\blowest\s+first\b|\bfrom\s+(?:the\s+)?lowest\b", text, re.IGNORECASE) else (
        "desc" if re.search(r"\bdescending\b|\bhighest\s+first\b|\bfrom\s+(?:the\s+)?highest\b", text, re.IGNORECASE) else None)
    if spec.measures and (found or spec.order):
        if not spec.order and found:
            spec = spec.model_copy(update={"order": stated or "desc"})  # "rank them by ...": the model left the sort out
        elif spec.order and stated and spec.order != stated:
            spec = spec.model_copy(update={"order": stated})  # the question says which way; the model's guess loses
    if not spec.order or len(spec.measures) < 2:
        return spec.model_copy(update={"order_by": ""}) if spec.order_by else spec
    if not found:
        return spec.model_copy(update={"order_by": ""})
    wanted = _stems(found.group("what"))
    scores = []
    for measure in spec.measures:
        have = _stems(f"{(measure.label or '').replace('_', ' ')} {measure.kind.replace('_', ' ')} {(measure.column or '').replace('_', ' ')}")
        scores.append(len(wanted & have))
    best = max(scores)
    winners = [i for i, score in enumerate(scores) if score == best]
    if best >= 1 and len(winners) == 1 and winners[0] != 0 and spec.measures[winners[0]].label:
        return spec.model_copy(update={"order_by": spec.measures[winners[0]].label})
    return spec.model_copy(update={"order_by": ""})


def _order_index(spec: Spec) -> int:
    """Position of the measure the result is sorted by: the one the question ranks by, else the first."""
    wanted = (spec.order_by or "").strip().lower()
    for index, measure in enumerate(spec.measures):
        if wanted and (measure.label or "").strip().lower() == wanted:
            return index
    return 0


def _extras_valid(spec: Spec, question: str, frame: pd.DataFrame) -> None:
    """Checks of the change / comparison / band / share fields against the data and the question's numbers."""
    c = _Compiler(frame)
    numbers = _numbers_stated(question)
    for change in spec.changes:
        column = c.column(change.column)
        if column in c.constant or not pd.api.types.is_numeric_dtype(frame[column]):
            raise DoesNotFit(f"{column} is not a daily number, so it has no change between days")
        if c.day is None or change.from_day < 1 or change.to_day < 1 or change.from_day == change.to_day:
            raise DoesNotFit("a change needs two different ICU days")
        if not (_stated(change.at_least, numbers) and _stated(change.from_day, numbers) and _stated(change.to_day, numbers)):
            raise DoesNotFit("a day or a size of change is not a number the question gives")
        if change.direction not in {"fall", "rise"} or change.at_least < 0:
            raise DoesNotFit("the direction or size of the change is invalid")
    if spec.compare_to_rest and not spec.changes:
        raise DoesNotFit("a comparison with the rest needs a change to compare on")
    if len(spec.changes) > 3:
        raise DoesNotFit("too many changes")
    bands = spec.group_by_bands
    if bands is not None:
        column = c.column(bands.column)
        if column not in c.constant or not pd.api.types.is_numeric_dtype(frame[column]):
            raise DoesNotFit(f"{column} is not a patient-level number, so it cannot be cut into bands")
        labels = [x.strip() for x in bands.labels]
        if not bands.edges or len(labels) != len(bands.edges) + 1 or len(set(labels)) != len(labels) or not all(labels):
            raise DoesNotFit("bands need one more distinct label than edges")
        if any(x >= y for x, y in zip(bands.edges, bands.edges[1:])) or len(labels) > 8:
            raise DoesNotFit("band edges must ascend")
        if not all(_stated(edge, numbers) for edge in bands.edges):
            raise DoesNotFit("a band edge is not a number the question gives")
    for part in (spec.consecutive, spec.recovery):
        if part is not None and (not part.conditions or part.min_days < 1 or not _stated(part.min_days, numbers)):
            raise DoesNotFit("a run of days needs conditions and a number of days the question gives")
    if spec.consecutive is not None and (spec.changes or bands is not None or spec.compare_to_rest):
        raise DoesNotFit("a run of days cannot be combined with changes or bands")
    if any(m.kind == "share_of_subset" for m in spec.measures):
        if len(spec.measures) != 1 or len(spec.group_by) != 1 or bands is not None or spec.changes:
            raise DoesNotFit("a share of a subset takes exactly one group and one measure")
        if not spec.measures[0].conditions and not spec.cohort:
            raise DoesNotFit("a share of a subset needs the conditions that define the subset")


# --- recover, don't refuse: what a small model leaves in the form that the wording and the data settle -----------------------

_IDENTIFIER_NAME = re.compile(r"(^|_)(id|ref|key|mrn|uid|pid)$", re.IGNORECASE)
_GENERIC_STEMS = {"icu", "day", "days", "hosp", "mean", "numb", "scor", "leve", "pati", "valu", "tota", "firs", "last", "stay"} - {"stay"}
_POSITIVE_FLAG_CUE = re.compile(
    r"\b(?:received|required|requiring|needed|needing|had|have|having|were\s+on|was\s+on|on|with|underwent|ventilated|given|experienced)\b", re.IGNORECASE)
_NEGATION = re.compile(r"\b(?:not|no|never|without|neither|nor|didn'?t|did not|non)\b", re.IGNORECASE)
_TIGHT = re.compile(r"[A-Za-z]{3,}")


def _own_stems(column: str) -> set[str]:
    return _own_words(column)


def _numbers_near_column(text: str, column: str) -> list[float]:
    """The numbers of the question that sit next to words of this column (62 characters before, 40 after)."""
    own = _own_stems(column) - _FILLER_STEMS - _GENERIC_STEMS
    found: list[float] = []
    for match in _NUMBER_AT.finditer(text):
        raw = match.group(0)
        number = float(raw) if re.fullmatch(r"\d+(?:\.\d+)?", raw) else _as_int(raw)
        if number is None:
            continue
        around = _stems(text[max(0, match.start() - 62):match.end() + 40])
        if any(a[:n] == b[:n] for a in own for b in around if (n := min(len(a), len(b))) >= 3) and number not in found:
            found.append(float(number))
    return found


def _recover_value(cond: Condition, c: "_Compiler", frame: pd.DataFrame, text: str) -> Condition | None:
    """A numeric condition whose value is not a number (']))', ':{', '<', 'null', '.3') takes the number the question puts next
    to that column's words when there is exactly one; a 0/1 flag takes 1 when the question says the patients HAD it;
    otherwise the condition is dropped. Dropping is not guessing: every field the wording does state is filled in later."""
    real = c.lookup.get(cond.column.strip().lower())
    if real is None:
        return cond
    if real == c.entity or _IDENTIFIER_NAME.search(real):
        return None  # a condition on an identifier ("icu_visit_id = 1") is never what a question says
    series = frame[real]
    if not pd.api.types.is_numeric_dtype(series):
        return cond
    raw = (cond.value or "").strip()
    op = cond.op
    found = _OP_IN_VALUE.match(raw)
    if found:  # ">3" in the value: the existing operator rules read it
        return cond
    try:
        number = float(raw)
    except ValueError:
        number = None
    if _is_flag(frame, real):
        if number is not None:
            return cond
        near = text.lower()
        stems = {w for w in _label_words(real, minimum=4)}
        spans = [m for m in _TIGHT.finditer(near) if any(m.group(0)[:n] == a[:n] for a in stems if (n := min(len(a), len(m.group(0)))) >= 4)]
        if spans and all(_POSITIVE_FLAG_CUE.search(near[max(0, m.start() - 60):m.start()]) and not _NEGATION.search(near[max(0, m.start() - 30):m.start()])
                         for m in spans):
            return Condition(column=cond.column, op="=", value="1")
        return None
    candidates = _numbers_near_column(text, real)
    if number is None:
        digits = re.sub(r"[^0-9.]", "", raw)
        if digits and any(abs(float(candidate) - float(digits)) < 1e-9 for candidate in candidates if re.fullmatch(r"\d+(?:\.\d+)?", digits)):
            return cond.model_copy(update={"value": digits})
        return cond.model_copy(update={"value": _literal_number(candidates[0])}) if len(candidates) == 1 else None
    numbers = _numbers_stated(text)
    if not _stated(number, numbers) and len(candidates) == 1:
        # '.3' for the stay limit "at least 3 days": the same digits as the one number the question gives for this column
        if re.sub(r"\D", "", raw) == re.sub(r"\D", "", _literal_number(candidates[0])):
            return cond.model_copy(update={"value": _literal_number(candidates[0])})
    return cond


def _map_conditions(spec: Spec, change) -> Spec:
    """`change(list[Condition]) -> list[Condition]` applied to every list of conditions of the form."""
    update: dict = {"cohort": change(spec.cohort),
                    "measures": [m.model_copy(update={"conditions": change(m.conditions)}) for m in spec.measures]}
    for field in ("consecutive", "recovery"):
        part = getattr(spec, field)
        if part is not None:
            update[field] = part.model_copy(update={"conditions": change(part.conditions)})
    return spec.model_copy(update=update)


def _recover_junk_values(spec: Spec, question: str, frame: pd.DataFrame) -> Spec:
    c = _Compiler(frame)
    text = question or ""
    return _map_conditions(spec, lambda conditions: [k for k in (_recover_value(x, c, frame, text) for x in conditions) if k])


def _drop_unnamed_groups(spec: Spec, question: str, frame: pd.DataFrame) -> Spec:
    """A group the question does not name: an identifier, a measured outcome, a continuous number (`bmi`,
    `charlson_comorbidity_index` for "by sex"). A group column must have its words after a grouping word."""
    if not spec.group_by:
        return spec
    c = _Compiler(frame)
    text = question or ""
    kept = []
    for name in spec.group_by:
        real = c.lookup.get(name.strip().lower())
        if real is None or real == c.day:
            kept.append(name)
            continue
        if real == c.entity or _IDENTIFIER_NAME.search(real):
            continue
        series = frame[real]
        named_after = False
        own = _label_words(real, {"icu", "mean", "score"})
        for phrase in _BREAKDOWN.findall(text):
            words = {f[:4] for w in re.findall(r"[A-Za-z]{3,}", phrase) for f in _with_synonyms(w)}
            if own & words:
                named_after = True
        loose = pd.api.types.is_numeric_dtype(series)  # a number as a group needs its words after "by", "per", "each" ...
        if loose and not named_after:
            continue
        kept.append(name)
    return spec.model_copy(update={"group_by": kept}) if len(kept) != len(spec.group_by) else spec


def _clear_stray_shapes(spec: Spec, question: str, frame: pd.DataFrame) -> Spec:
    """Fields of a shape the question does not have: bands without band wording, a run or a recovery without a run of days.
    They are the model filling every field of the form; the rest of the form is judged on its own."""
    text = question or ""
    update: dict = {}
    if spec.group_by_bands is not None and _bands_in(text) is None:
        update["group_by_bands"] = None
    if not _CONSECUTIVE.search(text) and (spec.consecutive is not None or spec.recovery is not None
                                           or any(m.kind in RECOVERY_KINDS for m in spec.measures)):
        update["consecutive"], update["recovery"] = None, None
        update["measures"] = [m for m in spec.measures if m.kind not in RECOVERY_KINDS]
    return spec.model_copy(update=update) if update else spec



def apply_question_hints(spec: Spec, question: str, frame: pd.DataFrame | None = None) -> Spec:
    """Correct the model's form from the question's wording (operators, day windows, groups, measures it left out).
    Raises DoesNotFit when the wording and form cannot be reconciled.
    """
    try:
        return _apply_question_hints(spec, question, frame)
    except DoesNotFit as exc:
        raise _refused(exc, spec) from exc


_HINT_FIELDS = ("cohort", "cohort_first_days", "group_by", "changes", "compare_to_rest", "met_label", "rest_label",
                "group_by_bands", "consecutive", "recovery", "criteria", "criteria_first_days", "criteria_label", "order_by",
                "measures", "min_patients", "order", "limit")


def _dumped(value):
    if isinstance(value, BaseModel):
        return value.model_dump(warnings=False)
    if isinstance(value, list):
        return [_dumped(x) for x in value]
    return value


def _brief(value) -> str:
    """A form value as column names, operators, numbers and labels only (never data), short enough for one log line."""
    text = repr(_dumped(value))
    return text if len(text) <= 160 else text[:157] + "..."


def _logged(stage: str, before: Spec, after: Spec) -> Spec:
    """One `HINT | override <field>` line for every field a wording rule changed. Nothing is logged when the rule left the
    model's value alone, so a rule that already agrees with the model is silent."""
    if after is before:
        return after
    from question.answer_explanation import HINT_NOTES

    changed = any(_dumped(getattr(before, f)) != _dumped(getattr(after, f)) for f in _HINT_FIELDS)
    notes = list(getattr(before, "_notes", None) or [])
    if changed and stage in HINT_NOTES and HINT_NOTES[stage] not in notes:
        notes.append(HINT_NOTES[stage])
    after._notes = notes
    for field in _HINT_FIELDS:
        was, now = _dumped(getattr(before, field)), _dumped(getattr(after, field))
        if was != now:
            logger.info("HINT | override %s: model=%s wording=%s", field, _brief(was), stage)
    return after


def _apply_question_hints(spec: Spec, question: str, frame: pd.DataFrame | None = None) -> Spec:
    """Things a small model gets wrong about the form that the question's own wording (and the data) settles.

    - `order` is set whether or not a sort was asked for: it is kept only when the question mentions one.
    - `limit` (top N) and `min_patients` (smallest group) are invented as often as they are left out. The model's value
      is kept only when that number appears in the question, outside any time window ("first three ICU days" is not a
      top 3). When the model left one out, a plainly worded request in the question fills it in. Wording is never used
      to delete a value the question itself states.
    - With the data: groups need grouping wording ("by", "each", "per", "which"...), a group is never the column being
      measured, "patient-days" counts days, conditions are cleaned and checked (see `_cleaned`), and every number and
      category in them must come from the question.

    Every one of those rules is an OVERRIDE of what the model wrote, and the writer and the independent checker run the
    same ones: a rule that fires wrongly gives both the same wrong form. So each rule (1) needs a specific wording match,
    (2) is silent when the model already agrees with it, (3) logs one `HINT | override <field>: model=<x> wording=<rule>`
    line when it changes something, and (4) prefers refusing the form (`DoesNotFit`: the normal writer and the checker
    take the question) to a guess when the wording is ambiguous.
    """
    from question.relax import minimum_group_size

    if frame is not None:
        def run(stage: str, rule) -> None:
            nonlocal spec
            spec = _logged(stage, spec, rule(spec))

        if not _criteria_wording(question):
            run("no-criteria-wording", lambda x: _without_stray_criteria(x, frame))
        run("identifier-measure", lambda x: _drop_identifier_measures(x, frame))
        run("junk-values", lambda x: _recover_junk_values(x, question, frame))
        run("stray-shapes", lambda x: _clear_stray_shapes(x, question, frame))
        run("unnamed-groups", lambda x: _drop_unnamed_groups(x, question, frame))
        run("listed-categories-are-the-group", lambda x: _group_from_listed_categories(x, question, frame))
        groups = list(spec.group_by) if _GROUPING.search(question or "") else []
        # a share of a subset is measured on the category itself: that column is the group, not a thing measured
        measured = {(m.column or "").strip().lower() for m in spec.measures if m.kind != "share_of_subset"}
        groups = [g for g in groups if g.strip().lower() not in measured]
        run("grouping-wording", lambda x: x.model_copy(update={"group_by": groups}))
        run("unnamed-group-categories", lambda x: _drop_unnamed_group_categories(x, question, frame))
        run("change-between-days", lambda x: _changes_from_wording(x, question, frame))
        run("compare-with-those-who-did-not-meet", lambda x: _compare_from_wording(x, question, frame))
        run("measures-listed-in-the-sentence", lambda x: _measures_from_wording(x, question, frame))
        run("age-groups-listed", lambda x: _bands_from_wording(x, question, frame))
        if spec.changes or spec.group_by_bands is not None:
            run("stay-limit", lambda x: _stay_limit_from_wording(x, question, frame))
        run("count-of-criteria", lambda x: _criteria_from_wording(x, question, frame))
        run("consecutive-days", lambda x: _consecutive_from_wording(x, question, frame))
        run("run-columns", lambda x: _run_columns_from_wording(x, question, frame))
        run("run-duplicates", lambda x: _drop_run_duplicates(x, question, frame))
        run("run-measures", lambda x: _run_measures_from_wording(x, question, frame))
        run("share-of-subset", lambda x: _share_from_wording(x, question, frame))
        run("operator-words", lambda x: _operators_from_wording(x, question, frame))
        if _PATIENT_DAYS.search(question or "") and all(m.kind in _DAY_TO_PATIENT for m in spec.measures):
            run("patient-days", lambda x: x.model_copy(update={"measures": [m.model_copy(update={"kind": _DAY_TO_PATIENT[m.kind]}) for m in x.measures]}))
        run("their-lowest-or-highest", lambda x: _extremes_from_wording(x, question, frame))
        run("repair-slips", lambda x: normalize_spec(x, _Compiler(frame)))
        run("numbers-must-be-in-the-question", lambda x: _checked_against_question(x, question, frame))
        if spec.changes or spec.group_by_bands is not None:
            run("stay-limit", lambda x: _stay_limit_from_wording(x, question, frame))  # the population limit always stays in the cohort
        _extras_valid(spec, question, frame)
        _require_named_breakdown(spec, question, frame)
        among_recovery = re.search(r"\bamong\s+(?:the\s+)?(?:non[- ]?)?recover\w*", question or "", re.IGNORECASE) \
            or spec.consecutive is not None or spec.recovery is not None or any(m.kind in RECOVERY_KINDS for m in spec.measures)
        if re.search(r"\bamong\s+(?:\w+\s+){0,2}(?:patients?|people|those)\b", question or "", re.IGNORECASE) and not spec.cohort \
                and not any(m.conditions for m in spec.measures) and not among_recovery:
            raise DoesNotFit('the question says "among patients ..." but the form has no cohort')
        run("first-days-window", lambda x: _window_from_wording(x, question, frame))
        run("rank-by", lambda x: _order_by_from_wording(x, question))

    stated = _numbers_outside_windows(question)
    update: dict = {}
    if spec.order and not _asks_for_order(question, explicit_only=bool(spec.criteria or spec.changes)):
        update["order"] = None
    for field, from_wording in (("limit", None), ("min_patients", minimum_group_size(question))):
        current = getattr(spec, field)
        if field == "limit":
            found = _TOP_N.search(question or "")
            from_wording = _as_int(found.group(1)) if found else None
            if current is not None and not (found or _N_TOP.search(question or "")):
                current = None  # a number somewhere in the question ("from zero to five") is not a top-N request
                update["limit"] = None
        if field == "min_patients" and current is not None and from_wording is None and not _group_size_wording(question, current):
            update[field] = None  # "below 8 g/dL" states an 8; nothing says that groups need 8 patients
        elif current is not None and current not in stated:
            update[field] = from_wording  # not a number the question gave: drop it (or use what the wording says)
        elif current is None and from_wording:
            update[field] = from_wording
    return _logged("order-limit-minimum", spec, spec.model_copy(update=update)) if update else spec


# Questions the form cannot express: decided from the wording, not by asking the model.
_ALWAYS_UNSUPPORTED = re.compile(r"\bratio of\b.*\b(to|over|versus|vs)\b|\bcorrelat|\brelated to\b|\bassociation\b", re.IGNORECASE)
_DAY_WORDING = re.compile(
    r"\bpatient[- ]days?\b|\bhow many days\b|\b(trend|over time|each day|per day|by (icu )?day|day by day|by week|by month)\b",
    re.IGNORECASE)


def day_grain_enabled() -> bool:
    """Measures over ICU days (trends, patient-day counts). SECUREQUERY_SPEC_DAY=on|off, default off until the question
    bank has shown it is reliable on the deployed model."""
    import os

    return os.getenv("SECUREQUERY_SPEC_DAY", "off").strip().lower() in {"on", "1", "true", "yes"}


_FOLLOW_UP = re.compile(r"^\s*(now|and|also|then|what about|how about)\b", re.IGNORECASE)
_REFERS_BACK = re.compile(r"\b(that|those|them|it|same)\b", re.IGNORECASE)
_COMPARATIVE = re.compile(r"\bfor every \w+.*\bhow many\b|\bhow many times\b|\btimes (?:higher|more|as)\b|\bfold\b", re.IGNORECASE)


# Shapes the form has no field for. They are decided from the wording so that no model call is spent on the form.
_LIST_OF_THRESHOLDS = re.compile(r"\bany of the following\b|\bnumber of (?:distinct |different )?abnormalit|\bhow many (?:distinct |different )?abnormalit", re.IGNORECASE)
_CONSECUTIVE = re.compile(r"\bconsecutive\b|\bin a row\b|\bback[- ]to[- ]back\b", re.IGNORECASE)
# the one consecutive-day shape the form has: "at least N consecutive ICU days on which <conditions>"
_CONSEC_RUN = re.compile(rf"\b(?:at least\s+)?(?P<n>{_NUMBER})\s+(?:or more\s+)?consecutive\s+(?:icu\s+|hospital\s+)?days?\b", re.IGNORECASE)


# "the total number of ventilated days for each patient ... categorize them into three groups": a count of days per patient
# cut into bands is not a shape the form has, so no model call is spent on it.
_DAYS_PER_PATIENT = re.compile(r"\b(?:total\s+)?number\s+of\s+(?:\w+\s+){0,3}?days\b[^.]{0,40}?\b(?:for\s+)?each\s+patient\b", re.IGNORECASE)
_PUT_INTO_GROUPS = re.compile(r"\b(?:categori[sz]e|group|classify|bin|divide|split)\w*\s+(?:them|these|patients?)\s+(?:\w+\s+){0,2}?(?:in)?to\s+(?:\w+\s+)?(?:groups?|bands?|categories|bins)\b", re.IGNORECASE)


def _bulleted_thresholds(text: str) -> bool:
    """Two or more list items that each state a number and a unit ("- Lactate greater than 4 mmol/L.")."""
    items = [line for line in text.splitlines() if re.match(r"\s*(?:[-*\u2022\u2013]|\d+[.)])\s+\S", line)]
    return sum(1 for line in items if re.search(r"\d", line)) >= 2


def unsupported_question(question: str) -> bool:
    """True when the wording asks for something the form cannot say (a comparison of two cohorts, a follow-up, a bare
    list of thresholds): the free writer takes over.
    """
    text = question or ""
    if _ALWAYS_UNSUPPORTED.search(text) or _COMPARATIVE.search(text) or _FOLLOW_UP.search(text):
        return True
    if (_LIST_OF_THRESHOLDS.search(text) or _bulleted_thresholds(text)) and not _criteria_wording(text):
        return True  # a list of thresholds is refused unless the question counts how many of them each patient met
    if _CONSECUTIVE.search(text) and not _CONSEC_RUN.search(text):  # "in a row", "longest consecutive streak" alone
        return True
    if _DAYS_PER_PATIENT.search(text) and _PUT_INTO_GROUPS.search(text):  # a count of days per patient, cut into bands
        return True
    if len(text.split()) <= 8 and _REFERS_BACK.search(text):  # "split that by sex": refers to an earlier answer
        return True
    return not day_grain_enabled() and bool(_DAY_WORDING.search(text))


_KIND_WORDS = {
    "percent_patients": "percent", "mean_patient": "mean", "median_patient": "median", "min_patient": "min",
    "max_patient": "max", "stddev_patient": "stddev", "mean_of_patient_max": "mean_peak",
    "mean_of_patient_min": "mean_lowest", "mean_change": "mean_change", "count_patients": "patients", "share_of_subset": "share",
    "mean_daily": "mean_daily", "median_daily": "median_daily", "max_daily": "max_daily", "min_daily": "min_daily",
    "percent_days": "percent_days", "count_days": "days", "recovery_rate": "recovery_rate",
    "mean_days_to_recovery": "days_to_recovery", "percent_among_recovered": "pct_recovered", "percent_among_not_recovered": "pct_not_recovered",
}
_OP_WORDS = {">": "above", ">=": "at_least", "<": "below", "<=": "at_most", "=": "is", "!=": "not"}


def _share_alias(measure: Measure, used: set[str], c: "_Compiler") -> str:
    """`share_of_survivors_pct` when the subset is survivors, else `<group>_share_pct` (`share_pct` without a group)."""
    survivors = any(
        re.search(r"death|mortal|died", c.lookup.get(x.column.strip().lower(), x.column), re.IGNORECASE)
        and x.op == "=" and (x.value or "").strip() in {"0", "0.0"} for x in measure.conditions)
    if survivors:
        return "share_of_survivors_pct"
    groups = [x for x in used if x != c.entity]
    return f"{_snake(groups[0])}_share_pct" if len(groups) == 1 else "share_pct"


def _measure_alias(measure: Measure, index: int, used: set[str], c: "_Compiler") -> str:
    subject = measure.column or (measure.conditions[0].column if measure.conditions else "")
    if measure.kind in {"percent_patients", "percent_days"} and measure.conditions:
        first = measure.conditions[0]
        if first.op != "=" or first.value not in {"1", "0"}:
            subject = f"{subject}_{_OP_WORDS[first.op]}_{first.value}"
    fallback = _snake(f"{_KIND_WORDS[measure.kind]}_{subject}") or f"measure_{index + 1}"
    label = _snake(measure.label)
    base = label if 0 < len(label) <= 40 else fallback  # a model's long label makes a poor column name
    if measure.kind == "share_of_subset" and not (0 < len(label) <= 24 and "share" in label):
        base = _share_alias(measure, used, c)  # named from what it is, not from a generic label ("percentage_patients_with_conditions")
    elif base in c.lookup.values() and fallback not in c.lookup.values():
        base = fallback  # a label that is a data column's name ("in_hospital_death") would become "in_hospital_death_2"
    candidate, n = base, 2
    while candidate in used or candidate in c.lookup.values():
        candidate, n = f"{base}_{n}", n + 1
    used.add(candidate)
    return candidate


def _literal_number(value: float) -> str:
    return repr(int(value)) if float(value).is_integer() else repr(float(value))


def _quote(text: str) -> str:
    return "'" + (text or "").replace("'", "''") + "'"


def _extras_valid_structure(spec: Spec, c: "_Compiler") -> None:
    """The structural checks `compile_spec` repeats on its own, so a hand-written form is as safe as a model's."""
    if (spec.changes or spec.group_by_bands is not None) and any(m.kind in DAY_KINDS for m in spec.measures):
        raise DoesNotFit("changes and bands are patient-level; they cannot be mixed with day measures")
    for change in spec.changes:
        column = c.column(change.column)
        if column in c.constant or c.day is None or change.from_day < 1 or change.to_day < 1 or change.from_day == change.to_day:
            raise DoesNotFit("a change needs a daily column and two different ICU days")
        if change.direction not in {"fall", "rise"}:
            raise DoesNotFit("a change is a fall or a rise")
    if spec.compare_to_rest and not spec.changes:
        raise DoesNotFit("a comparison with the rest needs a change to compare on")
    if spec.group_by_bands is not None:
        bands = spec.group_by_bands
        column = c.column(bands.column)
        if column not in c.constant or not pd.api.types.is_numeric_dtype(c.frame[column]):
            raise DoesNotFit(f"{column} cannot be cut into bands")
        if not bands.edges or len(bands.labels) != len(bands.edges) + 1 or any(x >= y for x, y in zip(bands.edges, bands.edges[1:])):
            raise DoesNotFit("bands need ascending edges and one more label than edges")
    if any(m.kind == "share_of_subset" for m in spec.measures):
        if len(spec.measures) != 1 or len(spec.group_by) != 1 or spec.group_by_bands is not None or spec.changes \
                or (not spec.measures[0].conditions and not spec.cohort):
            raise DoesNotFit("a share of a subset takes exactly one group, one measure and the conditions of the subset")


def _criteria_structure(spec: Spec, c: "_Compiler") -> None:
    """A count of criteria met is patient-level: criteria are daily numbers, and nothing else may reshape the groups."""
    if not 2 <= len(spec.criteria) <= MAX_CRITERIA:
        raise DoesNotFit(f"a count of criteria needs 2 to {MAX_CRITERIA} criteria")
    if spec.group_by or spec.changes or spec.compare_to_rest or spec.group_by_bands is not None or spec.consecutive is not None \
            or spec.recovery is not None:
        raise DoesNotFit("a count of criteria cannot be combined with other groups, changes or runs")
    for criterion in spec.criteria:
        column = c.column(criterion.column)
        if column in c.constant or column == c.day or not pd.api.types.is_numeric_dtype(c.frame[column]):
            raise DoesNotFit(f"{column} is not a daily number, so it cannot be a criterion")
    if any(c.column(x.column) not in c.constant for x in spec.cohort):
        raise DoesNotFit("with a count of criteria the other conditions must be on patient-level columns")
    if any(m.kind in DAY_KINDS or m.kind in {"share_of_subset"} | RECOVERY_KINDS for m in spec.measures):
        raise DoesNotFit("a count of criteria takes patient measures only")
    if spec.criteria_first_days is not None and spec.criteria_first_days < 1:
        raise DoesNotFit("the window of the criteria must be one day or more")


def _flag(parts: list[str]) -> str:
    return f"MAX(CASE WHEN {' AND '.join(parts)} THEN 1 ELSE 0 END)"


def _compile_day(spec: Spec, c: "_Compiler") -> Compiled:
    """Measures over ICU DAYS: every day is one observation (a trend by day, patient-days, a daily average).

    SELECT <groups>, <measures> FROM patients [WHERE <patient filters> AND <patients with the same-day event>] GROUP BY ..."""
    groups = [c.column(name) for name in spec.group_by]
    for name in groups:
        if name not in c.constant and name != c.day:
            raise DoesNotFit(f"{name} cannot be a group: only patient-level columns and the day number can")
    where: list[str] = []
    daily: list[str] = []
    day_rows: list[str] = []  # a condition on the day number itself limits WHICH days are summarised
    for condition in spec.cohort:
        column = c.column(condition.column)
        (where if column in c.constant else day_rows if column == c.day else daily).append(c.test(condition))
    if not daily and spec.cohort_first_days:  # "the first 5 ICU days" with no same-day event: only those days
        day_rows.append(c.window(spec.cohort_first_days))
    if daily:
        window = c.window(spec.cohort_first_days)
        if window:
            daily.append(window)
        # the patients who ever had the same-day event; all of their days are then summarised
        inner_where = f" WHERE {' AND '.join(where)}" if where else ""
        where.append(f"{c.entity} IN (SELECT {c.entity} FROM patients{inner_where} GROUP BY {c.entity} "
                     f"HAVING {_flag(daily)} = 1)")
    where.extend(day_rows)
    used = {c.entity, *groups}
    outer: list[str] = []
    aliases: list[str] = []
    has_count = False
    for index, measure in enumerate(spec.measures):
        alias = _measure_alias(measure, index, used, c)
        aliases.append(alias)
        window = c.window(measure.first_days)
        if measure.kind == "count_days":
            # days meeting the conditions (and inside the window), or every day when there are none
            parts = [c.test(cond) for cond in measure.conditions] + ([window] if window else [])
            outer.append(f"COUNT(CASE WHEN {' AND '.join(parts)} THEN 1 END) AS {alias}" if parts else f"COUNT(*) AS {alias}")
            has_count = True
        elif measure.kind == "percent_days":
            if not measure.conditions:
                raise DoesNotFit("percent_days needs conditions")
            hit = f"CASE WHEN {' AND '.join(c.test(cond) for cond in measure.conditions)} THEN 1 ELSE 0 END"
            outer.append(f"100.0 * AVG(CASE WHEN {window} THEN {hit} END) AS {alias}" if window else f"100.0 * AVG({hit}) AS {alias}")
        else:  # mean / median / max / min of a daily column
            column = c.column(measure.column)
            if column in c.constant:
                raise DoesNotFit(f"{column} does not change by day; use a patient measure")
            function = {"mean_daily": "AVG", "median_daily": "MEDIAN", "max_daily": "MAX", "min_daily": "MIN"}[measure.kind]
            inside = f"CASE WHEN {window} THEN {column} END" if window else column
            outer.append(f"{function}({inside}) AS {alias}")
    n_column = None
    if groups and not has_count:
        n_column = "day_count" if "day_count" not in used else "n_days"
        outer.append(f"COUNT(*) AS {n_column}")
    lines = [f"SELECT {', '.join([*groups, *outer])}", "FROM patients"]
    if where:
        lines.append(f"WHERE {' AND '.join(where)}")
    if groups:
        lines.append(f"GROUP BY {', '.join(groups)}")
    if spec.min_patients and spec.min_patients > 1:
        lines.append(f"HAVING COUNT(DISTINCT {c.entity}) >= {int(spec.min_patients)}")
    if spec.order and aliases:
        lines.append(f"ORDER BY {aliases[_order_index(spec)]} {spec.order.upper()}")
    elif groups:
        lines.append(f"ORDER BY {', '.join(groups)}")
    if spec.limit:
        if spec.limit < 1:
            raise DoesNotFit("limit must be positive")
        lines.append(f"LIMIT {int(spec.limit)}")
    kinds = {m.kind for m in spec.measures}
    if kinds == {"count_days"}:
        counted_by, denominator = "patient_days", None
    elif len(spec.measures) == 1 and kinds == {"percent_days"}:
        counted_by, denominator = "percent", "patient_days"
    else:
        counted_by, denominator = "value", None
    return Compiled(
        sql="\n".join(lines), title=_clip_title(spec.title) or "Daily summary",
        explanation="Every ICU day is one observation" + (f", summarised by {', '.join(groups)}." if groups else "."),
        counted_by=counted_by, denominator=denominator, key_columns=groups, n_column=n_column,
        columns=[*groups, *aliases, *([n_column] if n_column else [])],
        assumptions=["Averages and shares are over ICU days (one observation per patient per day), not per patient."]
        + ([f"Groups with fewer than {spec.min_patients} patients are left out."] if spec.min_patients and spec.min_patients > 1 else []),
    )


def _compile_consecutive(spec: Spec, c: "_Compiler") -> Compiled:
    """Patients with at least N consecutive ICU days on which the conditions hold together, and (optionally) whether
    they later recovered: a run of M days meeting the recovery conditions that starts after the first unstable day.

    Runs are found by numbering each patient's flagged days and subtracting that number from the day: days in an
    unbroken run share the same difference (gaps and islands)."""
    if c.day is None:
        raise DoesNotFit("a run of days needs a day column")
    cons, recovery = spec.consecutive, spec.recovery
    if cons is None or not cons.conditions or cons.min_days < 2:
        raise DoesNotFit("a run of days needs conditions and two or more days")
    if spec.changes or spec.compare_to_rest or spec.group_by_bands is not None or spec.cohort_first_days:
        raise DoesNotFit("a run of days cannot be combined with changes, bands or a first-days window")
    if any(m.kind in DAY_KINDS or m.kind == "share_of_subset" for m in spec.measures):
        raise DoesNotFit("a run of days takes patient measures only")
    uses_recovery = any(m.kind in RECOVERY_KINDS for m in spec.measures)
    if uses_recovery and (recovery is None or not recovery.conditions or recovery.min_days < 1):
        raise DoesNotFit("a recovery measure needs the recovery conditions")
    if recovery is not None and not uses_recovery:
        recovery = None
    taken = {"first_run_day", "longest_run", "calm_start", "patient_count", "n_patients"} & set(c.lookup.values())
    if taken:
        raise DoesNotFit(f"the data already has a column named {sorted(taken)[0]}")
    e, day = c.entity, c.day
    groups = [c.column(name) for name in spec.group_by]
    for name in groups:
        if name not in c.constant:
            raise DoesNotFit(f"{name} changes within a patient and cannot be a group")
    where_parts = []
    for condition in spec.cohort:
        column = c.column(condition.column)
        if column not in c.constant:
            raise DoesNotFit("with a run of days the other conditions must be on patient-level columns")
        where_parts.append(c.test(condition))
    where = f" WHERE {' AND '.join(where_parts)}" if where_parts else ""

    def daily_test(conditions: list[Condition]) -> str:
        tests = []
        for condition in conditions:
            if c.column(condition.column) in c.constant:
                raise DoesNotFit("the conditions of a run are on daily columns")
            tests.append(c.test(condition))
        return " AND ".join(tests)

    attrs: list[str] = list(groups)

    def need(column: str) -> str:
        real = c.column(column)
        if real not in c.constant:
            raise DoesNotFit(f"{real} changes by day; with a run of days measures use patient-level columns")
        if real not in attrs:
            attrs.append(real)
        return real

    used = {e, *groups}
    outer: list[str] = []
    aliases: list[str] = []
    has_count = False
    for index, measure in enumerate(spec.measures):
        alias = _measure_alias(measure, index, used, c)
        aliases.append(alias)
        if measure.first_days:
            raise DoesNotFit("a first-days window is not part of a run of days")
        if measure.kind == "count_patients":
            outer.append(f"COUNT(*) AS {alias}")
            has_count = True
        elif measure.kind == "recovery_rate":
            outer.append(f"100.0 * AVG(CASE WHEN calm_start IS NOT NULL THEN 1 ELSE 0 END) AS {alias}")
        elif measure.kind == "mean_days_to_recovery":
            outer.append(f"AVG(calm_start - first_run_day) AS {alias}")
        elif measure.kind in {"percent_among_recovered", "percent_among_not_recovered", "percent_patients"}:
            if not measure.conditions:
                raise DoesNotFit(f"{measure.kind} needs conditions")
            for condition in measure.conditions:
                need(condition.column)
            hit = f"CASE WHEN {' AND '.join(c.test(x) for x in measure.conditions)} THEN 1 ELSE 0 END"
            if measure.kind == "percent_patients":
                outer.append(f"100.0 * AVG({hit}) AS {alias}")
            else:
                who = "IS NOT NULL" if measure.kind == "percent_among_recovered" else "IS NULL"
                outer.append(f"100.0 * AVG(CASE WHEN calm_start {who} THEN {hit} END) AS {alias}")
        elif measure.kind in {"mean_patient", "median_patient", "min_patient", "max_patient", "stddev_patient"}:
            column = need(measure.column)
            function = {"mean_patient": "AVG", "median_patient": "MEDIAN", "min_patient": "MIN", "max_patient": "MAX",
                        "stddev_patient": "STDDEV_SAMP"}[measure.kind]
            outer.append(f"{function}({column}) AS {alias}")
        else:
            raise DoesNotFit(f"{measure.kind} is not available with a run of days")
    n_column = None
    if groups and not has_count:
        n_column = "patient_count" if "patient_count" not in used else "n_patients"
        outer.append(f"COUNT(*) AS {n_column}")

    def runs(flag: str, name: str, length: int) -> list[str]:
        return [f"{name} AS (",
                f"  SELECT {e}, MIN({day}) AS run_start, COUNT(*) AS run_days",
                f"  FROM (SELECT {e}, {day}, {day} - ROW_NUMBER() OVER (PARTITION BY {e} ORDER BY {day}) AS island FROM base WHERE {flag} = 1)",
                f"  GROUP BY {e}, island HAVING COUNT(*) >= {int(length)}", "),"]

    flags = f"CASE WHEN {daily_test(cons.conditions)} THEN 1 ELSE 0 END AS run_day"
    if recovery is not None:
        flags += f", CASE WHEN {daily_test(recovery.conditions)} THEN 1 ELSE 0 END AS calm_day"
    lines = ["WITH base AS (", f"  SELECT {e}, {day}, {flags}", f"  FROM patients{where}", "),"]
    lines += runs("run_day", "runs", cons.min_days)
    lines.append(f"cohort AS (SELECT {e}, MIN(run_start) AS first_run_day, MAX(run_days) AS longest_run FROM runs GROUP BY {e}),")
    if recovery is not None:
        lines += runs("calm_day", "calm_runs", recovery.min_days)
        lines.append(f"after_run AS (SELECT c.{e}, MIN(r.run_start) AS calm_start FROM cohort AS c LEFT JOIN calm_runs AS r "
                     f"ON r.{e} = c.{e} AND r.run_start > c.first_run_day GROUP BY c.{e}),")
    lines.append(f"attrs AS (SELECT {', '.join([e, *attrs])} FROM patients{where} GROUP BY ALL),")
    lines.append(f"per_patient AS (SELECT a.*, c.first_run_day, c.longest_run{', r.calm_start' if recovery is not None else ''} "
                 f"FROM attrs AS a JOIN cohort AS c ON c.{e} = a.{e}"
                 + (f" LEFT JOIN after_run AS r ON r.{e} = a.{e}" if recovery is not None else "") + ")")
    lines.append(f"SELECT {', '.join([*groups, *outer])}")
    lines.append("FROM per_patient")
    if groups:
        lines.append(f"GROUP BY {', '.join(groups)}")
    if spec.min_patients and spec.min_patients > 1:
        lines.append(f"HAVING COUNT(*) >= {int(spec.min_patients)}")
    if spec.order and aliases:
        lines.append(f"ORDER BY {aliases[_order_index(spec)]} {spec.order.upper()}")
    elif groups:
        lines.append(f"ORDER BY {', '.join(groups)}")
    if spec.limit:
        if spec.limit < 1:
            raise DoesNotFit("limit must be positive")
        lines.append(f"LIMIT {int(spec.limit)}")
    kinds = {m.kind for m in spec.measures}
    assumptions = [f"A qualifying patient has at least {cons.min_days} consecutive ICU days on which every condition holds."]
    if recovery is not None:
        assumptions.append(
            f"Recovered means a later run of at least {recovery.min_days} consecutive ICU days meeting the recovery "
            "conditions, starting after the first qualifying day; time to recovery counts from the first qualifying day to "
            "the start of that run.")
    return Compiled(
        sql="\n".join(lines), title=_clip_title(spec.title) or "Consecutive-day summary",
        explanation="Patients with a run of consecutive ICU days, summarised once per patient" + (f" by {', '.join(groups)}." if groups else "."),
        counted_by="patients" if kinds == {"count_patients"} else "value", denominator=None, key_columns=groups, n_column=n_column,
        columns=[*groups, *aliases, *([n_column] if n_column else [])],
        assumptions=assumptions + ([f"Groups with fewer than {spec.min_patients} patients are left out."] if spec.min_patients and spec.min_patients > 1 else []),
    )


def compile_spec(spec: Spec, frame: pd.DataFrame) -> Compiled:
    """Check the form against the data and write its SQL in one fixed shape, with an explanation built in code. Raises
    DoesNotFit when the form cannot be made right.
    """
    try:
        compiled = _compile_spec(spec, frame)
    except DoesNotFit as exc:
        raise _refused(exc, spec) from exc
    from question.answer_explanation import explain_answer

    compiled.how_computed = explain_answer(
        None, None, spec, _dictionary(), compiled.assumptions, compiled.explanation, frame=frame)
    return compiled


def _compile_spec(spec: Spec, frame: pd.DataFrame) -> Compiled:
    # `fits` is advisory: a small model sets it unreliably, and everything below is checked against the data anyway.
    if not spec.measures or len(spec.measures) > MAX_MEASURES or len(spec.group_by) > MAX_GROUPS:
        raise DoesNotFit("no measures, too many measures, or too many groups")
    c = _Compiler(frame)
    spec = normalize_spec(spec, c)
    if spec.criteria:
        _criteria_structure(spec, c)
    if spec.consecutive is not None or spec.recovery is not None or any(m.kind in RECOVERY_KINDS for m in spec.measures):
        return _compile_consecutive(spec, c)
    day_kinds = {m.kind for m in spec.measures} & DAY_KINDS
    if day_kinds:
        if {m.kind for m in spec.measures} - DAY_KINDS:
            raise DoesNotFit("patient measures and day measures cannot be mixed in one form")
        return _compile_day(spec, c)

    groups = [c.column(name) for name in spec.group_by]
    for name in groups:
        if name not in c.constant:
            raise DoesNotFit(f"{name} changes within a patient and cannot be a group")
    if spec.changes or spec.compare_to_rest or spec.group_by_bands is not None or any(m.kind == "share_of_subset" for m in spec.measures):
        _extras_valid_structure(spec, c)

    where: list[str] = []  # row filters on columns that never change within a patient
    daily: list[str] = []  # conditions that must hold together on one day
    for condition in spec.cohort:
        column = c.column(condition.column)
        (where if column in c.constant else daily).append(c.test(condition))
    cohort_window = c.window(spec.cohort_first_days) if daily else None
    if daily and cohort_window:
        daily.append(cohort_window)

    inner: list[str] = [c.entity, *groups]
    outer: list[str] = []
    aliases: list[str] = []
    used = {c.entity, *groups}

    def add_inner(expression: str) -> None:
        if expression not in inner:
            inner.append(expression)

    has_count = False
    assumptions: list[str] = []
    share_index = None
    measure_columns: list[list[str]] = []
    wants_coverage = False
    if spec.criteria:
        _criteria_structure(spec, c)
    for index, measure in enumerate(spec.measures):
        if measure.kind == "criteria_coverage":
            if not spec.criteria:
                raise DoesNotFit("coverage needs the criteria it is about")
            # one column per criterion: the share of patients with at least one recorded value of that column in the window
            names = []
            for i, criterion in enumerate(spec.criteria):
                base = _snake(f"{c.column(criterion.column)}_coverage_pct")
                name, n = base, 2
                while name in used or name in c.lookup.values():
                    name, n = f"{base}_{n}", n + 1
                used.add(name)
                names.append(name)
                outer.append(f"MAX(cov{i}) AS {name}")  # the same overall figure on every row, computed once in `classified`
            aliases.append(names[0])
            measure_columns.append(names)
            wants_coverage = True
            assumptions.append("Coverage is the share of ALL the patients counted who have at least one recorded value of that "
                               "column in the window; a missing measurement is never counted as normal.")
            continue
        alias = _measure_alias(measure, index, used, c)
        aliases.append(alias)
        measure_columns.append([alias])
        window = c.window(measure.first_days)
        if measure.kind == "count_patients":
            outer.append(f"COUNT(*) AS {alias}")
            has_count = True
        elif measure.kind == "share_of_subset":
            parts = [c.test(cond) for cond in measure.conditions] + ([window] if window else [])
            add_inner(f"{_flag(parts)} AS f{index}" if parts else f"1 AS f{index}")  # no conditions: the cohort is the subset
            share_index = index
            outer.append(alias)  # the share is written by the two-step shape below
        elif measure.kind == "percent_patients":
            if not measure.conditions:
                raise DoesNotFit("percent_patients needs conditions")
            parts = [c.test(cond) for cond in measure.conditions] + ([window] if window else [])
            add_inner(f"{_flag(parts)} AS f{index}")
            outer.append(f"100.0 * AVG(f{index}) AS {alias}")
        elif measure.kind in {"mean_patient", "median_patient", "min_patient", "max_patient", "stddev_patient"}:
            column = c.column(measure.column)
            if column not in c.constant:
                raise DoesNotFit(f"{column} changes by day; it cannot be summarised as a patient column")
            add_inner(column)
            function = {"mean_patient": "AVG", "median_patient": "MEDIAN", "min_patient": "MIN", "max_patient": "MAX",
                        "stddev_patient": "STDDEV_SAMP"}[measure.kind]
            outer.append(f"{function}({column}) AS {alias}")
        elif measure.kind == "mean_change":
            column = c.column(measure.column)
            if column in c.constant or c.day is None:
                raise DoesNotFit(f"{column} does not change by day, so it has no change over the stay")
            # first and last RECORDED value per patient (days with no value are skipped), then their difference
            first = f"arg_min({column}, {c.day}) FILTER (WHERE {column} IS NOT NULL)"
            last = f"arg_max({column}, {c.day}) FILTER (WHERE {column} IS NOT NULL)"
            add_inner(f"{last} - {first} AS f{index}")
            outer.append(f"AVG(f{index}) AS {alias}")
            assumptions.append(f"Change in {column} is the last recorded value minus the first recorded value, per patient.")
        else:  # mean_of_patient_max / mean_of_patient_min
            column = c.column(measure.column)
            if column in c.constant:
                raise DoesNotFit(f"{column} does not change by day; use mean_patient")
            pick = "MAX" if measure.kind == "mean_of_patient_max" else "MIN"
            inside = f"CASE WHEN {window} THEN {column} END" if window else column
            add_inner(f"{pick}({inside}) AS f{index}")
            outer.append(f"AVG(f{index}) AS {alias}")

    # changes between two days, an optional comparison with everyone else, and bands: pivoted per patient first
    group_cols = list(groups)
    classified: list[str] = []
    for i, change in enumerate(spec.changes):
        column = c.column(change.column)
        add_inner(f"MAX(CASE WHEN {c.day} = {int(change.from_day)} THEN {column} END) AS chg{i}_a")
        add_inner(f"MAX(CASE WHEN {c.day} = {int(change.to_day)} THEN {column} END) AS chg{i}_b")
    if spec.changes:
        tests = []
        for i, change in enumerate(spec.changes):
            size = _literal_number(change.at_least)
            difference = f"chg{i}_a - chg{i}_b" if change.direction == "fall" else f"chg{i}_b - chg{i}_a"
            tests.append(f"chg{i}_a IS NOT NULL AND chg{i}_b IS NOT NULL AND {difference} >= {size}")
        classified.append(f"CASE WHEN {' AND '.join(tests)} THEN 1 ELSE 0 END AS meets")
        assumptions.append(
            "A patient meets a change when both days have a value and the change is at least the stated size; "
            "a patient missing either day does not meet it.")
        if spec.compare_to_rest:
            met, rest = _quote(spec.met_label or "Met both"), _quote(spec.rest_label or "Did not meet both")
            if met == rest:
                raise DoesNotFit("the two comparison groups need different labels")
            classified.append(f"CASE WHEN {' AND '.join(tests)} THEN {met} ELSE {rest} END AS comparison_group")
            group_cols.insert(0, "comparison_group")
            used.add("comparison_group")
    bands = spec.group_by_bands
    band_name = None
    if bands is not None:
        column = c.column(bands.column)
        add_inner(column)
        band_name = "age_group" if column == _roles(c.frame)["age"] else f"{column}_band"  # the age column, as the dictionary describes it
        if band_name in used or band_name in c.lookup.values():
            band_name = f"{band_name}_2"
        whens = [f"WHEN {column} < {_literal_number(edge)} THEN {_quote(label)}" for edge, label in zip(bands.edges, bands.labels)]
        classified.append(f"CASE WHEN {column} IS NULL THEN NULL {' '.join(whens)} ELSE {_quote(bands.labels[-1])} END AS {band_name}")
        group_cols.append(band_name)
        used.add(band_name)

    if spec.criteria:
        # one 0/1 flag per criterion (met on any day inside the window; no value means not met) and how many a patient met
        window = c.window(spec.criteria_first_days) if spec.criteria_first_days else None
        flags = []
        for i, criterion in enumerate(spec.criteria):
            column = c.column(criterion.column)
            tests = " AND ".join(x for x in (window, c.test(criterion)) if x)
            add_inner(f"MAX(CASE WHEN {tests} THEN 1 ELSE 0 END) AS crit{i}")
            add_inner(f"COUNT(CASE WHEN {window} THEN {column} END) AS seen{i}" if window else f"COUNT({column}) AS seen{i}")
            flags.append(f"crit{i}")
        label = _snake(spec.criteria_label) or "criteria_met"
        while label in used or label in c.lookup.values():
            label = f"{label}_2"
        classified.append(f"{' + '.join(flags)} AS {label}")
        if wants_coverage:
            classified.extend(f"100.0 * AVG(CASE WHEN seen{i} > 0 THEN 1 ELSE 0 END) OVER () AS cov{i}" for i in range(len(spec.criteria)))
        group_cols.insert(0, label)
        used.add(label)
        assumptions.append(
            f"Each patient is counted by how many of the {len(spec.criteria)} criteria they met "
            + (f"on any of the first {int(spec.criteria_first_days)} ICU days" if spec.criteria_first_days else "on any day")
            + "; a criterion with no recorded value is not met.")

    n_column = None
    if group_cols and not has_count and any(m.kind != "count_patients" for m in spec.measures):
        n_column = "patient_count" if "patient_count" not in used else "n_patients"
        if share_index is None:
            outer.append(f"COUNT(*) AS {n_column}")
    elif has_count:
        n_column = None

    if daily:
        add_inner(f"{_flag(daily)} AS qualifies")

    lines = [f"WITH per_patient AS (", f"  SELECT {', '.join(inner)}", "  FROM patients"]
    if where:
        lines.append(f"  WHERE {' AND '.join(where)}")
    lines += ["  GROUP BY ALL", ")"]
    source = "per_patient"
    if classified:
        lines[-1] = "),"
        lines += [f"classified AS (SELECT *, {', '.join(classified)} FROM per_patient)"]
        source = "classified"
    filters = (["qualifies = 1"] if daily else []) + (["meets = 1"] if spec.changes and not spec.compare_to_rest else [])

    if share_index is not None:
        # each group's share of all the patients meeting the conditions: counted per group first, then divided by the total
        alias = aliases[share_index]
        group_sql = ", ".join(group_cols)
        counted = filters + [f"f{share_index} = 1"]
        lines[-1] = lines[-1] + ","
        lines += [f"counts AS (SELECT {group_sql}, COUNT(*) AS {n_column} FROM {source} WHERE {' AND '.join(counted)} "
                  f"GROUP BY {group_sql}" + (f" HAVING COUNT(*) >= {int(spec.min_patients)}" if spec.min_patients and spec.min_patients > 1 else "") + ")",
                  f"SELECT {group_sql}, 100.0 * {n_column} / SUM({n_column}) OVER () AS {alias}, {n_column}", "FROM counts"]
        if spec.order:
            lines.append(f"ORDER BY {alias} {spec.order.upper()}")
        else:
            lines.append(f"ORDER BY {group_sql}")
        if spec.limit:
            if spec.limit < 1:
                raise DoesNotFit("limit must be positive")
            lines.append(f"LIMIT {int(spec.limit)}")
        return Compiled(
            sql="\n".join(lines), title=_clip_title(spec.title) or "Share of the group",
            explanation=f"Each group's share of the patients meeting the conditions, by {group_sql}; the shares add up to 100.",
            counted_by="percent", denominator="patients", key_columns=group_cols, n_column=n_column,
            columns=[*group_cols, alias, n_column],
            assumptions=["The percentages are shares of all the patients in the subset, so they add up to 100."],
        )

    lines += [f"SELECT {', '.join([*group_cols, *outer])}", f"FROM {source}"]
    if filters:
        lines.append(f"WHERE {' AND '.join(filters)}")
    if group_cols:
        lines.append(f"GROUP BY {', '.join(group_cols)}")
    if spec.min_patients and spec.min_patients > 1:
        lines.append(f"HAVING COUNT(*) >= {int(spec.min_patients)}")
    if spec.order and aliases:
        lines.append(f"ORDER BY {aliases[_order_index(spec)]} {spec.order.upper()}")
    elif group_cols:
        lines.append(f"ORDER BY {', '.join(group_cols)}")
    if spec.limit:
        if spec.limit < 1:
            raise DoesNotFit("limit must be positive")
        lines.append(f"LIMIT {int(spec.limit)}")
    sql = "\n".join(lines)

    kinds = {m.kind for m in spec.measures}
    if kinds == {"count_patients"}:
        counted_by, denominator = "patients", None
    elif len(spec.measures) == 1 and kinds == {"percent_patients"}:
        counted_by, denominator = "percent", "patients"
    else:
        counted_by, denominator = "value", None
    title = _clip_title(spec.title) or "Cohort summary"
    return Compiled(
        sql=sql, title=title,
        explanation="Computed once per patient, then summarised" + (f" by {', '.join(group_cols)}." if group_cols else "."),
        counted_by=counted_by, denominator=denominator, key_columns=group_cols, n_column=n_column,
        columns=[*group_cols, *[name for names in measure_columns for name in names], *([n_column] if n_column else [])],
        measure_columns=measure_columns,
        assumptions=assumptions + ([f"Groups with fewer than {spec.min_patients} patients are left out."] if spec.min_patients and spec.min_patients > 1 else []),
    )


# --- asking the model to fill the form ---------------------------------------------------------------------------


_RULE_CHANGES = (
        "- changes: a patient-level change between two days ('<measure> decreased by at least N between day A and day B' "
        "is a fall of N on that measure's column from day A to day B; '<measure> increased by at least N' is a rise). "
        "compare_to_rest: only when the question compares those patients with the ones who did not meet them. "
        "group_by_bands: only for ranges the question lists ('under 40, 40-64, 65 or older' gives edges [40, 65]). "
        "A limit on who is included ('stayed at least three days') is a cohort condition, never part of a change.\n"
)
_RULE_RUN = (
        "- consecutive: 'at least two consecutive ICU days during which X and Y' (the conditions hold together on each day, "
        "min_days = 2); recovery: 'recovered, defined as ... for two consecutive ICU days' (its own conditions and min_days); "
        "measures recovery_rate, mean_days_to_recovery, percent_among_recovered / percent_among_not_recovered (patient "
        "conditions such as death); order_by: the label of the measure the question ranks by when it is not the first.\n"
)
_RULE_CRITERIA = (
        "- criteria: 'group patients by the NUMBER of the listed findings each had' ('any of the following abnormalities ... "
        "during the first N days'): one criterion per listed item (its column, operator and number), "
        "criteria_first_days = the window, criteria_label = what is counted; measures as asked, criteria_coverage for "
        "'measurement coverage'. A list every patient must meet is not criteria.\n"
)
_RULE_SHARE = (
        "- share_of_subset: 'what percentage of the surviving <treated> patients went to each <category>': one group_by, "
        "the subset's conditions on the measure (survivors: {ALIVE}), a daily flag in cohort.\n"
)



def spec_prompt(frame: pd.DataFrame, question: str | None = None) -> str:
    """System prompt for the model: the form and the real column names, split into patient and daily columns.

    With `question`, the rules for the shapes the question's wording cannot use are left out (`cue_groups`); without it
    every rule is there."""
    entity = entity_column(frame)
    constant = constant_columns(frame, entity) if entity else set()
    day = day_column(frame)

    # Category labels come from the data dictionary (documentation), never from the rows themselves: the model sees
    # the question and the schema, not values from the data.
    labels: dict[str, str] = {}
    try:
        from sql_agent.tools.database import read_data_dictionary

        table = read_data_dictionary()
        for record in table.fillna("").to_dict(orient="records"):
            listed = str(record.get("units_or_values", ""))
            if ";" in listed and len(listed) <= 240:
                labels[str(record.get("variable", ""))] = listed
    except Exception:
        labels = {}

    def label(name: str) -> str:
        return f"{name} [{labels[name]}]" if name in labels and not pd.api.types.is_numeric_dtype(frame[name]) else name

    patient_cols = [label(str(c)) for c in frame.columns if c in constant and c != entity]
    daily_set = daily_columns(frame)
    daily_cols = [str(c) for c in frame.columns if c in daily_set and c != entity]
    unstated = [str(c) for c in frame.columns if c not in constant and c not in daily_set and c not in {entity, day}]
    groups = cue_groups(question)
    if day:
        grain = "Each ROW is one patient on one day, but every number you describe is about PATIENTS."
    else:
        grain = "Each ROW is one patient (or one ICU stay); every number you describe is about PATIENTS."
    try:  # the examples name the dataset's own outcome column, found in the dictionary
        dead_column, dead_value = _death_flag(frame)
        dead, alive = f"{dead_column} = {dead_value}", f"{dead_column} = {'0' if dead_value == '1' else '1'}"
    except DoesNotFit:
        dead = alive = "the outcome flag the dictionary describes"
    return _prompt_examples((
        f"Fill in the form for a question about a patient dataset. {grain} Do not write SQL.\n"
        f"Patient-level columns (one value per patient): {', '.join(patient_cols)}\n"
        f"Daily columns (change by day): {', '.join(daily_cols)}\n"
        f"Day number column: {day or 'none'}\n"
        + (f"Columns whose level the dictionary does not state (never use them): {', '.join(unstated)}\n" if unstated else "")
        + (        "Rules:\n"
        "- cohort: every inclusion condition. Patient-level conditions filter directly; conditions on daily columns "
        "(for example two treatment flags) must happen TOGETHER on one day. 'At any point' means one day is "
        "enough. 'Within the first N days' sets cohort_first_days = N.\n"
        "- measures, in the order asked: a rate or percent of patients with an outcome or finding is percent_patients "
        "with conditions (death: {DEAD}; '<measure> below N at any point': that daily column < N). A "
        "'mean/average/median ... of a patient-level column' is mean_patient / median_patient. 'Each patient's "
        "peak/lowest' of a daily column is mean_of_patient_max / mean_of_patient_min. 'Average CHANGE (or difference) "
        "between the first and last day' of a daily column is mean_change, never a peak or a plain mean. 'How many "
        "patients' is count_patients.\n"
        "- A measure that says 'at any point during the stay' must NOT get first_days, even when the cohort does.\n"
        "- min_patients: set it when the question says only include groups with at least N patients.\n"
        "- order: set it only when the question says rank / sort / order / top; it sorts by the FIRST measure.\n"
        "- group_by: only when the question says by / per / for each, at most two patient-level columns.\n"
        "- Use the exact numbers and labels from the question, and the operator it implies ('at least 8' is >= 8).\n"
        "- Binary columns take 1 or 0 (never yes/no). Do not put the day column in cohort: use cohort_first_days.\n")
        + (_RULE_CHANGES if "changes" in groups or "bands" in groups else "")
        + (_RULE_RUN if "run" in groups else "")
        + (_RULE_CRITERIA if "criteria" in groups else "")
        + (_RULE_SHARE if "share" in groups else "")
        + "- If the question needs a ratio of counts, a trend over days, patient-day counts, a mean over days, or anything "
        "else these fields cannot say, set fits = false and leave measures empty. Never choose a nearby column instead."
    ), dead, alive)


def _prompt_examples(text: str, dead: str, alive: str) -> str:
    """The prompt's examples are written with placeholders ({DEAD}, {ALIVE}) for the outcome flag; this puts the dataset's
    own in, as the dictionary describes it."""
    return text.replace("{DEAD}", dead).replace("{ALIVE}", alive)

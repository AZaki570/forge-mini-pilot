"""What each column MEANS in this dataset, answered from the data dictionary and nowhere else.

The dictionary exists to explain the columns, so it is the only source of meaning. A column's role (patient identifier,
day index, death flag, ventilation flag ...), level (Patient / Visit / Day), declared type and coding are read from the
dictionary's own fields: description, units_or_values, type and level, matched against language ("died", "expired",
"mortality" ... for the death flag). The CONTRACT, tested in backend/tests/test_dataset_roles.py and enforced statically by
backend/tests/test_dictionary_contract.py:

* A column's NAME is never evidence when a dictionary exists. A column called `day_count` that the dictionary describes
  as the ICU stay length is a stay length; a column called `vent` described as a ventral hernia flag is not ventilation.
  (Only a frame with NO dictionary at all is read by its column names, as a last resort for callers that have nothing
  else; `Roles.name_only` says so.)
* The DATA is never evidence of meaning: no "constant within a patient so it is a patient column", no "varies so it is
  the day". The data supplies the list of column names and, only when the dictionary declares no type, the storage type
  of the column (a fact about how it is stored; `column_type` says which source answered).
* When the dictionary does not say enough to identify a concept with confidence the answer is None, and
  `Roles.notes[role]` says WHY in plain words. A role is never guessed. Every guard that needs a role or a level must
  skip when it is None. A level the dictionary does not state is unknown (None), never inferred.

The ONE API other code uses to ask what a column means (all answer from the dictionary only; None = it does not say):

    column_info(name, frame=None, dictionary=None) -> {"level", "type", "description", "units_or_values", "role"}
    level_of(name, ...)            "Patient" | "Visit" | "Day" | None
    is_binary(name, ...)           True | False | None   (False only when the dictionary declares a non-binary type)
    is_patient_level(name, ...)    True | False | None
    is_visit_level(name, ...)      True | False | None
    is_daily(name, ...)            True | False | None
    roles_for(frame, dictionary=None) -> Roles      role -> column | None, with .notes .level_notes .day_unit .name_only
    find_role(role, frame, dictionary=None) -> str | None
    current_roles() -> Roles                        for the dataset bound by sql_agent.tools.database.use_dataset
    entity_column / stay_column / day_column / day_unit (frame, dictionary=None)
    identifier_columns(frame, dictionary=None) -> set[str]

With frame and dictionary both omitted, the functions read the active dataset (the one bound for the current request).
`dictionary` may be the canonical frame (variable, level, type, units_or_values, description), a dict of
forge.prep.ColumnInfo, or None. Rows are matched to data columns ignoring case, spaces and punctuation.

Roles: entity, stay, day, outcome_death, icu_los, hospital_los, ventilation, vasopressor, severity_score,
comorbidity_index, discharge_location, diagnosis_category, age, sex.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass

import pandas as pd

try:
    from core.dictionary_import import match_columns, stated_level, stated_type, unstated_notes
except ImportError:  # pragma: no cover - imported as backend.dataset_roles
    from backend.core.dictionary_import import match_columns, stated_level, stated_type, unstated_notes

ROLE_NAMES = (
    "entity", "stay", "day", "outcome_death", "icu_los", "hospital_los", "ventilation", "vasopressor", "severity_score",
    "comorbidity_index", "discharge_location", "diagnosis_category", "age", "sex",
)

# --- what each concept looks like in language ---------------------------------------------------------------------------
_PERSON = (r"(?:patient|pat|pt|subject|subj|person|participant|member|study|record|anonymi[sz]ed|anon|deidentified|"
           r"de_identified|mrn|pid|usubjid|subjid)")
_ID = r"(?:id|ref|key|uid|uuid|guid|hash|num|number|no|code)"
_STAY = r"(?:icu_?stay|icustay|icu_?visit|stay|visit|encounter|episode)"
_NOT_FLAG_NAME = r"(?:days?|duration|hours?|free|los|length|count|since|start|end|time|date|mode|peep|setting|ratio|rate|number|total)"
_NOT_DAY_NAME = r"(?:length|los|duration|total|ventilat|free|count|since_(?:onset|diagnosis)|hospital_length)"


@dataclass(frozen=True)
class RoleSpec:
    """How to recognise one role (patient id, stay id, day, death flag ...): the dictionary language that marks it, a
    last-resort name hint used only when there is no dictionary, and the note to give when nothing fits.
    """
    label: str                      # words for notes ("the in-hospital death flag")
    missing: str                    # the note when nothing in the dictionary describes the concept
    kind: str                       # "id", "flag", "numeric", "categorical", "category_or_flag", "day"
    desc_strong: tuple[str, ...] = ()    # language in the DESCRIPTION / values that says the column is this
    name_strong: tuple[str, ...] = ()    # last resort, ONLY when there is no dictionary at all
    avoid_name: str = ""                 # (name-only mode) names that are not this
    levels: tuple[str, ...] = ()         # stated levels that fit (a small bonus; never required)


SPECS: dict[str, RoleSpec] = {
    "entity": RoleSpec(
        label="the patient identifier", kind="id",
        missing="the dictionary does not say which column identifies a patient",
        desc_strong=(r"\b(?:unique |de-?identified |anonymi[sz]ed )?(?:patient|subject|person|participant)\s+(?:id\b|identifier|identification)",
                     r"\bidentifier (?:of|for) (?:the |each )?(?:patient|subject|person|participant)",
                     r"\bidentifies (?:each|the) (?:patient|subject|person|participant)"),
        name_strong=(rf"(?:^|_){_PERSON}_?{_ID}(?:_|$)", r"^(?:mrn|pid|usubjid|subjid)(?:_|$)",
                     r"^(?:patient|subject|person|participant|member|pat|pt)(?:id|ref|key|num|number|no|uid)$"),
        avoid_name=r"(?:^|_)(?:stay|visit|encounter|admission|admit|hadm|episode|icustay)(?:_|$)|^(?:icustay|hadm)",
        levels=("Patient",)),
    "stay": RoleSpec(
        label="the ICU stay identifier", kind="id",
        missing="no column is described as an ICU stay identifier",
        desc_strong=(r"\bicu (?:stay|visit|admission) (?:id\b|identifier)", r"\b(?:stay|visit|encounter) (?:id\b|identifier)",
                     r"\bidentifier (?:of|for) the (?:icu )?(?:stay|visit)"),
        name_strong=(rf"(?:^|_){_STAY}_?{_ID}(?:_|$)", rf"^{_STAY}(?:id|ref|key|num|number|no|uid)$"),
        avoid_name=r"hadm|hospital_?admission", levels=("Visit",)),
    "day": RoleSpec(
        label="the day (or hour) number within a stay", kind="day",
        missing="no column is described as the day (or hour) number within a stay",
        desc_strong=(r"\bday (?:number|no\.?|index)\b", r"\bday of (?:the )?(?:icu|stay|admission|hospital)",
                     r"\bdays? since (?:icu |hospital )?(?:admission|admit|arrival)", r"\bhours? since\b",
                     r"\bhour (?:number|index|of the (?:stay|icu))", r"\btime index\b"),
        name_strong=(r"(?:^|_)(?:icu_?|hospital_?|stay_?|admission_?|episode_?|study_?)?day(?:_?(?:no|num|number|index|idx|n))?$",
                     r"^(?:hd|dos|chartday|dayofstay|dayno|daynum|day_in_icu)$", r"^day_of_(?:stay|icu|admission|hospitalization|hospitalisation)$",
                     r"(?:days?|hours?|hrs?)_since_(?:admit|admission|icu|arrival|intake|start|entry|icu_admit|icu_admission)",
                     r"^(?:icu_)?hours?$|^hour_(?:idx|index|num|of_stay)$|^hr$|(?:^|_)time_?(?:idx|index|step)$|^t_?idx$|^timestep$"),
        avoid_name=_NOT_DAY_NAME, levels=("Day",)),
    "outcome_death": RoleSpec(
        label="the in-hospital death flag", kind="flag",
        missing="no description mentions in-hospital death as a 0/1 flag",
        desc_strong=(r"\b(?:died|dies|death|deceased|expired|mortality|fatal|did not survive|non-?survivor)\b",),
        name_strong=(r"(?:^|_)(?:died|dead|death|deaths|deceased|expire|expired|mortality|fatal|fatality|exitus|nonsurvivor|non_survivor)(?:_|$)",
                     r"expire|mortality|deceased"),
        avoid_name=r"(?:^|_)(?:date|time|dt|days?|cause|reason|location|disposition|icd|within|after|before|since|to|until)(?:_|$)",
        levels=("Visit", "Patient")),
    "ventilation": RoleSpec(
        label="the mechanical ventilation flag", kind="flag",
        missing="no description mentions ventilation as a 0/1 flag",
        desc_strong=(r"\b(?:mechanical |invasive )?ventilat\w*", r"\bintubat\w*", r"\brespirator\b"),
        name_strong=(r"ventilat", r"(?:^|_)(?:vent|mv|imv|intubat\w*|intubated|respirator|mechvent)(?:_|$)", r"mech_?vent"),
        avoid_name=rf"(?:^|_){_NOT_FLAG_NAME}(?:_|$)|free", levels=("Day", "Visit", "Patient")),
    "vasopressor": RoleSpec(
        label="the vasopressor flag", kind="flag",
        missing="no description mentions vasopressors as a 0/1 flag",
        desc_strong=(r"\bvasopressor", r"\bpressors?\b", r"\bvasoactive\b", r"\b(?:nor)?epinephrine\b|\bnoradrenaline\b|\bdopamine\b|\bvasopressin\b"),
        name_strong=(r"vasopress", r"(?:^|_)(?:pressor|pressors|vaso|vasoactive|norepinephrine|noradrenaline|epinephrine|dopamine|vasopressin|phenylephrine)(?:_|$)"),
        avoid_name=rf"(?:^|_){_NOT_FLAG_NAME}(?:_|$)", levels=("Day", "Visit", "Patient")),
    "severity_score": RoleSpec(
        label="the severity score (SOFA-like)", kind="numeric",
        missing="no column is described as a SOFA-like severity score",
        desc_strong=(r"\b(?:sofa|apache|saps|oasis|severity score|acuity score)\b",),
        name_strong=(r"sofa|apache|saps|oasis|(?:^|_)(?:severity|acuity|lods|mews|news)(?:_|$)",),
        avoid_name=r"(?:^|_)(?:day|daily|max|min|mean|ratio)(?:_|$)", levels=("Visit", "Patient")),
    "comorbidity_index": RoleSpec(
        label="the comorbidity index (for example Charlson)", kind="numeric",
        missing="no column is described as a comorbidity index (for example Charlson)",
        desc_strong=(r"\b(?:charlson|elixhauser|comorbidity)\b",),
        name_strong=(r"charlson|elixhauser|comorbid|(?:^|_)cci(?:_|$)",), levels=("Patient", "Visit")),
    "icu_los": RoleSpec(
        label="the ICU length of stay", kind="numeric",
        missing="no column is described as the ICU length of stay",
        desc_strong=(r"\bicu (?:length of stay|los)\b", r"\blength of (?:the )?icu stay\b", r"\bdays in the icu\b",
                     r"\b(?:number|count|total) of icu days\b"),
        name_strong=(r"icu_?(?:los|length_?of_?stay|stay_?(?:length|days|duration))", r"(?:^|_)los_?icu(?:_|$)", r"(?:^|_)icu_(?:los|days)(?:_|$)"),
        avoid_name=r"hosp", levels=("Visit", "Patient")),
    "hospital_los": RoleSpec(
        label="the hospital length of stay", kind="numeric",
        missing="no column is described as the hospital length of stay",
        desc_strong=(r"\bhospital (?:length of stay|los)\b", r"\btotal hospital stay\b", r"\bdays in (?:the )?hospital\b"),
        name_strong=(r"hosp(?:ital)?_?(?:los|length_?of_?stay|stay|days)", r"(?:^|_)los_?hosp(?:ital)?(?:_|$)"),
        levels=("Visit", "Patient")),
    "discharge_location": RoleSpec(
        label="the discharge location", kind="categorical",
        missing="no column is described as the discharge location",
        desc_strong=(r"\bdischarge (?:location|disposition|destination)\b", r"\bwhere the patient (?:went|was sent|was discharged)",
                     r"\bdisposition\b", r"\bdestination\b"),
        name_strong=(r"discharge_?(?:location|disposition|destination|to|status)", r"(?:^|_)(?:disposition|destination|discharged_to)(?:_|$)"),
        avoid_name=r"(?:^|_)(?:date|time|hour|day|days)(?:_|$)", levels=("Visit", "Patient")),
    "diagnosis_category": RoleSpec(
        label="the diagnosis category", kind="categorical",
        missing="no column is described as a diagnosis category",
        desc_strong=(r"\bdiagnos\w*", r"\b(?:main |primary )?reason for (?:icu )?admission\b"),
        name_strong=(r"diagnos|(?:^|_)(?:dx|diag)(?:_|$)",),
        avoid_name=r"icd|code|count|date|time|num", levels=("Visit", "Patient")),
    "age": RoleSpec(
        label="the patient's age", kind="numeric",
        missing="no column is described as the patient's age",
        desc_strong=(r"\bage (?:at|in|of the patient)\b|\bpatient'?s? age\b|\bage in years\b|^age\b",),
        name_strong=(r"(?:^|_)age(?:_|$)", r"^(?:anchor|admit|admission|patient)?age(?:years|yrs|yr)?$"),
        avoid_name=r"group|band|bracket|range|categ|cat$|gestational|death|(?:^|_)(?:min|max|mean)(?:_|$)", levels=("Patient", "Visit")),
    "sex": RoleSpec(
        label="sex or gender", kind="category_or_flag",
        missing="no column is described as sex or gender",
        desc_strong=(r"\bsex\b|\bgender\b", r"\b(?:male|female)\b", r"\bm\s*(?:/|or|;|,)\s*f\b", r"\bf\s*(?:/|or|;|,)\s*m\b"),
        name_strong=(r"(?:^|_)(?:sex|gender)(?:_|$)",), levels=("Patient",)),
}


# --- facts the dictionary gives about each column -----------------------------------------------------------------------
@dataclass(frozen=True)
class Meta:
    """What is known about one column: the dictionary's description, values, declared type and level, and the data's own
    storage type (used only when the dictionary states no type).
    """
    name: str
    description: str
    values: str
    declared_type: str | None      # canonical, as the dictionary states it
    storage_type: str | None       # from the data's dtype; used ONLY when the dictionary declares no type
    level: str | None              # as the dictionary states it; None = not stated
    in_dictionary: bool            # the dictionary has a row for this column

    @property
    def type(self) -> str | None:
        return self.declared_type or self.storage_type

    @property
    def text(self) -> str:
        return f"{self.description} {self.values}".strip()


def _storage_type(series: pd.Series | None) -> str | None:
    if series is None:
        return None
    dtype = series.dtype
    if pd.api.types.is_bool_dtype(dtype):
        return "binary"
    if pd.api.types.is_datetime64_any_dtype(dtype):
        return "date"
    if pd.api.types.is_integer_dtype(dtype):
        return "integer"
    if pd.api.types.is_numeric_dtype(dtype):
        return "numeric"
    return "string"


def _dictionary_rows(dictionary) -> list[dict]:
    """The dictionary as plain rows (variable, level, type, units_or_values, description), whatever shape it arrives in."""
    if dictionary is None:
        return []
    if isinstance(dictionary, dict):  # forge.prep.ColumnInfo
        return [{"variable": name, "level": getattr(info, "level", ""), "type": getattr(info, "dtype", ""),
                 "units_or_values": getattr(info, "units_or_values", ""), "description": getattr(info, "description", "")}
                for name, info in dictionary.items()]
    if isinstance(dictionary, pd.DataFrame):
        if "variable" not in dictionary.columns:
            return []
        keep = [c for c in ("variable", "level", "type", "units_or_values", "description") if c in dictionary.columns]
        return dictionary[keep].fillna("").astype(str).to_dict(orient="records")
    return []


_PLACEHOLDERS = {"nan", "none", "—", "-", "unspecified"}


def _clean(text: object) -> str:
    text = "" if text is None or (isinstance(text, float) and pd.isna(text)) else str(text).strip()
    if text.lower() in _PLACEHOLDERS or text.lower().startswith("no data dictionary entry"):
        return ""
    return text


def _build_meta(frame: pd.DataFrame | None, dictionary) -> dict[str, Meta]:
    rows = _dictionary_rows(dictionary)
    columns = [str(c) for c in frame.columns] if frame is not None else [str(r["variable"]) for r in rows]
    matched = match_columns([str(r["variable"]) for r in rows], columns)
    by_column: dict[str, dict] = {}
    for row in rows:
        target = matched.get(str(row["variable"]))
        if target and target not in by_column:
            by_column[target] = row
    meta: dict[str, Meta] = {}
    for column in columns:
        row = by_column.get(column)
        description = _clean(row.get("description")) if row else ""
        if description == column:  # the import fills an empty description with the variable name itself
            description = ""
        meta[column] = Meta(
            name=column, description=description, values=_clean(row.get("units_or_values")) if row else "",
            declared_type=stated_type(_clean(row.get("type")), description) if row else None,
            storage_type=_storage_type(frame[column]) if frame is not None and column in frame.columns else None,
            level=stated_level(_clean(row.get("level")), description) if row else None,
            in_dictionary=row is not None)
    return meta


# --- matching --------------------------------------------------------------------------------------------------------------
def _normalise_name(name: str) -> str:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(name))
    return re.sub(r"[^a-z0-9]+", "_", spaced.lower()).strip("_")


_FLAG_CODING = re.compile(
    r"\b0\s*(?:/|or|=|:)\s*1\b|\b1\s*(?:/|or)\s*0\b|\b0\s*=|\b1\s*=|\b1 if\b|\byes\s*(?:/|;|,|or)\s*no\b|\bno\s*(?:/|;|,|or)\s*yes\b|"
    r"\btrue\s*(?:/|;|,|or)\s*false\b|\bbinary\b|\bflag\b|\bindicator\b|\b0\s*\(no\)|\b1\s*\(yes\)", re.IGNORECASE)


def _says_flag(meta: Meta) -> bool:
    """Does the DICTIONARY say this is a two-valued flag: declared type binary, or a stated 0/1 / yes-no coding in the
    values or the description. (A numeric storage type alone does not say so.)"""
    return meta.declared_type == "binary" or bool(_FLAG_CODING.search(meta.values) or _FLAG_CODING.search(meta.description))


def _lead_segments(meta: Meta) -> list[str]:
    """The parts of the dictionary text that say what the column IS: the first clause of the description (up to ';', '.', '('
    or a dash), each labelled part of a composed description, and the values text. Later clauses mention OTHER columns
    ("always >= ICU length of stay") and count for less."""
    parts = [p.split(":", 1)[1] if re.match(r"^\s*[A-Za-z ]{2,24}:\s", p) else p for p in meta.description.split(" · ") if p.strip()]
    leads = [re.split(r"[;.(]| - | — ", p, maxsplit=1)[0].strip() for p in parts]
    if meta.values:
        leads.append(meta.values)
    return [l.lower() for l in leads if l]


def _score(spec: RoleSpec, meta: Meta, name_only: bool) -> float:
    if meta.text:
        lead = any(re.search(p, seg) for seg in _lead_segments(meta) for p in spec.desc_strong)
        anywhere = any(re.search(p, meta.text.lower()) for p in spec.desc_strong)
        score = 3.0 if lead else 1.5 if anywhere else 0.0
    elif name_only:
        name = _normalise_name(meta.name)
        if spec.avoid_name and re.search(spec.avoid_name, name):
            return 0.0
        score = 3.0 if any(re.search(p, name) for p in spec.name_strong) else 0.0
    else:
        return 0.0
    if score and meta.level and meta.level in spec.levels:
        score += 0.5
    return score


def _kind_fits(spec: RoleSpec, meta: Meta) -> tuple[bool, str]:
    kind, type_ = spec.kind, meta.type
    if kind == "flag":
        if _says_flag(meta):
            return True, ""
        return False, f"'{meta.name}' is described as {spec.label} but the dictionary does not say it is a 0/1 flag (give its type as binary, or the coding in units_or_values)"
    if kind == "numeric":
        return (type_ in {"numeric", "integer"}), f"'{meta.name}' is described as {spec.label} but not as a number"
    if kind == "categorical":
        return (type_ in {"categorical", "string"}), f"'{meta.name}' is described as {spec.label} but not as a category"
    if kind == "category_or_flag":
        return (type_ in {"categorical", "string", "binary"}), ""
    if kind == "day":
        return (type_ in {"numeric", "integer", None}), f"'{meta.name}' is described as {spec.label} but not as a number"
    if kind == "id":
        return (type_ not in {"date", "binary"}), ""
    return True, ""


_MIN_SCORE = 3.0


def _resolve(role: str, meta: dict[str, Meta], name_only: bool) -> tuple[str | None, str]:
    spec = SPECS[role]
    fits: list[tuple[float, str]] = []
    rejected: list[str] = []
    for name, m in meta.items():
        score = _score(spec, m, name_only)
        if score < _MIN_SCORE:
            continue
        ok, why = _kind_fits(spec, m)
        if ok:
            fits.append((score, name))
        elif why:
            rejected.append(why)
    if not fits:
        note = rejected[0] if rejected else spec.missing
        if not name_only:  # tell the person which undescribed column the name suggests, without using it
            hints = [n for n, m in meta.items() if not m.description and any(re.search(p, _normalise_name(n)) for p in spec.name_strong)]
            if hints and not rejected:
                note += f" (column '{hints[0]}' has no description in the dictionary, so its name was not used)"
        return None, note
    fits.sort(key=lambda item: (-item[0], item[1]))
    close = [name for score, name in fits if fits[0][0] - score < 0.5]
    if len(close) > 1:
        return None, f"several columns could be {spec.label} ({', '.join(close[:4])}); the dictionary does not say which"
    return fits[0][1], ""


# --- results ---------------------------------------------------------------------------------------------------------------
class Roles(dict):
    """role -> column name | None. Attribute access works too (`roles.entity`).

    `notes`: role -> why it is None. `level_notes`: what the dictionary does not say (levels, descriptions).
    `day_unit`: 'day' | 'hour' | None. `name_only`: True when there was no dictionary and names were all there was."""

    notes: dict[str, str]
    level_notes: list[str]
    day_unit: str | None
    name_only: bool

    def __getattr__(self, item):  # pragma: no cover - trivial
        try:
            return self[item]
        except KeyError as exc:
            raise AttributeError(item) from exc

    def note_lines(self, only: tuple[str, ...] | None = None) -> list[str]:
        """The notes as sentences, for the import confirmation (every role that is None, or just `only`)."""
        names = only or tuple(self.notes)
        return [f"{self.notes[n][0].upper()}{self.notes[n][1:]}." for n in names if n in self.notes]


_lock = threading.Lock()
_cache: dict[tuple[int, int], tuple[object, object, Roles, dict[str, Meta]]] = {}
_CACHE_SIZE = 8


def _has_dictionary(dictionary) -> bool:
    return bool(_dictionary_rows(dictionary))


def _day_unit(column: str | None, meta: Meta | None) -> str | None:
    if column is None or meta is None:
        return None
    text = f"{_normalise_name(column)} {meta.description} {meta.values}".lower()
    return "hour" if re.search(r"(?:^|[^a-z])(?:hours?|hrs?)(?:[^a-z]|$)", text) else "day"


def _compute(frame: pd.DataFrame | None, dictionary) -> tuple[Roles, dict[str, Meta]]:
    meta = _build_meta(frame, dictionary)
    name_only = not _has_dictionary(dictionary)
    roles = Roles()
    roles.notes = {}
    roles.name_only = name_only
    for role in ROLE_NAMES:
        column, note = _resolve(role, meta, name_only)
        roles[role] = column
        if column is None:
            roles.notes[role] = note
    roles.day_unit = _day_unit(roles["day"], meta.get(roles["day"]) if roles["day"] else None)
    if name_only:
        roles.level_notes = ["No data dictionary was supplied, so the column names are the only guide."]
    else:
        rows = _dictionary_rows(dictionary)
        roles.level_notes = unstated_notes(pd.DataFrame(rows), list(meta))
    return roles, meta


def _state(frame, dictionary) -> tuple[Roles, dict[str, Meta]]:
    key = (id(frame), id(dictionary))
    with _lock:
        hit = _cache.get(key)
        if hit and hit[0] is frame and hit[1] is dictionary:
            return hit[2], hit[3]
    roles, meta = _compute(frame, dictionary)
    with _lock:
        if len(_cache) >= _CACHE_SIZE:
            _cache.pop(next(iter(_cache)))
        _cache[key] = (frame, dictionary, roles, meta)
    return roles, meta


def _active():
    try:
        from sql_agent.tools.database import read_data, read_data_dictionary
    except ImportError:  # pragma: no cover
        from backend.sql_agent.tools.database import read_data, read_data_dictionary
    return read_data(), read_data_dictionary()


def _resolve_inputs(frame, dictionary):
    if frame is None and dictionary is None:
        return _active()
    return frame, dictionary


def roles_for(frame: pd.DataFrame | None, dictionary=None) -> Roles:
    return _state(frame, dictionary)[0]


def current_roles() -> Roles:
    """Roles of the dataset currently bound by sql_agent.tools.database.use_dataset (or the default dataset)."""
    frame, dictionary = _active()
    return roles_for(frame, dictionary)


def find_role(role: str, frame: pd.DataFrame | None, dictionary=None) -> str | None:
    """The column that plays this role in the dataset, or None when the dictionary does not say. Raises KeyError for an
    unknown role name.
    """
    if role not in SPECS:
        raise KeyError(f"unknown role {role!r}; known roles: {', '.join(ROLE_NAMES)}")
    return roles_for(frame, dictionary)[role]


def entity_column(frame: pd.DataFrame, dictionary=None) -> str | None:
    return roles_for(frame, dictionary)["entity"]


def stay_column(frame: pd.DataFrame, dictionary=None) -> str | None:
    return roles_for(frame, dictionary)["stay"]


def day_column(frame: pd.DataFrame, dictionary=None) -> str | None:
    return roles_for(frame, dictionary)["day"]


def day_unit(frame: pd.DataFrame, dictionary=None) -> str | None:
    return roles_for(frame, dictionary).day_unit


def identifier_columns(frame: pd.DataFrame | None, dictionary=None) -> set[str]:
    """Columns the dictionary describes as identifying a patient, stay or admission (plus the resolved entity and stay)."""
    roles, meta = _state(frame, dictionary)
    found = {c for c in (roles["entity"], roles["stay"]) if c}
    describes_id = re.compile(r"\b(?:identifier|identification)\b|\bid\b", re.IGNORECASE)
    who = re.compile(r"\b(?:patient|subject|person|participant|stay|visit|encounter|admission|hospitali[sz]ation)\b", re.IGNORECASE)
    for name, m in meta.items():
        lead = " ".join(_lead_segments(m))
        if m.text and describes_id.search(lead) and who.search(lead):
            found.add(name)
    return found


# --- the ONE API for "what does this column mean" -------------------------------------------------------------------------
def _meta_of(name: str, frame, dictionary) -> Meta | None:
    frame, dictionary = _resolve_inputs(frame, dictionary)
    return _state(frame, dictionary)[1].get(str(name))


def column_info(name: str, frame: pd.DataFrame | None = None, dictionary=None) -> dict:
    """What the dictionary says about a column: {level, type, description, units_or_values, role}. Fields the dictionary
    does not state are None ('type' falls back to the data's storage type only when no type is declared, and then
    'type_source' says 'storage')."""
    frame, dictionary = _resolve_inputs(frame, dictionary)
    roles, metas = _state(frame, dictionary)
    meta = metas.get(str(name))
    if meta is None:
        return {"level": None, "type": None, "type_source": None, "description": None, "units_or_values": None, "role": None}
    role = next((r for r in ROLE_NAMES if roles[r] == meta.name), None)
    return {"level": meta.level, "type": meta.type,
            "type_source": "dictionary" if meta.declared_type else ("storage" if meta.storage_type else None),
            "description": meta.description or None, "units_or_values": meta.values or None, "role": role}


def level_of(name: str, frame: pd.DataFrame | None = None, dictionary=None) -> str | None:
    """'Patient', 'Visit' or 'Day' as the dictionary states it; None when it does not say."""
    meta = _meta_of(name, frame, dictionary)
    return meta.level if meta else None


def is_binary(name: str, frame: pd.DataFrame | None = None, dictionary=None) -> bool | None:
    """True when the dictionary says the column is a two-valued flag (type binary or a stated 0/1 coding); False when it
    declares another type and no such coding; None when it does not say."""
    meta = _meta_of(name, frame, dictionary)
    if meta is None:
        return None
    if _says_flag(meta):
        return True
    return False if meta.declared_type in {"numeric", "integer", "date", "categorical", "string"} else None


def is_patient_level(name: str, frame: pd.DataFrame | None = None, dictionary=None) -> bool | None:
    level = level_of(name, frame, dictionary)
    return None if level is None else level == "Patient"


def is_visit_level(name: str, frame: pd.DataFrame | None = None, dictionary=None) -> bool | None:
    level = level_of(name, frame, dictionary)
    return None if level is None else level == "Visit"


def is_daily(name: str, frame: pd.DataFrame | None = None, dictionary=None) -> bool | None:
    level = level_of(name, frame, dictionary)
    return None if level is None else level == "Day"


def levels_for(frame: pd.DataFrame | None, dictionary=None) -> dict[str, str | None]:
    """column -> the level the dictionary states (None when it does not)."""
    return {name: m.level for name, m in _state(frame, dictionary)[1].items()}


def column_type(column: str, frame: pd.DataFrame | None, dictionary=None) -> tuple[str | None, str]:
    """(type, source): the dictionary's declared type ('dictionary'), else the storage type of the data ('storage')."""
    info = column_info(column, frame, dictionary)
    return info["type"], info["type_source"] or "none"

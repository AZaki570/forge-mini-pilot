"""What the data dictionary SAYS, in the vocabulary the rest of the code uses.

The web app already lets the person choose the variable-name column and the dictionary columns to include, and always
sends the backend `variable, level, type, units_or_values, description`. This module does not guess headers and is not a
second import path. It only closes three real gaps between what a dictionary states and what the guards compare:

* level words: a dictionary may say `static`, `stay` or `daily`; the code compares `Patient`, `Visit`, `Day`;
* type words: `int`, `binary flag`, `bool`, `category` ... map to the canonical `integer`, `binary`, `categorical` ...;
* names: dictionary rows are matched to data columns ignoring case, spaces and punctuation (`MAP_min` -> `map_min`).

Nothing is inferred from the data. A level the dictionary does not state stays unknown (`None` / "Unspecified"), and
`unstated_notes` lists, in plain words, what the dictionary does not say, so the import can show it to the person.
"""
from __future__ import annotations

import re

import pandas as pd

_LEVEL_WORDS = {
    "Patient": {"patient", "static", "baseline", "subject", "person", "demographic", "demographics", "individual",
                "timeinvariant", "fixed", "constant", "participant"},
    "Visit": {"visit", "stay", "admission", "encounter", "episode", "icustay", "hospitalization", "hospitalisation",
              "case", "hospitalstay", "icuvisit"},
    "Day": {"day", "daily", "perday", "timevarying", "longitudinal", "hourly", "perhour", "measurement", "observation",
            "repeated", "dynamic", "timeseries", "perrow", "row"},
}
_LEVEL_LOOKUP = {word: level for level, words in _LEVEL_WORDS.items() for word in words}

_TYPE_WORDS = {
    "binary": {"binary", "bool", "boolean", "flag", "binaryflag", "indicator", "dichotomous", "yesno", "dummy", "01"},
    "integer": {"integer", "int", "int8", "int16", "int32", "int64", "long", "bigint", "smallint", "count", "wholenumber"},
    "numeric": {"numeric", "continuous", "float", "float32", "float64", "double", "real", "decimal", "number", "numerical",
               "quantitative"},
    "categorical": {"categorical", "category", "factor", "enum", "nominal", "ordinal", "coded"},
    "string": {"string", "str", "text", "char", "varchar", "freetext", "object"},
    "date": {"date", "datetime", "timestamp", "time", "datestamp"},
}
_TYPE_LOOKUP = {word: kind for kind, words in _TYPE_WORDS.items() for word in words}

_SEGMENT_SEPARATOR = " · "
_LEVEL_HEADERS = {"level", "scope", "granularity", "grain", "tier"}
_TYPE_HEADERS = {"type", "datatype", "dtype", "kind", "variabletype"}


def fuzzy_key(text: object) -> str:
    """A spelling-insensitive key: lower case, letters and digits only (`MAP_min`, `map min` and `map-min` agree)."""
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


def canonical_level(word: object) -> str | None:
    """`Patient`, `Visit` or `Day` when the dictionary's own word means that; None when it says nothing usable."""
    key = fuzzy_key(word)
    key = re.sub(r"(level|scope|specific|only)$", "", key)
    return _LEVEL_LOOKUP.get(key)


def canonical_type(word: object) -> str | None:
    """The canonical type (`numeric`, `integer`, `categorical`, `binary`, `date`, `string`) a dictionary's type word means."""
    return _TYPE_LOOKUP.get(fuzzy_key(word))


def stated_fields(description: object) -> dict[str, str]:
    """The labelled parts of a description the web app composed from several dictionary columns ("Level: static · Type:
    binary flag · Description: ..."). Keys are fuzzy header keys. Empty when the text is not in that form."""
    text = str(description or "")
    if _SEGMENT_SEPARATOR not in text and not re.match(r"^\s*[A-Za-z ]{2,24}:\s", text):
        return {}
    parts: dict[str, str] = {}
    for segment in text.split(_SEGMENT_SEPARATOR):
        head, sep, value = segment.partition(":")
        if sep and 0 < len(head.strip()) <= 24 and value.strip():
            parts.setdefault(fuzzy_key(head), value.strip())
    return parts


def stated_level(level: object, description: object = "") -> str | None:
    """The level the dictionary states: the `level` field, else a labelled `Level: ...` part of the description."""
    found = canonical_level(level)
    if found:
        return found
    parts = stated_fields(description)
    for header in _LEVEL_HEADERS:
        if header in parts and canonical_level(parts[header]):
            return canonical_level(parts[header])
    return None


def stated_type(type_word: object, description: object = "") -> str | None:
    """The type the dictionary states (canonical), from the `type` field or a labelled `Type: ...` part of the description."""
    found = canonical_type(type_word)
    if found:
        return found
    parts = stated_fields(description)
    for header in _TYPE_HEADERS:
        if header in parts and canonical_type(parts[header]):
            return canonical_type(parts[header])
    return None


def match_columns(names: list[str], columns: list[str]) -> dict[str, str | None]:
    """Each dictionary name -> the data column it describes: exact, else case-insensitive, else spelling-insensitive; None
    when there is no match or the match is ambiguous (never guessed)."""
    columns = [str(c) for c in columns]
    exact = set(columns)
    folded: dict[str, list[str]] = {}
    keyed: dict[str, list[str]] = {}
    for column in columns:
        folded.setdefault(column.casefold(), []).append(column)
        keyed.setdefault(fuzzy_key(column), []).append(column)
    out: dict[str, str | None] = {}
    for name in names:
        name = str(name)
        if name in exact:
            out[name] = name
            continue
        for table, key in ((folded, name.casefold()), (keyed, fuzzy_key(name))):
            hits = table.get(key, [])
            if len(hits) == 1:
                out[name] = hits[0]
                break
        else:
            out[name] = None
    return out


def unstated_notes(dictionary: pd.DataFrame | None, columns: list[str]) -> list[str]:
    """Plain-words notes about what the dictionary does not say (for the import confirmation). Short and countable:
    one line per kind of gap, with a few example names."""
    notes: list[str] = []
    if dictionary is None or "variable" not in getattr(dictionary, "columns", []):
        return ["No data dictionary was supplied, so column meanings cannot be read from it."]

    def sample(names: list[str]) -> str:
        shown = ", ".join(names[:4])
        return shown + ("…" if len(names) > 4 else "")

    rows = {fuzzy_key(r["variable"]): r for r in dictionary.to_dict(orient="records")}
    missing = [c for c in columns if fuzzy_key(c) not in rows]
    if missing:
        notes.append(f"{len(missing)} column(s) have no dictionary row ({sample(missing)}).")
    no_level, no_desc = [], []
    for column in columns:
        row = rows.get(fuzzy_key(column))
        if row is None:
            continue
        if stated_level(row.get("level"), row.get("description")) is None:
            no_level.append(column)
        text = str(row.get("description") or "").strip()
        if not text or text.startswith("No data dictionary entry") or text == str(column):
            no_desc.append(column)
    if no_level:
        notes.append(
            f"{len(no_level)} column(s) have no level (Patient, Visit or Day) in the dictionary ({sample(no_level)}): "
            "checks that need to know whether a value repeats are skipped for them. State the level in the dictionary."
        )
    if no_desc:
        notes.append(f"{len(no_desc)} column(s) have no description ({sample(no_desc)}), so their meaning is unknown to the agents.")
    return notes

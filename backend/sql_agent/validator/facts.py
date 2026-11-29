"""What the validator repairs may assume about the data's columns: answered from the DATA DICTIONARY and nowhere else.

The dictionary exists to say what each column means (its level, type, description), so the repairs ask it, through
`dataset_roles`, and never guess from a column's name or from statistics of the rows. A fact the dictionary does not
state is None / False here, and the repair that needs it does not run (`level_note` says so in the error message the
model receives, so the fix is to state the level in the dictionary).

Public: identifiers, is_identifier, entity, constant_per_entity, level, levels, binary_day_flag, day_level,
        level_note.
"""
from __future__ import annotations

try:
    from core import dataset_roles as roles
except ImportError:  # pragma: no cover - run without backend/ on the path
    from backend.core import dataset_roles as roles

from ..tools.database import read_data, read_data_dictionary

_ENTITY_LEVELS = {"patient", "visit"}


def _active():
    return read_data(), read_data_dictionary()


def identifiers() -> frozenset[str]:
    """Columns the dictionary describes as identifying a patient, a stay or an admission."""
    frame, dictionary = _active()
    return frozenset(roles.identifier_columns(frame, dictionary))


def is_identifier(name: object) -> bool:
    return str(name) in identifiers()


def entity() -> str | None:
    """The column the dictionary says identifies a patient (None when it does not say)."""
    frame, dictionary = _active()
    return roles.entity_column(frame, dictionary)


def day_index() -> str | None:
    frame, dictionary = _active()
    return roles.day_column(frame, dictionary)


def level(column: str) -> str | None:
    """'patient', 'visit' or 'day' as the dictionary states it; None when it does not say."""
    found = roles.level_of(str(column), *_active())
    return found.lower() if found else None


def levels() -> dict[str, str]:
    """column -> its dictionary level (lower case), only for the columns whose level the dictionary states."""
    return {name: lvl.lower() for name, lvl in roles.levels_for(*_active()).items() if lvl}


def constant_per_entity(column: str) -> bool:
    """True when the dictionary says the column does not change within a patient (an identifier, or a Patient / Visit
    level column). A column with no stated level is NOT assumed constant."""
    return is_identifier(column) or level(column) in _ENTITY_LEVELS


def day_level(column: str) -> bool:
    """True for a column the dictionary says changes from day to day (a daily measurement, treatment or flag). The day
    index itself and the identifiers are not 'day-level columns' in this sense."""
    return level(column) == "day" and not is_identifier(column) and column != day_index()


def binary_day_flag(column: str) -> bool:
    """A daily 0/1 flag, as the dictionary declares it (binary type or a stated 0/1 coding, level Day)."""
    return roles.is_binary(str(column), *_active()) is True and day_level(column)


def level_note(columns) -> str:
    """One sentence for an error message: which of these columns the dictionary gives no level for ('' when all do)."""
    frame, dictionary = _active()
    present = {str(c) for c in frame.columns}
    unknown = sorted({str(c) for c in columns if str(c) in present and roles.level_of(str(c), frame, dictionary) is None})
    if not unknown:
        return ""
    names = ", ".join(f"`{c}`" for c in unknown)
    return (f"The data dictionary does not state the level (Patient, Visit or Day) of {names}, so it cannot be repaired "
            "automatically; the dictionary should say it.")

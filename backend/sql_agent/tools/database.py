"""The mounted dataset for the current request (a context variable), plus readers for the data, its dictionary and the
patient summary table.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Iterator

import pandas as pd

DATA_DIR = Path(__file__).resolve().parents[3] / "data"
DB_PATH = DATA_DIR / "icu_synthetic_patient_days.csv"
DATA_DESCRIPTION_PATH = DATA_DIR / "data_dictionary.csv"
TABLE_NAME = "patients"
SUMMARY_TABLE = "patient_summary"  # one row per patient, built by code (backend/core/patient_summary.py)


@dataclass(frozen=True)
class DatasetContext:
    frame: pd.DataFrame
    dictionary: pd.DataFrame


_current_dataset: ContextVar[DatasetContext | None] = ContextVar(
    "sql_agent_dataset", default=None
)


@contextmanager
def use_dataset(frame: pd.DataFrame, dictionary: pd.DataFrame) -> Iterator[None]:
    """Bind one mounted dataset to the current request and its workflow nodes."""
    token = _current_dataset.set(DatasetContext(frame=frame, dictionary=dictionary))
    try:
        yield
    finally:
        _current_dataset.reset(token)


@lru_cache(maxsize=4)
def _read_csv(path: str) -> pd.DataFrame:
    return pd.read_csv(path)


def read_data() -> pd.DataFrame:
    mounted = _current_dataset.get()
    return mounted.frame if mounted else _read_csv(str(DB_PATH))


def read_patient_summary():
    """The code-built one-row-per-patient relation of the mounted dataset (None when switched off or not possible)."""
    try:
        from core.patient_summary import enabled, summary_for
    except ImportError:  # pragma: no cover - run without backend/ on the path
        from backend.core.patient_summary import enabled, summary_for
    if not enabled():
        return None
    return summary_for(read_data(), read_data_dictionary())


def read_patient_summary_plan():
    """What the summary contains, without building it (cheap; used for the prompt)."""
    try:
        from core.patient_summary import enabled, plan_for
    except ImportError:  # pragma: no cover
        from backend.core.patient_summary import enabled, plan_for
    if not enabled():
        return None
    return plan_for(read_data(), read_data_dictionary())


def read_data_dictionary() -> pd.DataFrame:
    mounted = _current_dataset.get()
    return mounted.dictionary if mounted else _read_csv(str(DATA_DESCRIPTION_PATH))

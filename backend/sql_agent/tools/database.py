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


def read_data_dictionary() -> pd.DataFrame:
    mounted = _current_dataset.get()
    return mounted.dictionary if mounted else _read_csv(str(DATA_DESCRIPTION_PATH))

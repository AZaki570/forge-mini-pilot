"""Load a fixture the way the app mounts an upload, and bind it for the code that reads the active dataset."""
from __future__ import annotations

import sys
from contextlib import contextmanager
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def ensure_paths() -> None:
    """Make backend/ and the repo root importable (a no-op under the normal test run, which already has them)."""
    for extra in (ROOT / "backend", ROOT):
        if str(extra) not in sys.path:
            sys.path.insert(0, str(extra))


DATA = HERE / "data"


def fixture_paths(name: str, variant: str | None = None) -> tuple[Path, Path]:
    """(data CSV, dictionary CSV) for a fixture name; `variant` picks an alternative dictionary file. 'synthetic' is the app's own data in the repository's data/ folder."""
    if name == "synthetic":
        return ROOT / "data" / "icu_synthetic_patient_days.csv", ROOT / "data" / "data_dictionary.csv"
    suffix = f"_dictionary_{variant}" if variant else "_dictionary"
    return DATA / f"{name}.csv", DATA / f"{name}{suffix}.csv"


def mount(name: str, variant: str | None = None):
    """Mount a fixture exactly as the app mounts an upload (the same `_parse_dataset`) and return (frame, normalised dictionary). Raises whatever the upload would raise."""
    ensure_paths()
    """What the app builds from an upload: (frame, normalised dictionary). Raises what the upload would raise."""
    from api.main import MountRequest, _parse_dataset

    cohort, dictionary = fixture_paths(name, variant)
    request = MountRequest(dataset_id="probe", cohort_csv=cohort.read_text(), dictionary_csv=dictionary.read_text())
    mounted = _parse_dataset(request)
    return mounted.frame, mounted.dictionary


@contextmanager
def active(frame: pd.DataFrame, dictionary: pd.DataFrame):
    """Context manager: make this (frame, dictionary) the active dataset for code that reads it (sql_agent.tools.database.use_dataset)."""
    ensure_paths()
    from sql_agent.tools.database import use_dataset

    with use_dataset(frame, dictionary):
        yield

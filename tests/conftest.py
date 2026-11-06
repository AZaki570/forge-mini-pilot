from pathlib import Path

import pandas as pd
import pytest

from forge.prep import parse_dictionary

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"


@pytest.fixture
def df() -> pd.DataFrame:
    return pd.read_csv(DATA_DIR / "icu_synthetic_patient_days.csv")


@pytest.fixture
def dictionary() -> pd.DataFrame:
    return pd.read_csv(DATA_DIR / "data_dictionary.csv")


@pytest.fixture
def columns(dictionary):
    return parse_dictionary(dictionary)

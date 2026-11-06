import os
from functools import lru_cache
from pathlib import Path

import pandas as pd

DATA_DIR = Path(__file__).resolve().parents[3] / "data"
DB_PATH = os.getenv("DATA_PATH", str(DATA_DIR / "icu_synthetic_patient_days.csv"))
DATA_DESCRIPTION_PATH = os.getenv("DICTIONARY_PATH", str(DATA_DIR / "data_dictionary.csv"))
TABLE_NAME = "patients"


@lru_cache(maxsize=1)
def read_data() -> pd.DataFrame:
    return pd.read_csv(DB_PATH)


@lru_cache(maxsize=1)
def read_data_dictionary() -> pd.DataFrame:
    return pd.read_csv(DATA_DESCRIPTION_PATH)

from functools import lru_cache
import pandas as pd

DB_PATH = "/Users/vincent/Forge Project/icu_synthetic_patient_days.csv"
DATA_DESCRIPTION_PATH = "/Users/vincent/Forge Project/data_dictionary.csv"
TABLE_NAME = "patients"


@lru_cache(maxsize=1)
def read_data() -> pd.DataFrame:
    return pd.read_csv(DB_PATH)


@lru_cache(maxsize=1)
def read_data_dictionary() -> pd.DataFrame:
    return pd.read_csv(DATA_DESCRIPTION_PATH)
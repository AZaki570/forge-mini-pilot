from pathlib import Path

import pandas as pd
import pytest

from forge.contracts import RunResult
from forge.sandbox import Sandbox, UnsafeCode, columns_in_code, validate_code

BENCHMARK = pd.read_csv(Path(__file__).resolve().parent.parent / "benchmark.csv")


@pytest.mark.parametrize("code", [
    "import os",
    "open('x')",
    "df.to_csv('x')",
    "df.__class__",
    "pd.read_csv('x')",
    "eval('1')",
    "pd.read_fwf('x')",
    "pd.read_html('x')",
    "df.to_html('x')",
    "df.to_string('x')",
    "np.save('x', 1)",
    "np.loadtxt('x')",
])
def test_validate_rejects_unsafe_code(code):
    with pytest.raises(UnsafeCode):
        validate_code(code)


@pytest.mark.parametrize("code", BENCHMARK["gold_code"].tolist(), ids=BENCHMARK["id"].tolist())
def test_validate_accepts_benchmark_gold_code(code):
    validate_code(code)


@pytest.mark.parametrize("code", [
    "answer = df.age_years.to_numpy().mean()",
    "answer = len(df.patient_id.unique().tolist())",
    "answer = pd.to_datetime(df.calendar_date).dt.year.max()",
    "answer = pd.to_numeric(df.bmi).mean()",
    "answer = df.to_dict()['age_years'][0]",
])
def test_validate_accepts_safe_conversions(code):
    validate_code(code)


def test_columns_in_code_finds_strings_and_attributes(df):
    code = "answer = df.loc[df.icu_day == 1, 'highest_lactate_mmol_l'].mean()"
    assert columns_in_code(code, df.columns) == {"icu_day", "highest_lactate_mmol_l"}


def test_run_counts_patients(df):
    assert Sandbox(df).run("answer = df.patient_id.nunique()") == RunResult(ok=True, answer=100)


def test_run_returns_python_int_for_numpy(df):
    result = Sandbox(df).run("answer = df.patient_id.nunique()")
    assert type(result.answer) is int


def test_nan_answer_is_failure(df):
    result = Sandbox(df).run("answer = float('nan')")
    assert result.ok is False
    assert "NaN" in result.error


def test_all_blank_column_mean_is_failure(df):
    result = Sandbox(df).run("answer = df.lowest_pao2_fio2_ratio.where(False).mean()")
    assert result.ok is False


def test_non_scalar_answer_is_failure(df):
    result = Sandbox(df).run("answer = {1, 2}")
    assert result.ok is False
    assert "must be a number or short string" in result.error


def test_exception_is_reported(df):
    result = Sandbox(df).run("answer = df.no_such_column.mean()")
    assert result.ok is False
    assert result.error.startswith("AttributeError: ")


def test_timeout(df):
    result = Sandbox(df).run("while True: pass", timeout=2)
    assert result.ok is False
    assert "timed out" in result.error


def test_column_summary(df):
    result = Sandbox(df).run("answer = df.age_years.mean()")
    assert result.column_summary["age_years"] == [22.0, 95.0]


def test_run_does_not_change_caller_frame(df):
    original = df.loc[0, "age_years"]
    Sandbox(df).run("df.loc[0, 'age_years'] = 1\nanswer = 1")
    assert df.loc[0, "age_years"] == original


def test_unsafe_code_returns_failed_run(df):
    result = Sandbox(df).run("import os")
    assert result.ok is False


def test_dataframe_answer_becomes_table(df):
    result = Sandbox(df).run("answer = df.groupby('sex', as_index=False).agg(n=('patient_id', 'nunique'))")
    assert result.ok, result.error
    assert result.answer.columns == ["sex", "n"]
    assert len(result.answer.rows) == 2
    assert all(type(row["n"]) is int for row in result.answer.rows)
    assert sum(row["n"] for row in result.answer.rows) == 100


def test_groupby_series_key_becomes_column(df):
    result = Sandbox(df).run("answer = df.groupby('sex').patient_id.nunique()")
    assert result.ok, result.error
    assert result.answer.columns == ["sex", "patient_id"]
    assert {row["sex"] for row in result.answer.rows} == {"Female", "Male"}


def test_blank_cells_become_none(df):
    code = "answer = pd.DataFrame({'group': ['a', 'b'], 'value': [1.5, float('nan')]})"
    result = Sandbox(df).run(code)
    assert result.ok, result.error
    assert result.answer.rows == [{"group": "a", "value": 1.5}, {"group": "b", "value": None}]


def test_date_keys_become_text(df):
    result = Sandbox(df).run("answer = df.assign(d=pd.to_datetime(df.calendar_date)).groupby('d').size().head(2)")
    assert result.ok, result.error
    assert all(isinstance(row["d"], str) for row in result.answer.rows)


def test_table_over_100_rows_is_failure(df):
    result = Sandbox(df).run("answer = df.head(101)[['patient_id']]")
    assert result.ok is False
    assert result.error == "answer table has more than 100 rows, too large to check"


def test_empty_table_is_failure(df):
    result = Sandbox(df).run("answer = df[df.age_years > 200][['patient_id']]")
    assert result.ok is False
    assert result.error == "answer table has no rows"


def test_a_dict_answer_is_rejected_with_a_hint_the_model_can_act_on():
    import pandas as pd
    from forge.sandbox import Sandbox

    result = Sandbox(pd.DataFrame({"sex": ["F", "M"], "age": [60.0, 70.0]})).run(
        "answer = df.groupby('sex')['age'].mean().reset_index().set_index('sex').T.to_dict()"
    )
    assert not result.ok
    assert result.error.startswith("answer must be")  # a safe prefix, so it is fed back to the model on retry
    assert "DataFrame" in result.error

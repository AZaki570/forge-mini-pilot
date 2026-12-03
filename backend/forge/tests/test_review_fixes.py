"""Regression tests for the final whole-branch review findings."""
import numpy as np
import pytest

from forge.brief import dataset_facts
from forge.contracts import AgentReply
from forge.pipeline import ask
from forge.referee import referee
from forge.sandbox import Sandbox, UnsafeCode, validate_code
from forge.tests.test_pipeline import DOUBLE_COUNT, GOLD_Q01, Q01
from forge.tests.test_referee import make_attempt


def recording(reply, seen):
    def agent(question, brief, feedback):
        seen.append(feedback)
        return reply
    return agent


# Finding 1: patient values must never reach an agent through retry feedback.
@pytest.mark.parametrize("code", [
    "answer = float(df.sex.iloc[0])",
    "raise ValueError(str(df.values.tolist()))",
])
def test_feedback_never_contains_patient_values(df, columns, code):
    seen = []
    leaky = AgentReply(code=code, unit="patients")
    ask(Q01.question, df, columns, recording(leaky, seen), recording(GOLD_Q01, seen))
    feedback = " ".join(f for f in seen if f)
    assert "Female" not in feedback and "P0001" not in feedback
    assert "ValueError" in feedback


def test_feedback_never_contains_text_answers(df, columns):
    seen = []
    first = df.icu_discharge_location.iloc[0]
    other = df.loc[df.icu_discharge_location != first, "icu_discharge_location"].iloc[0]
    writer = AgentReply(code="answer = df.icu_discharge_location.iloc[0]", unit="text")
    checker = AgentReply(code="answer = df.loc[df.icu_discharge_location != df.icu_discharge_location.iloc[0], "
                              "'icu_discharge_location'].iloc[0]", unit="text")
    ask(Q01.question, df, columns, recording(writer, seen), recording(checker, seen))
    feedback = " ".join(f for f in seen if f)
    assert feedback
    assert first not in feedback
    assert other not in feedback


# Finding 7: the checker must not be told the writer's answer.
def test_checker_is_not_told_the_writers_answer(df, columns):
    seen = []
    ask(Q01.question, df, columns, recording(GOLD_Q01, []), recording(DOUBLE_COUNT, seen))
    later = " ".join(seen[1:])
    assert "40" not in later and "110" not in later


# Finding 2: guard bypasses through pandas/numpy internals.
@pytest.mark.parametrize("code", [
    "pd.io.common.get_handle('/tmp/x', 'w')",
    "np.lib.npyio.DataSource(None).open('/etc/hosts')",
    "np.fromregex('/etc/hosts', 'x', [('a', 'S5')])",
    "pd.HDFStore('x.h5')",
    "p = pd\nanswer = p.io",
    "df.agg('to_csv', 0, '/tmp/x')",
    "df.values.dump('/tmp/x')",
    "df.plot().figure.savefig('/tmp/x.png')",
])
def test_validate_rejects_internal_file_access(code):
    with pytest.raises(UnsafeCode):
        validate_code(code)


@pytest.mark.parametrize("code", [
    "answer = pd.to_datetime(df.calendar_date).max().year",
    "answer = int(pd.isna(df.vas).sum())",
    "answer = float(np.mean(df.age_years))",
    "answer = int(np.where(df.age_years > 65, 1, 0).sum())",
    "answer = int(pd.cut(df.age_years, [0, 65, 120]).value_counts().iloc[0])",
])
def test_validate_accepts_common_pandas_numpy(code):
    validate_code(code)


def test_child_process_cannot_write_files(df, tmp_path):
    target = tmp_path / "escaped.csv"
    result = Sandbox(df)._execute(f"df.head(1).to_csv({str(target)!r})\nanswer = 1", timeout=20)
    # The OS limit stops any data being written; creating an empty file needs the container (PLAN.md D2).
    assert not target.exists() or target.stat().st_size == 0
    assert result.ok is False


def test_print_output_does_not_break_result(df):
    result = Sandbox(df).run("print('hello')\nanswer = 3")
    assert result.ok is True and result.answer == 3


# Finding 3: pathological code must not crash the pipeline.
def test_parser_overflow_is_failed_attempt(df, columns):
    deep = AgentReply(code="answer = " + "-" * 200000 + "1", unit="patients")
    result = ask(Q01.question, df, columns, recording(deep, []), recording(GOLD_Q01, []))
    assert result.status == "cannot_verify"


# Finding 4: a "nan" string is not an answer.
@pytest.mark.parametrize("code", ["answer = str(float('nan'))", "answer = 'None'", "answer = ''", "answer = 'inf'"])
def test_missing_value_text_is_failure(df, code):
    assert Sandbox(df).run(code).ok is False


# Finding 5: an all-blank column must not give a verified 0.
def test_all_blank_column_sum_cannot_be_verified(df, columns):
    blank = df.copy()
    blank["lowest_pao2_fio2_ratio"] = np.nan
    reply = AgentReply(code="answer = float(df.lowest_pao2_fio2_ratio.sum())", unit="value")
    result = ask("Total P/F ratio?", blank, columns, recording(reply, []), recording(reply, []))
    assert result.status == "cannot_verify"
    assert result.answer is None


def test_referee_rejects_blank_column(df, columns):
    blank = df.copy()
    blank["vas"] = np.nan
    facts = dataset_facts(blank, columns)
    verdict = referee(make_attempt("writer", 0.0, "value", {"vas"}), make_attempt("checker", 0.0, "value", {"vas"}), facts)
    assert verdict.reason.startswith("Sanity check failed")


# Finding 6: the absolute tolerance must not hide large relative differences in small values.
def test_small_values_with_large_relative_gap_disagree(df, columns):
    facts = dataset_facts(df, columns)
    cols = {"vas"}
    verdict = referee(make_attempt("writer", 0.10, "value", cols), make_attempt("checker", 0.15, "value", cols), facts)
    assert verdict.status == "retry"


def test_counts_must_match_exactly(df, columns):
    facts = dataset_facts(df, columns)
    cols = {"mechanical_ventilation", "patient_id"}
    verdict = referee(make_attempt("writer", 40, "patients", cols), make_attempt("checker", 40.04, "patients", cols), facts)
    assert verdict.status == "retry"

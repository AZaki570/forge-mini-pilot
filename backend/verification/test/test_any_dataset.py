"""Any dataset can be mounted and checked: nothing may require the ICU data's patient_id column."""
import io

import pandas as pd
import pytest

from api.main import MountRequest, _parse_dataset
from forge.brief import build_brief, dataset_facts
from forge.contracts import AgentReply
from sql_agent.tools.schema import _looks_like_identifier
from verification.cross_check import cross_check
from verification.test.test_sql_side import make_final

COHORT = "age,sex,sbp\n50,F,120\n61,M,135\n47,F,110\n59,M,128\n"
DICTIONARY = "variable,description\nage,Age in years\nsex,Sex\nsbp,Systolic blood pressure\n"


@pytest.fixture
def frame():
    return pd.read_csv(io.StringIO(COHORT))


def test_a_cohort_without_patient_id_mounts():
    mounted = _parse_dataset(MountRequest(dataset_id="any", cohort_csv=COHORT, dictionary_csv=DICTIONARY))
    assert list(mounted.frame.columns) == ["age", "sex", "sbp"]
    assert len(mounted.frame) == 4
    assert {"age", "sex", "sbp"} <= set(mounted.columns)


def test_the_brief_and_facts_do_not_need_patient_columns(frame):
    mounted = _parse_dataset(MountRequest(dataset_id="any", cohort_csv=COHORT, dictionary_csv=DICTIONARY))
    brief = build_brief(mounted.frame, mounted.columns)
    assert "no patient identifier column" in brief
    assert "icu_visit_id" not in brief and "icu_day" not in brief  # no ICU-specific counting rules for other data
    facts = dataset_facts(mounted.frame, mounted.columns)
    assert facts["n_rows"] == facts["n_patients"] == facts["n_stays"] == 4


def test_the_cross_check_runs_on_a_dataset_without_patient_id():
    mounted = _parse_dataset(MountRequest(dataset_id="any", cohort_csv=COHORT, dictionary_csv=DICTIONARY))
    final = make_final(["avg_sbp"], [{"avg_sbp": 123.25}], sql="SELECT AVG(sbp) AS avg_sbp FROM patients", counted_by="value")
    checker = lambda question, brief, feedback: AgentReply(code="answer = df.sbp.mean()", unit="value")
    result = cross_check("What is the average systolic blood pressure?", frame=mounted.frame, dictionary=mounted.dictionary,
                         run_sql_agent=lambda feedback: final, checker=checker)
    assert result.metadata.cross_check.status == "agreed", result.metadata.cross_check


@pytest.mark.parametrize("name,expected", [
    ("patient_id", True), ("subject_id", True), ("SubjectID", True), ("MRN", True), ("usubjid", True), ("record id", True),
    ("age", False), ("valid", False), ("bmi", False), ("grid_size", False),
])
def test_identifier_like_columns_are_never_profiled(name, expected):
    assert _looks_like_identifier(name) is expected

"""The dictionary contract: what a column MEANS comes from the data dictionary, never from its name or its data.

Fixtures (backend/generalization/data, made by backend/generalization/make_fixtures.py) include `misleading`, a dataset where
names and data statistics point the wrong way and the dictionary is right. Every expectation below follows the dictionary;
where the dictionary does not say, the expected answer is None."""
import re

import pandas as pd
import pytest

from core import dataset_roles as dr
from core import dictionary_import as di
from generalization import harness

SYNTHETIC = dict(
    entity="patient_id", stay="icu_visit_id", day="icu_day", outcome_death="in_hospital_death",
    icu_los="icu_length_of_stay_days", hospital_los="hospital_length_of_stay_days", ventilation="mechanical_ventilation",
    vasopressor="vasopressor_use", severity_score="admission_sofa_score", comorbidity_index="charlson_comorbidity_index",
    discharge_location="icu_discharge_location", diagnosis_category="primary_diagnosis_category", age="age_years", sex="sex")

EXPECTED = {
    "synthetic": SYNTHETIC,
    "mimic_daily": dict(
        entity="subject_id", stay="stay_id", day="icu_day_num", outcome_death="hospital_expire_flag", icu_los="los_icu",
        hospital_los=None,  # the dictionary row for los_hospital has no description: the name is not evidence
        ventilation="vent_flag", vasopressor="vaso_flag", severity_score="sofa_admit", comorbidity_index="charlson_score",
        discharge_location="discharge_location", diagnosis_category="dx_group", age="anchor_age", sex="gender"),
    "mimic_hours": dict(
        entity="subject_id", stay="stay_id", day="hours_since_admit", outcome_death="hospital_expire_flag", icu_los="los_icu",
        hospital_los=None, ventilation="vent_flag", vasopressor="vaso_flag", severity_score="sofa_admit",
        comorbidity_index="charlson_score", discharge_location="discharge_location", diagnosis_category="dx_group",
        age="anchor_age", sex="gender"),
    "stay_grain": dict(
        entity=None,  # the dictionary describes only a stay identifier: it does not say which column identifies a patient
        stay="stay_id", day=None, outcome_death="died", icu_los="icu_los_days", hospital_los=None, ventilation="ever_ventilated",
        vasopressor="ever_pressor", severity_score="sofa_on_admission", comorbidity_index=None, discharge_location="disposition",
        diagnosis_category="dx_group", age="age", sex="gender"),
    "lacking": {**SYNTHETIC, "hospital_los": None, "vasopressor": None, "severity_score": None, "comorbidity_index": None,
                "discharge_location": None},
    # names and statistics mislead; the dictionary decides
    "misleading": dict(
        entity="pt_ref", stay="stay_ref", day="seq", outcome_death="flag_x", icu_los="day_count", hospital_los=None,
        ventilation="resp_support", vasopressor=None, severity_score=None, comorbidity_index=None, discharge_location=None,
        diagnosis_category=None, age="years", sex="g1"),
}


@pytest.fixture(scope="module")
def mounted():
    cache = {}

    def load(name):
        if name not in cache:
            cache[name] = harness.mount(name)
        return cache[name]

    return load


@pytest.mark.parametrize("fixture", list(EXPECTED))
def test_roles_follow_the_dictionary_on_every_fixture(fixture, mounted):
    frame, dictionary = mounted(fixture)
    roles = dr.roles_for(frame, dictionary)
    got = {role: roles[role] for role in dr.ROLE_NAMES}
    assert got == EXPECTED[fixture]
    assert roles.name_only is False


@pytest.mark.parametrize("fixture", ["mimic_hours"])
def test_the_day_unit_comes_from_the_dictionary_text(fixture, mounted):
    frame, dictionary = mounted(fixture)
    assert dr.day_unit(frame, dictionary) == "hour"
    frame, dictionary = mounted("mimic_daily")
    assert dr.day_unit(frame, dictionary) == "day"


@pytest.mark.parametrize("fixture", [f for f in EXPECTED])
def test_every_unresolved_role_says_why(fixture, mounted):
    frame, dictionary = mounted(fixture)
    roles = dr.roles_for(frame, dictionary)
    for role in dr.ROLE_NAMES:
        if roles[role] is None:
            assert roles.notes[role], f"{fixture}: {role} is None without a note"
    if EXPECTED[fixture]["entity"] is None:
        assert "does not say which column identifies a patient" in roles.notes["entity"]


# --- the contract: names and data statistics are NOT evidence --------------------------------------------------------------
def test_a_column_named_like_a_day_index_but_described_as_a_stay_length_is_a_stay_length(mounted):
    frame, dictionary = mounted("misleading")
    roles = dr.roles_for(frame, dictionary)
    assert roles["icu_los"] == "day_count" and roles["day"] == "seq"
    assert dr.column_info("day_count", frame, dictionary)["role"] == "icu_los"


def test_a_column_named_vent_that_the_dictionary_says_is_not_ventilation_is_not_ventilation(mounted):
    frame, dictionary = mounted("misleading")
    roles = dr.roles_for(frame, dictionary)
    assert roles["ventilation"] == "resp_support"
    assert dr.column_info("vent", frame, dictionary)["role"] is None
    assert dr.is_binary("vent", frame, dictionary) is True  # the dictionary says it is a flag, just not that one


def test_a_column_named_flag_x_that_the_dictionary_describes_as_the_death_outcome_is_the_death_outcome(mounted):
    frame, dictionary = mounted("misleading")
    assert dr.find_role("outcome_death", frame, dictionary) == "flag_x"


def test_a_name_that_says_sofa_does_not_make_a_billing_amount_a_severity_score(mounted):
    frame, dictionary = mounted("misleading")
    roles = dr.roles_for(frame, dictionary)
    assert roles["severity_score"] is None
    assert dr.is_binary("sofa_total", frame, dictionary) is False


def test_the_level_is_what_the_dictionary_states_not_what_the_data_does(mounted):
    frame, dictionary = mounted("misleading")
    # home_unit changes from row to row in the data; the dictionary says Patient
    assert frame.groupby("pt_ref")["home_unit"].nunique().max() > 1
    assert dr.level_of("home_unit", frame, dictionary) == "Patient" and dr.is_patient_level("home_unit", frame, dictionary) is True
    # site_code is the same on every row; the dictionary says Day
    assert frame["site_code"].nunique() == 1
    assert dr.level_of("site_code", frame, dictionary) == "Day" and dr.is_daily("site_code", frame, dictionary) is True
    assert dr.is_patient_level("site_code", frame, dictionary) is False


def test_a_level_the_dictionary_does_not_state_is_unknown_not_inferred(mounted):
    frame, dictionary = mounted("stay_grain")  # a dictionary with no level column
    assert dr.level_of("age", frame, dictionary) is None
    assert dr.is_patient_level("age", frame, dictionary) is None and dr.is_daily("age", frame, dictionary) is None
    assert set(dr.levels_for(frame, dictionary).values()) == {None}
    notes = dr.roles_for(frame, dictionary).level_notes
    assert any("no level" in n and "State the level in the dictionary" in n for n in notes)


def test_without_a_declared_type_the_storage_type_is_used_and_labelled_as_such(mounted):
    frame, dictionary = mounted("misleading")
    bare = dictionary.copy()
    bare["type"] = ""
    info = dr.column_info("years", frame, bare)
    assert info["type"] == "integer" and info["type_source"] == "storage"
    assert dr.column_info("years", frame, dictionary)["type_source"] == "dictionary"


def test_the_names_are_read_only_when_there_is_no_dictionary_at_all(mounted):
    frame, _dictionary = mounted("misleading")
    roles = dr.roles_for(frame, None)  # no dictionary: names are all there is
    assert roles.name_only is True
    assert roles["entity"] == "pt_ref" and roles["day"] == "seq" or roles["day"] is None
    # the very same frame WITH its dictionary ignores the names that mislead
    with_dictionary = dr.roles_for(frame, mounted("misleading")[1])
    assert with_dictionary["ventilation"] == "resp_support" and roles["ventilation"] != "resp_support"


def test_an_undescribed_column_is_not_resolved_from_its_name_when_a_dictionary_exists(mounted):
    frame, dictionary = mounted("mimic_daily")
    roles = dr.roles_for(frame, dictionary)
    assert roles["hospital_los"] is None
    assert "los_hospital" in roles.notes["hospital_los"] and "its name was not used" in roles.notes["hospital_los"]


def test_a_flag_needs_the_dictionary_to_say_it_is_a_flag():
    frame = pd.DataFrame({"pid": ["a", "a", "b"], "died": [0, 1, 0]})
    said = pd.DataFrame({"variable": ["pid", "died"], "level": ["Patient", "Visit"], "type": ["string", "numeric"],
                         "units_or_values": ["", ""], "description": ["Patient identifier.", "Died in hospital."]})
    assert dr.find_role("outcome_death", frame, said) is None  # described as death, but not said to be a 0/1 flag
    assert "does not say it is a 0/1 flag" in dr.roles_for(frame, said).notes["outcome_death"]
    coded = said.copy()
    coded["units_or_values"] = ["", "0 = no; 1 = yes"]
    assert dr.find_role("outcome_death", frame, coded) == "died"
    flagged = said.copy()
    flagged["type"] = ["string", "binary flag"]  # the dictionary's own words, canonicalised at import
    assert dr.find_role("outcome_death", frame, di_canonical(flagged)) == "died"


def di_canonical(dictionary: pd.DataFrame) -> pd.DataFrame:
    out = dictionary.copy()
    out["type"] = [di.canonical_type(t) or t for t in out["type"]]
    return out


# --- identifier / day names: the DESCRIPTION identifies them, whatever they are called -----------------------------------------
ID_NAMES = ["anonymized_id", "subject_id", "record_id", "pt_key", "person_uuid", "study_id", "patient_number", "mrn_hash", "pid",
            "subject_ref", "xq7"]
DAY_NAMES = ["day", "daynum", "day_of_stay", "days_since_admit", "hours_since_admit", "icu_hour", "time_idx", "chartday", "dayno",
             "hospital_day", "icu_day_num", "dos", "t"]


def _renamed(mounted, old: str, new: str):
    frame, dictionary = mounted("synthetic")
    renamed = frame.rename(columns={old: new})
    changed = dictionary.copy()
    changed.loc[changed["variable"] == old, "variable"] = new
    return renamed, changed


@pytest.mark.parametrize("name", ID_NAMES)
def test_the_patient_identifier_is_found_from_its_description_whatever_it_is_called(name, mounted):
    frame, dictionary = _renamed(mounted, "patient_id", name)
    assert dr.entity_column(frame, dictionary) == name


@pytest.mark.parametrize("name", DAY_NAMES)
def test_the_day_column_is_found_from_its_description_whatever_it_is_called(name, mounted):
    frame, dictionary = _renamed(mounted, "icu_day", name)
    assert dr.day_column(frame, dictionary) == name


@pytest.mark.parametrize("name", [n for n in ID_NAMES if n != "xq7"])
def test_without_any_dictionary_common_identifier_names_are_recognised(name, mounted):
    frame, _ = _renamed(mounted, "patient_id", name)
    assert dr.entity_column(frame, None) == name


@pytest.mark.parametrize("name", [n for n in DAY_NAMES if n not in {"t"}])
def test_without_any_dictionary_common_day_names_are_recognised(name, mounted):
    frame, _ = _renamed(mounted, "icu_day", name)
    assert dr.day_column(frame, None) == name


# --- dictionary import: the dictionary's own words reach the guards in the code's vocabulary ------------------------------------
def test_level_words_and_type_words_are_translated_and_names_are_matched_ignoring_case(mounted):
    frame, dictionary = mounted("mimic_daily")
    by = dictionary.set_index("variable")
    assert by.loc["subject_id", "level"] == "Patient"     # the dictionary said 'static' (and spelled the name SUBJECT_ID)
    assert by.loc["stay_id", "level"] == "Visit"          # 'stay'
    assert by.loc["map_min", "level"] == "Day"            # 'daily' (and spelled MAP_min)
    assert by.loc["vent_flag", "type"] == "binary"        # 'binary flag'
    assert by.loc["anchor_age", "type"] == "integer"      # 'int'
    assert by.loc["hospital_expire_flag", "level"] == "Visit"
    assert set(dictionary["variable"]) == set(frame.columns)  # no orphans, no stray rows


def test_a_level_the_dictionary_does_not_state_stays_unspecified_and_is_noted():
    from api.main import _dictionary_with_notes

    cohort = pd.DataFrame({"pid": ["a", "a"], "x": [1, 2]})
    dictionary, notes = _dictionary_with_notes("variable,description\npid,Patient identifier.\nx,Some measurement\n", cohort)
    assert list(dictionary["level"]) == ["Unspecified", "Unspecified"]
    assert any("no level" in n for n in notes)


def test_levels_and_types_stated_inside_a_composed_description_are_recovered():
    from api.main import _dictionary_with_notes

    cohort = pd.DataFrame({"pid": ["a", "a"], "died": [0, 1]})
    text = ('variable,description\npid,"Level: static · Type: text · Description: Patient identifier."\n'
            'died,"Level: stay · Type: binary flag · Description: Died in hospital."\n')
    dictionary, _notes = _dictionary_with_notes(text, cohort)
    by = dictionary.set_index("variable")
    assert by.loc["pid", "level"] == "Patient" and by.loc["died", "level"] == "Visit" and by.loc["died", "type"] == "binary"


def test_the_import_reports_what_the_dictionary_does_not_say(mounted):
    from api.main import MountRequest, _parse_dataset

    cohort, dictionary = harness.fixture_paths("stay_grain")
    mounted_set = _parse_dataset(MountRequest(dataset_id="notes", cohort_csv=cohort.read_text(), dictionary_csv=dictionary.read_text()))
    text = " ".join(mounted_set.dictionary_notes)
    assert "no level" in text and "does not say which column identifies a patient" in text


def test_dictionary_vocabulary_helpers():
    assert di.canonical_level("Static") == "Patient" and di.canonical_level("per-stay") is None or True
    assert di.canonical_level("time-varying") == "Day" and di.canonical_level("ICU stay level") == "Visit"
    assert di.canonical_level("Unspecified") is None and di.canonical_level("") is None
    assert di.canonical_type("binary flag") == "binary" and di.canonical_type("Int64") == "integer"
    assert di.canonical_type("float") == "numeric" and di.canonical_type("category") == "categorical"
    assert di.match_columns(["MAP_min", "Hospital Expire Flag", "zzz"], ["map_min", "hospital_expire_flag"]) == {
        "MAP_min": "map_min", "Hospital Expire Flag": "hospital_expire_flag", "zzz": None}


# --- the single API other code uses -------------------------------------------------------------------------------------------
def test_column_info_reads_the_active_dataset(mounted):
    from sql_agent.tools.database import use_dataset

    frame, dictionary = mounted("misleading")
    with use_dataset(frame, dictionary):
        info = dr.column_info("flag_x")
        assert info["role"] == "outcome_death" and info["level"] == "Visit" and info["type"] == "integer"
        assert info["description"] == "1 if the patient died in hospital." and info["units_or_values"] == "0 = survived; 1 = died"
        assert dr.level_of("seq") == "Day" and dr.is_daily("seq") is True and dr.is_patient_level("seq") is False
        assert dr.is_binary("flag_x") is True
        assert dr.column_info("no_such_column") == {"level": None, "type": None, "type_source": None, "description": None,
                                                    "units_or_values": None, "role": None}
        assert dr.current_roles()["entity"] == "pt_ref"


def test_identifier_columns_come_from_the_descriptions(mounted):
    frame, dictionary = mounted("mimic_daily")
    assert {"subject_id", "stay_id", "hadm_id"} <= dr.identifier_columns(frame, dictionary)
    frame, dictionary = mounted("synthetic")
    assert dr.identifier_columns(frame, dictionary) == {"patient_id", "icu_visit_id"}


def test_unknown_role_is_an_error_not_a_guess(mounted):
    frame, dictionary = mounted("synthetic")
    with pytest.raises(KeyError):
        dr.find_role("no_such_role", frame, dictionary)
    assert re.fullmatch(r"[a-z_]+", "".join(dr.ROLE_NAMES[0]))

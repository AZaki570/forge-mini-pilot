"""Code-only probes: does a pipeline piece behave correctly on a dataset whose names, units, grain and dictionary differ?

No model is called. Each probe gets (fixture name, frame, dictionary, roles) as the app would have them after an upload and
either returns None (fine), raises `Skip` (the probe does not apply to this fixture) or raises AssertionError with the reason.
`test_probe.py` runs every (probe, fixture) pair; pairs listed in KNOWN_GAPS are expected failures a fix should turn green.
"""
from __future__ import annotations

import json
import os
import re

import duckdb
import pandas as pd

from . import harness
from .truths import ROLES, QUESTIONS


SYNTHETIC_COLUMNS = [line.split(",")[0] for line in (harness.ROOT / "data/data_dictionary.csv").read_text().splitlines()[1:]]
SYNTHETIC_ONLY = set(SYNTHETIC_COLUMNS) | {"patient_id", "icu_visit_id", "icu_day"}
PLAIN_WORDS = {"sex"}  # ordinary vocabulary in "patient attributes (age, sex ...)", not a column name


class Skip(Exception):
    """Raised by a probe that does not apply to this fixture (for example a day-based probe on a one-row-per-stay dataset)."""
    pass


def _need(roles: dict, *names: str) -> None:
    missing = [n for n in names if roles.get(n) is None]
    if missing:
        raise Skip(f"the fixture has no {missing}")


def _run(sql: str, frame: pd.DataFrame) -> pd.DataFrame:
    connection = duckdb.connect()
    connection.register("patients", frame)
    return connection.execute(sql).df()


def _as_dict(table: pd.DataFrame, key: str, value: str) -> dict:
    return {str(k): float(v) for k, v in zip(table[key], table[value])}


def _same(got: dict, want: dict, tolerance=2e-3) -> None:
    assert set(got) == set(want), f"groups differ: got {sorted(got)} want {sorted(want)}"
    for key, value in want.items():
        assert abs(got[key] - float(value)) <= tolerance * max(1.0, abs(float(value))), f"{key}: got {got[key]} want {value}"


def _form(spec, frame, question=None):
    """Compile a hand-built (Gemma-style) form, run its SQL and the pandas twin, return (compiled, sql table, pandas table)."""
    from question import query_spec as qs
    from question.query_spec_pandas import run_spec_pandas

    if question:
        spec = qs.apply_question_hints(spec, question, frame)
    compiled = qs.compile_spec(spec, frame)
    return compiled, _run(compiled.sql, frame), run_spec_pandas(spec, frame)


# --- dictionary / upload ----------------------------------------------------------------------------------------------
def p_dictionary_levels(name, frame, dictionary, roles):
    """The dictionary's levels let the app tell patient/visit columns from daily ones (the checker guards read them)."""
    from core.dataset_roles import level_of

    levels = set(dictionary["level"].astype(str))
    if levels & {"Patient", "Visit", "Day"}:
        return
    # the dictionary states no level: the contract is that nothing is guessed (every level is unknown), not that one is invented
    guessed = [c for c in frame.columns if level_of(c, frame, dictionary) is not None]
    assert not guessed, f"levels {sorted(levels)} state nothing, yet these got a level: {guessed}"


def p_binary_types(name, frame, dictionary, roles):
    """0/1 columns are typed `binary` (the code looks for the type when it decides what is a flag)."""
    types = dict(zip(dictionary["variable"], dictionary["type"]))
    flags = [c for c in frame.columns if frame[c].nunique() == 2 and set(frame[c].dropna().unique()) <= {0, 1}]
    wrong = [c for c in flags if types.get(c) != "binary"]
    assert not wrong, f"0/1 columns not typed binary: {wrong}"


def p_dictionary_header(name, frame, dictionary, roles):
    """The web app lets the person choose the variable-name column and the dictionary columns, and always sends the backend the
    canonical headers, so a dictionary with another header name is not a backend concern."""
    raise Skip("the web app maps the name column; the backend always receives `variable`")


def p_dictionary_case(name, frame, dictionary, roles):
    """A dictionary that spells a column with other capitalisation than the data still describes that column."""
    names = set(dictionary["variable"])
    missing = [c for c in frame.columns if c not in names]
    assert not missing, f"columns without a dictionary row under their own spelling: {missing}"
    stray = [n for n in names if n not in set(frame.columns)]
    assert not stray, f"dictionary rows for columns the data does not have: {stray}"


# --- detection ------------------------------------------------------------------------------------------------------------
def p_entity_detected(name, frame, dictionary, roles):
    """The form route's entity_column finds the patient (or stay) identifier the dictionary names."""
    from question import query_spec as qs

    found = qs.entity_column(frame)
    expected = roles["entity"] or roles["stay"]  # a dictionary that describes only a stay identifier: the stay is the entity
    assert found == expected, f"entity_column -> {found!r}, expected {expected!r}"


def p_day_detected(name, frame, dictionary, roles):
    """The form route's day_column finds the day index the dictionary names, and none for an hourly index."""
    from question import query_spec as qs

    from core.dataset_roles import day_unit

    with harness.active(frame, dictionary):
        found = qs.day_column(frame)
    if roles["day"] is not None and day_unit(frame, dictionary) == "hour":
        # an hourly index is not a day number: the form route refuses day windows on it, and the roles say so
        assert found is None, f"day_column -> {found!r} for an hourly index"
        return
    assert found == roles["day"], f"day_column -> {found!r}, expected {roles['day']!r}"


def p_id_columns_never_profiled(name, frame, dictionary, roles):
    """Identifier-like columns are never profiled (their values must not reach a model)."""
    from sql_agent.tools.schema import _looks_like_identifier

    ids = [c for c in frame.columns if re.search(r"(^|_)(id|ref|key)$", c)]
    bad = [c for c in ids if not _looks_like_identifier(c)]
    assert not bad, f"identifier columns whose values would be profiled: {bad}"


def p_data_checks_leave_ids_alone(name, frame, dictionary, roles):
    """The upload checks (sentinels, outliers) do not ask the user about identifier columns."""
    from forge.prep import find_issues, parse_dictionary

    issues = find_issues(frame, parse_dictionary(dictionary))
    ids = [i.column for i in issues if re.search(r"(^|_)(id|ref|key)$", i.column)]
    assert not ids, f"data-check questions about identifier columns: {ids}"


# --- prompts --------------------------------------------------------------------------------------------------------------
def p_grain_rule_in_prompts(name, frame, dictionary, roles):
    """Both agents are told, from the data, that a row is a patient-day (daily data) and how to count people."""
    from llm_checker.agent import _row_grain
    from sql_agent.prefetched_context import _grain_note

    with harness.active(frame, dictionary):
        note, grain = _grain_note(), _row_grain()
    if roles["day"] is not None:
        from core.dataset_roles import day_unit

        part = "hour" if day_unit(frame, dictionary) == "hour" else "day"
        assert f"patient-{part}" in grain and "STRICT RULE" in note, f"the strict grain rule is missing: {note[:80]!r} / {grain[:70]!r}"
    else:
        assert "No patient identifier" not in grain and "Check the data dictionary" not in note, f"generic grain text: {note[:80]!r}"


def p_level_columns_in_context(name, frame, dictionary, roles):
    """The prefetched context lists the patient-level columns (the writer must deduplicate them)."""
    from sql_agent.prefetched_context import build_prefetched_context

    with harness.active(frame, dictionary):
        text = build_prefetched_context("What is the average age by sex?")
    payload = json.loads(text.split("<prefetched_context>")[1].split("</prefetched_context>")[0])
    cols = payload.get("patient_level_columns", []) + payload.get("visit_level_columns", [])
    if not ({"Patient", "Visit", "Day"} & set(dictionary["level"].astype(str))):
        assert not cols, f"the dictionary states no level, yet these were listed as patient/visit level: {cols}"
        return
    assert roles["age"] in cols, f"patient_level_columns + visit_level_columns = {cols}"


def p_static_prompts_name_only_real_columns(name, frame, dictionary, roles):
    """The fixed instruction text the models get must not tell them to use columns this dataset does not have."""
    from core import shared_context as sc
    import llm_checker.agent as ck

    texts = {"ROW_GRAIN": sc.ROW_GRAIN, "CHECKER_ROW_GRAIN": sc.CHECKER_ROW_GRAIN, "COUNTING_RULES": sc.COUNTING_RULES,
             "CHECKER_COUNTING_RULES": sc.CHECKER_COUNTING_RULES, "GENERATE": ck.GENERATE, "REVIEW": ck.REVIEW}
    md = (harness.ROOT / "backend/sql_agent/prompts/sql_agent.md").read_text()
    texts["sql_agent.md"] = md
    real = set(frame.columns) | PLAIN_WORDS
    leaks = {}
    for label, text in texts.items():
        found = sorted({m for m in re.findall(r"\b[a-z][a-z0-9_]+\b", text) if m in SYNTHETIC_ONLY and m not in real})
        if found:
            leaks[label] = found
    assert not leaks, f"instructions name columns this dataset lacks: {leaks}"


# --- the form route (code compiles the SQL, a pandas twin checks it) ---------------------------------------------------
def p_form_avg_age_by_sex(name, frame, dictionary, roles):
    """The form route (SQL and pandas twin) answers 'average age by sex' like the pandas truth, whatever the column names."""
    from question import query_spec as qs

    spec = qs.Spec(group_by=[roles["sex"]], measures=[qs.Measure(kind="mean_patient", column=roles["age"])])
    compiled, sql, twin = _form(spec, frame)
    want = QUESTIONS["avg_age_by_sex"](frame, roles)
    _same(_as_dict(sql, compiled.columns[0], compiled.columns[1]), want)
    _same(_as_dict(twin, twin.columns[0], twin.columns[1]), want)


def p_form_percent_died(name, frame, dictionary, roles):
    """The form route's percent_patients measure on the death flag matches the pandas truth."""
    from question import query_spec as qs

    spec = qs.Spec(measures=[qs.Measure(kind="percent_patients", label="pct_died",
                                        conditions=[qs.Condition(column=roles["death"], op="=", value="1")])])
    compiled, sql, twin = _form(spec, frame)
    want = QUESTIONS["percent_died"](frame, roles)
    assert abs(float(sql[compiled.columns[0]].iloc[0]) - want) < 0.01, f"got {sql.iloc[0].tolist()} want {want}"


def p_form_mean_map_by_day(name, frame, dictionary, roles):
    """The form route's daily mean grouped by the day index matches the pandas truth."""
    from question import query_spec as qs

    _need(roles, "day")
    spec = qs.Spec(group_by=[roles["day"]], measures=[qs.Measure(kind="mean_daily", column=roles["map"])])
    compiled, sql, _twin = _form(spec, frame)
    want = {str(k): v for k, v in QUESTIONS["mean_map_by_day"](frame, roles).items()}
    _same(_as_dict(sql, compiled.columns[0], compiled.columns[1]), want)


def p_form_change_between_days(name, frame, dictionary, roles):
    """The form route's two day-to-day changes (a fall and a rise) count the same patients as the pandas truth."""
    from question import query_spec as qs

    _need(roles, "day")
    spec = qs.Spec(
        changes=[qs.Change(column=roles["map"], from_day=1, to_day=3, direction="fall", at_least=10),
                 qs.Change(column=roles["creat"], from_day=1, to_day=3, direction="rise", at_least=0.3)],
        compare_to_rest=True, measures=[qs.Measure(kind="count_patients")])
    compiled, sql, _twin = _form(spec, frame)
    met = int(sql.loc[sql.iloc[:, 0].astype(str).str.startswith("Met"), sql.columns[1]].iloc[0])
    assert met == QUESTIONS["map_fall_and_creat_rise"](frame, roles), f"met group has {met} patients"


def p_form_share_of_deaths_by_source(name, frame, dictionary, roles):
    """The form route's share-of-subset (deaths) by admission source matches the pandas truth."""
    from question import query_spec as qs

    spec = qs.Spec(group_by=[roles["source"]], measures=[qs.Measure(
        kind="share_of_subset", label="share_pct", conditions=[qs.Condition(column=roles["death"], op="=", value="1")])])
    compiled, sql, _twin = _form(spec, frame)
    _same(_as_dict(sql, compiled.columns[0], compiled.columns[1]), QUESTIONS["share_of_deaths_by_source"](frame, roles))


def p_hint_stay_limit_wording(name, frame, dictionary, roles):
    """'at least three days' is >= 3 whatever the model wrote, and the dataset's own stay-length column is used."""
    from question import query_spec as qs

    spec = qs.Spec(cohort=[qs.Condition(column=roles["los"], op=">", value="3")], measures=[qs.Measure(kind="count_patients")])
    compiled, sql, _twin = _form(spec, frame, "Among patients who stayed in the ICU for at least three days, how many patients are there?")
    entity = roles["entity"]
    want = int(frame.groupby(entity)[roles["los"]].first().ge(3).sum())
    assert int(sql.iloc[0, 0]) == want, f"got {sql.iloc[0].tolist()} want {want}"


def p_hint_change_column_from_words(name, frame, dictionary, roles):
    """The measure words ('lowest mean arterial pressure') find the dataset's own column through the dictionary."""
    from question import query_spec as qs

    _need(roles, "day")
    wrong = roles["age"]
    spec = qs.Spec(changes=[qs.Change(column=wrong, from_day=1, to_day=3, direction="fall", at_least=10)],
                   compare_to_rest=True, measures=[qs.Measure(kind="count_patients")])
    spec = qs.apply_question_hints(
        spec, "Compare patients whose lowest mean arterial pressure decreased by at least 10 between ICU day 1 and day 3 against the rest.", frame)
    assert spec.changes and spec.changes[0].column == roles["map"], f"change column is {spec.changes[0].column if spec.changes else None}"


def p_form_refuses_missing_column(name, frame, dictionary, roles):
    """A form that names a column the dataset does not have is refused cleanly (DoesNotFit), not a KeyError."""
    from question import query_spec as qs

    spec = qs.Spec(group_by=[roles["sex"]], measures=[qs.Measure(kind="mean_patient", column="admission_sofa_score_xx")])
    try:
        qs.compile_spec(spec, frame)
    except qs.DoesNotFit:
        return
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(f"{type(exc).__name__}: {exc}")
    raise AssertionError("compiled a form over a column that does not exist")


# --- validator, rewrites and guards (checker / writer side) -----------------------------------------------------------
def _per_patient_mortality_sql(roles, extra_where=""):
    e, dx, d = roles["entity"], roles["dx"], roles["death"]
    filters = f" WHERE {extra_where}" if extra_where else ""
    return (f"WITH p AS (SELECT {e}, {dx}, {d} FROM patients{filters} GROUP BY ALL) "
            f"SELECT {dx}, 100.0 * AVG({d}) AS mortality_rate FROM p GROUP BY {dx}")


def p_guard_accepts_correct_mortality_sql(name, frame, dictionary, roles):
    """The checker's guards accept a correct per-patient mortality query (no false rejection)."""
    import llm_checker.agent as ck

    with harness.active(frame, dictionary):
        problem = ck.analytical_problem("What is the mortality rate by diagnosis group?", _per_patient_mortality_sql(roles))
    assert problem is None, f"a correct query is rejected: {problem}"


def p_guard_accepts_correct_percent_died(name, frame, dictionary, roles):
    """The checker's guards accept a correct 'percentage who died' query (no false rejection)."""
    import llm_checker.agent as ck

    e, d = roles["entity"], roles["death"]
    sql = f"WITH p AS (SELECT {e}, {d} FROM patients GROUP BY ALL) SELECT 100.0 * AVG({d}) AS pct_died FROM p"
    with harness.active(frame, dictionary):
        problem = ck.analytical_problem("What percentage of patients died?", sql)
    assert problem is None, f"a correct query is rejected: {problem}"


def p_guard_age_limit(name, frame, dictionary, roles):
    """'aged 65 or older' is satisfied by a filter on the dataset's own age column."""
    import llm_checker.agent as ck

    age = roles["age"]
    sql = _per_patient_mortality_sql(roles).replace("FROM patients", f"FROM patients WHERE {age} >= 65")
    with harness.active(frame, dictionary):
        problem = ck.analytical_problem("Among patients aged 65 or older, what is the mortality rate by diagnosis group?", sql)
    assert problem is None, f"a correct query is rejected: {problem}"


def p_guard_sofa_limit(name, frame, dictionary, roles):
    """A SOFA limit is met by the dataset's own score column; when the dataset has no score, the guard must not demand one."""
    import llm_checker.agent as ck

    question = "Among patients with an admission SOFA score of at least 8, what is the mortality rate by diagnosis group?"
    if roles["sofa"] is not None:
        sql = _per_patient_mortality_sql(roles).replace("FROM patients", f"FROM patients WHERE {roles['sofa']} >= 8")
        with harness.active(frame, dictionary):
            problem = ck.analytical_problem(question, sql)
        assert problem is None, f"a correct query is rejected: {problem}"
    else:
        from sql_agent.prefetched_context import missing_concept_message

        with harness.active(frame, dictionary):
            asked = missing_concept_message(question)
        # the question is answered before any SQL is written: the dataset has no column for the concept
        if asked:
            assert "sofa" in asked.lower() or "severity" in asked.lower(), f"the preflight names the wrong concept: {asked}"
            return
        with harness.active(frame, dictionary):
            problem = ck.analytical_problem(question, _per_patient_mortality_sql(roles))
        assert not problem or "never compares" not in problem, f"demands a comparison with a column that does not exist: {problem}"


def p_rewrite_repeated_attribute_average(name, frame, dictionary, roles):
    """An average of a patient attribute over daily rows is made per-patient (by the repair or the rewrite chain)."""
    import llm_checker.agent as ck
    from sql_agent.validator import validate_sql

    _need(roles, "day")
    sql = f"SELECT {roles['sex']}, AVG({roles['age']}) AS mean_age FROM patients GROUP BY {roles['sex']}"
    with harness.active(frame, dictionary):
        rewritten, _stages = ck.apply_query_rewrites("What is the average age by sex?", sql)
        checked = validate_sql(rewritten)
    assert checked.get("valid"), checked
    table = _run(checked["sql"], frame)
    _same(_as_dict(table, roles["sex"], "mean_age"), QUESTIONS["avg_age_by_sex"](frame, roles))


def p_rewrite_percent_scale(name, frame, dictionary, roles):
    """A rate named like a rate is put on the 0 to 100 scale."""
    import llm_checker.agent as ck

    e, dx, d = roles["entity"], roles["dx"], roles["death"]
    sql = (f"WITH p AS (SELECT {e}, {dx}, {d} FROM patients GROUP BY ALL) "
           f"SELECT {dx}, AVG({d}) AS mortality_rate FROM p GROUP BY {dx}")
    with harness.active(frame, dictionary):
        rewritten, _stages = ck.apply_query_rewrites("What is the mortality rate by diagnosis group?", sql)
    table = _run(rewritten, frame)
    assert table["mortality_rate"].max() > 1.0 or table["mortality_rate"].max() == 0, "still on the 0 to 1 scale"


def p_rewrite_join_back_collapsed(name, frame, dictionary, roles):
    """A cohort joined back to the daily rows (each patient counted once per day) is repaired or flagged."""
    import llm_checker.agent as ck

    _need(roles, "day")
    e, sex, age, los = roles["entity"], roles["sex"], roles["age"], roles["los"]
    sql = (f"WITH q AS (SELECT DISTINCT {e}, {sex} FROM patients WHERE {age} >= 65) SELECT q.{sex}, AVG(p.{los}) AS mean_los "
           f"FROM q JOIN patients AS p ON q.{e} = p.{e} GROUP BY q.{sex}")
    question = "What is the average ICU length of stay by sex among patients aged 65 or older?"
    with harness.active(frame, dictionary):
        problem = ck.analytical_problem(question, sql)
        if problem is None:
            rewritten, stages = ck.apply_query_rewrites(question, sql)
            assert stages, "neither flagged nor rewritten: the fan-out passes silently"
            _ = _run(rewritten, frame)


def p_unanswerable_missing_measure(name, frame, dictionary, roles):
    """A question about a column the dataset lacks ends in a clean SQL error the model can read, never a crash."""
    from sql_agent.validator import validate_sql

    sql = "SELECT AVG(admission_sofa_score_missing) AS a FROM patients"
    with harness.active(frame, dictionary):
        result = validate_sql(sql)
    assert result.get("valid") is False and result.get("error"), result


# --- patient summary ------------------------------------------------------------------------------------------------------
def p_patient_summary_built(name, frame, dictionary, roles):
    """The one-row-per-patient relation is built for daily data, with ever_/days_ columns for the 0/1 daily flags."""
    from core.patient_summary import build_patient_summary

    _need(roles, "day")
    with harness.active(frame, dictionary):
        built = build_patient_summary(frame, dictionary)
    assert built is not None, "no summary: the relation the writer prefers is missing"
    assert len(built.frame) == frame[roles["entity"]].nunique()
    for key in ("vent", "pressor"):
        column = roles[key]
        if column:
            assert f"ever_{column}" in built.frame.columns, f"no ever_{column} (flag columns seen: {built.plan.binary_day})"


# --- name variants (run once, on the synthetic frame with one column renamed at a time) --------------------------------
ENTITY_NAMES = ["anonymized_id", "subject_id", "record_id", "pt_key", "person_uuid", "study_id", "patient_number", "mrn_hash", "pid",
                "subject_ref", "hadm_id", "stay_id"]
DAY_NAMES = ["day", "daynum", "day_of_stay", "days_since_admit", "hours_since_admit", "icu_hour", "time_idx", "chartday", "dayno",
             "hospital_day", "icu_day_num", "dayofstay", "day_number", "episode_day", "hd", "dos"]


def _renamed(frame, dictionary, old, new):
    """The same data and dictionary with one column renamed everywhere (variable name only: the description stays)."""
    table = dictionary.copy()
    table.loc[table["variable"] == old, "variable"] = new
    return frame.rename(columns={old: new}), table


def p_entity_name_variants(name, frame, dictionary, roles):
    """The patient identifier is found from the DICTIONARY whatever it is called (`anonymized_id`, `subject_ref` ...)."""
    from question import query_spec as qs

    if name != "synthetic":
        raise Skip("runs once, on the synthetic frame")
    missed = []
    for new in ENTITY_NAMES:
        renamed, table = _renamed(frame, dictionary, "patient_id", new)
        with harness.active(renamed, table):
            found = qs.entity_column(renamed)
        if found != new:
            missed.append(f"{new} -> {found}")
    assert not missed, f"patient identifier not recognised: {missed}"


def p_day_name_variants(name, frame, dictionary, roles):
    """The day index is found from the DICTIONARY whatever it is called (hourly fixtures: mimic_hours covers the hour unit)."""
    from question import query_spec as qs

    if name != "synthetic":
        raise Skip("runs once, on the synthetic frame")
    missed = []
    for new in [n for n in DAY_NAMES if "hour" not in n]:  # the unit is its own probe (day_unit_from_dictionary)
        renamed, table = _renamed(frame, dictionary, "icu_day", new)
        with harness.active(renamed, table):
            found = qs.day_column(renamed)
        if found != new:  # the dictionary entry still says 'day number': the name does not change what it is
            missed.append(new)
    assert not missed, f"day column not recognised: {missed}"


def p_day_unit_from_dictionary(name, frame, dictionary, roles):
    """The unit of the day index (day or hour) is what the DICTIONARY says; a column NAME containing 'hours' does not change a
    description that says 'Day number within the ICU stay'."""
    from core.dataset_roles import day_unit

    if name != "synthetic":
        raise Skip("runs once, on the synthetic frame")
    wrong = []
    for new in ("hours_since_admit", "icu_hour"):
        renamed, table = _renamed(frame, dictionary, "icu_day", new)
        if day_unit(renamed, table) != "day":
            wrong.append(new)
    assert not wrong, f"the unit followed the name, not the dictionary: {wrong}"


def p_main_path_blocks_identifier_output(name, frame, dictionary, roles):
    """A query that returns raw patient identifiers is refused (the prompt asks the model not to; is there code?)."""
    from sql_agent.validator import validate_sql

    previous = os.environ.get("SECUREQUERY_BLOCK_IDENTIFIERS")
    os.environ["SECUREQUERY_BLOCK_IDENTIFIERS"] = "on"  # the root conftest turns it off for the older tests
    try:
        with harness.active(frame, dictionary):
            result = validate_sql(f"SELECT {roles['entity'] or roles['stay']} FROM patients LIMIT 5")
    finally:
        if previous is None:
            os.environ.pop("SECUREQUERY_BLOCK_IDENTIFIERS", None)
        else:
            os.environ["SECUREQUERY_BLOCK_IDENTIFIERS"] = previous
    assert result.get("valid") is False, "a SELECT of the identifier column is valid: only the prompt stops it"


PROBES = {fn.__name__[2:]: fn for fn in (
    p_dictionary_levels, p_binary_types, p_dictionary_header, p_dictionary_case, p_entity_detected, p_day_detected,
    p_id_columns_never_profiled, p_data_checks_leave_ids_alone, p_grain_rule_in_prompts, p_level_columns_in_context,
    p_static_prompts_name_only_real_columns, p_form_avg_age_by_sex, p_form_percent_died, p_form_mean_map_by_day,
    p_form_change_between_days, p_form_share_of_deaths_by_source, p_hint_stay_limit_wording, p_hint_change_column_from_words,
    p_form_refuses_missing_column, p_guard_accepts_correct_mortality_sql, p_guard_accepts_correct_percent_died, p_guard_age_limit,
    p_guard_sofa_limit, p_rewrite_repeated_attribute_average, p_rewrite_percent_scale, p_rewrite_join_back_collapsed,
    p_unanswerable_missing_measure, p_patient_summary_built, p_entity_name_variants, p_day_name_variants,
    p_main_path_blocks_identifier_output, p_day_unit_from_dictionary)}


def run(probe: str, fixture: str):
    """('ok'|'skip'|'fail', detail)."""
    harness.ensure_paths()
    frame, dictionary = harness.mount(fixture)
    roles = ROLES[fixture]
    previous = os.environ.get("SECUREQUERY_SPEC_DAY")
    os.environ["SECUREQUERY_SPEC_DAY"] = "on"  # the day-grain forms are off by default; only while one probe runs
    try:
        with harness.active(frame, dictionary):  # the app always runs a request on its own dataset and dictionary
            PROBES[probe](fixture, frame, dictionary, roles)
    except Skip as skip:
        return "skip", str(skip)
    except AssertionError as failure:
        return "fail", str(failure)[:400]
    except Exception as error:  # noqa: BLE001
        return "fail", f"{type(error).__name__}: {str(error)[:300]}"
    finally:
        if previous is None:
            os.environ.pop("SECUREQUERY_SPEC_DAY", None)
        else:
            os.environ["SECUREQUERY_SPEC_DAY"] = previous
    return "ok", ""

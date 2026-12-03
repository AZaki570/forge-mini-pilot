from forge.brief import build_brief, dataset_facts, level_groups


def test_brief_states_size_and_rules(df, columns):
    brief = build_brief(df, columns)
    assert "413 rows" in brief
    assert "100 patients" in brief
    assert "COUNTING RULES" in brief
    assert "age_years" in brief


def test_brief_contains_no_patient_rows(df, columns):
    brief = build_brief(df, columns)
    first_row = ",".join(str(value) for value in df.iloc[0])
    assert first_row not in brief
    assert df.head(1).to_csv(index=False, header=False).strip() not in brief
    leaked_dates = [day for day in df["calendar_date"].unique() if day in brief]
    assert leaked_dates == []


def test_dataset_facts(df, columns):
    facts = dataset_facts(df, columns)
    assert facts["n_rows"] == 413
    assert facts["n_patients"] == 100
    assert facts["ranges"]["age_years"] == (18.0, 95.0)
    assert facts["id_columns"] == {"patient_id", "icu_visit_id"}


def test_dataset_facts_counts_stays(df, columns):
    assert dataset_facts(df, columns)["n_stays"] == 100


def test_counting_rules_define_n_bands_and_stays(df, columns):
    brief = build_brief(df, columns)
    for needed in ["recorded value", "18-29", "65+", "icu_visit_id", "single value"]:
        assert needed in brief


def test_brief_states_grain_from_the_data(df, columns):
    brief = build_brief(df, columns)
    assert "413 rows for 100 patients" in brief
    assert "Each row is ONE patient on ONE ICU day" in brief
    assert "Never count rows as patients" in brief


def test_brief_for_one_row_per_patient_data(df, columns):
    brief = build_brief(df.drop_duplicates("patient_id"), columns)
    assert "Each row is ONE patient." in brief
    assert "Never count rows as patients" not in brief


def test_level_groups_split_patient_visit_and_day(columns):
    groups = level_groups(columns)
    assert "age_years" in groups["patient"]
    assert "in_hospital_death" in groups["visit"]  # one value per ICU stay, not per patient
    assert "icu_length_of_stay_days" in groups["visit"]
    assert "lowest_gcs" in groups["day"]
    assert groups["patient"] == sorted(groups["patient"])
    assert not set(groups["patient"]) & set(groups["visit"])
    assert not (set(groups["patient"]) | set(groups["visit"])) & set(groups["day"])


def test_brief_lists_patient_level_columns(df, columns):
    brief = build_brief(df, columns)
    assert "PATIENT-LEVEL COLUMNS (same on every row of a patient; deduplicate by patient_id before averaging):" in brief
    assert "VISIT-LEVEL COLUMNS (same on every row of an ICU stay; deduplicate by icu_visit_id before averaging):" in brief
    assert "DAY-LEVEL COLUMNS (one value per ICU day):" in brief


def test_notes_added_when_configured(df, columns, tmp_path, monkeypatch):
    notes = tmp_path / "notes.txt"
    notes.write_text("CarpeDiem: patients on mechanical ventilation in the Northwestern ICU, 2018-2022.")
    monkeypatch.setenv("DATASET_NOTES_PATH", str(notes))
    brief = build_brief(df, columns)
    assert "DATASET NOTES" in brief
    assert "Northwestern ICU, 2018-2022" in brief


def test_notes_capped_at_4000_chars(df, columns, tmp_path, monkeypatch):
    notes = tmp_path / "notes.txt"
    notes.write_text("x" * 5000)
    monkeypatch.setenv("DATASET_NOTES_PATH", str(notes))
    assert "x" * 4000 in build_brief(df, columns)
    assert "x" * 4001 not in build_brief(df, columns)


def test_no_notes_when_unset(df, columns, monkeypatch):
    monkeypatch.delenv("DATASET_NOTES_PATH", raising=False)
    assert "DATASET NOTES" not in build_brief(df, columns)


def test_missing_notes_file_is_ignored(df, columns, tmp_path, monkeypatch):
    monkeypatch.setenv("DATASET_NOTES_PATH", str(tmp_path / "missing.txt"))
    assert "DATASET NOTES" not in build_brief(df, columns)

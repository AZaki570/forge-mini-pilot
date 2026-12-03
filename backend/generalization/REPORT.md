# Generalisation audit: how much of the system is tied to the synthetic ICU dataset

Written by a read-only audit (no app code was changed). Evidence is reproducible:

```bash
PYTHONPATH=backend:. uv run --with-requirements requirements.txt python backend/generalization/make_fixtures.py   # fixtures
PYTHONPATH=backend:. uv run --with-requirements requirements.txt python backend/generalization/inventory.py       # inventory
PYTHONPATH=backend:. uv run --with-requirements requirements.txt --with pytest python -m pytest backend/generalization -q
```

Scope agreed with the user: the datasets will still be ICU data, so ICU/clinical **vocabulary** in wording cues ("ventilat",
"vasopressor", "SOFA", "mortality", "died", "lactate" ...) is acceptable language. What must not be hard-coded is **column
names, units and the exact grain / level assumptions**.

## 1. Counts (static inventory, `inventory.py`, 973 hits in backend/ and forge/ app code, tests and the dev bank excluded)

| class | hits | meaning |
|---|---|---|
| (A) harmless | 503 | docstrings and comments naming the synthetic columns, plus the fixed table alias `patients` (the app always mounts the data under that name) |
| (B) prompt / doc examples | 245 | long strings sent to a model: examples and rules that name synthetic columns. Harmless as examples, but see C3 where the text is an INSTRUCTION |
| (C) code that drives logic | 190 | short literals in code and regexes: column names (173 incl. regex), level words (38), unit tokens (14). Reviewed by hand they collapse into the ~10 clusters of section 3 |

Where the (C) hits sit: `llm_checker/agent.py` 136, `sql_agent/prefetched_context.py` 20, `query_spec.py` 10, `sql_agent/validator/binder.py` 5,
`forge/agents.py` 5, `validator/semantic.py` 3, `forge/brief.py` 3, `tools/schema.py` 2, `forge/prep.py` 2. Most frequent
literals: `patient_id` 39, `icu_day` 32, `in_hospital_death` 22, `icu_visit_id` 14, `sex` 7. `backend/verification/gold_sql.py`
(benchmark gold SQL for the synthetic data) is excluded from the (C) count on purpose: it is a fixture.

`query_spec.py` itself is mostly dataset-agnostic: it resolves columns from the frame and the dictionary and detects the entity
and day columns from names and data (a recent change added `_ENTITY_PATTERNS` and `_DAY_NAME`). The coupling is in the checker's
guards, the prompts, and the dictionary import.

## 2. Dictionary format assumptions (what the app expects of an uploaded dictionary)

`api/main.py::_dictionary_frame` normalises an upload to `variable, level, type, units_or_values, description`:

* The name column must be called **`variable`** (after lower-casing and spaces to underscores). `name`, `column`, `column_name`,
  `field`, `variable_name` are rejected with `Dictionary CSV must include a "variable" column`.
* **`level`** is copied as written, empty becomes `Unspecified`. Downstream code compares against the exact words
  `Patient`, `Visit`, `Day` (`levels.get(c) == "Day"` and the like, 38 places) or lower-cases them to `patient`, `visit`, `day`
  (`prefetched_context._level_columns`, `patient_summary._levels`). Any other word (`static`, `stay`, `daily`, `time-varying`,
  `encounter`) or no level at all silently disables every level-based guard.
* **`type`** is mapped only from `continuous|float|numeric`, `integer|categorical|binary|date|string`. `int`, `binary flag`, `flag`,
  `category`, `text`, `bool` fall back to the pandas dtype, so a 0/1 column is `numeric`, never `binary`.
* **Name spelling** is kept as the dictionary writes it. A dictionary row `MAP_min` for the data column `map_min` is an orphan: the
  real column gets a stub row (`No data dictionary entry was supplied`) and loses its description.
* `description` falls back to `label`; `pct_missing`, `unit`, `reference_range` are optional.

## 3. Ranked (C) list: logic that breaks or silently misbehaves on a different dataset

Ranked by blast radius. "Probe" names the failing probe(s) in `backend/generalization/probes.py`.

**C1. Dictionary import does not normalise (HIGH, whole-system).** `api/main.py:298-375`. Header `variable` only; level words not
canonicalised and not inferred from the data; type words not canonicalised, 0/1 columns never `binary`; names matched case-sensitively.
Effect: an upload with a real-world dictionary either fails outright or mounts with every level-based guard blind (C2), no
`ever_<flag>` / `days_<flag>` in the patient summary (flags are found by type `binary`), no patient-level column list in the prompt,
wording-to-column resolution lost for sloppy-case names. Probes: `dictionary_levels`, `binary_types`, `dictionary_header`,
`dictionary_case`, `level_columns_in_context`, `patient_summary_built`, `hint_change_column_from_words`.
*Fix:* one `normalize_dictionary(frame, raw)` (header aliases; case-insensitive match to the data's spelling; level synonyms
`static|patient|subject|demographic` to Patient, `stay|visit|encounter|admission` to Visit, `daily|day|time-varying|per day|hourly`
to Day; when the level is missing or unknown INFER it from the data: constant within the entity means Patient/Visit, varies means Day;
type synonyms and data-derived `binary` for 0/1 columns).

**C2. Checker guards and rewrites name columns literally (HIGH).** `llm_checker/agent.py` (136 hits): `in_hospital_death` (lines 325,
845-941, 1075, 1111, 1360-1364, 2897-2907, 3148-3183), `patient_id` (about 35 lines: 109-111, 197, 206, 569, 1236-1239, 1295-1302, 2353,
2799, 2870-3112), `icu_visit_id` (288, 1206, 1272, 2979), `icu_day` (420-469, 502-504, 579, 652-659, 1139, 1733, 1759, 2447, 2572-2684,
2764, 3116-3200), the population limits `icu_length_of_stay_days` / `age_years` / `admission_sofa_score` (709-723), `_FLAG_COHORT_WORDS`
(790) and `_TREATMENT_COLUMNS` (1008) (ventilat to `mechanical_ventilation`, vasopressor to `vasopressor_use`), `_MEASURE_LEXICON`
(215-222), and the `levels.get(...) == "Day"` family (37 lines). Observed on the fixtures:
 * on MIMIC-style and stay-grain data the **mortality guard rejects every correct query that mentions death**: "The question asks
   about death, but SQL never uses the documented in_hospital_death outcome", a demand no model can satisfy (3 retries wasted, then a
   failed run);
 * the **patient-percentage guard fires falsely** ("The numerator counts repeated patient-day rows ...") because the levels are not
   Patient/Visit/Day;
 * **`apply_percent_scale` does not scale** a rate computed from the dataset's own outcome flag (the flag is not recognised: `_binary_columns`, line 1566, reads the dictionary type `binary`, which C1 never produces for `flag` / `binary flag`);
 * the **join-back fan-out passes silently**: neither flagged nor rewritten;
 * on a dataset **without SOFA** the population-limit guard demands "Apply that condition (>= 8)" for a column that does not exist.
 Probes: `guard_accepts_correct_mortality_sql`, `guard_accepts_correct_percent_died`, `guard_age_limit`, `guard_sofa_limit`,
 `rewrite_percent_scale`, `rewrite_join_back_collapsed`.
*Fix:* resolve once per dataset a `Roles` object (entity, stay, day, outcome/death flag, vent flag, vasopressor flag, age, ICU length of
stay), from names AND dictionary descriptions AND data tests (0/1, constant within entity, increments within entity), and give it to every
guard and rewrite instead of literals. A guard whose role is unresolved SKIPS (never demands). Measure-lexicon entries should resolve to
columns by description match, not by a fixed column list.

**C3. Instruction text and grain notes use literal names (HIGH).** `sql_agent/prefetched_context.py:90-108` (`_grain_note`: keys on
`patient_id` and `icu_visit_id`, so for `subject_id` data the **strict "a row is a day, not a person" rule is replaced by a generic
sentence**), `llm_checker/agent.py:106-118` (`_row_grain`, same), `prefetched_context.py:123` (`_level_columns` removes the literals),
`prefetched_context.py:44-53` (alias map: `age` to `age_years`, `patient` to `patient_id`), `shared_context.py` (ROW_GRAIN,
CHECKER_ROW_GRAIN, COUNTING_RULES, CHECKER_COUNTING_RULES: about 40 mentions of `patient_id`, `icu_day`, `icu_visit_id`, `sex`),
`llm_checker/agent.py` GENERATE and REVIEW (`in_hospital_death`, `highest_temp_c`, `bmi` ...), `sql_agent/prompts/sql_agent.md` (26 hits).
Probe `static_prompts_name_only_real_columns` lists, per prompt, the columns named that the dataset does not have (for MIMIC-style data:
`patient_id`, `icu_day`, `icu_visit_id`, `sex` in every counting rule). The instruction "use COUNT(DISTINCT patient_id)" is wrong text
for a dataset whose id is `subject_id`. Probes: `grain_rule_in_prompts`, `level_columns_in_context`.
*Fix:* template the instructions with `{entity}`, `{day}`, `{stay}`, `{table}` filled from the roles; derive the alias map from
dictionary descriptions; keep recipe skeleton placeholders.

**C4. Identifier and day-column detection misses real-world names (HIGH).** `query_spec._ENTITY_PATTERNS` and `_DAY_NAME`.
Entity: `anonymized_id` falls back to the stay id (or to None when there is none); `record_id`,
`person_uuid`, `study_id`, `mrn_hash` the same. Day: `day_of_stay`, `days_since_admit`, `hours_since_admit`, `icu_hour`, `time_idx`,
`chartday`, `dayofstay`, `dos` are not found, so every day-grain form (change between days, consecutive runs, trends) is refused and
the patient summary is not built. Hard-coded id sets elsewhere: `forge/brief.py:31` (`PATIENT_ID`: referee facts `n_patients` /
`n_stays` become the row count), `forge/prep.py:16` (`ID_COLUMNS`), `tools/schema.py:155` (the profile hides values for these two
names; `_looks_like_identifier` covers the rest). Probes: `entity_name_variants`, `day_name_variants`, `day_detected` (hours index).
*Fix:* detect the entity by dictionary description ("identifier of the patient") and data (one value repeated across rows, text or
integer, name contains id/ref/key/uuid/hash), the day by increments (integers 1..n per entity, or hours/24) and descriptions;
unit-convert an hours index or refuse cleanly.

**C5. No code-level refusal to return raw identifiers on the main path (HIGH, privacy; true on the synthetic data too).**
`sql_agent/validator/safety.py` accepts `SELECT <id> FROM patients LIMIT 5` (`validate_sql` valid=True on every fixture). Only the
prompt says "never return identifying information"; the one code check (`forge/sql.py:98-105`) belongs to the experimental forge pipeline
and lists two literal names. Probe: `main_path_blocks_identifier_output` fails on every fixture including the synthetic one.
*Fix:* a safety rule driven by the detected identifier roles (entity, stay, hospital admission): a projection of an identifier column is
rejected unless it sits inside COUNT / COUNT(DISTINCT).

**C6. Missing-column handling (MEDIUM).** The form route and the validator refuse cleanly (probes `form_refuses_missing_column`,
`unanswerable_missing_measure` pass), but no preflight tells the user "this dataset has no SOFA score" before the models are asked;
the model writes SQL, hits a semantic error and retries, or the population-limit guard demands the missing column (C2).
*Fix:* a preflight that resolves the question's named measures (SOFA, Charlson, discharge location, vasopressor) against the dictionary
and answers "this dataset has no <x> column" when none matches; every guard that needs a role skips when the role is missing.

**C7. Units (LOW, nothing hard-coded found).** No unit conversion exists or is assumed: a question's numbers are used as given, so
"temperature above 38" over a Fahrenheit column, or "SpO2 below 90" over a 0-1 fraction, returns a wrong answer silently. The dictionary's
`units_or_values` IS shown to the models (prefetched context), which is the only protection. `forge/prep.py` data checks (sentinels
999 ..., IQR outliers on the high side) do not use units. *Fix (optional):* a unit note in the form prompt and a refusal when a numeric
threshold in the question carries a unit that differs from the column's unit (needs the question parsed for a unit word).

**C8. Table name `patients` (A, harmless).** The data is always mounted as `patients` (`TABLE_NAME`); it appears in prompts and
error messages and `viz_agent/codegen.py`. Cosmetic for non-patient data, not a failure.

## 4. What already works on the alien datasets (probes that pass on MIMIC-style data)

* The form route compiles and the pandas twin agrees for average by group, percent of patients, share of a subset and (daily data
  with a day number) mean by day and change between two days, with different names (`form_*` probes).
* The stay-length wording ("at least three days") resolves the dataset's own stay column (`hint_stay_limit_wording`).
* Entity detection for `subject_id`, `stay_id`, `hadm_id`; day detection for `icu_day_num`, `hospital_day`, `daynum`, `day_number`.
* The validator repairs "average of a patient attribute over daily rows" from the data, not from the levels, so it works with unknown
  level words; `fix_repeated_attributes` and the `repeated_attributes` rewrite pass.
* A form that names a missing column is refused cleanly (DoesNotFit), and the validator returns a readable semantic error.
* Identifier columns are never value-profiled (`_looks_like_identifier`), and the upload data checks do not ask about ids.
* The per-dataset enum form (column names restricted to the dataset's columns) works with any names.

## 5. Probe results (`backend/generalization/probes.py`)

Fixtures (`make_fixtures.py`, derived from the synthetic data so every question has a pandas truth):
`mimic_daily` (MIMIC-style names, F temperature, 0-1 SpO2, litres of urine, sloppy dictionary), `mimic_hours` (same, day index
`hours_since_admit`), `stay_grain` (one row per stay, no level column, no units column, stay id only), `lacking` (synthetic names
without SOFA, Charlson, discharge location, vasopressor and hospital LOS). Dictionary variants with a `column_name` / `name`
header are written for the import probe. Totals: 87 pass, 51 fail (all listed as known gaps), 17 skipped (probe does not apply).

| probe | synthetic | mimic_daily | mimic_hours | stay_grain | lacking |
|---|---|---|---|---|---|
| dictionary_levels | pass | FAIL | FAIL | FAIL | pass |
| binary_types | pass | FAIL | FAIL | FAIL | pass |
| dictionary_header | - | FAIL | - | FAIL | - |
| dictionary_case | pass | FAIL | FAIL | pass | pass |
| entity_detected | pass | pass | pass | pass | pass |
| day_detected | pass | pass | FAIL | pass | pass |
| id_columns_never_profiled | pass | pass | pass | pass | pass |
| data_checks_leave_ids_alone | pass | pass | pass | pass | pass |
| grain_rule_in_prompts | pass | FAIL | FAIL | FAIL | pass |
| level_columns_in_context | pass | FAIL | FAIL | FAIL | pass |
| static_prompts_name_only_real_columns | pass | FAIL | FAIL | FAIL | pass |
| form_avg_age_by_sex | pass | pass | pass | pass | pass |
| form_percent_died | pass | pass | pass | pass | pass |
| form_mean_map_by_day | pass | pass | FAIL | - | pass |
| form_change_between_days | pass | pass | FAIL | - | pass |
| form_share_of_deaths_by_source | pass | pass | pass | pass | pass |
| hint_stay_limit_wording | pass | pass | pass | pass | pass |
| hint_change_column_from_words | pass | FAIL | FAIL | - | pass |
| form_refuses_missing_column | pass | pass | pass | pass | pass |
| guard_accepts_correct_mortality_sql | pass | FAIL | FAIL | FAIL | pass |
| guard_accepts_correct_percent_died | pass | FAIL | FAIL | FAIL | pass |
| guard_age_limit | pass | FAIL | FAIL | FAIL | pass |
| guard_sofa_limit | pass | FAIL | FAIL | FAIL | FAIL |
| rewrite_repeated_attribute_average | pass | pass | pass | - | pass |
| rewrite_percent_scale | pass | FAIL | FAIL | FAIL | pass |
| rewrite_join_back_collapsed | pass | FAIL | FAIL | - | pass |
| unanswerable_missing_measure | pass | pass | pass | pass | pass |
| patient_summary_built | pass | FAIL | FAIL | - | pass |
| entity_name_variants | FAIL | - | - | - | - |
| day_name_variants | FAIL | - | - | - | - |
| main_path_blocks_identifier_output | FAIL | FAIL | FAIL | FAIL | FAIL |

`pass` = the piece behaves correctly; `FAIL` = known gap (an xfail in `test_probe.py`, id `<probe>|<fixture>` in `gaps.py`); `-` = does not apply.
Remove the entry from `gaps.py` when a fix turns a probe green.

## 6. Proposed file-disjoint split of the fixes for three forks

Shared interface (agree first, tiny): `backend/core/dataset_roles.py` with `roles_for(frame, dictionary) -> Roles` (dataclass: `entity, stay,
day, outcome, vent, pressor, age, los, sex` each `str | None`, plus `daily_columns`, `patient_columns` as data-derived sets) and
`normalize_dictionary(frame, raw) -> DataFrame`. Fork 1 writes it first (small); forks 2 and 3 import it.

1. **Fork 1: foundation (dictionary and roles).** Owns `backend/core/dataset_roles.py` (new), `backend/api/main.py` (`_dictionary_frame` only),
   `forge/prep.py`, `forge/brief.py`, `backend/sql_agent/tools/schema.py`, `backend/question/query_spec.py` (`_ENTITY_PATTERNS`, `_DAY_NAME`,
   `entity_column`, `day_column`), `backend/core/patient_summary.py`. Fixes C1, C4, parts of C6. Flips: `dictionary_*`, `binary_types`,
   `entity_name_variants`, `day_name_variants`, `day_detected`, `patient_summary_built`, `hint_change_column_from_words`.
2. **Fork 2: checker guards and rewrites.** Owns `backend/llm_checker/agent.py`, `backend/question/recipes.py`. Fixes C2 and the missing-role
   skip rule of C6: every literal becomes `roles.*`; guards skip when a role is None. Flips: `guard_*`, `rewrite_percent_scale`,
   `rewrite_join_back_collapsed`.
3. **Fork 3: prompts, writer side and safety.** Owns `backend/core/shared_context.py`, `backend/sql_agent/prefetched_context.py`,
   `backend/sql_agent/prompts/sql_agent.md`, `backend/sql_agent/validator/safety.py`, `backend/sql_agent/workflow.py`. Fixes C3, C5 and the
   preflight "dataset has no <x> column" of C6. Flips: `grain_rule_in_prompts`, `level_columns_in_context`,
   `static_prompts_name_only_real_columns`, `main_path_blocks_identifier_output`.

Order: fork 1 first (or at least the `roles` module), then forks 2 and 3 in parallel; then rerun the probe suite and the held-out
set on the renamed fixtures with the form route (a live Gemma run on `mimic_daily` is the end-to-end proof).

## Roles API

**The only allowed way to ask what a column means.** Code must not decide a column's meaning from its name or from its data.
The data dictionary exists to explain columns; `backend/core/dataset_roles.py` reads it and nothing else.

```python
from dataset_roles import column_info, level_of, is_binary, is_patient_level, is_visit_level, is_daily
column_info(name)  -> {level, type, type_source, description, units_or_values, role}   # role None when no role fits
level_of(name)     -> "Patient" | "Visit" | "Day" | None
is_binary(name)    -> True | False | None      # None = dictionary does not say
is_patient_level(name) / is_visit_level(name) / is_daily(name) -> True | False | None
roles_for(frame, dictionary=None) -> Roles      # role -> column or None; .notes (why None), .day_unit, .name_only
find_role(role, frame, dictionary=None); current_roles(); entity_column(); stay_column(); day_column(); day_unit()
identifier_columns(frame, dictionary=None); levels_for(...); column_type(column, frame, dictionary) -> (type, source)
```

With no frame/dictionary argument the functions read the active dataset.

### Contract
- Dictionary only: description, units_or_values, declared type, stated level. Variable name is NOT evidence when a dictionary exists;
  names are used only when there is no dictionary at all (`Roles.name_only`).
- Data supplies column names and, when the dictionary declares no type, the storage dtype (labelled `type_source="storage"`).
- Level `Unspecified`/missing means unknown: `None`, never inferred from repetition in the data.
- When the dictionary does not say, the answer is `None` plus a note saying WHY (`Roles.notes`, shown at mount as `dictionary_notes`).
- Roles: entity, stay, day, outcome_death, icu_los, hospital_los, ventilation, vasopressor, severity_score, comorbidity_index,
  discharge_location, diagnosis_category, age, sex. `day_unit` is `day` or `hour`.

### Import (small, no second path)
The web app maps the dictionary columns. The backend only translates level words (`static`, `stay`, `daily`, ...) and type words
(`int`, `bool`, `category`, ...) to the code's vocabulary, matches dictionary rows to data columns ignoring case/punctuation
(`MAP_min` -> `map_min`), and notes what the dictionary does not say (`backend/core/dictionary_import.py`).

### Fixture resolutions
| fixture | entity | stay | day | notes |
|---|---|---|---|---|
| synthetic | patient_id | icu_visit_id | icu_day | all 14 roles |
| mimic_daily | described id | stay id | day | hospital_los None (undescribed) |
| mimic_hours | described id | stay id | hours_since_admit (unit hour) | |
| stay_grain | None (only a stay id described) | stay_id | None | comorbidity None |
| lacking | per what the dictionary says | | | roles absent when undescribed |
| misleading | pt_ref | stay_ref | seq | names/data point the wrong way: `day_count` is stay length, `vent` is a hernia, `flag_x` is death, `sofa_total` is billing, `home_unit` Patient though varying, `site_code` Day though constant |

### Enforcement
`backend/tests/test_dataset_roles.py` tests every fixture incl. `misleading`. `backend/tests/test_dictionary_contract.py` scans app code for
banned patterns (nunique-based level/constant-ness, 0/1 detection from data, regexes over column names, literals equal to a synthetic
column name). The allowlist `backend/generalization/known_violations.py` is now EMPTY: any violation fails the test. A line that is a statistical
threshold or text of generated code (not a decision about what a column means) may carry `# statistics, not meaning` or
`# generated code, not meaning`; wording regexes are tagged `# language cue, not a column name`.


## Status summary (after the burn-down)

**Dictionary-driven now.** What a column is (level, type, binary flag, identifier, day index and its unit, death outcome, stay
length, age, treatment flags, severity score ...) comes from the dictionary through `dataset_roles`; the form route, the
checker's guards and rewrites, the validator repairs, the prompts' grain and counting rules (built at runtime for the dataset's own
identifier, stay and day columns), the identifier-output rule and the missing-column preflight all use it. When the dictionary does
not say, the answer is None with a note and the piece skips or refuses; nothing is inferred from names or data statistics. The
static contract scan reports 0 violations, and tests run the same questions on the renamed, MIMIC-style, hourly, stay-only,
lacking-columns and misleading fixtures.

**Language cues only (acceptable).** Clinical wording regexes (died / survived, improve / worsen word lists, "ICU stay", "SOFA",
"ventilated", band and comparison phrases) and the synonym sets used to match a question's words against dictionary descriptions.

**Still dataset-grain-specific (by design, documented).**
- Patient-level means the dictionary says Patient or Visit; Day means a row-varying column; a column with no stated level is
  refused for level-dependent shapes.
- The compiled SQL names the table `patients` (the name the app gives every mounted table).
- The day index is an integer index. A dictionary that describes an hourly index gives no day number: day-window shapes refuse
  clearly (see Open gaps).
- Result labels such as `mortality_rate` / `patient_count` are fixed English concept labels (not column names).

## Open gaps (the only expected failures left; `gaps.py`)

| Probe | Fixture | Why it is still a gap | Owner | One-line proposal |
|---|---|---|---|---|
| form_mean_map_by_day, form_change_between_days, hint_change_column_from_words | mimic_hours | An hourly day index is not a day number; the form refuses day-window shapes on it (clear message, no wrong answer). | backend/question/query_spec.py | Convert 'first N days' / 'day A to B' to hour windows with `day_unit()` and bucket hours into days for a by-day group. |
| day_unit_from_dictionary | synthetic | `dataset_roles._day_unit` reads the column NAME ('hours_since_admit' -> hour) even when the dictionary describes a day number. | backend/core/dataset_roles.py | Use the description and values only when a dictionary exists; the name only when there is no dictionary. |

Fixed or re-specified during triage: the dictionary-level and level-column probes now assert the contract (no level stated =>
nothing guessed); the day / entity name-variant probes now rename the column in the dictionary too and check it is found from the
dictionary; the hourly-index probes assert the documented refusal; the SOFA probe on a dataset without a score asserts the
preflight message; the identifier-output probe turns the rule on for its run (the root conftest switches it off for the older
tests); the 14 expected-failures that now pass were removed.

## Leftovers found outside the files this pass owns
- `backend/core/dataset_roles.py` `_day_unit`: the unit follows the column name (see Open gaps).
- `backend/sql_agent/validator/binder.py:155,232`: error-message TEXT names `patient_id` and `icu_day` ("in a step grouped by
  patient_id", "PARTITION BY patient_id ORDER BY icu_day"); it should interpolate the dataset's entity and day columns.
- The viz stage is not bound to the dataset: `backend/viz_agent/profile.py` now decides time axes from the result's own types and,
  when the caller passes `time_columns=dictionary_time_columns(frame, dictionary)`, from the dictionary. `backend/viz_agent/agent.py`
  should pass it (`mounted.frame` and its dictionary) to `build_profile` and `is_simple_shape`; until then a numeric day axis such as
  the day index is not recognised as a time axis by the rule-based chart shortcut (the model chart call is used instead).

"""Expected failures of the generalisation probes (see probes.py). Each is a REAL, known gap: remove its entry when a fix lands.
Ids are "<probe>|<fixture>". Everything else passes, and the rest of the original audit's gaps were fixed or became probes of the
dictionary-first contract (see REPORT.md, 'Open gaps')."""

KNOWN_GAPS = {
    # An hourly day index is not a day number: the form route refuses day-window shapes on it (by design, clearly, instead of
    # mixing hours with days). Supporting it means converting a 'first N days' window to hours using day_unit().
    "form_mean_map_by_day|mimic_hours": "DoesNotFit: an hourly index cannot be a group by day (needs hour bucketing)",
    "form_change_between_days|mimic_hours": "DoesNotFit: a change between ICU days needs a day number; the index is hourly",
    "hint_change_column_from_words|mimic_hours": "DoesNotFit: day wording on an hourly index is refused (needs the hour conversion)",
    # backend/core/dataset_roles.py `_day_unit` reads the column NAME as evidence of the unit ('hours_since_admit' -> hour) even when
    # the dictionary describes a day number. One-line fix: use the description and values only when a dictionary exists.
    "day_unit_from_dictionary|synthetic": "dataset_roles._day_unit followed the column name ('hours_since_admit'), not the dictionary",
}

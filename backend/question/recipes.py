"""Question-shape recipes: short, proven SQL patterns added to a prompt only when the question looks like one.

Why: a small model writes the right SQL much more often when it is shown the pattern, but a pattern that sits in every
prompt costs tokens on every call. Plain code matches the question's wording against each recipe's cue words and adds
at most two recipes. The SQL agent and the independent checker get differently written versions of the same recipe, so
a slip in one wording is unlikely to be repeated in the other. Skeletons use <placeholders> for dictionary columns; the
tests fill them in and run every skeleton on the synthetic data, so a recipe that does not execute cannot ship.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

try:
    from core import dataset_roles as _dataset_roles
except ImportError:  # pragma: no cover - imported as backend.recipes
    from backend.core import dataset_roles as _dataset_roles

MAX_RECIPES = 2


@dataclass(frozen=True)
class Recipe:
    """A worked pattern for one kind of question: the wording that triggers it, plus a rule and example SQL for the
    writer and for the checker, kept alike so both reach the same answer.
    """
    name: str
    cues: re.Pattern
    writer_rule: str
    writer_sql: str
    checker_rule: str
    checker_sql: str


def _cue(*patterns: str) -> re.Pattern:
    return re.compile("|".join(f"(?:{p})" for p in patterns), re.IGNORECASE)


RECIPES: tuple[Recipe, ...] = (
    Recipe(
        name="histogram_bins",
        cues=_cue(
            r"\bhistograms?\b",
            r"\bdistributions?\b[^.?]{0,60}\bbins?\b",
            r"\bbins?\b[^.?]{0,40}\b(?:of|as|every|each)\s+\d+",
            r"\bin (?:bins|bands|groups) of \d+",
        ),
        writer_rule=(
            "A histogram or a distribution in bins of a given width: ONE ROW PER BIN (many rows, never one), each with the "
            "bin as a label and the count of patients in it. First make one row per patient (a patient attribute such as "
            "age is taken once per patient with MAX), then bin it with FLOOR(value / width) * width, then COUNT(*) per bin "
            "and ORDER BY the bin start. Label the bin with its start and end (20-29), never with the count of rows. Use "
            "the width the person gave; empty bins may be left out."
        ),
        writer_sql=(
            "WITH p AS (SELECT <entity>, MAX(<age>) AS v FROM patients GROUP BY <entity>),\n"
            "b AS (SELECT FLOOR(v / 10) * 10 AS lo FROM p WHERE v IS NOT NULL)\n"
            "SELECT CAST(lo AS INTEGER) || '-' || CAST(lo + 9 AS INTEGER) AS age_range, COUNT(*) AS patients\n"
            "FROM b GROUP BY lo ORDER BY lo"
        ),
        checker_rule=(
            "Histogram in bins of a stated width. Step 1: one row per patient with the value (MAX of the patient's rows). "
            "Step 2: assign each patient to a bin by integer division (value // width) * width. Step 3: count patients "
            "per bin and list every occupied bin in order, one row each, with the bin's start and end as the label. The "
            "answer has one row per bin, so it normally has several rows."
        ),
        checker_sql=(
            "SELECT (v // 10) * 10 AS bin_start, ((v // 10) * 10) || '-' || ((v // 10) * 10 + 9) AS bin_label,\n"
            "  COUNT(*) AS n_patients\n"
            "FROM (SELECT <entity>, CAST(MAX(<age>) AS INTEGER) AS v FROM patients GROUP BY <entity>) AS t\n"
            "WHERE v IS NOT NULL GROUP BY 1, 2 ORDER BY 1"
        ),
    ),
    Recipe(
        name="change_between_days",
        cues=_cue(
            r"between (?:icu )?day \d+ and (?:icu )?day \d+",
            r"from (?:icu )?day \d+ to (?:icu )?day \d+",
            r"\b(?:decreased|increased|dropped|fell|rose|declined|reduced|worsened) by at least",
            r"compare (?:these|those) patients (?:against|with|to) patients who did not",
        ),
        writer_rule=(
            "A change between two days: per patient take each named day's value with MAX(CASE WHEN <day> = N THEN col "
            "END), then subtract in the direction the words give (a fall is earlier minus later: d1 - d3 >= 10; a rise is "
            "later minus earlier). Use the dictionary's column exactly, no LAG, no absolute value, no IS NOT NULL in place "
            "of a threshold; a patient missing either day does not meet it. \"Compare against those who did not meet\" "
            "means the met / not-met flag is a SELECT item and a GROUP BY column, so both groups appear; never wrap a "
            "measure in CASE WHEN met THEN ... ELSE NULL. \"Stratify by\" adds a second grouping column (age bands come "
            "from a CASE on the patient's age). Keep age, outcome and scores in the same per-patient step."
        ),
        writer_sql=(
            "WITH p AS (SELECT <entity>, <age>, <death>, <los>, <score>,\n"
            "  MAX(CASE WHEN <day> = 1 THEN <x> END) AS x1, MAX(CASE WHEN <day> = 3 THEN <x> END) AS x3,\n"
            "  MAX(CASE WHEN <day> = 1 THEN <y> END) AS y1, MAX(CASE WHEN <day> = 3 THEN <y> END) AS y3,\n"
            "  MAX(<vent>) AS ever_vent FROM patients GROUP BY ALL),\n"
            "f AS (SELECT *, CASE WHEN x1 - x3 >= 10 AND y3 - y1 >= 0.3 THEN 'Met both' ELSE 'Did not meet both' END AS grp,\n"
            "  CASE WHEN <age> < 40 THEN 'under 40' WHEN <age> < 65 THEN '40-64' ELSE '65+' END AS band\n"
            "  FROM p WHERE <los> >= 3)\n"
            "SELECT grp, band, COUNT(*) AS patients, 100.0 * AVG(<death>) AS mortality_rate, AVG(<score>) AS avg_score,\n"
            "  AVG(<los>) AS avg_los, 100.0 * AVG(ever_vent) AS pct_ventilated\n"
            "FROM f GROUP BY ALL ORDER BY band, grp"
        ),
        checker_rule=(
            "Two-day change criteria. Build ONE row per patient first; each day-specific value is MAX(CASE WHEN <day> = "
            "A THEN col END) with the day inside the CASE (a CASE on IS NOT NULL picks no day). Direction comes from "
            "the verb: fell/decreased = day A minus day B >= N; rose/increased = day B minus day A >= N. A patient "
            "lacking either day does not meet it. Do not self-join the table on two days. When the question sets those "
            "who met the criteria against those who did not, output both groups: the group label is a grouping column and "
            "every measure is a plain AVG per group. Bands such as under 40 / 40-64 / 65+ are a CASE over the patient's "
            "age, used as another grouping column."
        ),
        checker_sql=(
            "WITH per_patient AS (SELECT <entity>, <age>, <death>, <los>, <score>,\n"
            "    MAX(CASE WHEN <day> = 1 THEN <x> END) AS first_x, MAX(CASE WHEN <day> = 3 THEN <x> END) AS third_x,\n"
            "    MAX(CASE WHEN <day> = 1 THEN <y> END) AS first_y, MAX(CASE WHEN <day> = 3 THEN <y> END) AS third_y,\n"
            "    MAX(CASE WHEN <vent> = 1 THEN 1 ELSE 0 END) AS vent_any\n"
            "  FROM patients GROUP BY <entity>, <age>, <death>, <los>, <score>)\n"
            "SELECT CASE WHEN first_x - third_x >= 10 AND third_y - first_y >= 0.3 THEN 'Met' ELSE 'Not met' END AS criteria,\n"
            "  CASE WHEN <age> < 40 THEN 'Under 40' WHEN <age> <= 64 THEN '40-64' ELSE '65 or older' END AS age_group,\n"
            "  COUNT(*) AS n, 100.0 * AVG(<death>) AS mortality, AVG(<score>) AS mean_score, AVG(<los>) AS mean_los,\n"
            "  100.0 * AVG(vent_any) AS vent_pct\n"
            "FROM per_patient WHERE <los> >= 3 GROUP BY 1, 2 ORDER BY 2, 1"
        ),
    ),
    Recipe(
        name="days_count_groups",
        cues=_cue(
            r"(?:total )?number of (?:\w+ )?days",
            r"categori[sz]e (?:them|patients|these)[^.]{0,60}\d+\s*[-–]\s*\d+ days",
            r"\d+\s*[-–]\s*\d+ days,? and \d+ or more",
            r"during (?:the )?(?:\w+ )?days? (?:of|on|with)",
        ),
        writer_rule=(
            "Groups made from a count of days per patient: one per-patient step with SUM(CASE WHEN flag = 1 THEN 1 ELSE 0 "
            "END) AS flag_days (keep only patients with flag_days >= 1 when the question says they had it), then bin "
            "flag_days with a CASE into the stated bands (label each band exactly as the question words it, e.g. '6 or more "
            "days', not '6+ days') and group by the band. A daily measure \"during the flagged "
            "days\" is AVG(CASE WHEN flag = 1 THEN measure END) per patient, averaged again across the group; a "
            "\"also had another treatment on a flagged day\" share is MAX(CASE WHEN flag = 1 AND other = 1 ...) per patient. "
            "\"Average daily value during flagged days\" is AVG(CASE WHEN flag = 1 THEN daily END) per patient, NOT "
            "MAX or MIN of the column over the whole stay. "
            "Outcome and stay length are read once per patient. A second table with a different grouping (for example "
            "survivors by discharge location) is its own query: answer the first and say in assumptions what was left out."
        ),
        writer_sql=(
            "WITH p AS (SELECT <entity>, <death>, <hosp_los>,\n"
            "  SUM(CASE WHEN <flag> = 1 THEN 1 ELSE 0 END) AS flag_days,\n"
            "  AVG(CASE WHEN <flag> = 1 THEN <daily> END) AS daily_on_flag_days,\n"
            "  MAX(CASE WHEN <flag> = 1 AND <other> = 1 THEN 1 ELSE 0 END) AS also_other\n"
            "  FROM patients GROUP BY ALL HAVING SUM(CASE WHEN <flag> = 1 THEN 1 ELSE 0 END) >= 1)\n"
            "SELECT CASE WHEN flag_days <= 2 THEN '1-2 days' WHEN flag_days <= 5 THEN '3-5 days' ELSE '6 or more days' END AS grp,\n"
            "  COUNT(*) AS patients, 100.0 * AVG(<death>) AS mortality_rate, AVG(<hosp_los>) AS avg_hospital_los,\n"
            "  AVG(daily_on_flag_days) AS avg_daily_on_flag_days, 100.0 * AVG(also_other) AS pct_also_other\n"
            "FROM p GROUP BY ALL ORDER BY MIN(flag_days)"
        ),
        checker_rule=(
            "Counting days per patient and grouping by the count: first a relation with one row per patient holding "
            "n_days = SUM of a 0/1 day flag over that patient's rows (days are rows). Bands (1-2, 3-5, 6 or more) are a "
            "CASE over n_days in the final SELECT, grouped by that CASE. Measures taken only on those days are "
            "per-patient averages with the day filter inside the CASE (AVG(CASE WHEN flag = 1 THEN col END)); "
            "\"also received X on at least one such day\" needs both flags in the same CASE. An average of a daily value "
            "over those days is AVG(CASE WHEN flag = 1 THEN value END) per patient (never MAX/MIN over the whole stay). "
            "Person-level outcomes "
            "come from the same per-patient relation. Do not join back to the daily table."
        ),
        checker_sql=(
            "WITH per_patient AS (SELECT <entity>, <death>, <hosp_los>,\n"
            "    SUM(<flag>) AS n_days,\n"
            "    AVG(CASE WHEN <flag> = 1 THEN <daily> END) AS mean_daily,\n"
            "    MAX(CASE WHEN <flag> = 1 AND <other> = 1 THEN 1 ELSE 0 END) AS both_flags\n"
            "  FROM patients GROUP BY <entity>, <death>, <hosp_los>)\n"
            "SELECT CASE WHEN n_days BETWEEN 1 AND 2 THEN '1-2 days' WHEN n_days BETWEEN 3 AND 5 THEN '3-5 days'\n"
            "    ELSE '6 or more days' END AS band,\n"
            "  COUNT(DISTINCT <entity>) AS n_patients, 100.0 * AVG(<death>) AS mortality_pct,\n"
            "  AVG(<hosp_los>) AS mean_hospital_los, AVG(mean_daily) AS mean_daily_value, 100.0 * AVG(both_flags) AS both_pct\n"
            "FROM per_patient WHERE n_days >= 1 GROUP BY 1 ORDER BY MIN(n_days)"
        ),
    ),
    Recipe(
        name="abnormality_count",
        cues=_cue(
            r"number of (?:distinct )?abnormalit",
            r"any of the following",
            r"measurement coverage",
            r"do not classify missing",
        ),
        writer_rule=(
            "Number of abnormal findings per patient: one per-patient step with a 0/1 flag per criterion, "
            "MAX(CASE WHEN <day> <= 3 AND lab > t THEN 1 ELSE 0 END), and a measured count per lab, "
            "COUNT(CASE WHEN <day> <= 3 THEN lab END). Missing is not normal: a lab with no measurement in the window "
            "gives a NULL flag (CASE WHEN measured = 0 THEN NULL ELSE flag END), the number of abnormalities adds the "
            "flags with COALESCE(flag, 0), and coverage per lab is the percent of patients with measured > 0 (a recorded "
            "value), reported as its own column: coverage counts patients who HAVE a value, never how many crossed the "
            "cut-off, so never put the threshold inside the coverage expression. Then group by the number of "
            "abnormalities and average the per-patient measures."
        ),
        writer_sql=(
            "WITH p AS (SELECT <entity>, <death>, <charlson>, <los>,\n"
            "  MAX(CASE WHEN <day> <= 3 AND <lactate> > 4 THEN 1 ELSE 0 END) AS a_lactate,\n"
            "  MAX(CASE WHEN <day> <= 3 AND <platelets> < 100 THEN 1 ELSE 0 END) AS a_platelets,\n"
            "  COUNT(CASE WHEN <day> <= 3 THEN <lactate> END) AS m_lactate,\n"
            "  COUNT(CASE WHEN <day> <= 3 THEN <platelets> END) AS m_platelets,\n"
            "  MAX(CASE WHEN <day> <= 3 AND <vaso> = 1 THEN 1 ELSE 0 END) AS pressor\n"
            "  FROM patients WHERE <score> >= 6 GROUP BY ALL),\n"
            "q AS (SELECT *, COALESCE(CASE WHEN m_lactate = 0 THEN NULL ELSE a_lactate END, 0)\n"
            "  + COALESCE(CASE WHEN m_platelets = 0 THEN NULL ELSE a_platelets END, 0) AS n_abnormal FROM p)\n"
            "SELECT n_abnormal, COUNT(*) AS patients, 100.0 * AVG(<death>) AS mortality_rate, AVG(<charlson>) AS avg_charlson,\n"
            "  AVG(<los>) AS avg_los, 100.0 * AVG(pressor) AS pct_pressors,\n"
            "  100.0 * AVG(CASE WHEN m_lactate > 0 THEN 1 ELSE 0 END) AS lactate_coverage_pct,\n"
            "  100.0 * AVG(CASE WHEN m_platelets > 0 THEN 1 ELSE 0 END) AS platelets_coverage_pct\n"
            "FROM q GROUP BY ALL ORDER BY n_abnormal"
        ),
        checker_rule=(
            "Counting criteria met per patient. Per patient (one row each) compute, for every criterion, whether any "
            "day in the stated window crossed the cut-off, and how many days in that window have a recorded value. A "
            "criterion with no recorded value is unknown, not normal: it adds nothing to the count, and coverage for "
            "that criterion is the share of patients with at least one recorded value in the window (a separate "
            "column; never how many crossed the cut-off, so no threshold in the coverage expression). Sum the criteria into one number per patient, group by that number (include every value the "
            "patients actually reach), and average the requested measures per group."
        ),
        checker_sql=(
            "WITH per_patient AS (SELECT <entity>, <death>, <charlson>, <los>,\n"
            "    MAX(CASE WHEN <day> <= 3 AND <lactate> > 4 THEN 1 ELSE 0 END) AS lactate_high,\n"
            "    MAX(CASE WHEN <day> <= 3 AND <platelets> < 100 THEN 1 ELSE 0 END) AS platelets_low,\n"
            "    SUM(CASE WHEN <day> <= 3 AND <lactate> IS NOT NULL THEN 1 ELSE 0 END) AS lactate_days,\n"
            "    SUM(CASE WHEN <day> <= 3 AND <platelets> IS NOT NULL THEN 1 ELSE 0 END) AS platelet_days,\n"
            "    MAX(CASE WHEN <day> <= 3 AND <vaso> = 1 THEN 1 ELSE 0 END) AS on_pressor\n"
            "  FROM patients WHERE <score> >= 6 GROUP BY <entity>, <death>, <charlson>, <los>),\n"
            "scored AS (SELECT *, (CASE WHEN lactate_days > 0 THEN lactate_high ELSE 0 END)\n"
            "    + (CASE WHEN platelet_days > 0 THEN platelets_low ELSE 0 END) AS criteria_met FROM per_patient)\n"
            "SELECT criteria_met, COUNT(*) AS n, 100.0 * AVG(<death>) AS mortality_pct, AVG(<charlson>) AS mean_charlson,\n"
            "  AVG(<los>) AS mean_los, 100.0 * AVG(on_pressor) AS pressor_pct,\n"
            "  100.0 * AVG(CASE WHEN lactate_days > 0 THEN 1 ELSE 0 END) AS lactate_coverage,\n"
            "  100.0 * AVG(CASE WHEN platelet_days > 0 THEN 1 ELSE 0 END) AS platelet_coverage\n"
            "FROM scored GROUP BY 1 ORDER BY 1"
        ),
    ),
    Recipe(
        name="consecutive_days",
        cues=_cue(
            r"consecutive",
            r"in a row",
            r"longest (?:\w+ )?(?:period|streak|run|stretch)",
            r"first day of (?:\w+ )?(?:instability|deterioration|event)",
            r"\brecover(?:y|ed)\b[^.]{0,80}\btwo (?:consecutive )?(?:icu )?days",
        ),
        writer_rule=(
            "Runs of consecutive days (gaps and islands): mark each day 0/1 (CASE WHEN condition_a AND condition_b), keep "
            "the flagged days, and subtract ROW_NUMBER() OVER (PARTITION BY <entity> ORDER BY <day>) from <day>: "
            "days in one unbroken run share that difference. GROUP BY patient and difference to get each run's first day, "
            "last day and length (COUNT(*)); keep runs with HAVING COUNT(*) >= N. Per patient: first day = MIN of run "
            "starts, longest run = MAX of run lengths. A later event (recovery) is the same pattern on its own flag, "
            "keeping only runs that start after the first run's first day. Rates and means then use one row per patient: "
            "a rate is 100.0 * AVG(0/1 flag); a mean over a subset is AVG(CASE WHEN subset THEN value END)."
        ),
        writer_sql=(
            "WITH d AS (SELECT <entity>, <dx>, <death>, <day>,\n"
            "  CASE WHEN <map> < 65 AND <vaso> = 1 THEN 1 ELSE 0 END AS unstable,\n"
            "  CASE WHEN <map> >= 65 AND <vaso> = 0 THEN 1 ELSE 0 END AS stable FROM patients),\n"
            "bad AS (SELECT <entity>, MIN(<day>) AS s, COUNT(*) AS len FROM (SELECT *, <day> - ROW_NUMBER() OVER\n"
            "  (PARTITION BY <entity> ORDER BY <day>) AS g FROM d WHERE unstable = 1) GROUP BY <entity>, g HAVING COUNT(*) >= 2),\n"
            "q AS (SELECT <entity>, MIN(s) AS first_day, MAX(len) AS longest FROM bad GROUP BY <entity>),\n"
            "good AS (SELECT <entity>, MIN(<day>) AS s, COUNT(*) AS len FROM (SELECT *, <day> - ROW_NUMBER() OVER\n"
            "  (PARTITION BY <entity> ORDER BY <day>) AS g FROM d WHERE stable = 1) GROUP BY <entity>, g HAVING COUNT(*) >= 2),\n"
            "r AS (SELECT q.<entity>, q.first_day, MIN(good.s) AS recovery_day FROM q LEFT JOIN good\n"
            "  ON good.<entity> = q.<entity> AND good.s > q.first_day GROUP BY q.<entity>, q.first_day),\n"
            "per AS (SELECT <entity>, <dx>, MAX(<death>) AS died FROM d GROUP BY ALL)\n"
            "SELECT per.<dx>, COUNT(*) AS patients, 100.0 * AVG(CASE WHEN recovery_day IS NOT NULL THEN 1 ELSE 0 END) AS recovery_rate,\n"
            "  AVG(recovery_day - first_day) AS avg_days_to_recovery,\n"
            "  100.0 * AVG(CASE WHEN recovery_day IS NOT NULL THEN died END) AS mortality_recovered,\n"
            "  100.0 * AVG(CASE WHEN recovery_day IS NULL THEN died END) AS mortality_not_recovered\n"
            "FROM per JOIN r ON r.<entity> = per.<entity> GROUP BY ALL HAVING COUNT(*) >= 3 ORDER BY recovery_rate DESC"
        ),
        checker_rule=(
            "Consecutive-day events. Step 1: a per-day table with a 0/1 flag for the event. Step 2: number the flagged days "
            "per patient with ROW_NUMBER() OVER (PARTITION BY <entity> ORDER BY <day>) and compute "
            "<day> - that number: equal values mean consecutive days. Step 3: GROUP BY patient and that difference "
            "to get each run's start, end and length; keep runs of the required length. Step 4: one row per patient "
            "(first start, longest length). Follow-on events such as recovery repeat steps 1-3 with their own flag "
            "and must begin after the first run's start. Final rates are 100.0 * AVG(flag) over the per-patient rows; "
            "a mean for only some patients is AVG(CASE WHEN that_group THEN value END)."
        ),
        checker_sql=(
            "WITH day_flags AS (SELECT <entity>, <dx>, <day>, <death>,\n"
            "    CASE WHEN <map> < 65 AND <vaso> = 1 THEN 1 ELSE 0 END AS is_unstable,\n"
            "    CASE WHEN <map> >= 65 AND <vaso> = 0 THEN 1 ELSE 0 END AS is_stable FROM patients),\n"
            "unstable_runs AS (SELECT <entity>, MIN(<day>) AS run_start, COUNT(*) AS run_days\n"
            "  FROM (SELECT <entity>, <day>, <day> - ROW_NUMBER() OVER (PARTITION BY <entity> ORDER BY <day>) AS grp\n"
            "        FROM day_flags WHERE is_unstable = 1) GROUP BY <entity>, grp HAVING COUNT(*) >= 2),\n"
            "cohort AS (SELECT <entity>, MIN(run_start) AS first_unstable, MAX(run_days) AS longest_run\n"
            "  FROM unstable_runs GROUP BY <entity>),\n"
            "stable_runs AS (SELECT <entity>, MIN(<day>) AS run_start FROM (SELECT <entity>, <day>,\n"
            "    <day> - ROW_NUMBER() OVER (PARTITION BY <entity> ORDER BY <day>) AS grp FROM day_flags\n"
            "    WHERE is_stable = 1) GROUP BY <entity>, grp HAVING COUNT(*) >= 2),\n"
            "outcome AS (SELECT c.<entity>, MIN(s.run_start) AS recovered_on FROM cohort c\n"
            "  LEFT JOIN stable_runs s ON s.<entity> = c.<entity> AND s.run_start > c.first_unstable GROUP BY c.<entity>),\n"
            "who AS (SELECT <entity>, <dx> AS dx, MAX(<death>) AS died FROM day_flags GROUP BY <entity>, <dx>)\n"
            "SELECT w.dx, COUNT(*) AS n_patients,\n"
            "  100.0 * AVG(CASE WHEN o.recovered_on IS NULL THEN 0 ELSE 1 END) AS recovery_pct,\n"
            "  AVG(o.recovered_on - c.first_unstable) AS mean_days_to_recovery,\n"
            "  100.0 * AVG(CASE WHEN o.recovered_on IS NOT NULL THEN w.died END) AS death_pct_recovered,\n"
            "  100.0 * AVG(CASE WHEN o.recovered_on IS NULL THEN w.died END) AS death_pct_not_recovered\n"
            "FROM cohort c JOIN outcome o ON o.<entity> = c.<entity> JOIN who w ON w.<entity> = c.<entity>\n"
            "GROUP BY w.dx HAVING COUNT(*) >= 3 ORDER BY recovery_pct DESC"
        ),
    ),
    Recipe(
        name="first_to_last_change",
        cues=_cue(
            r"between the first and (?:the )?last (?:icu )?day",
            r"change (?:in|of) [\w\s-]{1,40} (?:between|from) the first",
            r"first and last (?:icu )?days?",
        ),
        writer_rule=(
            "Change from a patient's first to last ICU day: per patient arg_max(col, <day>) - arg_min(col, <day>) "
            "(last value minus first value), computed in the same per-patient step as the cohort flag; then average that "
            "change across the cohort per group. A change is signed (negative means a fall)."
        ),
        writer_sql=(
            "WITH p AS (SELECT <entity>, <category>, <death>, <los>, <charlson>,\n"
            "  MAX(CASE WHEN <a> = 1 AND <b> = 1 AND <day> <= 3 THEN 1 ELSE 0 END) AS qualifies,\n"
            "  MAX(CASE WHEN <pf> < 100 THEN 1 ELSE 0 END) AS severe,\n"
            "  arg_max(<x>, <day>) - arg_min(<x>, <day>) AS x_change\n"
            "  FROM patients WHERE <age> >= 65 AND <score> >= 8 GROUP BY ALL)\n"
            "SELECT <category>, COUNT(*) AS patients, 100.0 * AVG(<death>) AS mortality_rate, AVG(<los>) AS avg_los,\n"
            "  AVG(<charlson>) AS avg_charlson, 100.0 * AVG(severe) AS pct_severe, AVG(x_change) AS avg_change\n"
            "FROM p WHERE qualifies = 1 GROUP BY ALL HAVING COUNT(*) >= 5 ORDER BY mortality_rate DESC"
        ),
        checker_rule=(
            "Change between a patient's first and last recorded day: per patient the value on the last <day> minus the "
            "value on the first <day> (arg_max / arg_min by <day>, or MAX/MIN of CASE on that day), inside the "
            "per-patient step that also holds the cohort flag; the group's figure is the mean of those per-patient "
            "changes. Apply a minimum group size with HAVING on the patient count."
        ),
        checker_sql=(
            "WITH per_patient AS (SELECT <entity>, <category>, <death>, <los>, <charlson>,\n"
            "    MAX(CASE WHEN <a> = 1 AND <b> = 1 AND <day> <= 3 THEN 1 ELSE 0 END) AS in_cohort,\n"
            "    MAX(CASE WHEN <pf> < 100 THEN 1 ELSE 0 END) AS severe_any,\n"
            "    arg_max(<x>, <day>) - arg_min(<x>, <day>) AS delta_x\n"
            "  FROM patients WHERE <age> >= 65 AND <score> >= 8 GROUP BY <entity>, <category>, <death>, <los>, <charlson>)\n"
            "SELECT <category>, COUNT(*) AS n, 100.0 * AVG(<death>) AS mortality_pct, AVG(<los>) AS mean_los,\n"
            "  AVG(<charlson>) AS mean_charlson, 100.0 * AVG(severe_any) AS severe_pct, AVG(delta_x) AS mean_delta\n"
            "FROM per_patient WHERE in_cohort = 1 GROUP BY <category> HAVING COUNT(*) >= 5 ORDER BY 3 DESC"
        ),
    ),
    Recipe(
        name="share_among_subset",
        cues=_cue(
            r"percentage of (?:the )?(?:surviv\w+|\w+) patients (?:who (?:were )?)?(?:discharged|admitted|transferred|sent)\b[^.]{0,40}\beach",
            r"percentage of surviving patients",
            r"what (?:percentage|share|proportion) of (?:the )?survivors",
            r"breakdown of (?:the )?survivors",
            r"distribution of (?:the )?(?:surviving|\w+) patients",
            r"share of [^.]{0,40}\b(?:by|per|across) (?:each )?\w+",
        ),
        writer_rule=(
            "A share of a subset by category (for example the percentage of surviving ventilated patients discharged to "
            "each location): the subset is one row per patient kept by the question's conditions, and each category's "
            "count is made in its own step (COUNT(*) ... GROUP BY category) and its figure is 100.0 * patients / "
            "SUM(patients) OVER () (never a window over an aggregate in the same step). The denominator is the subset's own "
            "total, not each category's total, so the shares add up to 100 and are not the survival rate of each "
            "category. Any stated cohort (\"among patients who received X\") stays in the per-patient step as HAVING "
            "SUM(CASE WHEN flag = 1 THEN 1 ELSE 0 END) > 0 or WHERE; the subset filter (survivors: death = 0) comes "
            "after it. A category nobody in the subset belongs to does not appear."
        ),
        writer_sql=(
            "WITH p AS (SELECT <entity>, <death>, <location>\n"
            "  FROM patients GROUP BY ALL\n"
            "  HAVING SUM(CASE WHEN <flag> = 1 THEN 1 ELSE 0 END) > 0),\n"
            "s AS (SELECT * FROM p WHERE <death> = 0),\n"
            "c AS (SELECT <location>, COUNT(*) AS patients FROM s GROUP BY ALL)\n"
            "SELECT <location>, patients, 100.0 * patients / SUM(patients) OVER () AS share_pct FROM c ORDER BY share_pct DESC"
        ),
        checker_rule=(
            "Distribution within a subset. Step 1: one row per patient with the patient's outcome, the category and the "
            "cohort test (number of days the flag was on, from SUM over that patient's rows). Step 2: keep only the "
            "patients in the cohort (flag days > 0) and in the subset (for survivors, outcome = 0); a category with no "
            "such patients is simply absent. Step 3: for each category, patients in it divided by ALL patients "
            "kept in step 2, times 100, so the column sums to 100. Do not divide by the category's own size (that is a "
            "rate within the category and is 100 or 0 for survivors)."
        ),
        checker_sql=(
            "WITH per_patient AS (SELECT <entity>, MAX(<death>) AS died, MAX(<location>) AS loc,\n"
            "    SUM(CASE WHEN <flag> = 1 THEN 1 ELSE 0 END) AS flag_days\n"
            "  FROM patients GROUP BY <entity>),\n"
            "kept AS (SELECT loc FROM per_patient WHERE flag_days > 0 AND died = 0)\n"
            "SELECT loc AS category, COUNT(*) AS n,\n"
            "  100.0 * COUNT(*) / (SELECT COUNT(*) FROM kept) AS share_pct\n"
            "FROM kept GROUP BY loc ORDER BY share_pct DESC"
        ),
    ),
    Recipe(
        name="flag_days_threshold",
        cues=_cue(
            r"(?:ventilat|vasopressor|on mechanical|received)[^.?]{0,60}\b(?:for|on)\s+(?:more than|at least|over|fewer than|less than|at most|exactly)\s+\w+\s+(?:icu\s+)?days",
            r"(?:more than|at least|over|fewer than|less than|at most|exactly)\s+\w+\s+(?:icu\s+)?days\s+(?:on|of|with)\s+(?:mechanical|a ventilator|ventilat|vasopressor)",
        ),
        writer_rule=(
            "A threshold on the NUMBER OF DAYS a treatment was given ('on mechanical ventilation for more than two ICU "
            "days'): per patient SUM(CASE WHEN flag = 1 THEN 1 ELSE 0 END) AS flag_days, then keep patients whose "
            "flag_days passes the cut-off (more than N is > N, at least N is >= N) and count them with COUNT(*) over "
            "that one-row-per-patient step. It is not the stay length: the stay-length column counts every day in the "
            "ICU, treated or not."
        ),
        writer_sql=(
            "WITH p AS (SELECT <entity>, SUM(CASE WHEN <flag> = 1 THEN 1 ELSE 0 END) AS flag_days\n"
            "  FROM patients GROUP BY <entity>)\n"
            "SELECT COUNT(*) AS patients FROM p WHERE flag_days > 2"
        ),
        checker_rule=(
            "Days of a treatment above a cut-off: the number of days is the count of that patient's rows where the "
            "treatment flag is 1 (SUM of the 0/1 flag per patient), compared with the cut-off in a HAVING on the "
            "per-patient grouping. Do not use the length-of-stay column for it, and do not require the flag on every "
            "day. Count the patients that remain."
        ),
        checker_sql=(
            "SELECT COUNT(*) AS n_patients FROM (\n"
            "  SELECT <entity> FROM patients GROUP BY <entity>\n"
            "  HAVING SUM(CASE WHEN <flag> = 1 THEN 1 ELSE 0 END) > 2) AS t"
        ),
    ),
)


def matching(question: str) -> list[Recipe]:
    """The recipes whose cue words appear in the question, best match first, at most MAX_RECIPES."""
    scored = []
    for recipe in RECIPES:
        hits = len(recipe.cues.findall(question or ""))
        if hits:
            scored.append((hits, recipe))
    scored.sort(key=lambda pair: -pair[0])  # stable: ties keep the order above
    return [recipe for _, recipe in scored[:MAX_RECIPES]]


# Placeholder -> the dictionary role whose column fills it. A placeholder whose role the dictionary does not describe stays as it
# is (the model picks the column from the dataset context), so a recipe never names a column this dataset lacks.
PLACEHOLDER_ROLES = {
    "entity": "entity", "day": "day", "death": "outcome_death", "los": "icu_los", "hosp_los": "hospital_los",
    "charlson": "comorbidity_index", "score": "severity_score", "age": "age", "vaso": "vasopressor", "vent": "ventilation",
    "location": "discharge_location", "dx": "diagnosis_category", "category": "diagnosis_category",
}


def localise(text: str) -> str:
    """Fill the placeholders that stand for a role with this dataset's own column (read from the dictionary)."""
    try:
        roles = _dataset_roles.current_roles()
    except Exception:  # no dictionary readable: the placeholders stay
        return text

    def fill(match: re.Match) -> str:
        role = PLACEHOLDER_ROLES.get(match.group(1))
        column = roles.get(role) if role else None
        return column if column else match.group(0)

    return re.sub(r"<(\w+)>", fill, text)


def writer_text(question: str) -> str:
    """Text for the SQL agent's "extra rules" block (empty when no recipe applies)."""
    found = matching(question)
    return localise("\n".join(f"{r.writer_rule}\nPattern (placeholders in <>):\n{r.writer_sql}" for r in found))


def checker_text(question: str) -> str:
    """Text for the independent checker's request (empty when no recipe applies)."""
    found = matching(question)
    return localise("\n".join(f"{r.checker_rule}\nPattern (placeholders in <>):\n{r.checker_sql}" for r in found))

"""Text and formatting both SQL agents share, so they are told the same thing.

The SQL agent (sql_agent) and the independent SQL checker (llm_checker) keep separate prompts and separate
dataset context on purpose. Anything that defines what a row means, or what the user already said, lives here once.
"""
from __future__ import annotations

import os
import re
import threading

# --- Azure reasoning settings -------------------------------------------------------------------------------------
# gpt-5 style deployments bill hidden reasoning tokens at the output price. AZURE_REASONING_EFFORT picks how much of it
# the model may spend (minimal|low|medium|high; "off" sends nothing and lets the deployment use its own default). It is
# a setting, not guessed from the deployment name, because Azure deployment names are arbitrary. A deployment that
# rejects the parameter (HTTP 400) is retried once without it, and remembered for the rest of the process.
REASONING_EFFORTS = ("minimal", "low", "medium", "high")
DEFAULT_REASONING_EFFORT = "low"
_REASONING_OFF = {"off", "none", "false", "no", "0", "disabled"}
_reasoning_rejected = False
_reasoning_lock = threading.Lock()


def azure_reasoning_setting() -> str:
    """The effort to send, or "off". Unset or unrecognised text means the default."""
    raw = os.getenv("AZURE_REASONING_EFFORT", "").strip().lower()
    if raw in _REASONING_OFF:
        return "off"
    return raw if raw in REASONING_EFFORTS else DEFAULT_REASONING_EFFORT


def azure_reasoning_effort() -> str | None:
    """The effort to send with a request now: None when it is off or this deployment already rejected it."""
    if _reasoning_rejected:
        return None
    setting = azure_reasoning_setting()
    return None if setting == "off" else setting


DEFAULT_MAX_COMPLETION_TOKENS = 8192
_CAP_OFF = {"off", "none", "false", "no", "0", "disabled", "unlimited"}


def azure_max_completion_tokens() -> int | None:
    """Cap on reply tokens for the Azure model (AZURE_MAX_COMPLETION_TOKENS, default 8192). The cap counts the hidden
    reasoning tokens too, so one that is too small cuts a structured reply short; a reply that stops at the cap is
    asked for once more with twice the room. "off" (or 0) removes the cap. An unreadable value means the default."""
    raw = os.getenv("AZURE_MAX_COMPLETION_TOKENS", "").strip().lower()
    if not raw:
        return DEFAULT_MAX_COMPLETION_TOKENS
    if raw in _CAP_OFF:
        return None
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_MAX_COMPLETION_TOKENS
    return value if value > 0 else None


def is_reasoning_rejection(error: BaseException) -> bool:
    """True for an HTTP 400 that blames reasoning_effort (or an unsupported parameter in general)."""
    status = getattr(error, "status_code", None)
    if status is None:
        status = getattr(getattr(error, "response", None), "status_code", None)
    if status != 400:
        return False
    try:
        from core.azure_runtime import rejected_parameter
    except ImportError:  # pragma: no cover
        from backend.core.azure_runtime import rejected_parameter
    named = rejected_parameter(error)
    if named is not None:  # the 400 names the parameter it refuses: only reasoning_effort is this function's business
        return named == "reasoning_effort"
    text = str(error).lower()
    return "reasoning_effort" in text or "reasoning effort" in text or "unsupported_parameter" in text \
        or "unsupported parameter" in text


def reasoning_was_rejected() -> bool:
    return _reasoning_rejected


def remember_reasoning_rejected() -> None:
    """Remember that the deployment refused the reasoning-effort setting, so later requests omit it."""
    global _reasoning_rejected
    with _reasoning_lock:
        _reasoning_rejected = True


def reset_reasoning_rejected() -> None:
    """Forget a remembered rejection (used by tests and after the settings change)."""
    global _reasoning_rejected
    with _reasoning_lock:
        _reasoning_rejected = False


def call_with_reasoning_retry(call):
    """call(effort) runs one request with `effort` (None = leave the parameter out). If the API answers 400 about
    reasoning_effort, run it once more without the parameter and remember that for the process."""
    effort = azure_reasoning_effort()
    try:
        return call(effort)
    except Exception as error:
        if effort is None or not is_reasoning_rejection(error):
            raise
        remember_reasoning_rejected()
        return call(None)


# The SQL agent and the independent checker are deliberately given DIFFERENT wording (and different worked
# examples) for the same facts, so a misreading in one prompt is unlikely to be repeated in the other.
ROW_GRAIN = (
    "CRITICAL DATA SHAPE (the dataset context's grain_note names the columns): in a patient-day dataset every row in the table is ONE DAY in the ICU for ONE patient. A row is a day, NOT a person. "
    "The same <patient id column> repeats on many rows, one per ICU day: a patient with a 5-day stay is 5 rows, and the "
    "patient-level columns (age, sex, outcome, admission score, length of stay) are copied onto all 5. Because of this, "
    "any metric about PEOPLE must be computed over DISTINCT patients: reduce the rows to one per patient first "
    "(GROUP BY <patient id column>, or SELECT DISTINCT <patient id column>, ...), then aggregate that. AVG, SUM and COUNT(*) over raw "
    "rows weight each patient by the length of the stay. Use raw rows only when the question is about ICU days. "
    "Before writing each AVG, SUM, COUNT or percent, ask: is this over people or over days, and does the relation it "
    "reads have exactly one row per patient?"
)

CHECKER_ROW_GRAIN = (
    "Fact about the data you are querying: a row is a patient-day (a single day of one patient's ICU stay), never a "
    "person. Many rows share one <patient id column>; a patient with a 4-day stay has 4 rows. Columns the dictionary marks as "
    "patient or visit level (age, sex, outcome, scores, stay length) hold the same value on every one of those rows, "
    "while day-level columns (<day column>, labs, vitals, treatments) change from row to row. Whenever the question is "
    "about patients, first build a patient-level relation with ONE row per patient (GROUP BY <patient id column>, taking "
    "MAX/MIN of day-level columns; or SELECT DISTINCT <patient id column>, <attributes>) and compute every average, rate and "
    "count on that relation. Only questions about days or daily measurements may aggregate the raw rows. Never count "
    "or average over rows when people are meant, and never join a patient-level relation back to the daily table."
)

COUNTING_RULES = """
These rules apply when the dataset context's row_grain says a row is one patient on one ICU day. For another dataset
follow row_grain and the dictionary (no patient identifier column: a row is one record).
STRICT RULE: this ICU dataset contains one row per patient-day. Each row is one day
in the ICU for one patient, and a row is never a person. If a patient identifier appears
on 5 rows, that is 5 ICU days for the same one patient, not 5 different people.
Count people only with COUNT(DISTINCT <patient id column>); never use COUNT(*) to count
patients. Count ICU days by counting rows. Patient and visit attributes repeat on every daily row, so an average,
median or percentage of one is first reduced to one row per patient (a SELECT DISTINCT <patient id column>, <attributes>
subquery), never computed over raw rows. AVG(DISTINCT age) is wrong: different patients share ages.
- Percent of patients with an outcome: 100.0 * COUNT(DISTINCT CASE WHEN <outcome flag> = 1 THEN <patient id column> END) /
  COUNT(DISTINCT <patient id column>), never SUM(flag) / COUNT(DISTINCT <patient id column>): the flag repeats on every daily row.
  Numerator and denominator use the same subgroup and grain; a rate per category has its own denominator per category.
- Percentages, rates and proportions are on a 0 to 100 scale (multiply a fraction by 100.0), never 0 to 1, and every
  such column in one answer uses the same scale.
- Repetition inflates sums. A column that is constant per patient is copied onto each of the patient's rows. Selecting
  patients by a daily condition (SELECT DISTINCT <patient id column> ... WHERE <row condition>) gives only ids; joining it back
  brings every daily row with it, so SUM or AVG of a patient-level column weights each patient by its days and
  a rate can pass 100 percent. Instead use ONE pass over the table, with the row condition as a 0/1 flag per patient and the
  filter applied afterwards (no join back, no lost columns):
  WITH one AS (SELECT <patient id column>, <category>, <patient columns>,
                      MAX(CASE WHEN <row condition> THEN 1 ELSE 0 END) AS qualifies,
                      MIN(<repeated measure>) AS m
               FROM <table> WHERE <patient-level filters> GROUP BY ALL)
  SELECT <category>, 100.0 * AVG(<0/1 flag>), AVG(<numeric column>) FROM one WHERE qualifies = 1 GROUP BY 1.
  A flag that is computed but never filtered on or averaged leaves the whole population in. Every non-aggregated
  select item, a CASE included, must be grouped: write GROUP BY ALL (a numbered list that omits one raises a
  BinderException).
- Give each measure its own scope. The condition defining the group (for example "ventilated on the same day within
  the first 3 ICU days") restricts only that condition: put the day window inside the CASE that builds the flag. A
  whole-stay measure (outcome, length of stay, admission score, comorbidity index) is read once per patient and is not
  narrowed by that window. A daily measure summarised per patient (worst, peak, lowest) is MAX or MIN per patient over
  the days the question names, then averaged across patients; never nest the aggregates.
- Cut-offs: "at least" and "or older" are >=; "more than", "above", "over", "exceeds" are >; "below", "under" are <;
  "at most", "or less" are <=. Use the dictionary's column for the measure and the same cut-off everywhere. A missing
  value never meets a cut-off.
- Plan columns before writing steps: list what the filters, aggregates and final select need, and give each WITH step
  the columns its successors read; a step can only use what the step it reads from selected. A step with SELECT
  DISTINCT patient attributes cannot supply a daily measure later, so derive that measure (MAX or MIN) in the step that
  reads the raw table. "Column ... could not be resolved" means a step dropped it: add it in the step the error names.
- "Ever" or "at any point" means any recorded day qualifies. For a COUNT of patients, filter the qualifying rows and
  count distinct <patient id column>; when the cohort's own columns are averaged, use the one-pass flag. Add date boundaries
  only when the user asks. "On day 1" is <day column> = 1. Conditions "on the same day" are all required on the same row
  with AND.
- COUNT(*) counts rows: right for ICU days, over a step with one row per patient (GROUP BY <patient id column> or SELECT DISTINCT
  <patient id column>), one row per stay (<stay id column>), or to count output groups. Over raw daily rows, or a step that joined
  the daily table back, it counts days: for people use COUNT(DISTINCT <patient id column>) or collapse to one row per patient.
- If it is unclear whether the question is about people or ICU days, state the choice in assumptions (or ask); do not
  default to counting rows.
- Write clean SQL: one WITH step per idea, named for what it holds (cohort, per_patient, by_category), at most three
  steps, a plain SELECT when one is enough. Select only the columns the answer needs, give each a short snake_case
  alias, keywords in capitals, one clause per line, and no SQL comments, unused steps, repeated subqueries or
  DISTINCT that changes nothing.
- Keep missing values (aggregates skip NULL; do not fill with 0). Do not invent columns, labels, time boundaries or
  clinical definitions.
"""


CHECKER_COUNTING_RULES = """
How to count in this ICU patient-day table (when the context's row_grain says so; otherwise follow row_grain and the
dictionary, treating a row as one record if there is no patient identifier).
0. If more than one column could fit a term in the question, read the dictionary's description, level, type and units
   for each candidate and use the one whose meaning matches. Never pick a column from its name alone.
1. Decide what is counted: patients (people) or patient-days (rows). If unclear, say which you chose in assumptions.
2. People: build a patient-level relation first, WITH p AS (SELECT DISTINCT <patient id column>, <patient attributes needed>
   FROM patients) SELECT ... FROM p, and compute the average, median, percentage or count on p; count people with
   COUNT(DISTINCT <patient id column>). Days: aggregate the raw rows (COUNT(*) is patient-days).
3. Never average, take a median of, or take a percentage of a patient attribute (age, sex, BMI, outcome) over raw
   rows: patients with more days would count more. AVG(DISTINCT x) does not fix this.
4. A subgroup percentage takes numerator and denominator from the same subgroup and grain; a category rate needs a
   denominator inside each category.
5. Percentages and rates are on a 0 to 100 scale (multiply a fraction by 100.0), never 0 to 1, in every column of one
   answer. Keep NULLs (aggregates skip them; no filling with 0). Use only dictionary columns and labels.
6. "Ever"/"at any point": any recorded day qualifies; filter the daily rows, then count DISTINCT <patient id column>. "On day 1"
   is <day column> = 1. Add date windows only if the user asks.
7. Watch for fan-out. A column that is the same on all of an entity's rows (outcome flag, score, attribute) is
   repeated. Picking entities by a condition on some rows and joining back, or grouping the raw table, makes SUM and
   AVG count each entity once per row: means drift and rates can pass 100. Collapse to one row per entity first
   (GROUP BY the id; MIN or MAX for a repeated measure), then group by the requested category (rate is
   100.0 * AVG(flag), mean is AVG(column)). Do it in one pass: per patient MAX(CASE WHEN <daily condition> THEN 1
   ELSE 0 END) AS qualifies, then filter qualifies = 1 and group by category, not a cohort CTE joined back. A CTE may
   only use columns the CTE before it selected, so list the source columns each step needs and carry them forward;
   never reduce to DISTINCT patient attributes early if a later step needs a daily measure (take MAX/MIN of it in the
   step that reads the raw table). When a column "could not be resolved", add it to the step the error names.
8. Return exactly the shape asked for, with no grouping the user did not request. "Is A related to B?" or
   "correlation between A and B" for two numeric columns is one overall CORR(A, B) over the patient-level relation,
   no GROUP BY. Group only for "by X", "per X", "for each X".
9. Group safely: for a one-row-per-patient relation use GROUP BY ALL (or name every non-aggregated select item); a
   numbered GROUP BY must cover every non-aggregate item, CASE expressions included, or DuckDB raises a
   BinderException. DuckDB cannot nest aggregates (AVG inside SUM): use CORR(x, y), COVAR_SAMP, STDDEV_SAMP or MEDIAN
   on the patient-level relation.
10. Keep the SQL tidy and short: the fewest CTEs that stay readable, each named for its content, every output column
   aliased in snake_case, only the needed columns, indented by clause, skip SQL comments, and remove any step, join
   or DISTINCT that does not change the result.
11. Each measure keeps its own scope. A window ("within the first N days") or a "same day" pairing belongs inside
   the CASE that selects the cohort, not on the whole query. Outcomes, stay length, admission scores and comorbidity
   counts describe the whole visit: read once per patient, unrestricted by that window. A worst/peak value of a daily
   column is MIN/MAX per patient over the days named; the mean or rate is then taken across patients.
12. Which COUNT: COUNT(*) is correct for patient-days questions, over a relation that already has one row per patient
   or per stay (also COUNT(*) FILTER (WHERE ...) over it), and when counting groups of an aggregated step. It is wrong over
   daily rows, including a step that re-joined the daily table, when people are meant: COUNT(DISTINCT <patient id column>) or
   collapse to one row per patient first.
13. Cut-offs literally: "at least"/"or older" >=, "above"/"over"/"more than" >, "below"/"under" <, "at most"/"or
   less" <=. A missing value never satisfies a cut-off, and every measure the user lists is its own output column.
"""


# --- Output layout by question type -------------------------------------------------------------------------------
# Both agents are told, in plain code from the question's wording, what shape the result must have. Without this they
# add counts, extra groupings or extra columns on their own and the two results can no longer be compared.
_TREND = re.compile(r"\b(over time|trend|by (icu )?day|per (icu )?day|by week|by month|each day|day by day|"
                    r"from one (icu )?day to the next|day to day|across (icu )?days|from day to day)\b", re.I)
_RANKED = re.compile(r"\b(top \d+|top|highest|lowest|most|least|rank(ed|ing)?|largest|smallest)\b", re.I)
_GROUPED = re.compile(r"\b(by|per|for each|in each|for every|in every|across|within each|broken down by|split by|grouped by|stratified by|"
                      r"compared? (between|across)|differ(s|ence)? (between|by|across))\b", re.I)
_SINGLE = re.compile(r"^\s*(how many|how much|what (is|was|are) the (average|mean|median|total|overall|percentage|"
                     r"proportion|rate|correlation|number|count|maximum|minimum|max|min|sum|standard)|what percent|"
                     r"what proportion|is .{1,60}\b(related|associated|correlated)|are .{1,60}\b(related|associated|"
                     r"correlated)|(average|mean|median|total|count|percentage|correlation|max|min)\b)", re.I)


def answer_shape(question: str) -> str | None:
    """"trend", "ranked", "grouped", "single", or None when the question is free-form (list, show, describe...)."""
    q = question or ""
    if _TREND.search(q):
        return "trend"
    if _RANKED.search(q):
        return "ranked"
    if _GROUPED.search(q):
        return "grouped"
    if _SINGLE.search(q):
        return "single"
    return None


SQL_AGENT_FORMATS = {
    "single": "OUTPUT FORMAT: exactly ONE row and ONE column holding the number (no GROUP BY, no label column, no "
              "extra count column).",
    "grouped": "OUTPUT FORMAT: one row per group. Columns: the grouping column(s) the question names, then one result "
               "column for each measure the question asks for. Add a per-group count column (and declare it in "
               "n_column) only for a grouped mean, median or percent. Add no other extra columns, and do not group by "
               "anything the question did not name.",
    "ranked": "OUTPUT FORMAT: for 'which category has the highest/lowest ...' return ONLY the category column "
              "(ORDER BY the metric, LIMIT 1). For 'top N' or a ranking return the category then exactly ONE metric "
              "column, ORDER BY the metric (DESC for highest/most/top, ASC for lowest/least), LIMIT to the number "
              "asked for. No extra columns.",
    "trend": "OUTPUT FORMAT: the time column (for example <day column>) first, then exactly ONE metric column, ordered by the "
             "time column ascending. No extra columns.",
}

CHECKER_FORMATS = {
    "single": "answer_format: return a one-row, one-column result containing only the requested number. Do not group "
              "and do not return supporting columns.",
    "grouped": "answer_format: return one row per requested group with the group column(s) followed by one column per "
               "requested measure. A per-group count column is allowed only for a grouped mean, median or percent; "
               "no other supporting columns, and do not invent extra groupings.",
    "ranked": "answer_format: for 'which category has the highest/lowest', return just the category (sorted by its "
              "metric, one row). For a top-N or a ranking, return the category and a single metric, sorted by that "
              "metric (descending for highest/most, ascending for lowest/least) and limited to the count requested. "
              "Nothing else.",
    "trend": "answer_format: return the time column then a single metric, sorted ascending by time. Nothing else.",
}

# --- What the dataset calls things (from its dictionary), and what the question asks for --------------------------------
# The prompt rules above are templates: they say <patient id column>, <stay id column>, <day column>. The names of THIS
# dataset's columns come from its data dictionary (through dataset_roles) and travel in the per-request context, so the
# static system prompt is the same for every dataset and stays cacheable.


def _active_roles():
    """(roles, frame, table name) of the dataset bound for this request, or None when it cannot be read."""
    try:
        try:
            from core.dataset_roles import current_roles
        except ImportError:  # pragma: no cover - run without backend/ on the path
            from backend.core.dataset_roles import current_roles
        from sql_agent.tools.database import TABLE_NAME, read_data

        return current_roles(), read_data(), TABLE_NAME
    except Exception:
        return None


def resolve_names(text: str) -> str:
    """Replace the template names in a rule with this dataset's columns (left as they are when the dictionary does not
    say which column that is)."""
    active = _active_roles()
    if active is None:
        return text
    roles = active[0]
    for token, role in (("<patient id column>", "entity"), ("<stay id column>", "stay"), ("<day column>", "day")):
        if roles[role]:
            text = text.replace(token, roles[role])
    return text


def grain_note() -> str:
    """What one row is in THIS dataset, from its dictionary: the identifier, stay and day columns by name and the grain.
    Row counts are facts about the data; the meaning comes from the dictionary only."""
    active = _active_roles()
    if active is None:
        return ("Check the data dictionary for what one row represents before counting rows; "
                "count distinct identifiers for people.")
    roles, frame, table = active
    entity, stay, day = roles["entity"], roles["stay"], roles["day"]
    rows = len(frame)
    people = int(frame[entity].nunique()) if entity and entity in frame.columns else None
    stays = int(frame[stay].nunique()) if stay and stay in frame.columns else None
    if not entity:
        return ("The data dictionary does not say which column identifies a patient. Check it for what one row "
                "represents before counting rows; count distinct identifiers for people.")
    if not day:
        counts = f"The table {table} has {rows} rows and {people} distinct {entity} values"
        counts += f" and {stays} distinct {stay} values." if stays else "."
        return (f"{counts} The dictionary identifies `{entity}` as the patient identifier"
                + (f" and `{stay}` as the stay identifier" if stay else "")
                + " and names no day index, so a row is one record of whatever the dictionary describes. Count people with "
                f"COUNT(DISTINCT {entity}); if one {entity} repeats on several rows, reduce to one row per patient before "
                "averaging a patient attribute.")
    unit = "hour" if roles.day_unit == "hour" else "day"
    stay_part = f" and {stays} stays (count distinct {stay})" if stays else ""
    return (f"The table {table} has {rows} rows for {people} patients{stay_part}, about {rows / max(people, 1):.1f} rows per "
            f"patient. Each row is one patient in one ICU {unit} (identifier `{entity}`, {unit} index `{day}`), not one "
            f"patient. STRICT RULE: a row is never a person; a {entity} on 5 rows is one patient with 5 ICU {unit}s, not 5 "
            f"different people. Never count rows as patients: use COUNT(DISTINCT {entity}) and reduce to one row per "
            "patient before averaging a patient attribute.")


# The answer contract: WHAT is being asked, read from the question's own words by plain code. Both agents get the same
# one, so they compute the same thing (same population, same group labels, same measures in the same order); how each
# computes it stays theirs.
_CONTRACT_VERBS = r"identify|calculate|compare|determine|report|show|list|find|group|what|how|count|estimate|summari[sz]e"
_LEADING_POPULATION = re.compile(
    rf"^\s*(?:among|within|restricted to)\s+(.+?),\s*(?:{_CONTRACT_VERBS})\b", re.IGNORECASE | re.DOTALL)
_LEADING_IDENTIFY = re.compile(r"^\s*identify\s+(?:all\s+)?(patients?\b[^.;]+?)[.;]", re.IGNORECASE)
_LISTED_GROUPS = re.compile(
    r"(?:into\s+(?:\w+\s+)?(?:groups?|categories|bands|brackets)|(?:age\s+)?(?:groups?|categories|bands|brackets))\s*:\s*([^.]+)\.",
    re.IGNORECASE)
_GROUPED_BY = re.compile(
    r"(?:group(?:ed)?\s+(?:these\s+|the\s+)?(?:patients\s+)?by|for each|stratif\w+\s+(?:the\s+)?(?:results\s+)?by)\s+"
    r"([^,.;:]+?)(?:\s+(?:and|then|compare|calculate)\b|[,.;:]|$)", re.IGNORECASE)
_MET_NOT_MET = re.compile(
    r"(?:against|with|to|versus|vs\.?)\s+(?:the\s+)?(?:other\s+)?patients\s+who\s+did\s+not\s+meet\s+(both|either|all|any)?",
    re.IGNORECASE)
_MEASURE_SENTENCE = re.compile(
    rf"\b(?:calculate|report|determine|compute|show|return)\s+(?:also\s+)?(?:the\s+)?([^.]+)\.", re.IGNORECASE)
_DAYS_WORDING = re.compile(
    r"\b(?:per|each|every|by)\s+(?:icu\s+)?day\b|\bpatient[- ]days?\b|\bhow many (?:icu )?days\b|\bday by day\b",
    re.IGNORECASE)
_PERCENT_WORDING = re.compile(r"\b(?:percent(?:age)?|rate|proportion|share|%)\b", re.IGNORECASE)


def _split_list(text: str) -> list[str]:
    """Comma-separated items, with a leading 'and' / 'or' dropped (a list such as '1-2 days, 3-5 days, and 6 or more
    days' keeps its own 'or')."""
    items = []
    for part in re.split(r"\s*,\s*", text.strip()):
        part = re.sub(r"^(?:and|or)\s+", "", part.strip(), flags=re.IGNORECASE).strip()
        if part:
            items.append(part)
    return items


def answer_contract(question: str) -> str:
    """What the question asks for, in one short block: the unit, the population, the groups with their labels copied from
    the question, the measures in order, and the scale. Pure code (no model), deterministic, '' when there is nothing to
    say. It states WHAT to compute, never how and never a column name."""
    text = " ".join((question or "").split())
    if not text:
        return ""
    lines: list[str] = []
    population = None
    for pattern in (_LEADING_POPULATION, _LEADING_IDENTIFY):
        found = pattern.match(text)
        if found:
            population = found.group(1).strip()
            break
    listed = _LISTED_GROUPS.search(text)
    labels = _split_list(listed.group(1)) if listed else []
    grouped = _GROUPED_BY.search(text)
    compared = _MET_NOT_MET.search(text)
    measures: list[str] = []
    sentence = None
    for candidate in _MEASURE_SENTENCE.finditer(text):
        body = candidate.group(1)
        if re.search(r"\bcategori[sz]e\b|\bgroups?\s*:", body, re.IGNORECASE) or _LISTED_GROUPS.search(body + "."):
            continue  # the sentence that defines the groups, not the one that lists the measures
        lead = text[max(0, candidate.start() - 24):candidate.start()].lower()
        if sentence is None or re.search(r"for each (?:group|of)|for every group", lead):
            sentence = candidate
            if re.search(r"for each (?:group|of)|for every group", lead):
                break
    if sentence:
        measures = [m for m in _split_list(sentence.group(1)) if 2 < len(m) <= 110][:8]
    if len(labels) < 2 and not population and len(measures) < 2 and not compared:
        return ""
    unit = "ICU days (rows of the daily table)" if _DAYS_WORDING.search(text) else "patients (one row per patient before any average)"
    lines.append(f"Unit: {unit}.")
    if population:
        lines.append(f"Population: {population}.")
    if compared:
        which = (compared.group(1) or "").lower()
        both = f" {which}" if which else ""
        lines.append(f'Groups, labelled exactly: "Met{both}", "Did not meet{both}".')
    if len(labels) >= 2:
        lines.append("Groups" + (" within each of those" if compared else "") + ", labelled exactly: "
                     + ", ".join(f'"{label}"' for label in labels[:10]) + ".")
    elif grouped and not compared:
        lines.append(f"Groups: by {grouped.group(1).strip()[:70]}.")
    if measures:
        lines.append("Measures, one column each, in this order: "
                     + "; ".join(f"{i}) {m}" for i, m in enumerate(measures, 1)) + ".")
    if _PERCENT_WORDING.search(text):
        lines.append("Percentages and rates are on a 0 to 100 scale.")
    lines.append("One row per group; no extra columns.")
    return "Answer contract (what to compute, not how):\n- " + "\n- ".join(lines)


TURN_CHARS = 600


def _clip(text: str) -> str:
    """Long replies (usually the earlier SQL) are cut; the start says what was asked and answered."""
    return text if len(text) <= TURN_CHARS else text[:TURN_CHARS].rstrip() + " …"


def format_conversation(history: list[dict[str, str]] | None, limit: int = 16) -> str:
    """Earlier user questions and assistant replies, as one block. Empty when there are none."""
    if not history:
        return ""
    lines: list[str] = []
    for turn in history[-limit:]:
        role = str(turn.get("role", "")).strip().lower()
        content = str(turn.get("content", "")).strip()
        if not content:
            continue
        label = "User" if role == "user" else "Assistant"
        lines.append(f"{label}:\n{_clip(content)}")
    if not lines:
        return ""
    return "<prior_conversation>\n" + "\n\n---\n\n".join(lines) + "\n</prior_conversation>\n\n"

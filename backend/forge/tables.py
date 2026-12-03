"""Row-by-row comparison of two table answers. Plain code, no LLM.

Both sides declare their key columns and count column. Groups must match, the count per
group must match exactly, and every value must agree within the referee's tolerance.
Feedback names the kind of problem only, never a group name or a value.
"""
import re

from forge.contracts import Attempt, Scalar, Table, Verdict

FEEDBACK = {
    "shape": "The two independent checks gave different kinds of answer. Follow the answer shape asked for, "
             "and declare key_columns and n_column.",
    "groups": "The two independent checks returned different groups: one included groups the other left out, which "
              "usually means a filter or cohort condition was applied by only one of them. Re-read the question for "
              "every condition that restricts which patients or days belong in the table and apply each one once, to "
              "every measure. Also check how blanks are grouped and the band labels in the COUNTING RULES.",
    "counts": "The two independent checks counted a different number of units in at least one group. "
              "Re-read the rule for the per-group count in the COUNTING RULES.",
    "values": "The two independent checks got different results for at least one group. "
              "Re-check filters and deduplication.",
    "sanity": "Sanity check failed: a value in the table is outside what is possible for this data.",
}


class _Problem(Exception):
    def __init__(self, category: str, detail: str):
        super().__init__(detail)
        self.category = category
        self.detail = detail


def _key(value: Scalar | None) -> str:
    if value is None:
        return "(blank)"
    text = str(value).strip().lower()
    return text[:-len("t00:00:00")] if text.endswith("t00:00:00") else text  # 2025-07-02 == 2025-07-02T00:00:00


_NUMBER = r"(\d+(?:\.\d+)?)"
_OPEN_TOP = (r"\+|plus|or more|or older|or above|or over|or greater|or higher|or elder|and over|and above|and older|"
             r"and more|and up|and upwards|or up")
_UNIT_WORDS = r"(?:days?|years?|yrs?|yr|y/o|yo|years old|year olds?)"


def _canonical_label(text: str) -> str:
    """One spelling for the ways a band or category label is written, used ONLY to match group labels between the
    two tables ("6+ days" == "6 or more days", "40-64" == "40 to 64", "65+" == "65 or older", "<40" == "under 40").
    It never touches numeric values and is never shown to the user."""
    label = re.sub(r"\s+", " ", text.strip().lower())
    label = re.sub(r"[\u2010-\u2015\u2212]", "-", label)  # hyphen, en and em dashes, minus
    label = re.sub(rf"{_NUMBER}\s*(?:to|through|thru)\s*{_NUMBER}", r"\1-\2", label)
    label = re.sub(rf"{_NUMBER}\s*-\s*{_NUMBER}", r"\1-\2", label)
    label = re.sub(rf"{_NUMBER}\s*(?:{_OPEN_TOP})", r"\1+", label)
    label = re.sub(rf"(?:at least|no less than|not less than|>=|\u2265|=>)\s*{_NUMBER}", r"\1+", label)
    label = re.sub(rf"(?:under|less than|below|fewer than|younger than|<)\s*{_NUMBER}", r"<\1", label)
    label = re.sub(rf"(?<=[\d+])\s*{_UNIT_WORDS}\b", "", label)  # "6+ days" -> "6+", "<40 years" -> "<40"
    return re.sub(r"\s+", " ", label).strip()


def _by_name(writer_names: list[str], checker_names: list[str]) -> list[str]:
    """Checker columns in the writer's order when both sides use the same names; otherwise as given."""
    lookup = {name.strip().lower(): name for name in checker_names}
    if sorted(lookup) != sorted(name.strip().lower() for name in writer_names):
        return checker_names
    return [lookup[name.strip().lower()] for name in writer_names]


def _squash(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


def _resolve(name: str, columns: list[str], taken: set[str]) -> str | None:
    """The real column a declared name points at: exact, then ignoring case, spaces and underscores, then the one
    column whose name contains it (or is contained in it). None when nothing fits or several do. Models often declare
    a column loosely ("count" for `patient_count`), and that is a naming slip, not a different answer."""
    if name in columns and name not in taken:
        return name
    wanted = _squash(name)
    free = [c for c in columns if c not in taken]
    for match in (
        [c for c in free if _squash(c) == wanted],
        # Containment only counts for names of three or more letters, so a column called "n" never matches by accident.
        [c for c in free if len(wanted) >= 3 and len(_squash(c)) >= 3 and (wanted in _squash(c) or _squash(c) in wanted)],
    ):
        if len(match) == 1:
            return match[0]
    return None


def _infer_keys(table: Table, count: int, taken: set[str]) -> list[str]:
    """The grouping columns of a table whose declared names do not point at real columns: its text columns, then its
    leading columns, `count` of them. Names are a labelling choice; the values decide."""
    from forge.referee import _is_number

    free = [c for c in table.columns if c not in taken]
    text = [c for c in free if table.rows and not all(_is_number(r.get(c)) or r.get(c) is None for r in table.rows)]
    chosen = text[:count]
    chosen += [c for c in free if c not in chosen][: count - len(chosen)]
    return [c for c in free if c in chosen]  # in table order


def _layout(attempt: Attempt) -> tuple[list[str], str | None, list[str]]:
    """Key columns, count column and value columns of one side's table, with declared names matched leniently. A
    declared name that matches no column (or none declared on a table with several rows) is a naming slip, not a
    different answer, so the grouping columns are then inferred from the table itself."""
    table: Table = attempt.run.answer
    columns = list(table.columns)
    taken: set[str] = set()
    keys: list[str] = []
    for declared in attempt.reply.key_columns:
        found = _resolve(declared, columns, taken)
        if found is not None:
            keys.append(found)
            taken.add(found)
    n_column = None
    if attempt.reply.n_column:
        n_column = _resolve(attempt.reply.n_column, columns, taken)  # an unmatched count name is just ignored
        if n_column:
            taken.add(n_column)
    wanted = len(attempt.reply.key_columns) or (1 if len(table.rows) != 1 else 0)
    if len(keys) < wanted:
        more = _infer_keys(table, wanted - len(keys), taken)
        keys = [c for c in columns if c in {*keys, *more}]
        taken.update(keys)
    values = [name for name in columns if name not in keys and name != n_column]
    if not keys and len(table.rows) != 1:
        raise _Problem("shape", f"the {attempt.agent}'s table has several rows but no key columns")
    return keys, n_column, values


def _rows_by_group(attempt: Attempt, keys: list[str], canonical: bool = False) -> dict[tuple, dict]:
    grouped = {}
    for row in attempt.run.answer.rows:
        group = tuple(_key(row.get(name)) for name in keys)
        if canonical:
            group = tuple(_canonical_label(part) for part in group)
        if group in grouped:
            if grouped[group] == row:
                continue  # the same row twice (a fanned-out join): it counts once
            raise _Problem("groups", f"the {attempt.agent}'s table repeats group {group}")
        grouped[group] = row
    return grouped


def _group_rows(writer: Attempt, checker: Attempt, w_keys: list[str], c_keys: list[str]) -> tuple[dict, dict]:
    """Each side's rows by group. Labels are compared exactly. Only when that leaves the two sets of groups different
    are the labels compared in their canonical spelling, and the canonical form is used only if it makes the two sets
    equal without merging any two different labels on a side (a merge could hide a real disagreement)."""
    w_rows, c_rows = _rows_by_group(writer, w_keys), _rows_by_group(checker, c_keys)
    if set(w_rows) == set(c_rows):
        return w_rows, c_rows
    try:
        w_canon = _rows_by_group(writer, w_keys, canonical=True)
        c_canon = _rows_by_group(checker, c_keys, canonical=True)
    except _Problem:  # two labels on one side became the same: keep the exact comparison
        return w_rows, c_rows
    if len(w_canon) == len(w_rows) and len(c_canon) == len(c_rows) and set(w_canon) == set(c_canon):
        return w_canon, c_canon
    return _pair_by_numbers(w_rows, c_rows, w_keys, c_keys) or (w_rows, c_rows)


def _numbers(row: dict, keys: list[str]) -> list[float]:
    """The numeric cells of a row outside its key columns, sorted so column order and column names do not matter."""
    from forge.referee import _is_number

    return sorted(float(v) for k, v in row.items() if k not in keys and _is_number(v))


def _pair_by_numbers(w_rows: dict, c_rows: dict, w_keys: list[str], c_keys: list[str]) -> tuple[dict, dict] | None:
    """Groups whose labels are worded differently ("Died" and "Deceased") are the same group when their numbers match.
    Used only as a last resort, and never for labels that carry numbers: every row on both sides must have numbers, and each writer row must agree with exactly
    one checker row and the other way round, so a real difference in the numbers still fails. Checker rows are
    relabelled with the writer's group."""
    from forge.referee import _answers_agree

    if not w_rows or len(w_rows) != len(c_rows):
        return None
    # Bands numbered differently ("3-5" and "3-6", "65+" and "70+") are different groups, however alike the numbers.
    def numbered(groups: set) -> set:
        return {tuple(re.findall(r"\d+", part)) for g in groups for part in g if re.search(r"\d", part)}

    w_numbered, c_numbered = numbered(set(w_rows) - set(c_rows)), numbered(set(c_rows) - set(w_rows))
    if w_numbered and c_numbered and w_numbered != c_numbered:
        return None
    w_nums = {g: _numbers(r, w_keys) for g, r in w_rows.items()}
    c_nums = {g: _numbers(r, c_keys) for g, r in c_rows.items()}
    if any(not n for n in [*w_nums.values(), *c_nums.values()]):
        return None

    def same(a: list[float], b: list[float]) -> bool:
        return len(a) == len(b) and all(_answers_agree(x, y, "value") for x, y in zip(a, b))

    match = {w: [c for c in c_nums if same(w_nums[w], c_nums[c])] for w in w_nums}
    back = {c: [w for w in w_nums if same(w_nums[w], c_nums[c])] for c in c_nums}
    if any(len(m) != 1 for m in match.values()) or any(len(m) != 1 for m in back.values()):
        return None
    return w_rows, {w: c_rows[match[w][0]] for w in w_rows}


def _same_count(a: Scalar | None, b: Scalar | None) -> bool:
    if a is None or b is None:
        return a is b
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return False


def _cell_problem(value: Scalar | None, unit: str, attempt: Attempt, facts: dict, check_range: bool = True) -> str | None:
    from forge.referee import _is_count, _is_number  # shared number rules

    if value is None:
        return None
    if unit == "patients" and not _is_count(value, facts["n_patients"]):
        return f"a patient count must be a whole number from 0 to {facts['n_patients']}"
    if unit == "icu_stays" and not _is_count(value, facts["n_stays"]):
        return f"an ICU stay count must be a whole number from 0 to {facts['n_stays']}"
    if unit == "days" and not _is_count(value, facts["n_rows"]):
        return f"a day count must be a whole number from 0 to {facts['n_rows']}"
    if unit == "percent" and not (_is_number(value) and 0 <= value <= 100):
        return "a percent must be from 0 to 100"
    if unit == "text" and not isinstance(value, str):
        return "expected text"
    if unit == "value":
        if not _is_number(value):
            return "expected a number"
        ranged = [c for c in attempt.columns_in_code if c not in facts["id_columns"] and c in facts["ranges"]]
        if check_range and len(ranged) == 1:
            low, high = facts["ranges"][ranged[0]]
            if not low <= value <= high:
                return f"a value is outside the valid range of {ranged[0]} ({low:g} to {high:g})"
    return None


def _shared_keys(side: Attempt, keys: list[str], values: list[str], other: Attempt, other_keys: list[str],
                 other_values: list[str]) -> tuple[list[str], list[str]]:
    """When this side has more grouping columns than the other, the extras are usually a helper (a bin sort order, a
    bin start). Drop the extras to value columns if the remaining keys give exactly the other side's groups, one row
    each; otherwise leave the keys alone so the mismatch is reported."""
    from itertools import combinations

    if len(keys) <= len(other_keys) or not other_keys:
        return keys, values
    for kept in combinations(keys, len(other_keys)):
        try:
            if set(_rows_by_group(side, list(kept))) == set(_rows_by_group(other, other_keys)):
                return list(kept), [*[k for k in keys if k not in kept], *values]
        except _Problem:
            continue
    return keys, values


def _check(writer: Attempt, checker: Attempt, facts: dict) -> None:
    from forge.referee import _answers_agree

    w_keys, w_n, w_values = _layout(writer)
    c_keys, c_n, c_values = _layout(checker)
    # Compare on what both sides share: a helper column only one side has (a sort key, a share, a count) is dropped
    # from the comparison instead of failing it, as long as the columns both sides do have still agree.
    if len(w_keys) != len(c_keys):
        w_keys, w_values = _shared_keys(writer, w_keys, w_values, checker, c_keys, c_values)
        c_keys, c_values = _shared_keys(checker, c_keys, c_values, writer, w_keys, w_values)
    if (w_n is None) != (c_n is None):
        if w_n:
            w_values, w_n = [*w_values, w_n], None
        else:
            c_values, c_n = [*c_values, c_n], None
    c_keys, c_values = _by_name(w_keys, c_keys), _by_name(w_values, c_values)
    if len(w_keys) != len(c_keys):
        raise _Problem("shape", "the tables are grouped by a different number of columns")
    w_rows, c_rows = _group_rows(writer, checker, w_keys, c_keys)
    if set(w_rows) != set(c_rows):
        only_writer = sorted(set(w_rows) - set(c_rows))
        only_checker = sorted(set(c_rows) - set(w_rows))
        raise _Problem("groups", f"groups only the writer has: {only_writer}; only the checker has: {only_checker}")

    unit = writer.reply.unit
    # One declared unit describes a one-measure table. With several measures (for example a count, a rate and an
    # average side by side) each column is checked and compared as a plain number.
    cell_unit = unit if len(w_values) <= 1 else "value"
    blank = sorted(set(writer.columns_in_code) & facts.get("blank_columns", set()))
    if blank:
        raise _Problem("sanity", f"column {', '.join(blank)} has no recorded values")
    groups = list(w_rows)
    for group in groups:
        w_row, c_row = w_rows[group], c_rows[group]
        if w_n and not _same_count(w_row.get(w_n), c_row.get(c_n)):
            raise _Problem("counts", f"group {group}: n is {w_row.get(w_n)} vs {c_row.get(c_n)}")
        if w_n:
            problem = _cell_problem(w_row.get(w_n), "days", writer, facts)
            if problem:
                raise _Problem("sanity", f"group {group}, {w_n}: {problem}")
        for w_name in w_values:
            cell = w_row.get(w_name)
            if cell_unit == "value" and unit != "value" and isinstance(cell, str):
                continue  # a label column among several measures: nothing to range-check
            # With several measures the one documented range cannot say which column it belongs to.
            problem = _cell_problem(cell, cell_unit, writer, facts, check_range=len(w_values) <= 1)
            if problem:
                raise _Problem("sanity", f"group {group}, {w_name}: {problem}")

    def same_column(w_name: str, c_name: str) -> bool:
        for group in groups:
            w_value, c_value = w_rows[group].get(w_name), c_rows[group].get(c_name)
            if (w_value is None) != (c_value is None):
                return False
            if w_value is not None and not _answers_agree(w_value, c_value, cell_unit):
                return False
        return True

    # Value columns are paired by what they hold, not by name or position. A column only one side has (an extra
    # share or total) is fine as long as every column the other side has found its partner.
    free = list(c_values)
    unmatched_writer = []
    for w_name in w_values:
        same_name = [c for c in free if c.strip().lower() == w_name.strip().lower()]
        partner = next((c for c in [*same_name, *free] if same_column(w_name, c)), None)
        if partner is None:
            unmatched_writer.append(w_name)
        else:
            free.remove(partner)
    if unmatched_writer and free:
        raise _Problem("values", f"no value column agrees: the writer's {unmatched_writer[0]} has no match")


def compare_tables(writer: Attempt, checker: Attempt, facts: dict) -> Verdict | None:
    """None when the two tables agree; otherwise a retry Verdict."""
    try:
        _check(writer, checker, facts)
    except _Problem as problem:
        prefix = "Sanity check failed: " if problem.category == "sanity" else "The tables differ: "
        return Verdict(status="retry", category=problem.category, reason=prefix + problem.detail + ".",
                       feedback=FEEDBACK[problem.category])
    return None


def group_set_verdict(writer: Attempt, checker: Attempt) -> Verdict | None:
    """A retry Verdict when the two tables list different sets of groups and the difference is structural: a
    different number of groups, or one set strictly inside the other. That points at a filter only one side applied
    and is more useful than the unit or value messages, so the referee asks before comparing units. None when the
    tables cannot be laid out or the groups match. The reason names counts only, never a label."""
    try:
        w_keys, _, _ = _layout(writer)
        c_keys, _, _ = _layout(checker)
        if not w_keys or len(w_keys) != len(c_keys):
            return None
        w_rows, c_rows = _group_rows(writer, checker, w_keys, _by_name(w_keys, c_keys))
    except _Problem:
        return None
    w_set, c_set = set(w_rows), set(c_rows)
    if w_set == c_set or not (len(w_set) != len(c_set) or w_set < c_set or c_set < w_set):
        return None
    return Verdict(status="retry", category="groups",
                   reason=f"The two methods returned different groups: the writer has {len(w_set)} and the checker "
                          f"has {len(c_set)}; one included groups the other left out.",
                   feedback=FEEDBACK["groups"])


def agreed_on_shared_groups(writer: Attempt, checker: Attempt, facts: dict) -> tuple[list[int], int, int] | None:
    """For two tables whose group sets differ (one method returned groups the other left out): (indexes of the writer's
    rows that both methods produced, how many writer-only groups, how many checker-only groups) when those shared groups
    agree in every count and value; None when there are no shared groups, nothing is left out, or a shared group differs.

    Only the shared rows are verified, so only they can be shown. The caller decides when to use this (after the rounds
    ran out), because a group only one method found can also mean a filter only one of them applied."""
    try:
        w_keys, _, _ = _layout(writer)
        c_keys, _, _ = _layout(checker)
        if not w_keys or len(w_keys) != len(c_keys):
            return None
        w_rows, c_rows = _group_rows(writer, checker, w_keys, _by_name(w_keys, c_keys))
    except _Problem:
        return None
    shared = [group for group in w_rows if group in c_rows]
    only_writer, only_checker = len(w_rows) - len(shared), len(c_rows) - len(shared)
    if not shared or (only_writer == 0 and only_checker == 0):
        return None

    def restricted(attempt: Attempt, rows: dict) -> Attempt:
        table = Table(columns=list(attempt.run.answer.columns), rows=[rows[group] for group in shared])
        return attempt.model_copy(update={"run": attempt.run.model_copy(update={"answer": table})})

    if compare_tables(restricted(writer, w_rows), restricted(checker, c_rows), facts) is not None:
        return None
    position = {id(row): index for index, row in enumerate(writer.run.answer.rows)}
    return sorted(position[id(w_rows[group])] for group in shared), only_writer, only_checker

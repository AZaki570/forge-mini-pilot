"""Row-by-row comparison of two table answers. Plain code, no LLM.

Both sides declare their key columns and count column. Groups must match, the count per
group must match exactly, and every value must agree within the referee's tolerance.
Feedback names the kind of problem only, never a group name or a value.
"""
from forge.contracts import Attempt, Scalar, Table, Verdict

FEEDBACK = {
    "shape": "The two independent checks gave different kinds of answer. Follow the answer shape asked for, "
             "and declare key_columns and n_column.",
    "groups": "The two independent checks found different groups. Check filters, how blanks are grouped, "
              "and the band labels in the COUNTING RULES.",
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


def _by_name(writer_names: list[str], checker_names: list[str]) -> list[str]:
    """Checker columns in the writer's order when both sides use the same names; otherwise as given."""
    lookup = {name.strip().lower(): name for name in checker_names}
    if sorted(lookup) != sorted(name.strip().lower() for name in writer_names):
        return checker_names
    return [lookup[name.strip().lower()] for name in writer_names]


def _layout(attempt: Attempt) -> tuple[list[str], str | None, list[str]]:
    """Key columns, count column and value columns of one side's table."""
    table: Table = attempt.run.answer
    keys, n_column = attempt.reply.key_columns, attempt.reply.n_column
    for name in [*keys, *([n_column] if n_column else [])]:
        if name not in table.columns:
            raise _Problem("shape", f"the {attempt.agent} declared column {name!r}, which is not in its table")
    values = [name for name in table.columns if name not in keys and name != n_column]
    if not keys and len(table.rows) != 1:
        raise _Problem("shape", f"the {attempt.agent}'s table has several rows but no key columns")
    return keys, n_column, values


def _rows_by_group(attempt: Attempt, keys: list[str]) -> dict[tuple, dict]:
    grouped = {}
    for row in attempt.run.answer.rows:
        group = tuple(_key(row.get(name)) for name in keys)
        if group in grouped:
            raise _Problem("groups", f"the {attempt.agent}'s table repeats group {group}")
        grouped[group] = row
    return grouped


def _same_count(a: Scalar | None, b: Scalar | None) -> bool:
    if a is None or b is None:
        return a is b
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return False


def _cell_problem(value: Scalar | None, unit: str, attempt: Attempt, facts: dict) -> str | None:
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
        if len(ranged) == 1:
            low, high = facts["ranges"][ranged[0]]
            if not low <= value <= high:
                return f"a value is outside the valid range of {ranged[0]} ({low:g} to {high:g})"
    return None


def _check(writer: Attempt, checker: Attempt, facts: dict) -> None:
    from forge.referee import _answers_agree

    w_keys, w_n, w_values = _layout(writer)
    c_keys, c_n, c_values = _layout(checker)
    c_keys, c_values = _by_name(w_keys, c_keys), _by_name(w_values, c_values)
    if len(w_keys) != len(c_keys):
        raise _Problem("shape", "the tables are grouped by a different number of columns")
    if (w_n is None) != (c_n is None):
        raise _Problem("shape", "only one table has a per-group count")
    w_rows, c_rows = _rows_by_group(writer, w_keys), _rows_by_group(checker, c_keys)
    if set(w_rows) != set(c_rows):
        only_writer = sorted(set(w_rows) - set(c_rows))
        only_checker = sorted(set(c_rows) - set(w_rows))
        raise _Problem("groups", f"groups only the writer has: {only_writer}; only the checker has: {only_checker}")

    unit = writer.reply.unit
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
            problem = _cell_problem(w_row.get(w_name), unit, writer, facts)
            if problem:
                raise _Problem("sanity", f"group {group}, {w_name}: {problem}")

    def same_column(w_name: str, c_name: str) -> bool:
        for group in groups:
            w_value, c_value = w_rows[group].get(w_name), c_rows[group].get(c_name)
            if (w_value is None) != (c_value is None):
                return False
            if w_value is not None and not _answers_agree(w_value, c_value, unit):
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

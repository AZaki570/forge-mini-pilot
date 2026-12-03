"""Plain-language account of why an answer could not be verified. No LLM, and never any patient values.

Everything here is built from categories, names, counts and our own error messages. Result values, group
labels and the other method's answer are deliberately left out: a number that failed its check must not leak
into the screen through the explanation.
"""
import re

from forge.contracts import Attempt, Table
from forge.referee import SAFE_ERROR_PREFIXES, _safe_error
from sql_agent.state import MethodReport, RoundReport
from verification.settings import debug_output_enabled

SQL_METHOD = "SQL agent"
PANDAS_METHOD = "Independent pandas check"
PANDAS_WRITER_METHOD = "Forge writer (pandas)"
SQL_CHECK_METHOD = "Independent SQL checker"
_NAMES = {"sql_agent": SQL_METHOD, "pandas_check": PANDAS_METHOD, "pandas_writer": PANDAS_WRITER_METHOD,
          "sql_check": SQL_CHECK_METHOD}

SQL_CHECKER_NOTE = (
    "Right now an answer is checked by the SQL agent and a separate SQL checker with its own counting rules and "
    "self-review. If no separate checker model is configured, both use the model provider you selected, so "
    "a disagreement means they read your question differently or one of them failed. It does not prove which one is right."
)

# The checker is a second calculation in pandas, written by a separate call to the same model provider.
# There is no second SQL agent, so say so plainly instead of implying two separate agents.
ARCHITECTURE_NOTE = (
    "Right now an answer is checked by one SQL agent and one independent pandas calculation. Both are written by "
    "the model provider you selected, and there is no second SQL agent, so a disagreement means the two methods "
    "read your question differently or one of them failed. It does not prove which one is right."
)

# Messages written by our own adapter code (not copied from data), safe to show in full.
_OWN_WRITER_ERRORS = ("SQL agent did not", "answer table has", "answer has a value type")

EXPLANATIONS = {
    "failed_run": "One of the two methods could not produce an answer to compare, so there was nothing to check it against.",
    "unit": "The two methods counted different things, for example patients in one and ICU days in the other.",
    "denominator": "The two methods gave a percentage out of different totals, for example out of patients in one and out of ICU days in the other.",
    "shape": "The two methods gave answers with different layouts (a single number versus a table, or different grouping or count columns), so they could not be compared.",
    "groups": "The two methods returned different groups: one included groups the other left out, which usually means a filter was applied by only one of them.",
    "counts": "The two methods agreed on the groups but counted a different number of patients in at least one group.",
    "values": "Both methods ran and counted the same kind of thing, but their results did not match.",
    "columns": "The two methods used different columns of your data to answer, which usually means they understood the question differently.",
    "sanity": "The result is outside what is possible for this data (for example more patients than the cohort holds), so it was not shown.",
}

SUGGESTIONS = {
    "failed_run": [
        "Ask again; a one-off failure often clears on a second try.",
        "Make the question simpler or ask for one group or measure at a time.",
        "If it keeps failing, use Send to data team and include the SQL below.",
    ],
    "unit": [
        "Say what to count: patients, ICU stays, or ICU days (patient-days).",
        "For example: \"How many different patients...\" or \"How many patient-days...\".",
    ],
    "denominator": [
        "Say what the percentage is out of, for example \"percent of patients\" or \"percent of ICU days\".",
    ],
    "shape": [
        "Say whether you want one overall number or a breakdown by group.",
    ],
    "groups": [
        "State every condition that limits who is included (for example a diagnosis, ventilation or a time window) so both methods apply it.",
        "Open Show SQL and Show the checker's code below and compare their WHERE conditions.",
        "Name the groups you want compared and the column that defines them.",
        "Check the categories in the Variable Dictionary and use those exact names.",
    ],
    "counts": [
        "Say whether each patient should be counted once, or once per day or stay.",
    ],
    "values": [
        "Spell out the filters and the time window, for example \"at any point during the ICU stay\".",
        "Say whether repeated measurements should be averaged first or counted separately.",
        "Open Show SQL and Show pandas code below to see where the two differ.",
    ],
    "columns": [
        "Name the variable you mean, using its name from the Variable Dictionary.",
        "Open Show SQL and Show pandas code below to see which columns each method used.",
    ],
    "sanity": [
        "Check the question's filters; a very small or very large cohort can push a result outside what is possible.",
        "Use Send to data team if the question looks right.",
    ],
}


def _friendly(error: str, kind: str) -> str | None:
    """Plain wording for errors raised while reading a model's reply (never data: these are about the reply's format)."""
    who = {"pandas_check": "checker", "pandas_writer": "writer", "sql_check": "SQL checker"}.get(kind, "SQL agent")
    if "reply is missing or has bad fields" in error:
        unit = re.search(r"unit\s+Input should be[^\n]*?input_value='([A-Za-z0-9 _%./-]{1,30})'", error)
        extra = f" (it labelled the answer's unit \"{unit.group(1)}\", which the system does not recognise)" if unit else ""
        return f"The {who}'s reply was not in the expected format{extra}."
    if "reply JSON is malformed" in error or "no JSON object found" in error:
        return f"The {who}'s reply was not valid JSON."
    if error.startswith("Agent error:"):
        kind_of_error = error[len("Agent error:"):].split(":")[0].strip()[:40] or "an error"
        return f"The model call for the {who} failed ({kind_of_error})."
    return None


def _detail(attempt: Attempt, kind: str) -> str | None:
    """A value-free sentence about why a method failed, or None when it ran."""
    if attempt.run.ok:
        return None
    error = attempt.run.error or "unknown error"
    friendly = _friendly(error, kind)
    if friendly:
        return friendly
    if kind == "sql_agent" and error.startswith(_OWN_WRITER_ERRORS):
        return error[:300]
    if kind == "sql_check" and error.startswith("SQL checker:"):
        reason = clean_reason(error[len("SQL checker:"):])
        text = f"SQL checker: {reason}"
        # The raw model text (it may be cut mid-sentence) is shown only in debug output.
        return f"{text} [raw: {error[:300]}]" if debug_output_enabled() else text
    if kind not in ("sql_agent", "sql_check") and error.startswith(SAFE_ERROR_PREFIXES):
        return error[:300]
    return _safe_error(error)


def _group_count(attempt: Attempt) -> str:
    answer = attempt.run.answer
    n = len(answer.rows) if isinstance(answer, Table) else 1
    return f"{n} row{'s' if n != 1 else ''}"


_SENTENCE = re.compile(r"^(.{12,200}?[.!?])(?:\s|$)", re.S)
GENERIC_REASON = "it could not produce a usable result."


def clean_reason(raw: str, limit: int = 160) -> str:
    """A short, complete sentence from a model's free-text reason: the first sentence, capped, never a fragment cut
    mid-sentence. Falls back to a fixed phrase when no whole sentence is there."""
    text = " ".join((raw or "").split())
    if 0 < len(text) <= limit and text[-1] in ".!?":
        return text
    match = _SENTENCE.match(text)
    if not match and 0 < len(text) <= 80:
        return text  # a short fixed message with no full stop; raw model text is far longer than this
    if not match or len(match.group(1)) > limit:
        return GENERIC_REASON
    return match.group(1)


def method_report(attempt: Attempt, kind: str) -> MethodReport:
    """Summarise one side's Attempt for the clinician: method name, outcome, shape and row count, columns used, assumptions and code. Never includes result values."""
    answer = attempt.run.answer if attempt.run.ok else None
    shape = None
    rows = None
    if attempt.run.ok:
        is_table = isinstance(answer, Table)
        shape = "table" if is_table else "single value"
        rows = len(answer.rows) if is_table else 1
    return MethodReport(
        name=_NAMES[kind],
        kind=kind,
        outcome="answered" if attempt.run.ok else "failed",
        detail=_detail(attempt, kind),
        unit=attempt.reply.unit if attempt.run.ok or attempt.reply.code else None,
        shape=shape,
        rows=rows,
        columns_used=sorted(attempt.columns_in_code),
        assumptions=[a[:300] for a in attempt.reply.assumptions][:6],
        code=attempt.reply.code or None,
    )


def round_report(number: int, category: str, writer: Attempt, checker: Attempt,
                 checker_label: str = "pandas check", detail: str | None = None) -> RoundReport:
    """One line per round, value-free."""
    if category == "failed_run":
        failed = [name for name, a in (("SQL agent", writer), (checker_label, checker)) if not a.run.ok]
        summary = f"The {' and the '.join(failed)} could not produce an answer."
    elif category == "columns":
        only_sql = sorted(set(writer.columns_in_code) - set(checker.columns_in_code))
        only_pandas = sorted(set(checker.columns_in_code) - set(writer.columns_in_code))
        summary = (
            f"Different columns: only the SQL agent used {', '.join(only_sql) or 'none'}; "
            f"only the {checker_label} used {', '.join(only_pandas) or 'none'}."
        )
    else:
        summary = EXPLANATIONS.get(category, EXPLANATIONS["values"])
        if category == "groups" and _group_count(writer) != _group_count(checker):
            summary += f" The SQL agent returned {_group_count(writer)} and the {checker_label} {_group_count(checker)}."
        if category == "shape" and detail:
            summary += f" Detail: {detail}"  # structure only: column counts and names, never a value
    return RoundReport(round=number, category=category, summary=summary)

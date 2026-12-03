"""Run the question bank through the structured-form WRITER route exactly as production does (no SQL fallback).

  python backend/question_bank/run.py --provider llama_cpp|azure --split heldout|dev|all [--only ID ...] [--out report.json]

Classes: correct | fell_back (unsupported wording, DoesNotFit, empty measures, model error) | silently_wrong (compiled
and ran but differs from truth) | wrongly_fit (a must_not_fit question that compiled) | refused_ok (must_not_fit that
fell back) | unscored (ambiguous, or no truth / compiled for an ambiguous question). Writes nothing to question_log.jsonl.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from question_bank.bank import BANK, Entry  # noqa: E402

_TOKENS = re.compile(r"TOKENS \| in=(\S+) cached=(\S+) out=(\S+) reasoning=(\S+)")


class TokenCounter(logging.Handler):
    """Sums the 'TOKENS | in=.. cached=.. out=.. reasoning=..' lines the usage logger writes."""

    def __init__(self):
        super().__init__(logging.INFO)
        self.reset()

    def reset(self):
        """Zero the counters."""
        self.tokens_in = self.tokens_out = 0

    def emit(self, record):
        """Add the token counts from a usage log line (a `None` value counts as 0)."""
        m = _TOKENS.search(record.getMessage())
        if m:
            self.tokens_in += int(m.group(1) or 0) if m.group(1) != "None" else 0
            self.tokens_out += int(m.group(3) or 0) if m.group(3) != "None" else 0


def frames_equal(got: pd.DataFrame, truth: pd.DataFrame, group_cols, ordered: bool, tol: float = 1e-6) -> bool:
    """Compare by position; a trailing patient-count column on `got` that the truth lacks is ignored."""
    if got.shape[1] == truth.shape[1] + 1:
        got = got.iloc[:, :-1]
    if got.shape != truth.shape:
        return False
    got, truth = got.copy(), truth.copy()
    got.columns = truth.columns = range(truth.shape[1])
    n = len(group_cols)
    if n and not ordered:
        keys = list(range(n))
        for f in (got, truth):
            for k in keys:
                f[k] = f[k].astype(str)
        got = got.sort_values(keys, kind="stable").reset_index(drop=True)
        truth = truth.sort_values(keys, kind="stable").reset_index(drop=True)
    for col in range(truth.shape[1]):
        for a, b in zip(got[col], truth[col]):
            if col < n:
                if str(a) != str(b):
                    return False
            elif pd.isna(a) or pd.isna(b):
                if not (pd.isna(a) and pd.isna(b)):
                    return False
            elif not math.isclose(float(a), float(b), rel_tol=tol, abs_tol=tol):
                return False
    return True


def result_frame(out: dict) -> pd.DataFrame:
    """The `rows`/`columns` of a SQL result dict as a DataFrame (rows may be dicts or lists)."""
    rows, columns = out.get("rows") or [], out.get("columns")
    if rows and isinstance(rows[0], dict):
        return pd.DataFrame(rows)
    return pd.DataFrame([list(r) for r in rows], columns=columns if columns else None)


def run_entry(entry: Entry, frame: pd.DataFrame, make_spec, run_sql, counter: TokenCounter | None = None) -> dict:
    """make_spec(system_prompt, question) -> Spec. Returns one result row."""
    from question.query_spec import DoesNotFit, Spec, apply_question_hints, compile_spec, spec_prompt, unsupported_question

    row = {"id": entry.id, "split": entry.split, "kind": entry.kind, "question": entry.question,
           "class": "", "detail": "", "tokens_in": 0, "tokens_out": 0, "sql": None}
    if counter:
        counter.reset()
    try:
        if unsupported_question(entry.question):
            row.update({"class": "fell_back", "detail": "unsupported wording"})
        else:
            reply = make_spec(spec_prompt(frame), entry.question)
            spec = reply if isinstance(reply, Spec) else Spec.model_validate(reply)
            compiled = compile_spec(apply_question_hints(spec, entry.question, frame), frame)
            row["sql"] = compiled.sql
            out = run_sql(compiled.sql)
            if out.get("status") == "error":
                row.update({"class": "fell_back", "detail": f"sql error: {out.get('error')}"})
                row["sql_error"] = True
            else:
                got = result_frame(out)
                row["_got"] = got
                row["class"] = "compiled"
    except DoesNotFit as exc:
        row.update({"class": "fell_back", "detail": f"does not fit: {exc}"})
    except Exception as exc:  # model or parsing error: production falls back to the SQL writer
        row.update({"class": "fell_back", "detail": f"model error: {type(exc).__name__}: {exc}"[:300]})
    if counter:
        row["tokens_in"], row["tokens_out"] = counter.tokens_in, counter.tokens_out

    got = row.pop("_got", None)
    if row["class"] == "compiled":
        if entry.kind == "must_not_fit":
            row["class"] = "wrongly_fit"
        elif entry.kind == "ambiguous":
            row["class"] = "unscored"
        elif entry.truth is None:
            row["class"] = "unscored"
        else:
            try:
                ok = frames_equal(got, entry.truth(frame), entry.group_cols, entry.ordered)
            except Exception as exc:
                ok, row["detail"] = False, f"compare error: {exc}"
            row["class"] = "correct" if ok else "silently_wrong"
    elif row["class"] == "fell_back" and entry.kind == "must_not_fit":
        row["class"] = "refused_ok"
    return row


def summarize(rows: list[dict]) -> str:
    """Plain-text report: one line per question, counts by split and kind, mean tokens per question, and the silently_wrong / wrongly_fit totals."""
    lines = [f"{'id':32} {'split':8} {'kind':13} {'class':15} tok_in tok_out"]
    for r in rows:
        lines.append(f"{r['id']:32} {r['split']:8} {r['kind']:13} {r['class']:15} {r['tokens_in']:6} {r['tokens_out']:7}")
    for key in ("split", "kind"):
        lines.append(f"\nby {key}:")
        groups = defaultdict(Counter)
        for r in rows:
            groups[r[key]][r["class"]] += 1
        for name, counts in sorted(groups.items()):
            lines.append(f"  {name:13} " + ", ".join(f"{c}={n}" for c, n in sorted(counts.items())))
    if rows:
        lines.append(f"\nmean tokens per question: in={sum(r['tokens_in'] for r in rows) / len(rows):.0f} "
                     f"out={sum(r['tokens_out'] for r in rows) / len(rows):.0f}")
    lines.append(f"silently_wrong: {sum(r['class'] == 'silently_wrong' for r in rows)}   "
                 f"wrongly_fit: {sum(r['class'] == 'wrongly_fit' for r in rows)}")
    return "\n".join(lines)


def select(split: str = "all", only: list[str] | None = None) -> list[Entry]:
    """The bank entries of the chosen split ('all' keeps every split), optionally only the listed ids."""
    entries = [e for e in BANK if split == "all" or e.split == split]
    return [e for e in entries if e.id in only] if only else entries


def run_bank(entries, frame, make_spec, run_sql, counter=None) -> list[dict]:
    """Run each entry through `run_entry` and return the result rows."""
    return [run_entry(e, frame, make_spec, run_sql, counter) for e in entries]


def main(argv=None) -> int:
    """CLI entry point (see the module docstring for the arguments). Calls the real model for the chosen provider; run only on purpose."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--provider", choices=["llama_cpp", "azure"], required=True)
    ap.add_argument("--split", choices=["heldout", "dev", "all"], default="heldout")
    ap.add_argument("--only", nargs="*", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)

    from question.query_spec import Spec
    from sql_agent.agent import create_chat_model
    from sql_agent.callbacks import UsageLogger
    from sql_agent.tools.database import read_data
    from sql_agent.tools.execution import run_sql

    counter = TokenCounter()
    for name in ("forge.sql_agent", "sql_agent"):
        logging.getLogger(name).addHandler(counter)
    model = create_chat_model(args.provider)
    writer = model.with_structured_output(Spec)

    def make_spec(system, question):
        return writer.invoke([("system", system), ("user", question)], config={"callbacks": [UsageLogger()]})

    frame = read_data()
    rows = run_bank(select(args.split, args.only), frame, make_spec, run_sql, counter)
    print(summarize(rows))
    if args.out:
        Path(args.out).write_text(json.dumps(rows, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())

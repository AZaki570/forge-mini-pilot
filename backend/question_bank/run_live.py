"""Run the held-out questions END TO END against a running API server, one at a time, and grade the answers.

    python backend/question_bank/run_live.py --server-url http://localhost:8090 --out results.json \
        --log-path <repo or copy>/backend/sql_agent/agent.log [--only a1,b2] [--timeout 720]

Verdicts: correct | silently_wrong (a table was shown and it differs from the pandas truth) | honest_failure (no table:
error / could not verify) | wrongly_refused (the question was refused / answered as a general question).
Questions are run serially so the log window between two questions belongs to one question: model calls and tokens are
read from the `TOKENS | in=.. cached=.. out=..` lines the server wrote in that window. Point --log-path at the log of
the server you are testing. Local llama_cpp only: this script never calls /v1/model.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from question_bank.heldout import DATA, ENTRIES  # noqa: E402

DICTIONARY = DATA.parent / "data_dictionary.csv"
TOKENS = re.compile(r"TOKENS \| in=(\d+) cached=(\d+) out=(\d+)")
INTERESTING = re.compile(r"SPEC \||RETRY|REPAIR|VERIFY \| valid=False|rewrite|CROSS CHECK|MODEL ERROR|gave up|budget|WARNING|ERROR")


def post(base: str, path: str, body: dict, timeout: float):
    """POST a JSON body to the running API server and return the open response."""
    request = urllib.request.Request(base + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return urllib.request.urlopen(request, timeout=timeout)


def get_json(base: str, path: str, timeout: float = 20):
    """GET a path from the API server and return the parsed JSON."""
    return json.load(urllib.request.urlopen(base + path, timeout=timeout))


def ask(base: str, dataset_id: str, question: str, deadline: float) -> tuple[dict | None, str | None, list[str]]:
    """Returns (result payload, error text, progress messages)."""
    progress, result, error = [], None, None
    response = post(base, "/v1/query/stream", {"dataset_id": dataset_id, "question": question}, timeout=120)
    for raw in response:
        if time.time() > deadline:
            error = "client timeout"
            break
        line = raw.decode("utf-8", "replace").strip()
        if not line.startswith("data: "):
            continue
        event = json.loads(line[6:])
        if event.get("type") == "progress":
            progress.append(event.get("message", ""))
        elif event.get("type") == "result":
            result = event.get("payload", {}).get("result")
        elif event.get("type") == "error":
            error = event.get("message")
    return result, error, progress


# ------------------------------------------------------------------------------------------------ grading
def tokens_of(text: str) -> str:
    """Lower-cased alphanumeric words of a text, joined by single spaces (for loose label matching)."""
    return " ".join(re.findall(r"[a-z0-9]+", str(text).lower()))


def numbers_of(values) -> list[float]:
    """The numeric values among `values` (bools and None skipped; numeric strings parsed)."""
    out = []
    for value in values:
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, (int, float)):
            out.append(float(value))
        elif isinstance(value, str):
            try:
                out.append(float(value))
            except ValueError:
                pass
    return out


def near(a: float, b: float) -> bool:
    """Tolerance 0.01 (a value the system rounded to one decimal gets 0.05)."""
    return abs(a - b) <= 0.011 or (abs(a - round(a, 1)) < 1e-9 and abs(a - b) <= 0.051)


def contains_all(pool: list[float], needed: list[float]) -> bool:
    """True when every number in `needed` can be matched (within `near`) to a distinct value in `pool`."""
    pool = list(pool)
    for number in needed:
        for i, value in enumerate(pool):
            if near(value, number):
                pool.pop(i)
                break
        else:
            return False
    return True


def grade_table(truth: pd.DataFrame, columns: list[str], rows: list[dict], group_cols: tuple[str, ...], ordered: bool) -> dict:
    """Numbers decide; labels are judged loosely (reported, not decisive)."""
    sys_rows = [{"nums": numbers_of(r.get(c) for c in columns), "text": " ".join(str(r.get(c)) for c in columns
                                                                                if not isinstance(r.get(c), (int, float)) or isinstance(r.get(c), bool))}
                for r in rows]
    truth_rows = []
    for _, tr in truth.iterrows():
        nums = [float(v) for c, v in tr.items() if isinstance(v, (int, float)) and not isinstance(v, bool) and pd.notna(v)]
        labels = [str(v) for c, v in tr.items() if isinstance(v, str)]
        truth_rows.append({"nums": nums, "labels": labels})
    for scale, name in ((1.0, "ok"), (100.0, "scale_x100"), (0.01, "scale_div100")):
        used, matched, order = set(), [], []
        for ti, tr in enumerate(truth_rows):
            for si, sr in enumerate(sys_rows):
                if si in used:
                    continue
                pool = [v * scale if (scale != 1.0 and 0 <= v <= (1.0 if scale == 100.0 else 100.0) and v != round(v)) else v
                        for v in sr["nums"]] if scale != 1.0 else sr["nums"]
                if contains_all(pool, tr["nums"]):
                    used.add(si)
                    matched.append(ti)
                    order.append(si)
                    break
        if len(matched) == len(truth_rows):
            extra = len(sys_rows) - len(truth_rows)
            label_ok = all(all(any(t in tokens_of(sr["text"]) for t in tokens_of(label).split()) for label in tr["labels"])
                           for tr, sr in zip(truth_rows, [sys_rows[i] for i in order]))
            in_order = order == sorted(order)
            return {"numbers_match": True, "scale": name, "extra_rows": extra, "labels_loose_ok": label_ok,
                    "order_ok": (in_order or not ordered)}
    return {"numbers_match": False, "matched_rows": len(matched), "truth_rows": len(truth_rows), "system_rows": len(sys_rows)}


def verdict_of(entry, result: dict | None, error: str | None, truth: pd.DataFrame) -> dict:
    """Grade one live answer: honest_failure (no table), wrongly_refused (answered as a general question or asked to clarify), correct, or silently_wrong when a table differs from the pandas truth."""
    if result is None:
        return {"verdict": "honest_failure", "why": error or "no result"}
    meta = result.get("metadata") or {}
    check = meta.get("cross_check") or {}
    columns = [c["key"] for c in (result.get("data") or {}).get("columns", [])]
    rows = (result.get("data") or {}).get("rows", [])
    if check.get("category") == "general_answer":
        return {"verdict": "wrongly_refused", "why": "answered as a general question"}
    if result.get("status") == "clarification_required":
        return {"verdict": "wrongly_refused", "why": "asked for clarification"}
    if result.get("status") != "success" or check.get("status") == "disagreed" or not rows:
        why = (result.get("error") or check.get("reason") or check.get("explanation") or "no table")[:300]
        return {"verdict": "honest_failure", "why": why}
    grade = grade_table(truth, columns, rows, entry.group_cols, entry.ordered)
    if grade["numbers_match"] and grade["order_ok"] and grade["scale"] == "ok" and grade["extra_rows"] <= 0:
        return {"verdict": "correct", "grade": grade}
    if grade["numbers_match"] and grade["order_ok"] and grade["scale"] == "ok" and grade["extra_rows"] > 0:
        return {"verdict": "correct", "grade": grade, "why": f"{grade['extra_rows']} extra row(s)"}
    return {"verdict": "silently_wrong", "grade": grade}


# ------------------------------------------------------------------------------------------------ main
def main() -> None:
    """CLI entry point: refuses to run unless the server's model is llama_cpp, mounts the synthetic dataset, asks each held-out question in turn and writes the graded results."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--server-url", default="http://localhost:8000")
    parser.add_argument("--out", required=True)
    parser.add_argument("--log-path", required=True, help="agent.log of the server under test (token counts)")
    parser.add_argument("--dataset-id", default="heldout-eval")
    parser.add_argument("--only", default="", help="comma separated ids")
    parser.add_argument("--timeout", type=float, default=720)
    args = parser.parse_args()

    base = args.server_url.rstrip("/")
    model = get_json(base, "/v1/model")
    print("model:", model, flush=True)
    if "llama_cpp" not in json.dumps(model):
        sys.exit("refusing to run: the server's model is not llama_cpp")
    mounted = json.load(post(base, "/v1/datasets/mount", {
        "dataset_id": args.dataset_id, "cohort_csv": DATA.read_text(), "dictionary_csv": DICTIONARY.read_text(),
        "confirm_issues": True}, timeout=120))
    print("mounted:", mounted.get("row_count"), flush=True)

    df = pd.read_csv(DATA)
    wanted = {i.strip() for i in args.only.split(",") if i.strip()}
    log_path = Path(args.log_path)
    results = json.loads(Path(args.out).read_text()) if Path(args.out).exists() else {}
    for entry in ENTRIES:
        if wanted and entry.id not in wanted:
            continue
        truth = entry.truth(df)
        offset = log_path.stat().st_size if log_path.exists() else 0
        started = time.time()
        try:
            result, error, progress = ask(base, args.dataset_id, entry.question, started + args.timeout)
        except Exception as exc:  # connection dropped etc.
            result, error, progress = None, f"{type(exc).__name__}: {exc}", []
        wall = round(time.time() - started, 1)
        window = ""
        if log_path.exists():
            with log_path.open("rb") as handle:
                handle.seek(offset)
                window = handle.read().decode("utf-8", "replace")
        calls = TOKENS.findall(window)
        record = {
            "id": entry.id, "category": entry.category, "wall_s": wall,
            "model_calls": len(calls), "input_tokens": sum(int(c[0]) for c in calls),
            "cached_tokens": sum(int(c[1]) for c in calls), "output_tokens": sum(int(c[2]) for c in calls),
            **verdict_of(entry, result, error, truth),
            "cross_check": ((result or {}).get("metadata") or {}).get("cross_check", {}) and
            {k: ((result or {}).get("metadata") or {}).get("cross_check", {}).get(k) for k in ("status", "category", "rounds", "reason")},
            "table": {"columns": [c["key"] for c in ((result or {}).get("data") or {}).get("columns", [])],
                      "rows": ((result or {}).get("data") or {}).get("rows", [])[:30]},
            "methods": [{"name": m.get("name"), "outcome": m.get("outcome"), "detail": (m.get("detail") or "")[:500],
                         "rows": m.get("rows"), "unit": m.get("unit"), "code": (m.get("code") or "")[:2200]}
                        for m in (((result or {}).get("metadata") or {}).get("cross_check") or {}).get("methods", [])],
            "explanation": (((result or {}).get("metadata") or {}).get("cross_check") or {}).get("explanation"),
            "parts": [{"question": p.get("question"), "status": p.get("status"),
                       "cross_check": ((p.get("metadata") or {}).get("cross_check") or {}).get("status"),
                       "category": ((p.get("metadata") or {}).get("cross_check") or {}).get("category")}
                      for p in (result or {}).get("parts", [])],
            "truth": json.loads(truth.to_json(orient="records")),
            "log_lines": [line[:400] for line in window.splitlines() if INTERESTING.search(line)][:60],
            "sql": ((result or {}).get("metadata") or {}).get("sql"),
        }
        results[entry.id] = record
        Path(args.out).write_text(json.dumps(results, indent=1, default=str))
        print(f"{entry.id:3} {entry.category} {record['verdict']:15} calls={record['model_calls']:3} in={record['input_tokens']:6} "
              f"out={record['output_tokens']:5} {wall:6.1f}s", flush=True)
    counts: dict[str, int] = {}
    for record in results.values():
        counts[record["verdict"]] = counts.get(record["verdict"], 0) + 1
    print("summary:", counts, flush=True)


if __name__ == "__main__":
    main()

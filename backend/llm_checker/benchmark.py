"""Evaluate the Checker against the repository's synthetic benchmark."""

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import time

from .agent import check_question
from .provider import configure_model
try:
    from sql_agent.tools.database import DB_PATH, DATA_DESCRIPTION_PATH
except ImportError:  # pragma: no cover - run as `backend.llm_checker` from the repository root
    from backend.sql_agent.tools.database import DB_PATH, DATA_DESCRIPTION_PATH

ROOT = Path(__file__).resolve().parents[2]


def answers_match(actual, expected: str) -> bool:
    """Use the existing benchmark's absolute rounding tolerance."""
    if isinstance(actual, bool) or actual is None:
        return False
    try:
        number = float(actual)
        target = float(expected)
    except (TypeError, ValueError):
        return str(actual).strip().casefold() == expected.strip().casefold()
    return math.isfinite(number) and math.isfinite(target) and abs(number - target) <= 0.06


def extract_scalar(execution: dict):
    """The single value of a one-row, one-column, non-truncated execution result; None for any other shape."""
    rows = execution.get("rows") or []
    columns = execution.get("columns") or []
    if execution.get("truncated") or len(rows) != 1 or len(columns) != 1:
        raise ValueError("Benchmark expects one row and one column.")
    return rows[0][columns[0]]


def file_hash(path: Path) -> str:
    """SHA-256 hex digest of a file's bytes (identifies the exact benchmark file a run used)."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    """CLI entry point for the checker benchmark run."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", help="Override the configured model or Azure deployment.")
    parser.add_argument("--max-attempts", type=int, choices=range(1, 4), default=1)
    parser.add_argument("--benchmark", type=Path, default=ROOT / "backend" / "forge" / "benchmark.csv")
    parser.add_argument("--output", type=Path, default=ROOT / "checker_reports")
    parser.add_argument("--limit", type=int, help="Run only the first N questions.")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")

    with args.benchmark.open(newline="", encoding="utf-8-sig") as source:
        reader = csv.DictReader(source)
        required = {"id", "question", "gold_answer"}
        if not required.issubset(reader.fieldnames or []):
            parser.error("Benchmark requires id, question and gold_answer columns.")
        cases = list(reader)
    if args.limit:
        cases = cases[:args.limit]
    if not cases or len({case["id"] for case in cases}) != len(cases):
        parser.error("Benchmark must contain cases with unique IDs.")

    # Hash inputs before starting so a report identifies the evaluated files.
    inputs = {
        "benchmark": file_hash(args.benchmark),
        "dataset": file_hash(Path(DB_PATH)),
        "dictionary": file_hash(Path(DATA_DESCRIPTION_PATH)),
    }
    args.output.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    csv_path = args.output / f"{stamp}.csv"
    json_path = args.output / f"{stamp}.json"
    try:
        provider, model_name, model = configure_model(args.model)
    except ValueError as exc:
        parser.error(str(exc))
    details = []
    fields = [
        "id", "question", "trap", "label", "expected", "actual", "status",
        "attempts", "seconds", "sql", "unit", "grain", "reason",
    ]
    with csv_path.open("x", newline="", encoding="utf-8") as target:
        writer = csv.DictWriter(target, fieldnames=fields)
        writer.writeheader()
        for case in cases:
            start = time.perf_counter()
            row = {
                "id": case["id"], "question": case["question"],
                "trap": case.get("trap", ""), "expected": case["gold_answer"],
                "actual": None, "label": "ERROR", "status": "error",
                "attempts": 0, "sql": "", "unit": "", "grain": "", "reason": "",
            }
            result_payload = None
            try:
                result = check_question(case["question"], model, max_attempts=args.max_attempts)
                result_payload = result.model_dump()
                row.update(status=result.status, attempts=result.attempts, reason=result.reason or "")
                if result.candidate:
                    row.update(
                        sql=result.candidate.sql or "", unit=result.candidate.unit or "",
                        grain=result.candidate.grain or "",
                    )
                if result.status == "completed":
                    actual = extract_scalar(result.execution or {})
                    row["actual"] = actual
                    row["label"] = "PASS" if answers_match(actual, case["gold_answer"]) else "WRONG"
                elif result.status == "clarification_required":
                    row["label"] = "CLARIFICATION"
                    row["reason"] = result.candidate.clarification_question if result.candidate else ""
                else:
                    row["label"] = "CANNOT_VERIFY"
            except Exception as exc:
                row["reason"] = f"{type(exc).__name__}: {exc}"
            row["seconds"] = round(time.perf_counter() - start, 2)
            writer.writerow(row)
            target.flush()
            details.append({"case": row, "checker_result": result_payload})
            print(f"{case['id']} {row['label']} expected={row['expected']} actual={row['actual']}", flush=True)

    counts = {label: sum(item["case"]["label"] == label for item in details)
              for label in ("PASS", "WRONG", "CLARIFICATION", "CANNOT_VERIFY", "ERROR")}
    total = len(details)
    answered = counts["PASS"] + counts["WRONG"]
    report = {
        "provider": provider, "model": model_name,
        "max_attempts": args.max_attempts, "input_sha256": inputs,
        "started_utc": stamp, "total": total, "counts": counts,
        "accuracy_all_questions": counts["PASS"] / total,
        "accuracy_completed_answers": counts["PASS"] / answered if answered else None,
        "wrong_completed_rate_all_questions": counts["WRONG"] / total,
        "comparison": "Scalar results only; absolute numeric tolerance 0.06; case-insensitive text.",
        "results": details,
    }
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Accuracy: {counts['PASS']}/{total} ({100 * counts['PASS'] / total:.1f}%)")
    print(f"Counts: {counts}")
    print(f"Reports: {csv_path} and {json_path}")
    return 0 if counts["PASS"] == total else 1


if __name__ == "__main__":
    raise SystemExit(main())

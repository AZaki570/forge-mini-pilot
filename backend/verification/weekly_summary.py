"""Weekly summary of the question log: how many questions, how they ended, what people ask most.

Usage (from backend/):  PYTHONPATH=.. python -m verification.weekly_summary [--days 7]
"""
import argparse
import json
import os
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.state_dir import state_path

DEFAULT_QUESTION_LOG = state_path("question_log.jsonl")
# SECUREQUERY_QUESTION_LOG points a test or scratch server at its own file, so it never touches the real history.
QUESTION_LOG = Path(os.environ["SECUREQUERY_QUESTION_LOG"]).expanduser() if os.environ.get("SECUREQUERY_QUESTION_LOG", "").strip() else DEFAULT_QUESTION_LOG


def _outcome(line: dict) -> str:
    if line["status"] == "clarification_required":
        return "clarify"
    return line["cross_check"] or line["status"]


def summarize(path: Path, since: datetime) -> dict:
    """Count questions in the log since a date: totals, outcome counts and the 10 most asked questions."""
    lines = []
    if path.exists():
        for raw in path.read_text().splitlines():
            line = json.loads(raw)
            if datetime.fromisoformat(line["time"]) >= since:
                lines.append(line)
    asked = Counter(line["question"].strip().lower() for line in lines)
    return {
        "questions": len(lines),
        "by_outcome": dict(Counter(_outcome(line) for line in lines)),
        "most_asked": asked.most_common(10),
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: prints the summary for the last `--days` days."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--days", type=int, default=7)
    args = parser.parse_args(argv)
    summary = summarize(QUESTION_LOG, since=datetime.now(timezone.utc) - timedelta(days=args.days))
    print(f"Last {args.days} days: {summary['questions']} questions")
    for outcome, count in sorted(summary["by_outcome"].items()):
        print(f"  {outcome}: {count}")
    print("Most asked:")
    for question, count in summary["most_asked"]:
        print(f"  {count} × {question}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

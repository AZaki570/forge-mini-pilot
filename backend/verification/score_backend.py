"""Benchmark score for the backend path: correct, wrong, can't verify, clarify, errors.

"Wrong" means the cross-check agreed on an answer that does not match gold. It must stay 0.

Usage (from backend/):  PYTHONPATH=.. python -m verification.score_backend --fake
"""
import argparse
from typing import Callable

from pydantic import BaseModel

from sql_agent.state import FinalResult
from verification.benchmark_runner import answer_of, matches_gold


# Counts of benchmark outcomes (correct, wrong, cannot_verify, clarify, errors) and the mean number of rounds.
class ScoreReport(BaseModel):
    total: int = 0
    correct: int = 0
    wrong: int = 0
    cannot_verify: int = 0
    clarify: int = 0
    errors: int = 0
    mean_rounds: float = 0.0
    per_question: list[dict] = []


COUNT_FIELD = {"correct": "correct", "wrong": "wrong", "cannot_verify": "cannot_verify",
               "clarify": "clarify", "error": "errors"}


def _outcome(result: FinalResult, gold) -> str:
    cross = result.metadata.cross_check if result.metadata else None
    if result.status == "clarification_required":
        return "clarify"
    if cross and cross.status == "agreed":
        return "correct" if result.data and matches_gold(answer_of(result), gold) else "wrong"
    if cross and cross.status == "disagreed":
        return "cannot_verify"
    return "error"


def score(rows: list[dict], run_question: Callable[[dict], FinalResult]) -> ScoreReport:
    """Run every benchmark row through `run_question` and tally the outcomes into a ScoreReport."""
    report = ScoreReport()
    rounds = []
    for row in rows:
        result = run_question(row)
        outcome = _outcome(result, row["gold_answer"])
        cross = result.metadata.cross_check if result.metadata else None
        if cross and cross.status in ("agreed", "disagreed"):
            rounds.append(cross.rounds)
        got = answer_of(result) if result.data and result.data.rows else None
        report.per_question.append({"id": row["id"], "outcome": outcome, "gold": row["gold_answer"], "got": got,
                                    "rounds": cross.rounds if cross else 0})
        report.total += 1
        field = COUNT_FIELD[outcome]
        setattr(report, field, getattr(report, field) + 1)
    report.mean_rounds = sum(rounds) / len(rounds) if rounds else 0.0
    return report


def main(argv: list[str] | None = None) -> int:
    """CLI entry point. Only `--fake` runs are allowed for now; real runs are refused."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fake", action="store_true", help="script both LLMs with known-correct answers")
    args = parser.parse_args(argv)
    if not args.fake:
        print("Real runs call the AI service and are off until the team approves API use. Use --fake for now.")
        return 2

    from verification.benchmark_runner import fake_run_question, load_benchmark
    report = score(load_benchmark(), fake_run_question())
    for item in report.per_question:
        print(f"{item['outcome'].upper():14} {item['id']}  gold={item['gold']}  got={item['got']}  rounds={item['rounds']}")
    print(f"\nScore: {report.correct}/{report.total} correct, {report.wrong} wrong, "
          f"{report.cannot_verify} can't verify, {report.clarify} clarify, mean rounds {report.mean_rounds:.1f}")
    return 1 if report.wrong else 0


if __name__ == "__main__":
    raise SystemExit(main())

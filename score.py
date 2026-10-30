"""Runs every benchmark question through the pipeline and scores it.

Usage:
    python3 score.py          # real LLM, provider from .env
    python3 score.py --fake   # benchmark gold code, no LLM (checks the pipeline itself)

WRONG means the pipeline said "verified" with an answer that does not match gold. It must stay 0.
Writes results.csv in the current folder.
"""
import argparse

import pandas as pd

from forge.agents import make_checker, make_writer
from forge.fakes import BENCHMARK_PATH, gold_agent
from forge.pipeline import ask
from forge.prep import parse_dictionary
from pilot import load_data


def answers_match(answer, gold, tolerance=0.06) -> bool:
    try:
        return abs(float(answer) - float(gold)) <= tolerance
    except (TypeError, ValueError):
        return str(answer).strip().lower() == str(gold).strip().lower()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fake", action="store_true", help="use benchmark gold code instead of an LLM")
    args = parser.parse_args()

    benchmark = pd.read_csv(BENCHMARK_PATH)
    df, dictionary = load_data()
    columns = parse_dictionary(dictionary)
    if args.fake:
        writer = checker = gold_agent()
    else:
        writer, checker = make_writer(), make_checker()

    rows = []
    for _, item in benchmark.iterrows():
        result = ask(item.question, df, columns, writer, checker)
        if result.status != "pass":
            label = "CANT_VERIFY"
        elif answers_match(result.answer, item.gold_answer):
            label = "PASS"
        else:
            label = "WRONG"
        print(f"{label}  {item.id}  gold={item.gold_answer}  got={result.answer}")
        rows.append({"id": item.id, "trap": item.trap, "label": label, "gold": item.gold_answer,
                     "got": result.answer, "status": result.status, "attempts": result.attempts,
                     "code": result.code, "message": result.message})

    results = pd.DataFrame(rows)
    results.to_csv("results.csv", index=False)
    counts = results.label.value_counts()
    print(f"\nScore: {counts.get('PASS', 0)}/{len(results)} correct, {counts.get('WRONG', 0)} wrong, "
          f"{counts.get('CANT_VERIFY', 0)} can't verify")
    return 1 if counts.get("WRONG", 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())

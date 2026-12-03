"""Runs every benchmark question through the pilot and scores it.

Usage:
    python score.py                              # calls your LLM for each question
    python score.py --responses responses.json   # scores code you already have ({"Q01": "code", ...})
"""
import json
import sys

import pandas as pd

from pilot import ask, load_data, run_code


def answers_match(model_answer, gold_answer, tolerance=0.06):
    try:
        cleaned_answer = str(model_answer).strip().rstrip("%").strip()
        return abs(float(cleaned_answer) - float(gold_answer)) <= tolerance
    except (TypeError, ValueError):
        return str(model_answer).strip().lower() == str(gold_answer).strip().lower()


def main():
    benchmark = pd.read_csv("backend/forge/benchmark.csv")
    saved_responses = None
    if "--responses" in sys.argv:
        with open(sys.argv[sys.argv.index("--responses") + 1]) as responses_file:
            saved_responses = json.load(responses_file)
        df, _ = load_data()

    result_rows = []
    for _, benchmark_row in benchmark.iterrows():
        if saved_responses is not None:
            code = saved_responses.get(benchmark_row.id, "")
            model_answer = run_code(code, df)
        else:
            model_answer, code = ask(benchmark_row.question)
        if isinstance(model_answer, float):
            model_answer = round(model_answer, 2)
        is_correct = answers_match(model_answer, benchmark_row.gold_answer)
        result_rows.append({
            "id": benchmark_row.id,
            "trap": benchmark_row.trap,
            "gold": benchmark_row.gold_answer,
            "model": model_answer,
            "correct": is_correct,
            "code": code,
        })
        print(f"{'PASS' if is_correct else 'FAIL'}  {benchmark_row.id}  gold={benchmark_row.gold_answer}  model={model_answer}")

    results = pd.DataFrame(result_rows)
    results.to_csv("results.csv", index=False)
    print(f"\nScore: {results.correct.sum()}/{len(results)}  (details in results.csv)")


if __name__ == "__main__":
    main()

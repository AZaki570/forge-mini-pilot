"""Ask one question: confirm data fixes, then writer + checker + referee give a verified answer.

Usage:
    python3 pilot.py "How many patients were ventilated?"            # real LLM, provider from .env
    python3 pilot.py "How many patients were ventilated?" --fake     # benchmark gold code, no LLM
    python3 pilot.py "..." --yes                                     # accept every suggested data fix

Data paths come from .env (DATA_PATH, DICTIONARY_PATH); the defaults are the synthetic files in data/.
"""
import argparse
import os
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv

from forge.agents import make_checker, make_writer
from forge.fakes import BENCHMARK_PATH, gold_agent
from forge.pipeline import ask
from forge.prep import apply_fixes, find_issues, parse_dictionary

REPO_ROOT = Path(__file__).resolve().parent


def load_data() -> tuple[pd.DataFrame, pd.DataFrame]:
    load_dotenv()
    data_path = os.getenv("DATA_PATH", str(REPO_ROOT / "data" / "icu_synthetic_patient_days.csv"))
    dictionary_path = os.getenv("DICTIONARY_PATH", str(REPO_ROOT / "data" / "data_dictionary.csv"))
    return pd.read_csv(data_path), pd.read_csv(dictionary_path)


def confirm(question: str) -> bool:
    try:
        return input(f"{question} [y/n] ").strip().lower().startswith("y")
    except EOFError:
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("question", nargs="+")
    parser.add_argument("--fake", action="store_true", help="use benchmark gold code instead of an LLM")
    parser.add_argument("--yes", action="store_true", help="accept every suggested data fix")
    args = parser.parse_args()
    question = " ".join(args.question)

    if args.fake and question not in set(pd.read_csv(BENCHMARK_PATH)["question"]):
        print("--fake only knows the 12 questions in benchmark.csv. Ask one of those, or drop --fake.")
        return 1

    df, dictionary = load_data()
    columns = parse_dictionary(dictionary)
    issues = find_issues(df, columns)
    accepted = {issue.id for issue in issues if args.yes or confirm(issue.question)}
    df, log = apply_fixes(df, issues, accepted)
    for line in log:
        print(f"Fixed {line}")

    if args.fake:
        writer = checker = gold_agent()
    else:
        writer, checker = make_writer(), make_checker()
    result = ask(question, df, columns, writer, checker)
    print(f"ANSWER: {result.answer}" if result.status == "pass" else result.message)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

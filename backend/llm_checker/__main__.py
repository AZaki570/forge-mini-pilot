"""Run the Checker locally from the repository root."""

import argparse

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question")
    parser.add_argument("--model", default="qwen2.5-coder:3b")
    parser.add_argument("--max-attempts", type=int, choices=range(1, 4), default=1)
    args = parser.parse_args()

    from .agent import check_question
    from .ollama_client import make_ollama_model

    result = check_question(
        args.question,
        make_ollama_model(args.model),
        max_attempts=args.max_attempts,
    )
    print(result.model_dump_json(indent=2))
    return 0 if result.status == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())

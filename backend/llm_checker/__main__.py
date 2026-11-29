"""Run the Checker from the repository root."""

import argparse

def main() -> int:
    """CLI: `python -m llm_checker "<question>" [--model M] [--max-attempts 1..3]`. Prints the CheckerResult as JSON; exit code 0 only when its status is "completed"."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question")
    parser.add_argument("--model", help="Override the configured model or Azure deployment.")
    parser.add_argument("--max-attempts", type=int, choices=range(1, 4), default=1)
    args = parser.parse_args()

    from .agent import check_question
    from .provider import configure_model

    try:
        _, _, model = configure_model(args.model)
    except ValueError as exc:
        parser.error(str(exc))

    result = check_question(
        args.question,
        model,
        max_attempts=args.max_attempts,
    )
    print(result.model_dump_json(indent=2))
    return 0 if result.status == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())

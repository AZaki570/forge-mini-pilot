"""Recipes reach the prompts only when the question's wording asks for them (writer and independent checker)."""
import json
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from llm_checker.agent import check_question  # noqa: E402
from sql_agent.prefetched_context import build_generator_user_message, special_rules  # noqa: E402

DETERIORATION = (
    "Among patients who stayed in the ICU for at least three days, identify those whose lowest mean arterial pressure "
    "decreased by at least 10 mmHg and whose highest creatinine increased by at least 0.3 mg/dL between ICU day 1 and "
    "day 3. Compare these patients against patients who did not meet both deterioration criteria. For each group, "
    "calculate the in-hospital mortality rate and average ICU length of stay."
)
PLAIN = "What is the average age for each sex?"


def test_writer_message_carries_the_change_recipe_only_for_a_change_question():
    asked = build_generator_user_message(question=DETERIORATION)
    assert "MAX(CASE WHEN icu_day = N THEN col END)" in asked and "Pattern (placeholders in <>)" in asked
    assert "d1 - d3 >= 10" in special_rules(DETERIORATION)
    plain = build_generator_user_message(question=PLAIN)
    assert "Pattern (placeholders in <>)" not in plain and "icu_day = N" not in plain


def checker_first_message(question):
    calls = []

    def model(system, message):
        calls.append(message)
        return json.dumps({"analysis": "x", "status": "cannot_answer"})

    with patch("llm_checker.agent.run_sql", return_value={"status": "success", "rows": [], "columns": [], "truncated": False}):
        check_question(question, model, max_attempts=1, review_first=False)
    return json.loads(calls[0])


def test_checker_payload_has_recipes_before_the_question_only_when_they_apply():
    payload = checker_first_message(DETERIORATION)
    assert "icu_day = A THEN col END" in payload["recipes"]
    keys = list(payload)
    assert keys.index("recipes") < keys.index("question") and keys[-1] == "question"
    assert "recipes" not in checker_first_message(PLAIN)


def test_the_two_sides_get_differently_worded_recipes():
    from question.recipes import checker_text, writer_text

    assert writer_text(DETERIORATION) != checker_text(DETERIORATION)

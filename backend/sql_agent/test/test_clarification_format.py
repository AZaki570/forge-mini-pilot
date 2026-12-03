"""A clarification is shown as readable questions, one per line, never as one run-on sentence."""
from sql_agent.result_builder import build_clarification_final_result, format_clarification


def test_one_question_is_shown_as_it_is():
    assert format_clarification("Which outcome do you mean by recovery?") == "Which outcome do you mean by recovery?"


def test_two_questions_in_one_string_become_a_numbered_list():
    text = format_clarification("Do you want the mean or the median? Should discharge deaths count as survivors?")
    assert "1. Do you want the mean or the median?" in text and "2. Should discharge deaths count as survivors?" in text


def test_a_list_of_meanings_and_bullets_are_cleaned_and_deduplicated():
    text = format_clarification(["- Which diagnosis column?", "* Which diagnosis column?", "Which window?"])
    assert text.count("Which diagnosis column?") == 1 and "2. Which window?" in text


def test_nothing_to_show_still_gives_a_polite_prompt():
    assert "more detail" in format_clarification([])


def test_the_final_result_carries_the_formatted_text():
    result = build_clarification_final_result(question="q", clarification_question=["A?", "B?"], generation={})
    assert result.status == "clarification_required" and "1. A?" in result.clarification_question


def test_identical_duplicate_rows_are_shown_once():
    from sql_agent.result_builder import build_success_final_result

    rows = [{"g": "a", "n": 3}, {"g": "a", "n": 3}, {"g": "b", "n": 5}, {"g": "a", "n": 3}]
    done = build_success_final_result(
        question="q", sql="SELECT 1", tables_used=["patients"],
        execution={"status": "success", "columns": ["g", "n"], "rows": rows, "row_count": 4, "truncated": False},
        generation={"answer_title": "Answer", "counted_by": "patients"})
    assert [r["g"] for r in done.data.rows] == ["a", "b"] and done.data.row_count == 2

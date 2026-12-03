"""When "only include groups with at least N patients" leaves nothing to show, the question is asked again without it."""
from api.main import QueryRequest, _with_minimum_rule_left_out
from sql_agent.result_builder import build_error_final_result, build_success_final_result

QUESTION = ("Compare mortality by diagnosis category. Only include categories with at least five qualifying patients, "
            "and rank them by mortality rate in descending order.")


def request(question=QUESTION):
    return QueryRequest(dataset_id="d", question=question)


def result(rows):
    columns = ["category", "mortality_rate", "patient_count"]
    return build_success_final_result(
        question="q", sql="SELECT 1", tables_used=["patients"],
        execution={"status": "success", "columns": columns, "rows": rows, "row_count": len(rows), "truncated": False},
        generation={"answer_title": "Mortality by category", "counted_by": "value"},
    )


ROWS = [{"category": "Sepsis", "mortality_rate": 0.0, "patient_count": 1},
        {"category": "Trauma", "mortality_rate": 100.0, "patient_count": 2}]


def test_an_empty_answer_is_replaced_by_the_question_without_the_minimum_rule_and_says_so():
    asked = []

    def retry(question):
        asked.append(question)
        return result(ROWS)

    out = _with_minimum_rule_left_out(request(), result([]), retry)
    assert asked == ["Compare mortality by diagnosis category. Rank them by mortality rate in descending order."]
    assert out.data.row_count == 2 and out.question == QUESTION
    assert "left nothing to show on this data" in out.answer.summary
    assert "Only include categories with at least five qualifying patients" in out.metadata.assumptions[0]


def test_a_failed_run_does_not_get_a_second_try_without_the_rule():
    """The minimum-size rule says nothing about SQL that could not run: asking again would repeat the failure."""
    failed = build_error_final_result(question="q", error="Query execution failed (BinderException).")

    def no_retry(question):
        raise AssertionError("a failed run must not be asked again without the rule")

    assert _with_minimum_rule_left_out(request(), failed, no_retry) is failed
    disagreed = result([])
    disagreed.status = "error"
    assert _with_minimum_rule_left_out(request(), disagreed, no_retry) is disagreed


def test_nothing_changes_when_there_is_already_an_answer_or_no_rule_or_the_second_try_fails():
    shown = result(ROWS)
    assert _with_minimum_rule_left_out(request(), shown, lambda q: (_ for _ in ()).throw(AssertionError("no retry"))) is shown
    empty = result([])
    no_rule = request("Compare mortality by diagnosis category.")
    assert _with_minimum_rule_left_out(no_rule, empty, lambda q: (_ for _ in ()).throw(AssertionError("no retry"))) is empty
    assert _with_minimum_rule_left_out(request(), empty, lambda q: result([])) is empty  # still nothing: keep the first answer
    assert _with_minimum_rule_left_out(request(), empty, lambda q: build_error_final_result(question="q", error="x")) is empty

    def boom(question):
        raise RuntimeError("model down")

    assert _with_minimum_rule_left_out(request(), empty, boom) is empty

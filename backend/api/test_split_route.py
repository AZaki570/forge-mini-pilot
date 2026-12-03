"""A question with a separate follow-on request is answered part by part when the whole thing could not be verified."""
from api.main import QueryRequest, _with_parts_when_it_fails
from sql_agent.result_builder import build_error_final_result, build_success_final_result
from sql_agent.state import CrossCheck, QueryMetadata

QUESTION = ("Identify all patients who received mechanical ventilation at least once during their ICU stay. Calculate the "
            "number of unique patients and the mortality rate for each group. Additionally, calculate the percentage of "
            "surviving patients discharged to each discharge location.")


def request(question=QUESTION):
    return QueryRequest(dataset_id="d", question=question)


def agreed(question, status="agreed"):
    columns = ["group", "patients"]
    out = build_success_final_result(
        question=question, sql="SELECT 1", tables_used=["patients"],
        execution={"status": "success", "columns": columns, "rows": [{"group": "a", "patients": 3}], "row_count": 1,
                   "truncated": False},
        generation={"answer_title": "Answer", "counted_by": "value"},
    )
    out.metadata = out.metadata or QueryMetadata()
    out.metadata.cross_check = CrossCheck(status=status)
    return out


def disagreed(question):
    out = build_error_final_result(question=question, error="One of the two methods could not produce an answer.")
    out.metadata = out.metadata or QueryMetadata()
    out.metadata.cross_check = CrossCheck(status="disagreed", category="failed_run")
    return out


def test_when_the_whole_fails_each_part_is_answered_and_the_unverified_one_is_listed():
    asked = []

    def run_one(part):
        asked.append(part)
        return agreed(part) if len(asked) == 1 else disagreed(part)

    out = _with_parts_when_it_fails(request(), disagreed(QUESTION), run_one)
    assert len(asked) == 2 and asked[1].startswith("Among patients who received mechanical ventilation")
    assert out.status == "success" and out.question == QUESTION
    assert "more than one part" in out.answer.summary and "more than one part" in out.metadata.assumptions[0]
    assert len(out.parts) == 1 and out.parts[0].question == asked[1] and out.parts[0].status == "error"
    assert out.parts[0].metadata.cross_check.status == "disagreed"
    assert out.model_dump()["parts"][0]["question"] == asked[1] and out.parts[0].parts == []


def test_a_later_verified_part_becomes_the_answer_when_the_first_part_fails():
    calls = []

    def run_one(part):
        calls.append(part)
        return disagreed(part) if len(calls) == 1 else agreed(part)

    out = _with_parts_when_it_fails(request(), disagreed(QUESTION), run_one)
    assert out.status == "success" and out.question == QUESTION and out.parts[0].status == "error"


def test_nothing_is_split_when_the_answer_already_succeeded_or_no_part_is_verified_or_there_is_one_part():
    def boom(part):
        raise AssertionError("no second run")

    good = agreed(QUESTION)
    assert _with_parts_when_it_fails(request(), good, boom) is good
    plain = request("What is the average age for each sex?")
    failed = disagreed(plain.question)
    assert _with_parts_when_it_fails(plain, failed, boom) is failed
    whole = disagreed(QUESTION)
    assert _with_parts_when_it_fails(request(), whole, lambda part: disagreed(part)) is whole

    def crash(part):
        raise RuntimeError("model down")

    assert _with_parts_when_it_fails(request(), whole, crash) is whole


def test_the_stream_sends_a_keepalive_while_the_agent_is_silent(monkeypatch):
    import time

    import api.main as main
    from fastapi.testclient import TestClient

    monkeypatch.setattr(main, "STREAM_KEEPALIVE_SECONDS", 0.05)

    def slow(request, mounted, on_status=None, **kwargs):
        time.sleep(0.3)
        return main.build_error_final_result(question=request.question, error="x")

    monkeypatch.setattr(main, "_run_sql_agent", slow)
    monkeypatch.setattr(main, "_find_dataset", lambda request: object())
    monkeypatch.setattr(main, "_scoped", lambda mounted, scope: mounted)
    monkeypatch.setattr(main, "_run_visualization_agent", lambda result, mounted, scoped=False: result)
    with TestClient(main.app).stream("POST", "/v1/query/stream", json={"dataset_id": "d", "question": "q"}) as response:
        body = "".join(response.iter_text())
    assert ": keepalive" in body and '"type": "result"' in body


def _two_parts(monkeypatch):
    import api.main as main

    monkeypatch.setattr("question.split_question.split_parts", lambda question: ["part one", "part two"])
    return main


def _failed(main):
    return main.build_error_final_result(question="q", error="x")


def test_the_parts_run_at_the_same_time_and_keep_their_order(monkeypatch):
    import threading
    import time

    main = _two_parts(monkeypatch)
    started = threading.Barrier(2, timeout=2)

    def run_one(part):
        started.wait()  # both parts must be running together or this times out
        time.sleep(0.2)
        return agreed(part) if part == "part two" else disagreed(part)

    began = time.monotonic()
    out = main._with_parts_when_it_fails(request(), _failed(main), run_one)
    assert time.monotonic() - began < 0.55
    assert out.question == QUESTION and [p.question for p in out.parts] == ["part one"]
    assert out.parts[0].metadata.cross_check.status == "disagreed"


def test_a_part_that_raises_does_not_stop_the_other(monkeypatch):
    main = _two_parts(monkeypatch)

    def run_one(part):
        if part == "part one":
            raise RuntimeError("model down")
        return agreed(part)

    out = main._with_parts_when_it_fails(request(), _failed(main), run_one)
    assert out.status == "success" and len(out.parts) == 1 and out.parts[0].status == "error"
    assert "could not be completed" in out.parts[0].error


def test_with_the_setting_off_the_parts_run_one_after_another(monkeypatch):
    import threading

    main = _two_parts(monkeypatch)
    monkeypatch.setenv("SECUREQUERY_SPLIT_PARALLEL", "off")
    running, overlap = 0, []
    lock = threading.Lock()

    def run_one(part):
        nonlocal running
        with lock:
            running += 1
            overlap.append(running)
        import time
        time.sleep(0.05)
        with lock:
            running -= 1
        return agreed(part)

    main._with_parts_when_it_fails(request(), _failed(main), run_one)
    assert max(overlap) == 1


def test_status_lines_are_labelled_by_part_when_several_parts_run(monkeypatch):
    main = _two_parts(monkeypatch)
    seen = []

    def run_one(part, status=None):
        status("checking")
        return agreed(part)

    main._with_parts_when_it_fails(request(), _failed(main), run_one, seen.append)
    assert sorted(seen) == ["Part 1: checking", "Part 2: checking"]


Q3_FULL = ("Identify all patients who received mechanical ventilation at least once during their ICU stay. Calculate the "
           "total number of ventilated days for each patient and categorize them into three groups: 1-2 days, 3-5 days, and "
           "6 or more days. For each group, calculate the number of unique patients and the in-hospital mortality rate. "
           "Additionally, calculate the percentage of surviving patients discharged to each discharge location.")
Q1_FULL = ("Among ICU patients aged 65 or older with an admission SOFA score of at least 8, identify patients who received "
           "mechanical ventilation and vasopressors on the same day within their first three ICU days. Group these patients "
           "by their primary diagnosis category and compare their in-hospital mortality rate and average ICU length of "
           "stay. Additionally, calculate the average change in serum creatinine between the first and last ICU days for "
           "each diagnosis category.")


def _pipeline(monkeypatch, outcome):
    """Run `_run_sql_agent` with the model and the cross-check replaced by `outcome(question) -> FinalResult`, and record
    every question that reaches the check (in order, safely from several threads)."""
    import threading

    import api.main as main

    asked, lock = [], threading.Lock()

    def checked(request, mounted, run_sql_agent, checker, **kwargs):
        with lock:
            asked.append(request.question)
        return outcome(request.question)

    monkeypatch.setattr(main.demo, "is_demo", lambda: False)
    monkeypatch.setattr(main, "get_model_selection_status", lambda provider: {"configured": True, "missing": []})
    monkeypatch.setattr(main, "_general_answer_if_not_a_data_question", lambda *a, **k: None)
    monkeypatch.setattr(main, "forge_enabled", lambda: False)
    monkeypatch.setattr(main, "create_sql_workflow", lambda **k: object())
    monkeypatch.setattr(main, "cross_check_enabled", lambda: True)
    monkeypatch.setattr(main, "checker_kind", lambda: "llm")
    monkeypatch.setattr(main, "make_llm_sql_checker", lambda provider: object())
    monkeypatch.setattr(main, "_checked_result", checked)
    monkeypatch.delenv("SECUREQUERY_SPLIT_FIRST", raising=False)
    return main, asked


def _run(main, question):
    return main._run_sql_agent(QueryRequest(dataset_id="d", question=question), object())


def test_a_follow_on_with_its_own_grouping_is_asked_as_two_questions_from_the_start(monkeypatch):
    main, asked = _pipeline(monkeypatch, lambda q: agreed(q))
    out = _run(main, Q3_FULL)
    assert len(asked) == 2 and Q3_FULL not in asked  # the whole question is never run as one
    assert any(a.startswith("Among patients who received mechanical ventilation") for a in asked)
    assert out.question == Q3_FULL and "more than one part" in out.answer.summary
    assert len(out.parts) == 1 and out.parts[0].status == "success"


def test_a_follow_on_that_reuses_the_main_grouping_stays_one_question(monkeypatch):
    main, asked = _pipeline(monkeypatch, lambda q: agreed(q))
    out = _run(main, Q1_FULL)
    assert asked == [Q1_FULL] and out.parts == []


def test_a_question_without_a_follow_on_is_unchanged(monkeypatch):
    main, asked = _pipeline(monkeypatch, lambda q: agreed(q))
    out = _run(main, "What is the average age for each sex?")
    assert asked == ["What is the average age for each sex?"] and out.parts == []


def test_when_no_part_is_verified_the_first_parts_failure_is_shown_with_the_other_part_attached(monkeypatch):
    main, asked = _pipeline(monkeypatch, lambda q: disagreed(q))
    out = _run(main, Q3_FULL)
    assert len(asked) == 2 and out.status == "error" and out.question == Q3_FULL
    assert len(out.parts) == 1 and out.parts[0].metadata.cross_check.status == "disagreed"
    assert out.parts[0].question != Q3_FULL


def test_the_first_verified_part_in_order_becomes_the_answer_even_when_the_first_part_fails(monkeypatch):
    main, asked = _pipeline(monkeypatch, lambda q: agreed(q) if q.startswith("Among patients who received") else disagreed(q))
    out = _run(main, Q3_FULL)
    assert out.status == "success" and out.question == Q3_FULL
    assert [p.metadata.cross_check.status for p in out.parts] == ["disagreed"]


def test_with_split_first_off_the_whole_question_runs_first_and_is_split_only_after_it_fails(monkeypatch):
    main, asked = _pipeline(monkeypatch, lambda q: disagreed(q) if q == Q3_FULL else agreed(q))
    monkeypatch.setenv("SECUREQUERY_SPLIT_FIRST", "off")
    out = _run(main, Q3_FULL)
    assert asked[0] == Q3_FULL and len(asked) == 3  # whole question, then its two parts
    assert out.question == Q3_FULL and len(out.parts) == 1


def test_a_scoped_question_is_never_split_up_front(monkeypatch):
    from api.main import QueryScope

    main, asked = _pipeline(monkeypatch, lambda q: agreed(q))
    monkeypatch.setattr(main, "_scoped", lambda mounted, scope: mounted, raising=False)
    request = QueryRequest(dataset_id="d", question=Q3_FULL, scope=QueryScope(column="patient_id", id="P1"))
    main._run_sql_agent(request, object())
    assert asked == [Q3_FULL]


def test_parts_and_a_relaxed_retry_share_the_questions_one_budget(monkeypatch):
    import api.main as main
    from core import call_budget

    seen = []

    def inner(request, mounted, on_status=None, relaxing=False, splitting=False):
        seen.append(call_budget._current.get())
        return "done"

    monkeypatch.setattr(main, "_run_sql_agent_inner", inner)
    with call_budget.question_budget() as outer:
        main._run_sql_agent("r", "m", None, False, False)
        main._run_sql_agent("r", "m", None, True, True)
        main._run_sql_agent("r", "m", None, False, True)
    assert all(budget is outer for budget in seen)  # one budget for the question, its parts and its retries

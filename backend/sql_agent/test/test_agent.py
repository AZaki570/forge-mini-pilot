from unittest.mock import MagicMock

from sql_agent.agent import (
    ask_agent,
    build_system_prompt,
    create_sql_agent,
    create_sql_generator,
    create_sql_workflow,
)
from sql_agent.result_builder import build_success_final_result
from sql_agent.state import SQLAgentOutput

VALID_SQL = (
    "SELECT sex, AVG(age_years) AS avg_age FROM "
    "(SELECT DISTINCT patient_id, sex, age_years FROM patients) GROUP BY sex"
)


def test_create_sql_agent_aliases_workflow_factory():
    assert create_sql_agent is create_sql_workflow


def test_create_sql_generator_has_no_tools(monkeypatch):
    captured: dict = {}

    def fake_create_agent(*_args, **kwargs):
        captured["tools"] = kwargs["tools"]
        return MagicMock()

    monkeypatch.setattr("sql_agent.agent.create_agent", fake_create_agent)
    monkeypatch.setattr("sql_agent.agent.ChatOpenAI", MagicMock())

    create_sql_generator()

    assert captured["tools"] == []


def test_build_system_prompt_mentions_prefetched_context():
    prompt = build_system_prompt()

    assert "prefetched_context" in prompt
    assert "SQL Agent" in prompt


def test_ask_agent_maps_workflow_state_to_output():
    final = build_success_final_result(
        question="avg age by sex",
        sql=VALID_SQL,
        tables_used=["patients"],
        execution={
            "status": "success",
            "columns": ["sex", "avg_age"],
            "rows": [{"sex": "M", "avg_age": 65.0}],
            "row_count": 1,
            "truncated": False,
        },
        generation={"explanation": "Average age by sex at patient level."},
    )
    workflow = MagicMock()
    workflow.invoke.return_value = {"final_response": final}

    output = ask_agent(workflow, "avg age by sex")

    assert isinstance(output, SQLAgentOutput)
    assert output.result == final
    assert output.result.metadata is not None
    assert output.result.metadata.verified is True
    workflow.invoke.assert_called_once()


def test_ask_agent_handles_missing_final_response():
    workflow = MagicMock()
    workflow.invoke.return_value = {}

    output = ask_agent(workflow, "missing final")

    assert output.result.status == "error"
    assert "without a final response" in (output.result.error or "")

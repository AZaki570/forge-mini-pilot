from unittest.mock import MagicMock

import pandas as pd

import api.main as main
from api.main import MountedDataset, QueryRequest


def test_query_explains_missing_model_settings_without_calling_the_model(monkeypatch):
    classify = MagicMock()
    monkeypatch.setattr(main, "classify_task", classify)
    monkeypatch.setattr(main, "get_active_model_provider", lambda: "azure")
    monkeypatch.setattr(
        main,
        "get_model_selection_status",
        lambda provider=None: {
            "provider": "azure",
            "label": "Azure OpenAI",
            "configured": False,
            "missing": ["AZURE_OPENAI_API_KEY", "AZURE_OPENAI_DEPLOYMENT"],
        },
    )
    monkeypatch.setitem(
        main._datasets,
        "synthetic",
        MountedDataset(frame=pd.DataFrame({"patient_id": ["P1"]}), dictionary=pd.DataFrame(), columns={}),
    )

    result = main.query(QueryRequest(dataset_id="synthetic", question="How many patients?")).result

    classify.assert_not_called()
    assert result.status == "error"
    assert "AI model isn't set up" in result.error
    assert "AZURE_OPENAI_API_KEY" in result.error

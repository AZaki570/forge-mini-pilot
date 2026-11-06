import pytest

from forge.llm import _azure_settings

NEW = {"AZURE_OPENAI_ENDPOINT": "https://new.example", "AZURE_OPENAI_API_KEY": "new-key",
       "AZURE_OPENAI_DEPLOYMENT": "new-deploy", "AZURE_OPENAI_API_VERSION": "2025-01-01"}
OLD = {"AZURE_ENDPOINT": "https://old.example", "API_KEY": "old-key", "MODEL": "old-deploy",
       "AZURE_API_VERSION": "2024-01-01"}


@pytest.fixture
def clean_env(monkeypatch):
    for name in [*NEW, *OLD]:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_reads_team_setting_names(clean_env):
    for name, value in NEW.items():
        clean_env.setenv(name, value)
    assert _azure_settings() == {"endpoint": "https://new.example", "api_key": "new-key",
                                 "deployment": "new-deploy", "api_version": "2025-01-01"}


def test_old_setting_names_still_work(clean_env):
    for name, value in OLD.items():
        clean_env.setenv(name, value)
    assert _azure_settings()["api_key"] == "old-key"
    assert _azure_settings()["deployment"] == "old-deploy"


def test_team_names_win_when_both_are_set(clean_env):
    for name, value in {**OLD, **NEW}.items():
        clean_env.setenv(name, value)
    assert _azure_settings()["api_key"] == "new-key"


def test_missing_key_names_the_team_setting(clean_env):
    clean_env.setenv("AZURE_OPENAI_ENDPOINT", "https://new.example")
    clean_env.setenv("AZURE_OPENAI_DEPLOYMENT", "new-deploy")
    with pytest.raises(RuntimeError, match="AZURE_OPENAI_API_KEY"):
        _azure_settings()

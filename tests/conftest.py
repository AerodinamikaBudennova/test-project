import pytest


@pytest.fixture(autouse=True)
def isolate_provider_mode(monkeypatch):
    """Keep local demo settings from overriding the tests' scripted providers."""
    monkeypatch.setenv("MOCK_LLM", "false")

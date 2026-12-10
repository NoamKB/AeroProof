"""The Langfuse tracing environment (decisions A23): development, production or evaluation."""

import pytest
from pydantic import ValidationError

from worker.agent import tracing
from worker.config import Settings, get_settings


def test_the_environment_is_development_unless_set(monkeypatch):
    monkeypatch.delenv("LANGFUSE_TRACING_ENVIRONMENT", raising=False)
    assert Settings().langfuse_tracing_environment == "development"

    monkeypatch.setenv("LANGFUSE_TRACING_ENVIRONMENT", "evaluation")
    assert Settings().langfuse_tracing_environment == "evaluation"


def test_an_unknown_environment_stops_the_worker(monkeypatch):
    """Langfuse itself would only log a warning and trace into "default"."""
    monkeypatch.setenv("LANGFUSE_TRACING_ENVIRONMENT", "prod")
    with pytest.raises(ValidationError):
        Settings()


def test_the_langfuse_client_gets_the_environment(monkeypatch):
    created = []
    monkeypatch.setattr(tracing, "Langfuse", lambda **kwargs: created.append(kwargs) or object())
    settings = get_settings()
    monkeypatch.setattr(settings, "langfuse_public_key", "pk-test")
    monkeypatch.setattr(settings, "langfuse_secret_key", "sk-test")
    monkeypatch.setattr(settings, "langfuse_tracing_environment", "production")
    tracing.langfuse_client.cache_clear()
    try:
        assert tracing.langfuse_client() is not None
    finally:
        tracing.langfuse_client.cache_clear()  # later tests must not get the stand-in client

    [kwargs] = created
    assert kwargs["environment"] == "production"

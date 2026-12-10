"""Shared pytest fixtures ensuring all tests run offline without reading local .env."""

import pytest

from app.config import Settings


@pytest.fixture(autouse=True)
def _isolate_test_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent local .env secrets from affecting offline unit and API tests."""
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("USE_VERTEX_AI", "false")
    monkeypatch.setattr(
        Settings,
        "model_config",
        {**Settings.model_config, "env_file": None},
    )

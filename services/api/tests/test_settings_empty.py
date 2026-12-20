"""`make env` writes empty lines such as `TURNSTILE_SECRET_KEY=`: they must mean "not set"."""

from __future__ import annotations

import pytest

from interviewer_agent.settings import AgentSettings
from interviewer_api.settings import ApiSettings


def test_empty_values_count_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("TURNSTILE_SECRET_KEY", "ANTHROPIC_API_KEY", "AGENT_API_TOKEN", "GNANI_API_KEY"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("ENVIRONMENT", "dev")
    monkeypatch.setenv("SPEECH_MODE", "auto")
    api = ApiSettings(_env_file=None)  # type: ignore[call-arg]
    assert api.turnstile_secret_key is None  # so the public link uses its dev fallback
    assert api.anthropic_api_key is None
    assert api.agent_api_token is None
    agent = AgentSettings(_env_file=None)  # type: ignore[call-arg]
    assert agent.gnani_api_key is None
    assert agent.resolved_speech_mode == "fake"

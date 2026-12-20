"""The voice worker's settings, from the environment, then the repository's ``.env``."""

from __future__ import annotations

from pathlib import Path
from typing import Final, Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# services/agent/src/interviewer_agent/settings.py -> repository root.
REPO_ROOT = Path(__file__).resolve().parents[4]

GNANI_STT_MODEL: Final = "prisma-v3.0"  # D47
GNANI_TTS_MODEL: Final = "timbre-v3.0"  # D47
DEFAULT_VOICE = "Avinash"  # D49: the plugin's default timbre-v3.0 voice


class AgentSettings(BaseSettings):
    # An empty line such as `TURNSTILE_SECRET_KEY=` means "not set", not an empty secret.
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env", extra="ignore", env_ignore_empty=True
    )

    environment: Literal["dev", "test", "prod"] = "dev"

    # The API's internal endpoints, and the shared secret for them.
    api_base_url: str = "http://127.0.0.1:8000"
    agent_api_token: SecretStr | None = None

    # LiveKit (D50). The defaults match `make voice-server` (development mode).
    livekit_url: str = "ws://127.0.0.1:7880"
    livekit_api_key: str = "devkey"
    livekit_api_secret: SecretStr = SecretStr("secret")
    livekit_agent_name: str = "interviewer"

    # auto: Gnani when GNANI_API_KEY is set, else the stand-in voice (D48).
    speech_mode: Literal["auto", "gnani", "fake"] = "auto"
    gnani_api_key: SecretStr | None = None
    voice: str = DEFAULT_VOICE
    # Pre-made audio for the fixed lines (Phase 4, CONV-09); git-ignored.
    phrase_cache_dir: Path = REPO_ROOT / "var" / "phrase-cache"

    @model_validator(mode="after")
    def _stand_in_only_in_development(self) -> AgentSettings:
        if self.environment == "prod" and self.resolved_speech_mode == "fake":
            raise ValueError(
                "ENVIRONMENT=prod needs Gnani speech: set GNANI_API_KEY "
                "(the stand-in voice is for development and tests only, D48)"
            )
        return self

    @property
    def has_gnani_key(self) -> bool:
        return self.gnani_api_key is not None and bool(self.gnani_api_key.get_secret_value())

    @property
    def resolved_speech_mode(self) -> Literal["gnani", "fake"]:
        if self.speech_mode == "auto":
            return "gnani" if self.has_gnani_key else "fake"
        return self.speech_mode

    @property
    def api_token(self) -> str:
        token = self.agent_api_token.get_secret_value() if self.agent_api_token else ""
        if len(token) < 32:
            raise RuntimeError("AGENT_API_TOKEN is missing or too short: run `make env`")
        return token

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

# services/api/src/interviewer_api/settings.py -> repository root. When the package is
# installed elsewhere (a container image) the file simply doesn't exist and is skipped.
REPO_ROOT = Path(__file__).resolve().parents[4]


class ApiSettings(BaseSettings):
    """Read from environment variables, then the repository's ``.env`` file."""

    # An empty line such as `TURNSTILE_SECRET_KEY=` means "not set", not an empty secret.
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env", extra="ignore", env_ignore_empty=True
    )

    environment: Literal["dev", "test", "prod"] = "dev"

    # Runtime role: NOBYPASSRLS, data access only (ADR 0004). `make db-setup` creates the
    # role, its password and the database named here.
    database_url_app: str = (
        "postgresql+asyncpg://interviewer_app:change-me-dev-only@127.0.0.1:5432/interviewer"
    )
    # Owner role: owns the schema and runs migrations. Default: your OS user over the
    # local Unix socket (peer authentication).
    database_url_owner: str = "postgresql+psycopg:///interviewer?host=/var/run/postgresql"

    kek_b64: SecretStr | None = None
    blind_index_key_b64: SecretStr | None = None

    cors_origins: list[str] = ["http://localhost:3000"]

    # The recruiter website (T2). Links in emails point here, and state-changing
    # requests must come from this origin (or one in cors_origins).
    web_base_url: str = "http://localhost:3000"
    # Only these peers may tell us the client's IP via X-Forwarded-For (the
    # Next.js server proxies every browser request to the API).
    trusted_proxy_ips: list[str] = ["127.0.0.1", "::1"]

    # --- AI assistant (decisions.md Q16)
    # auto: use Claude when a key or an `ant auth login` sign-in is found, otherwise
    #       library-only drafts (D21). off: never call Claude.
    # fake: sample AI replies, so the whole flow can be tried without a key;
    #       refused unless ENVIRONMENT is dev or test.
    ai_mode: Literal["auto", "off", "fake"] = "auto"
    # Optional. Without it the SDK looks for ANTHROPIC_API_KEY in the process
    # environment, then the `ant auth login` profile. Production: a key from a
    # secret store.
    anthropic_api_key: SecretStr | None = None
    ai_model: str = "claude-opus-5-5"
    # Per company, rolling 24 hours (D23). Library-only drafts don't count.
    ai_daily_drafts: int = 20
    ai_daily_chat_edits: int = 200

    # --- Candidate entry (decisions.md Q18)
    # Cloudflare Turnstile secret for the public link's sign-up form (D39). Without it
    # the check is skipped, which is allowed only in development and tests.
    turnstile_secret_key: SecretStr | None = None

    # --- Voice interview (decisions.md Q19)
    # The LiveKit server (D50). `make voice-server` runs one locally in development mode,
    # which uses these well-known development credentials; production needs real ones.
    livekit_url: str = "ws://127.0.0.1:7880"
    # What the candidate's browser connects to, when it differs from the API's view.
    livekit_public_url: str | None = None
    livekit_api_key: str = "devkey"
    livekit_api_secret: SecretStr = SecretStr("secret")
    # The voice worker's name; rooms get exactly this interviewer (explicit dispatch).
    livekit_agent_name: str = "interviewer"
    # Shared secret the voice worker sends to the internal endpoints. `make env` writes one.
    agent_api_token: SecretStr | None = None
    # At most this many live interviews at once (SCALE-03, simple): each uses 2 Gnani
    # connections and the pay-as-you-go plan allows 20.
    voice_max_live: int = 8

    # --- Recording and housekeeping (Phase 3b, decisions.md Q20)
    # Encrypted recording pieces live here (git-ignored). Cloud storage replaces it later.
    recordings_dir: Path = REPO_ROOT / "var" / "recordings"
    # Background clean-up inside the API: stuck live attempts every minute, deletion after
    # the retention periods every few hours. Tests turn it off and call it directly.
    housekeeping: bool = True

    @model_validator(mode="after")
    def _fake_ai_only_in_development(self) -> ApiSettings:
        if self.ai_mode == "fake" and self.environment == "prod":
            raise ValueError("AI_MODE=fake (sample replies) is not allowed when ENVIRONMENT=prod")
        return self

    @model_validator(mode="after")
    def _turnstile_in_production(self) -> ApiSettings:
        if self.environment == "prod" and self.turnstile_secret_key is None:
            raise ValueError("TURNSTILE_SECRET_KEY is required when ENVIRONMENT=prod (D39)")
        return self

    @model_validator(mode="after")
    def _real_livekit_credentials_in_production(self) -> ApiSettings:
        if self.environment == "prod" and (
            self.livekit_api_key == "devkey"
            or self.livekit_api_secret.get_secret_value() == "secret"
            or self.agent_api_token is None
        ):
            raise ValueError(
                "ENVIRONMENT=prod needs real LIVEKIT_API_KEY, LIVEKIT_API_SECRET and "
                "AGENT_API_TOKEN (the development defaults are public)"
            )
        return self

    @property
    def demo_enabled(self) -> bool:
        """Demo buttons and the dev outbox (D4, T3) exist only in development."""
        return self.environment == "dev"

    @property
    def allowed_origins(self) -> set[str]:
        return {self.web_base_url.rstrip("/"), *(o.rstrip("/") for o in self.cors_origins)}

    @property
    def secure_cookies(self) -> bool:
        return self.environment == "prod"

    @property
    def app_url(self) -> URL:
        return make_url(self.database_url_app)

    @property
    def app_db_role(self) -> str:
        return self.app_url.username or "interviewer_app"

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

# services/api/src/interviewer_api/settings.py -> repository root. When the package is
# installed elsewhere (a container image) the file simply doesn't exist and is skipped.
REPO_ROOT = Path(__file__).resolve().parents[4]


class ApiSettings(BaseSettings):
    """Read from environment variables, then the repository's ``.env`` file."""

    model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", extra="ignore")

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

    @property
    def app_url(self) -> URL:
        return make_url(self.database_url_app)

    @property
    def app_db_role(self) -> str:
        return self.app_url.username or "interviewer_app"

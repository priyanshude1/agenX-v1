from decimal import Decimal
from functools import lru_cache
from typing import Self

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All configuration comes from environment variables.

    Required fields have no default on purpose: a missing value stops the
    process at startup instead of failing later in some request.
    """

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Two logins to the same database:
    #  database_url:     the OWNER (superuser). Used only by migrations, which must create tables.
    #  app_database_url: the limited "agenx_app" login. Used by the API and worker, and the one
    #                    row-level security applies to.
    database_url: str  # postgresql+asyncpg://user:pass@host:5432/db
    app_database_url: str
    redis_url: str  # redis://host:6379/0
    log_level: str = "INFO"
    environment: str = "local"

    # Signs the session cookie. Required: without it anyone could forge a login cookie.
    # Generate one with: python -c "import secrets; print(secrets.token_urlsafe(48))"
    session_secret: SecretStr
    # The address browsers use to reach the app. Google redirects back to it, and an
    # https:// value turns on the cookie's "secure" flag.
    public_base_url: str = "http://localhost:8080"
    # Google sign-in (from a Google Cloud OAuth client). Optional so the rest of the
    # app starts without it; /auth/login answers 503 until both are set.
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None

    # Optional LangSmith tracing of model calls (see agenx.llm.tracing). Off by default, and
    # even when on, prompt and answer text stay local unless langsmith_send_content is set.
    langsmith_tracing: bool = False
    langsmith_api_key: SecretStr | None = None
    langsmith_project: str = "agenx"
    langsmith_send_content: bool = False

    # Encrypts stored OAuth refresh tokens (Fernet key; several may be listed, comma-separated,
    # newest first, to rotate). Optional at startup; build_cipher() refuses to run without it.
    token_encryption_key: SecretStr | None = None

    # From @BotFather. Optional so the API starts without it; the bot refuses to run without it.
    telegram_bot_token: SecretStr | None = None

    # Optional at startup (the API and worker don't all need the model), but
    # build_llm_wrapper() refuses to run without it. SecretStr keeps the key out
    # of repr(), logs and tracebacks; read it with .get_secret_value().
    anthropic_api_key: SecretStr | None = None
    # Spend caps in US dollars (see the usage wrapper).
    user_daily_cap_usd: Decimal = Decimal("0.50")
    global_monthly_cap_usd: Decimal = Decimal("8")
    # False turns the spend caps off (dev machine only; usage is still recorded).
    # Refused at startup when environment is "production".
    caps_enabled: bool = True

    @model_validator(mode="after")
    def _caps_must_stay_on_in_production(self) -> Self:
        if self.environment.strip().lower() == "production" and not self.caps_enabled:
            raise ValueError("CAPS_ENABLED=false is not allowed when ENVIRONMENT=production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment

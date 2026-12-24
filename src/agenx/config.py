from decimal import Decimal
from functools import lru_cache

from pydantic import SecretStr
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

    # Optional at startup (the API and worker don't all need the model), but
    # build_llm_wrapper() refuses to run without it. SecretStr keeps the key out
    # of repr(), logs and tracebacks; read it with .get_secret_value().
    anthropic_api_key: SecretStr | None = None
    # Spend caps in US dollars (see the usage wrapper).
    user_daily_cap_usd: Decimal = Decimal("0.50")
    global_monthly_cap_usd: Decimal = Decimal("8")


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment

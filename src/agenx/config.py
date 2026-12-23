from functools import lru_cache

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


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment

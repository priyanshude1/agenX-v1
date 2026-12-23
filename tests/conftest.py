import os

# Tests run on the host against the loopback-published services (compose.dev.yml
# locally, service containers in CI). Set before any agenx import reads settings.
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://agenx:dev-only-password@127.0.0.1:5432/agenx"
)
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6379/0")
os.environ.setdefault("APP_DB_PASSWORD", "dev-only-app-password")
os.environ.setdefault(
    "APP_DATABASE_URL", "postgresql+asyncpg://agenx_app:dev-only-app-password@127.0.0.1:5432/agenx"
)

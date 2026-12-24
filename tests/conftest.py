import os
import subprocess
import sys

import pytest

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
os.environ.setdefault("SESSION_SECRET", "test-only-session-secret")
os.environ.setdefault("GOOGLE_CLIENT_ID", "test-client-id.apps.googleusercontent.com")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "test-only-client-secret")


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> None:
    """Bring the database to the latest schema once, before any test runs.

    CI starts with an empty database, so no test may assume tables or roles exist.
    """
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)  # noqa: S603

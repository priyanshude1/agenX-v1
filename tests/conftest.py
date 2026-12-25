import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

# Tests run against a THROWAWAY Postgres (service "postgres-test" in compose.dev.yml, a
# service container in CI) on port 5433, never the dev database on 5432: the migration test
# drops every table. These are assigned, not setdefault, on purpose: a variable in your
# shell or a line in .env must not be able to point the tests at real data.
# Set before any agenx import reads settings.
os.environ["DATABASE_URL"] = (
    "postgresql+asyncpg://agenx:dev-only-password@127.0.0.1:5433/agenx_test"
)
os.environ["APP_DB_PASSWORD"] = "dev-only-app-password"  # noqa: S105 (throwaway test value)
os.environ["APP_DATABASE_URL"] = (
    "postgresql+asyncpg://agenx_app:dev-only-app-password@127.0.0.1:5433/agenx_test"
)
os.environ["REDIS_URL"] = "redis://127.0.0.1:6379/15"  # dev data lives in database 0
os.environ.setdefault("SESSION_SECRET", "test-only-session-secret")
os.environ.setdefault("GOOGLE_CLIENT_ID", "test-client-id.apps.googleusercontent.com")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "test-only-client-secret")


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> None:
    """Bring the database to the latest schema once, before any test runs.

    CI starts with an empty database, so no test may assume tables or roles exist.
    """
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)  # noqa: S603


@pytest.fixture(autouse=True)
async def _reset_app_engine() -> AsyncIterator[None]:
    """Each test has its own event loop, so the app's pooled connections can't carry over."""
    yield
    from agenx.db import dispose_engine

    await dispose_engine()


@pytest.fixture
async def users() -> AsyncIterator[tuple[uuid.UUID, uuid.UUID]]:
    """Two fresh users (created as the owner, removed afterwards with everything of theirs)."""
    engine: AsyncEngine = create_async_engine(os.environ["DATABASE_URL"])
    ids: list[uuid.UUID] = []
    async with engine.begin() as conn:
        for name in ("a", "b"):
            row = await conn.execute(
                text("INSERT INTO users (google_sub, email) VALUES (:s, :e) RETURNING id"),
                {"s": f"sub-{name}-{uuid.uuid4()}", "e": f"{name}@example.test"},
            )
            ids.append(row.scalar_one())
    yield ids[0], ids[1]
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM users WHERE id = ANY(:ids)"), {"ids": ids})
    await engine.dispose()

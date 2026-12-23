"""Row-level security: user A must never see or change user B's rows.

Two database logins are used on purpose:
  * the OWNER (DATABASE_URL, a superuser): sets up test data. Superusers
    bypass row-level security, so they see everything.
  * the APP role (APP_DATABASE_URL, limited): what the API will really use.
    This is the one RLS applies to, and the one these tests exercise.
"""

import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from agenx.db import set_current_user

INSERT_USAGE = text(
    "INSERT INTO llm_usage (user_id, module, model, input_tokens, output_tokens, cost_usd) "
    "VALUES (:uid, 'test', 'haiku', 10, 5, 0.0001)"
)


@pytest.fixture(scope="module", autouse=True)
def schema() -> None:
    """Make sure the database has the latest tables before these tests run."""
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)  # noqa: S603


@pytest.fixture
async def owner() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(os.environ["DATABASE_URL"])
    yield engine
    await engine.dispose()


@pytest.fixture
async def app() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(os.environ["APP_DATABASE_URL"])
    yield engine
    await engine.dispose()


@pytest.fixture
async def two_users(owner: AsyncEngine) -> AsyncIterator[tuple[uuid.UUID, uuid.UUID]]:
    """Create user A and user B, each with one usage row, then clean up."""
    ids: list[uuid.UUID] = []
    async with owner.begin() as conn:
        for name in ("a", "b"):
            row = await conn.execute(
                text("INSERT INTO users (google_sub, email) VALUES (:s, :e) RETURNING id"),
                {"s": f"sub-{name}-{uuid.uuid4()}", "e": f"{name}@example.test"},
            )
            user_id = row.scalar_one()
            ids.append(user_id)
            await conn.execute(INSERT_USAGE, {"uid": user_id})
    yield ids[0], ids[1]
    async with owner.begin() as conn:  # cascades to llm_usage
        await conn.execute(text("DELETE FROM users WHERE id = ANY(:ids)"), {"ids": ids})


COUNT_BOTH = text("SELECT user_id FROM llm_usage WHERE user_id IN (:a, :b)")


async def test_user_sees_only_own_rows(
    app: AsyncEngine, two_users: tuple[uuid.UUID, uuid.UUID]
) -> None:
    a, b = two_users
    async with app.begin() as conn:
        await set_current_user(conn, a)
        rows = (await conn.execute(COUNT_BOTH, {"a": a, "b": b})).scalars().all()
    assert rows == [a]  # B's row exists, but A cannot see it


async def test_no_user_set_sees_nothing(
    app: AsyncEngine, two_users: tuple[uuid.UUID, uuid.UUID]
) -> None:
    a, b = two_users
    async with app.begin() as conn:  # forgot to call set_current_user
        rows = (await conn.execute(COUNT_BOTH, {"a": a, "b": b})).scalars().all()
    assert rows == []  # safe by default: no identity, no rows


async def test_cannot_insert_a_row_for_another_user(
    app: AsyncEngine, two_users: tuple[uuid.UUID, uuid.UUID]
) -> None:
    a, b = two_users
    with pytest.raises(DBAPIError, match="row-level security"):
        async with app.begin() as conn:
            await set_current_user(conn, a)
            await conn.execute(INSERT_USAGE, {"uid": b})  # A pretends to be B


async def test_usage_log_is_append_only(
    app: AsyncEngine, two_users: tuple[uuid.UUID, uuid.UUID]
) -> None:
    a, _ = two_users
    async with app.connect() as conn:
        await conn.begin()
        await set_current_user(conn, a)
        with pytest.raises(DBAPIError, match="permission denied"):
            await conn.execute(text("DELETE FROM llm_usage"))
        await conn.rollback()


async def test_identity_does_not_leak_to_the_next_transaction(
    app: AsyncEngine, two_users: tuple[uuid.UUID, uuid.UUID]
) -> None:
    """Connections are pooled and reused. A's identity must not stick to the connection."""
    a, b = two_users
    async with app.connect() as conn:
        async with conn.begin():
            await set_current_user(conn, a)
        async with conn.begin():  # same connection, new transaction, no identity set
            rows = (await conn.execute(COUNT_BOTH, {"a": a, "b": b})).scalars().all()
    assert rows == []


async def test_negative_control_owner_bypasses_rls(
    owner: AsyncEngine, two_users: tuple[uuid.UUID, uuid.UUID]
) -> None:
    """Proves the tests above are meaningful: the rows really exist, and a superuser
    sees both. If the app role saw them too, RLS would not be doing its job."""
    a, b = two_users
    async with owner.connect() as conn:
        rows = (await conn.execute(COUNT_BOTH, {"a": a, "b": b})).scalars().all()
    assert sorted(rows) == sorted([a, b])

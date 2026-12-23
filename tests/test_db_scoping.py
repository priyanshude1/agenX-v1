"""Tests of the app's REAL database path (agenx.db), not hand-built connections.

test_isolation.py proves the database rules work. These prove the application
actually runs under those rules: the right login, and identity set for us.
"""

import os
import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from agenx.db import dispose_engine, get_session, user_session


@pytest.fixture(autouse=True)
async def reset_app_engine() -> AsyncIterator[None]:
    """agenx.db keeps one global engine; close it after each test (each test has its own loop)."""
    yield
    await dispose_engine()


@pytest.fixture
async def owner() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(os.environ["DATABASE_URL"])
    yield engine
    await engine.dispose()


@pytest.fixture
async def two_users(owner: AsyncEngine) -> AsyncIterator[tuple[uuid.UUID, uuid.UUID]]:
    ids: list[uuid.UUID] = []
    async with owner.begin() as conn:
        for name in ("a", "b"):
            user_id = (
                await conn.execute(
                    text("INSERT INTO users (google_sub, email) VALUES (:s, :e) RETURNING id"),
                    {"s": f"sub-{name}-{uuid.uuid4()}", "e": f"{name}@example.test"},
                )
            ).scalar_one()
            ids.append(user_id)
            await conn.execute(
                text(
                    "INSERT INTO llm_usage (user_id, module, model, input_tokens, "
                    "output_tokens, cost_usd) VALUES (:u, 'test', 'haiku', 1, 1, 0.0001)"
                ),
                {"u": user_id},
            )
    yield ids[0], ids[1]
    async with owner.begin() as conn:
        await conn.execute(text("DELETE FROM users WHERE id = ANY(:ids)"), {"ids": ids})


async def test_app_connects_as_the_limited_role() -> None:
    """If this is the superuser, row-level security is silently skipped."""
    async for session in get_session():
        row = (
            await session.execute(
                text(
                    "SELECT current_user, "
                    "(SELECT rolsuper FROM pg_roles WHERE rolname = current_user)"
                )
            )
        ).one()
    assert tuple(row) == ("agenx_app", False)


async def test_user_session_is_scoped_to_that_user(
    two_users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    a, b = two_users
    async with user_session(a) as session:  # no manual set_current_user call
        rows = (
            (
                await session.execute(
                    text("SELECT user_id FROM llm_usage WHERE user_id IN (:a, :b)"),
                    {"a": a, "b": b},
                )
            )
            .scalars()
            .all()
        )
    assert rows == [a]


async def test_plain_session_sees_no_user_data(
    two_users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    """get_session is for routes like /health. If code uses it for user data by mistake,
    it gets nothing back instead of everyone's data."""
    a, b = two_users
    async for session in get_session():
        rows = (
            (
                await session.execute(
                    text("SELECT user_id FROM llm_usage WHERE user_id IN (:a, :b)"),
                    {"a": a, "b": b},
                )
            )
            .scalars()
            .all()
        )
    assert rows == []

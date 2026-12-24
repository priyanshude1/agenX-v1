"""Signing in: finding or creating a user before we know who they are.

The app login can no longer browse the users table. The only way in is the
find_or_create_user() function, reached through login_user().
"""

import asyncio
import os
import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from agenx.db import dispose_engine, user_session
from agenx.users import login_user


@pytest.fixture(autouse=True)
async def reset_app_engine() -> AsyncIterator[None]:
    yield
    await dispose_engine()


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
def google_sub() -> str:
    return f"sub-{uuid.uuid4()}"  # a fresh Google account for each test


@pytest.fixture(autouse=True)
async def cleanup(owner: AsyncEngine, google_sub: str) -> AsyncIterator[None]:
    yield
    async with owner.begin() as conn:
        await conn.execute(text("DELETE FROM users WHERE google_sub LIKE 'sub-%'"))


async def sign_in(app: AsyncEngine, sub: str, email: str = "me@example.test") -> uuid.UUID | None:
    async with AsyncSession(app) as session:
        return await login_user(session, google_sub=sub, email=email)


async def test_first_sign_in_creates_a_user_and_the_second_finds_the_same_one(
    app: AsyncEngine, google_sub: str
) -> None:
    first = await sign_in(app, google_sub)
    second = await sign_in(app, google_sub)
    assert first is not None
    assert first == second


async def test_sign_in_refreshes_a_changed_email(
    app: AsyncEngine, owner: AsyncEngine, google_sub: str
) -> None:
    await sign_in(app, google_sub, "old@example.test")
    await sign_in(app, google_sub, "new@example.test")
    async with owner.connect() as conn:
        emails = (
            await conn.execute(
                text("SELECT email FROM users WHERE google_sub = :s"), {"s": google_sub}
            )
        ).all()
    assert [e[0] for e in emails] == ["new@example.test"]  # one row, updated


async def test_simultaneous_first_sign_ins_make_only_one_user(
    app: AsyncEngine, owner: AsyncEngine, google_sub: str
) -> None:
    """Double-click on 'sign in with Google': five requests race. Still one account."""
    ids = await asyncio.gather(*(sign_in(app, google_sub) for _ in range(5)))
    assert len(set(ids)) == 1
    async with owner.connect() as conn:
        count = (
            await conn.execute(
                text("SELECT count(*) FROM users WHERE google_sub = :s"), {"s": google_sub}
            )
        ).scalar_one()
    assert count == 1


async def test_a_disabled_user_cannot_sign_in(
    app: AsyncEngine, owner: AsyncEngine, google_sub: str
) -> None:
    await sign_in(app, google_sub)
    async with owner.begin() as conn:
        await conn.execute(
            text("UPDATE users SET status = 'disabled' WHERE google_sub = :s"), {"s": google_sub}
        )
    assert await sign_in(app, google_sub) is None


async def test_the_app_cannot_browse_the_users_table(app: AsyncEngine, google_sub: str) -> None:
    await sign_in(app, google_sub)  # a user now exists
    async with AsyncSession(app) as session:  # no identity announced
        count = (await session.execute(text("SELECT count(*) FROM users"))).scalar_one()
    assert count == 0  # fail closed: the existing user is invisible


async def test_a_signed_in_user_sees_only_their_own_row(app: AsyncEngine, google_sub: str) -> None:
    me = await sign_in(app, google_sub)
    other = await sign_in(app, f"sub-{uuid.uuid4()}", "other@example.test")
    assert me is not None and other is not None
    async with user_session(me) as session:
        rows = (await session.execute(text("SELECT id FROM users"))).all()
    assert [r[0] for r in rows] == [me]


async def test_the_app_cannot_insert_users_directly(app: AsyncEngine) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        async with AsyncSession(app) as session:
            await session.execute(
                text(
                    "INSERT INTO users (google_sub, email) VALUES ('sub-sneaky', 'x@example.test')"
                )
            )

"""The audit log: who did what. Private per user, append-only, and atomic with the action."""

import os
import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from agenx.audit import record_audit
from agenx.db import dispose_engine, user_session


@pytest.fixture(autouse=True)
async def reset_app_engine() -> AsyncIterator[None]:
    yield
    await dispose_engine()


@pytest.fixture
async def users() -> AsyncIterator[tuple[uuid.UUID, uuid.UUID]]:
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


async def my_audit_rows(user_id: uuid.UUID) -> list[tuple[str, str | None, dict[str, object]]]:
    async with user_session(user_id) as session:
        rows = await session.execute(
            text("SELECT action, target, details FROM audit_log ORDER BY id")
        )
        return [(r[0], r[1], r[2]) for r in rows]


async def test_an_event_is_recorded_and_can_be_read_back(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    a, _ = users
    async with user_session(a) as session:
        await record_audit(
            session, user_id=a, action="telegram.linked", target="chat:42", details={"via": "code"}
        )
    assert await my_audit_rows(a) == [("telegram.linked", "chat:42", {"via": "code"})]


async def test_audit_rows_are_private_to_their_user(users: tuple[uuid.UUID, uuid.UUID]) -> None:
    a, b = users
    async with user_session(a) as session:
        await record_audit(session, user_id=a, action="login")
    assert await my_audit_rows(b) == []  # b sees nothing of a's trail


async def test_the_app_cannot_edit_or_delete_audit_rows(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    a, _ = users
    async with user_session(a) as session:
        await record_audit(session, user_id=a, action="login")
    with pytest.raises(DBAPIError, match="permission denied"):
        async with user_session(a) as session:
            await session.execute(text("UPDATE audit_log SET action = 'nothing happened'"))
    with pytest.raises(DBAPIError, match="permission denied"):
        async with user_session(a) as session:
            await session.execute(text("DELETE FROM audit_log"))
    assert [row[0] for row in await my_audit_rows(a)] == ["login"]  # still intact


async def test_a_user_cannot_write_an_event_as_someone_else(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    a, b = users
    with pytest.raises(DBAPIError, match="row-level security"):
        async with user_session(a) as session:
            await record_audit(session, user_id=b, action="forged")


async def test_the_record_rolls_back_together_with_the_action(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    """If the action fails after auditing, the audit row must not survive: no phantom events."""
    a, _ = users
    with pytest.raises(RuntimeError):
        async with user_session(a) as session:
            await record_audit(session, user_id=a, action="email.sent")
            raise RuntimeError("the send failed")
    assert await my_audit_rows(a) == []

"""Linking a Telegram chat to a user with a one-time code.

The bot only ever knows a chat id. The code, shown to the user on the web, is what
lets us tie that chat to the right account.
"""

import asyncio
import os
import random
import re
import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from agenx.db import user_session
from agenx.telegram_link import (
    create_link_code,
    redeem_link_code,
    unlink_telegram,
    user_for_chat,
)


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


def new_chat_id() -> int:
    return random.randint(10**9, 10**12)  # noqa: S311 (a fake id, not a secret)


async def redeem(app: AsyncEngine, code: str, chat_id: int) -> uuid.UUID | None:
    async with AsyncSession(app) as session:  # the bot has no user identity yet
        return await redeem_link_code(session, code=code, chat_id=chat_id)


async def lookup(app: AsyncEngine, chat_id: int) -> uuid.UUID | None:
    async with AsyncSession(app) as session:
        return await user_for_chat(session, chat_id=chat_id)


async def test_a_code_looks_like_two_groups_of_four_unambiguous_characters(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    a, _ = users
    code = await create_link_code(a)
    assert re.fullmatch(r"[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}", code)  # no 0/O/1/I
    assert await create_link_code(a) != code


async def test_redeeming_links_the_chat_to_the_user(
    users: tuple[uuid.UUID, uuid.UUID], app: AsyncEngine
) -> None:
    a, _ = users
    chat = new_chat_id()
    assert await redeem(app, await create_link_code(a), chat) == a
    assert await lookup(app, chat) == a


async def test_an_unknown_chat_belongs_to_nobody(app: AsyncEngine) -> None:
    assert await lookup(app, new_chat_id()) is None


async def test_a_wrong_code_does_nothing(
    users: tuple[uuid.UUID, uuid.UUID], app: AsyncEngine
) -> None:
    a, _ = users
    await create_link_code(a)
    chat = new_chat_id()
    assert await redeem(app, "AAAA-AAAA", chat) is None
    assert await lookup(app, chat) is None


async def test_typing_the_code_loosely_still_works(
    users: tuple[uuid.UUID, uuid.UUID], app: AsyncEngine
) -> None:
    a, _ = users
    code = await create_link_code(a)
    sloppy = " " + code.lower().replace("-", "") + " "  # lowercase, no dash, stray spaces
    assert await redeem(app, sloppy, new_chat_id()) == a


async def test_a_code_works_only_once(users: tuple[uuid.UUID, uuid.UUID], app: AsyncEngine) -> None:
    a, _ = users
    code = await create_link_code(a)
    assert await redeem(app, code, new_chat_id()) == a
    assert await redeem(app, code, new_chat_id()) is None


async def test_simultaneous_redemptions_have_exactly_one_winner(
    users: tuple[uuid.UUID, uuid.UUID], app: AsyncEngine
) -> None:
    a, _ = users
    code = await create_link_code(a)
    results = await asyncio.gather(*(redeem(app, code, new_chat_id()) for _ in range(5)))
    assert [r for r in results if r is not None] == [a]


async def test_an_expired_code_is_refused(
    users: tuple[uuid.UUID, uuid.UUID], app: AsyncEngine, owner: AsyncEngine
) -> None:
    a, _ = users
    code = await create_link_code(a)
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "UPDATE telegram_link_codes SET expires_at = now() - interval '1 second' "
                "WHERE user_id = :u"
            ),
            {"u": a},
        )
    assert await redeem(app, code, new_chat_id()) is None


async def test_a_newer_code_replaces_the_older_one(
    users: tuple[uuid.UUID, uuid.UUID], app: AsyncEngine
) -> None:
    a, _ = users
    old = await create_link_code(a)
    new = await create_link_code(a)
    assert await redeem(app, old, new_chat_id()) is None
    assert await redeem(app, new, new_chat_id()) == a


async def test_the_database_never_stores_the_code_itself(
    users: tuple[uuid.UUID, uuid.UUID], owner: AsyncEngine
) -> None:
    a, _ = users
    code = await create_link_code(a)
    async with owner.connect() as conn:
        stored = (
            await conn.execute(
                text("SELECT code_hash FROM telegram_link_codes WHERE user_id = :u"), {"u": a}
            )
        ).scalar_one()
    assert code.replace("-", "") not in stored
    assert len(stored) == 64  # a SHA-256 hex digest


async def test_relinking_moves_the_user_to_the_new_chat(
    users: tuple[uuid.UUID, uuid.UUID], app: AsyncEngine
) -> None:
    a, _ = users
    old_chat, new_chat = new_chat_id(), new_chat_id()
    await redeem(app, await create_link_code(a), old_chat)
    await redeem(app, await create_link_code(a), new_chat)
    assert await lookup(app, old_chat) is None
    assert await lookup(app, new_chat) == a


async def test_a_chat_can_belong_to_only_one_user(
    users: tuple[uuid.UUID, uuid.UUID], app: AsyncEngine
) -> None:
    a, b = users
    chat = new_chat_id()
    await redeem(app, await create_link_code(a), chat)
    await redeem(app, await create_link_code(b), chat)  # b now claims the same chat
    assert await lookup(app, chat) == b


async def test_a_disabled_user_no_longer_resolves(
    users: tuple[uuid.UUID, uuid.UUID], app: AsyncEngine, owner: AsyncEngine
) -> None:
    a, _ = users
    chat = new_chat_id()
    await redeem(app, await create_link_code(a), chat)
    async with owner.begin() as conn:
        await conn.execute(text("UPDATE users SET status = 'disabled' WHERE id = :u"), {"u": a})
    assert await lookup(app, chat) is None


async def test_linking_and_unlinking_leave_audit_rows(
    users: tuple[uuid.UUID, uuid.UUID], app: AsyncEngine
) -> None:
    a, _ = users
    chat = new_chat_id()
    await redeem(app, await create_link_code(a), chat)
    await unlink_telegram(a)
    async with user_session(a) as session:
        actions = [
            r[0] for r in await session.execute(text("SELECT action FROM audit_log ORDER BY id"))
        ]
    assert actions == ["telegram.link_code_created", "telegram.linked", "telegram.unlinked"]
    assert await lookup(app, chat) is None


async def test_links_and_codes_are_private_to_their_user(
    users: tuple[uuid.UUID, uuid.UUID], app: AsyncEngine
) -> None:
    a, b = users
    await redeem(app, await create_link_code(a), new_chat_id())
    await create_link_code(a)
    async with user_session(b) as session:
        links = (await session.execute(text("SELECT count(*) FROM telegram_links"))).scalar_one()
        codes = (
            await session.execute(text("SELECT count(*) FROM telegram_link_codes"))
        ).scalar_one()
    assert (links, codes) == (0, 0)


async def test_the_app_cannot_create_links_directly(
    users: tuple[uuid.UUID, uuid.UUID], app: AsyncEngine
) -> None:
    a, _ = users
    with pytest.raises(DBAPIError, match="permission denied"):
        async with user_session(a) as session:
            await session.execute(
                text("INSERT INTO telegram_links (telegram_chat_id, user_id) VALUES (1, :u)"),
                {"u": a},
            )

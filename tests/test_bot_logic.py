"""The bot's brain: text in, reply out. No Telegram involved, so it is easy to test.

Telegram only delivers (chat id, text). handle_text() decides what to answer and does
the database work through the functions we already tested in test_telegram_link.py.
"""

import os
import random
import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from agenx.bot.logic import (
    BAD_CODE,
    LINKED_IDLE,
    LINKED_OK,
    NOT_LINKED,
    TOO_MANY,
    UNLINKED,
    USAGE_LINK,
    WELCOME,
    AttemptLimiter,
    handle_text,
)
from agenx.telegram_link import create_link_code, user_for_chat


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


class Clock:
    """A clock the test moves by hand, so 'wait 10 minutes' takes no time."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def new_chat_id() -> int:
    return random.randint(10**9, 10**12)  # noqa: S311 (a fake id, not a secret)


async def say(app: AsyncEngine, limiter: AttemptLimiter, chat_id: int, message: str) -> str:
    """What the real bot does for one incoming message."""
    async with AsyncSession(app) as session:
        return await handle_text(session, chat_id=chat_id, text=message, limiter=limiter)


async def owner_of(app: AsyncEngine, chat_id: int) -> uuid.UUID | None:
    async with AsyncSession(app) as session:
        return await user_for_chat(session, chat_id=chat_id)


# --- the limiter on its own -------------------------------------------------------------


def test_the_limiter_blocks_after_too_many_failures_and_forgives_with_time() -> None:
    clock = Clock()
    limiter = AttemptLimiter(max_failures=3, window_seconds=600, clock=clock)
    for _ in range(2):
        limiter.record_failure(1)
    assert not limiter.blocked(1)
    limiter.record_failure(1)
    assert limiter.blocked(1)
    assert not limiter.blocked(2)  # other chats are unaffected
    clock.now += 601
    assert not limiter.blocked(1)  # the failures have aged out


# --- what the bot answers ---------------------------------------------------------------


async def test_start_explains_how_to_link(app: AsyncEngine) -> None:
    assert await say(app, AttemptLimiter(), new_chat_id(), "/start") == WELCOME


async def test_an_unlinked_chat_is_told_to_link_first(app: AsyncEngine) -> None:
    assert await say(app, AttemptLimiter(), new_chat_id(), "what did I spend?") == NOT_LINKED


async def test_link_with_a_valid_code_links_the_chat(
    users: tuple[uuid.UUID, uuid.UUID], app: AsyncEngine
) -> None:
    a, _ = users
    chat = new_chat_id()
    limiter = AttemptLimiter()
    code = await create_link_code(a)

    assert await say(app, limiter, chat, f"/link {code}") == LINKED_OK
    assert await owner_of(app, chat) == a
    # from now on the chat is recognised: it no longer gets the "link first" answer
    assert await say(app, limiter, chat, "hello") == LINKED_IDLE


async def test_a_wrong_code_does_not_link(app: AsyncEngine) -> None:
    chat = new_chat_id()
    assert await say(app, AttemptLimiter(), chat, "/link ABCD-EFGH") == BAD_CODE
    assert await owner_of(app, chat) is None


async def test_link_without_a_code_shows_usage_and_is_not_a_failed_attempt(
    app: AsyncEngine,
) -> None:
    limiter = AttemptLimiter(max_failures=1)
    chat = new_chat_id()
    assert await say(app, limiter, chat, "/link") == USAGE_LINK
    assert not limiter.blocked(chat)


async def test_typing_is_forgiving_about_case_spaces_and_the_bot_name(
    users: tuple[uuid.UUID, uuid.UUID], app: AsyncEngine
) -> None:
    a, b = users
    code_a = (await create_link_code(a)).lower().replace("-", " ")  # "k7qm 2xpa"
    chat_a = new_chat_id()
    assert await say(app, AttemptLimiter(), chat_a, f"/Link {code_a}") == LINKED_OK
    assert await owner_of(app, chat_a) == a

    # in group chats Telegram writes the command as /link@botname
    chat_b = new_chat_id()
    code_b = await create_link_code(b)
    assert await say(app, AttemptLimiter(), chat_b, f"/link@agenx_bot {code_b}") == LINKED_OK
    assert await owner_of(app, chat_b) == b


async def test_guessing_is_stopped_after_five_wrong_codes(
    users: tuple[uuid.UUID, uuid.UUID], app: AsyncEngine
) -> None:
    a, _ = users
    clock = Clock()
    limiter = AttemptLimiter(max_failures=5, window_seconds=600, clock=clock)
    chat = new_chat_id()
    for _ in range(5):
        assert await say(app, limiter, chat, "/link AAAA-AAAA") == BAD_CODE

    # even the RIGHT code is refused now: the bot doesn't consult the database at all
    code = await create_link_code(a)
    assert await say(app, limiter, chat, f"/link {code}") == TOO_MANY
    assert await owner_of(app, chat) is None

    # another chat is not punished for this one
    other = new_chat_id()
    assert await say(app, limiter, other, f"/link {code}") == LINKED_OK

    # and after the window the first chat may try again
    clock.now += 601
    assert not limiter.blocked(chat)


async def test_a_successful_link_clears_earlier_failures(
    users: tuple[uuid.UUID, uuid.UUID], app: AsyncEngine
) -> None:
    a, _ = users
    limiter = AttemptLimiter(max_failures=5)
    chat = new_chat_id()
    for _ in range(4):
        await say(app, limiter, chat, "/link AAAA-AAAA")
    assert await say(app, limiter, chat, f"/link {await create_link_code(a)}") == LINKED_OK
    assert not limiter.blocked(chat)
    await say(app, limiter, chat, "/link AAAA-AAAA")  # one more failure is nowhere near blocked
    assert not limiter.blocked(chat)


async def test_unlink_removes_the_link(
    users: tuple[uuid.UUID, uuid.UUID], app: AsyncEngine
) -> None:
    a, _ = users
    chat = new_chat_id()
    limiter = AttemptLimiter()
    await say(app, limiter, chat, f"/link {await create_link_code(a)}")

    assert await say(app, limiter, chat, "/unlink") == UNLINKED
    assert await owner_of(app, chat) is None
    assert await say(app, limiter, chat, "hello") == NOT_LINKED


async def test_unlink_from_an_unlinked_chat_says_link_first(app: AsyncEngine) -> None:
    assert await say(app, AttemptLimiter(), new_chat_id(), "/unlink") == NOT_LINKED


async def test_a_disabled_user_is_treated_as_unlinked(
    users: tuple[uuid.UUID, uuid.UUID], app: AsyncEngine, owner: AsyncEngine
) -> None:
    a, _ = users
    chat = new_chat_id()
    limiter = AttemptLimiter()
    await say(app, limiter, chat, f"/link {await create_link_code(a)}")
    async with owner.begin() as conn:
        await conn.execute(text("UPDATE users SET status = 'disabled' WHERE id = :u"), {"u": a})
    assert await say(app, limiter, chat, "hello") == NOT_LINKED

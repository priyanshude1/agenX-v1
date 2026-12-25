"""The web half of linking: a signed-in user asks for a code; the bot half then redeems it.

Sign-in is faked the same way as in test_auth.py (a stand-in for Google). Everything after
that is real: the cookie, the route, the database, and the bot's answer() function.
"""

import os
import random
import re
import uuid
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from agenx.api.auth import GoogleIdentity, get_google_identity
from agenx.api.main import app
from agenx.bot.logic import LINKED_OK, NOT_LINKED, UNLINKED, AttemptLimiter
from agenx.bot.runner import answer
from agenx.db import dispose_engine


@pytest.fixture(autouse=True)
async def reset_app_engine() -> AsyncIterator[None]:
    yield
    await dispose_engine()


@pytest.fixture
async def owner() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(os.environ["DATABASE_URL"])
    yield engine
    async with engine.begin() as conn:  # deleting the user also deletes links and codes
        await conn.execute(text("DELETE FROM users WHERE google_sub LIKE 'sub-%'"))
    await engine.dispose()


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture
def signed_in_identity() -> AsyncIterator[GoogleIdentity]:
    identity = GoogleIdentity(
        sub=f"sub-{uuid.uuid4()}", email="anna@example.test", email_verified=True
    )
    app.dependency_overrides[get_google_identity] = lambda: identity
    yield identity  # type: ignore[misc]
    app.dependency_overrides.clear()


@pytest.fixture
async def signed_in(
    client: AsyncClient, signed_in_identity: GoogleIdentity, owner: AsyncEngine
) -> AsyncClient:
    await client.get("/auth/callback")
    return client


def new_chat_id() -> int:
    return random.randint(10**9, 10**12)  # noqa: S311 (a fake id, not a secret)


async def test_asking_for_a_code_needs_a_signed_in_user(client: AsyncClient) -> None:
    assert (await client.post("/telegram/link-code")).status_code == 401
    assert (await client.post("/telegram/unlink")).status_code == 401


async def test_a_signed_in_user_gets_a_code_in_the_agreed_shape(signed_in: AsyncClient) -> None:
    resp = await signed_in.post("/telegram/link-code")
    assert resp.status_code == 200
    body = resp.json()
    assert re.fullmatch(r"[A-Z2-9]{4}-[A-Z2-9]{4}", body["code"])
    assert body["expires_in_minutes"] == 10


async def test_the_whole_flow_from_web_code_to_a_linked_chat(signed_in: AsyncClient) -> None:
    chat = new_chat_id()
    limiter = AttemptLimiter()
    assert await answer(chat, "hello", limiter) == NOT_LINKED

    code = (await signed_in.post("/telegram/link-code")).json()["code"]
    assert await answer(chat, f"/link {code}", limiter) == LINKED_OK
    assert await answer(chat, "hello", limiter) != NOT_LINKED

    # the code was single-use: a second chat cannot reuse it
    assert await answer(new_chat_id(), f"/link {code}", AttemptLimiter()) != LINKED_OK

    # unlinking from the web side cuts the chat off
    assert (await signed_in.post("/telegram/unlink")).status_code == 204
    assert await answer(chat, "hello", limiter) == NOT_LINKED


async def test_unlinking_from_the_chat_works_too(signed_in: AsyncClient) -> None:
    chat = new_chat_id()
    limiter = AttemptLimiter()
    code = (await signed_in.post("/telegram/link-code")).json()["code"]
    await answer(chat, f"/link {code}", limiter)
    assert await answer(chat, "/unlink", limiter) == UNLINKED
    assert await answer(chat, "hello", limiter) == NOT_LINKED


async def test_asking_again_replaces_the_earlier_code(signed_in: AsyncClient) -> None:
    first = (await signed_in.post("/telegram/link-code")).json()["code"]
    second = (await signed_in.post("/telegram/link-code")).json()["code"]
    assert await answer(new_chat_id(), f"/link {first}", AttemptLimiter()) != LINKED_OK
    assert await answer(new_chat_id(), f"/link {second}", AttemptLimiter()) == LINKED_OK

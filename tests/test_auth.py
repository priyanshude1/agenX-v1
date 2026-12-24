"""Google sign-in and the session cookie.

The one step that really talks to Google (turning the callback into a verified
identity) is replaced by a stand-in. Everything after it is the real code:
user lookup, audit row, cookie, and who may see what.
"""

import os
import uuid
from collections.abc import AsyncIterator
from urllib.parse import parse_qs, urlparse

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from agenx.api.auth import GoogleIdentity, get_google_identity
from agenx.api.main import app
from agenx.db import dispose_engine, user_session


@pytest.fixture(autouse=True)
async def reset_app_engine() -> AsyncIterator[None]:
    yield
    await dispose_engine()


@pytest.fixture
async def owner() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(os.environ["DATABASE_URL"])
    yield engine
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM users WHERE google_sub LIKE 'sub-%'"))
    await engine.dispose()


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    # No lifespan needed: sign-in touches only Postgres. The client keeps cookies, like a browser.
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


class FakeGoogle:
    """What Google 'says' about whoever just signed in. Tests edit it before the callback."""

    def __init__(self) -> None:
        self.identity = GoogleIdentity(
            sub=f"sub-{uuid.uuid4()}", email="anna@example.test", email_verified=True
        )


@pytest.fixture
def google() -> AsyncIterator[FakeGoogle]:
    fake = FakeGoogle()
    app.dependency_overrides[get_google_identity] = lambda: fake.identity
    yield fake  # type: ignore[misc]
    app.dependency_overrides.clear()


async def test_login_sends_the_browser_to_google(client: AsyncClient) -> None:
    resp = await client.get("/auth/login")
    assert resp.status_code in (302, 307)
    url = urlparse(resp.headers["location"])
    query = parse_qs(url.query)
    assert url.netloc == "accounts.google.com"
    assert query["client_id"] == [os.environ["GOOGLE_CLIENT_ID"]]
    assert {"openid", "email"} <= set(query["scope"][0].split())
    assert query["state"][0]  # anti-forgery token, checked again on the way back


async def test_me_without_a_session_is_refused(client: AsyncClient) -> None:
    assert (await client.get("/auth/me")).status_code == 401


async def test_a_forged_cookie_is_refused(client: AsyncClient) -> None:
    client.cookies.set("session", "not-a-real-signed-cookie")
    assert (await client.get("/auth/me")).status_code == 401


async def test_callback_signs_the_user_in(
    client: AsyncClient, google: FakeGoogle, owner: AsyncEngine
) -> None:
    resp = await client.get("/auth/callback")
    assert resp.status_code == 303
    me = await client.get("/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == "anna@example.test"


async def test_sign_in_leaves_an_audit_row(
    client: AsyncClient, google: FakeGoogle, owner: AsyncEngine
) -> None:
    await client.get("/auth/callback")
    user_id = uuid.UUID((await client.get("/auth/me")).json()["id"])
    async with user_session(user_id) as session:
        rows = (await session.execute(text("SELECT action, details FROM audit_log"))).all()
    assert [(r[0], r[1]) for r in rows] == [("login", {"provider": "google"})]


async def test_an_unverified_google_email_is_refused(
    client: AsyncClient, google: FakeGoogle, owner: AsyncEngine
) -> None:
    google.identity = GoogleIdentity(google.identity.sub, "anna@example.test", False)
    resp = await client.get("/auth/callback")
    assert resp.status_code == 403
    assert (await client.get("/auth/me")).status_code == 401  # no session was started
    async with owner.connect() as conn:
        count = (
            await conn.execute(
                text("SELECT count(*) FROM users WHERE google_sub = :s"),
                {"s": google.identity.sub},
            )
        ).scalar_one()
    assert count == 0  # and no account was created


async def test_a_disabled_user_is_refused(
    client: AsyncClient, google: FakeGoogle, owner: AsyncEngine
) -> None:
    await client.get("/auth/callback")  # creates the account
    async with owner.begin() as conn:
        await conn.execute(
            text("UPDATE users SET status = 'disabled' WHERE google_sub = :s"),
            {"s": google.identity.sub},
        )
    await client.post("/auth/logout")
    assert (await client.get("/auth/callback")).status_code == 403
    assert (await client.get("/auth/me")).status_code == 401


async def test_logout_ends_the_session(client: AsyncClient, google: FakeGoogle) -> None:
    await client.get("/auth/callback")
    assert (await client.get("/auth/me")).status_code == 200
    await client.post("/auth/logout")
    assert (await client.get("/auth/me")).status_code == 401


async def test_disabling_a_signed_in_user_cuts_off_their_cookie_at_once(
    client: AsyncClient, google: FakeGoogle, owner: AsyncEngine
) -> None:
    await client.get("/auth/callback")
    assert (await client.get("/auth/me")).status_code == 200
    async with owner.begin() as conn:
        await conn.execute(
            text("UPDATE users SET status = 'disabled' WHERE google_sub = :s"),
            {"s": google.identity.sub},
        )
    assert (await client.get("/auth/me")).status_code == 401  # same cookie, now refused

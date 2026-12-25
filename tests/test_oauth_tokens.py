"""Encrypted storage for Google refresh tokens.

A refresh token is a long-lived key to a user's Gmail. So the database never holds it in
readable form: the app encrypts it with a key that lives only in the environment, and a
copy of the database alone is useless.
"""

import os
import uuid
from collections.abc import AsyncIterator

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from agenx.db import user_session
from agenx.oauth_tokens import (
    TokenCipher,
    TokenDecryptError,
    build_cipher,
    delete_refresh_token,
    get_refresh_token,
    save_refresh_token,
)

TOKEN = "1//0g-very-secret-refresh-token"  # noqa: S105 (a fake token)
SCOPES = "https://www.googleapis.com/auth/gmail.readonly"


def new_key() -> str:
    return Fernet.generate_key().decode()


@pytest.fixture
def cipher() -> TokenCipher:
    return TokenCipher([new_key()])


@pytest.fixture
async def owner() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(os.environ["DATABASE_URL"])
    yield engine
    await engine.dispose()


async def save(cipher: TokenCipher, user: uuid.UUID, token: str = TOKEN) -> None:
    await save_refresh_token(
        cipher, user_id=user, provider="google", refresh_token=token, scopes=SCOPES
    )


async def test_a_saved_token_can_be_read_back(
    users: tuple[uuid.UUID, uuid.UUID], cipher: TokenCipher
) -> None:
    a, _ = users
    assert await get_refresh_token(cipher, user_id=a, provider="google") is None
    await save(cipher, a)
    assert await get_refresh_token(cipher, user_id=a, provider="google") == TOKEN


async def test_the_database_never_holds_the_token_in_readable_form(
    users: tuple[uuid.UUID, uuid.UUID], cipher: TokenCipher, owner: AsyncEngine
) -> None:
    a, _ = users
    await save(cipher, a)
    async with owner.connect() as conn:  # even the all-seeing owner only sees ciphertext
        stored = (
            await conn.execute(
                text("SELECT refresh_token_enc FROM oauth_tokens WHERE user_id = :u"), {"u": a}
            )
        ).scalar_one()
    assert TOKEN not in stored
    assert "very-secret" not in stored
    assert stored.startswith("gAAAA")  # the Fernet format


async def test_saving_again_replaces_the_old_token(
    users: tuple[uuid.UUID, uuid.UUID], cipher: TokenCipher, owner: AsyncEngine
) -> None:
    a, _ = users
    await save(cipher, a, "old-token")
    await save(cipher, a, "new-token")
    assert await get_refresh_token(cipher, user_id=a, provider="google") == "new-token"
    async with owner.connect() as conn:
        count = (
            await conn.execute(
                text("SELECT count(*) FROM oauth_tokens WHERE user_id = :u"), {"u": a}
            )
        ).scalar_one()
    assert count == 1


async def test_users_cannot_see_each_others_tokens(
    users: tuple[uuid.UUID, uuid.UUID], cipher: TokenCipher
) -> None:
    a, b = users
    await save(cipher, a)
    assert await get_refresh_token(cipher, user_id=b, provider="google") is None
    async with user_session(b) as session:  # not even by asking the table directly
        rows = (await session.execute(text("SELECT count(*) FROM oauth_tokens"))).scalar_one()
    assert rows == 0


async def test_the_wrong_key_is_an_error_not_garbage(
    users: tuple[uuid.UUID, uuid.UUID], cipher: TokenCipher
) -> None:
    a, _ = users
    await save(cipher, a)
    with pytest.raises(TokenDecryptError):
        await get_refresh_token(TokenCipher([new_key()]), user_id=a, provider="google")


async def test_a_ciphertext_copied_into_another_users_row_is_refused(
    users: tuple[uuid.UUID, uuid.UUID], cipher: TokenCipher, owner: AsyncEngine
) -> None:
    """Someone with database access can't hand user A's token to user B by copying the row."""
    a, b = users
    await save(cipher, a)
    await save(cipher, b, "b-token")
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "UPDATE oauth_tokens SET refresh_token_enc = "
                "(SELECT refresh_token_enc FROM oauth_tokens WHERE user_id = :a) WHERE user_id = :b"
            ),
            {"a": a, "b": b},
        )
    with pytest.raises(TokenDecryptError):
        await get_refresh_token(cipher, user_id=b, provider="google")


async def test_a_key_can_be_rotated_without_losing_tokens(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    a, _ = users
    old, new = new_key(), new_key()
    await save(TokenCipher([old]), a)
    # new key first (used to encrypt from now on), old key kept so existing tokens still open
    rotated = TokenCipher([new, old])
    assert await get_refresh_token(rotated, user_id=a, provider="google") == TOKEN


async def test_deleting_removes_the_token(
    users: tuple[uuid.UUID, uuid.UUID], cipher: TokenCipher
) -> None:
    a, _ = users
    await save(cipher, a)
    await delete_refresh_token(user_id=a, provider="google")
    assert await get_refresh_token(cipher, user_id=a, provider="google") is None


async def test_saving_and_deleting_leave_audit_rows_without_the_token(
    users: tuple[uuid.UUID, uuid.UUID], cipher: TokenCipher
) -> None:
    a, _ = users
    await save(cipher, a)
    await delete_refresh_token(user_id=a, provider="google")
    async with user_session(a) as session:
        rows = (
            await session.execute(
                text("SELECT action, target, details::text FROM audit_log ORDER BY id")
            )
        ).all()
    assert [(r[0], r[1]) for r in rows] == [
        ("oauth.token_saved", "google"),
        ("oauth.token_deleted", "google"),
    ]
    assert all("secret" not in r[2] and TOKEN not in r[2] for r in rows)


def test_a_missing_or_invalid_key_stops_startup_with_a_clear_message() -> None:
    from agenx.config import Settings

    with pytest.raises(RuntimeError, match="TOKEN_ENCRYPTION_KEY"):
        build_cipher(Settings(token_encryption_key=None))  # type: ignore[call-arg]
    with pytest.raises(ValueError):
        TokenCipher(["not-a-valid-fernet-key"])

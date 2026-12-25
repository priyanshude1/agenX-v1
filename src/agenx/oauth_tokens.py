"""Storing a user's OAuth refresh token (e.g. for Gmail) safely.

A refresh token lets us act on a user's Google account for months, so:
  * it is encrypted (Fernet) before it reaches the database, with a key kept only in the
    environment (TOKEN_ENCRYPTION_KEY): a stolen copy of the database holds no usable tokens;
  * the ciphertext is bound to its owner (user + provider), so copying a row to another user
    doesn't hand over the token;
  * saving and deleting are audited, and the audit rows never contain the token.
"""

import json
from collections.abc import Sequence
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from sqlalchemy import text

from agenx.audit import record_audit
from agenx.config import Settings
from agenx.db import user_session

UPSERT = text(
    "INSERT INTO oauth_tokens (user_id, provider, scopes, refresh_token_enc) "
    "VALUES (:user_id, :provider, :scopes, :blob) "
    "ON CONFLICT (user_id, provider) DO UPDATE "
    "SET scopes = EXCLUDED.scopes, refresh_token_enc = EXCLUDED.refresh_token_enc, "
    "updated_at = now()"
)
# No WHERE user_id: row-level security already limits every query to the signed-in user.
SELECT_TOKEN = text("SELECT refresh_token_enc FROM oauth_tokens WHERE provider = :provider")
DELETE_TOKEN = text("DELETE FROM oauth_tokens WHERE provider = :provider")


class TokenDecryptError(Exception):
    """The stored token can't be opened: wrong key, damaged, or it belongs to someone else."""


class TokenCipher:
    """Encrypts and decrypts tokens. `keys[0]` encrypts; every key can decrypt (key rotation)."""

    def __init__(self, keys: Sequence[str]) -> None:
        if not keys:
            raise ValueError("at least one encryption key is required")
        self._fernet = MultiFernet([Fernet(key) for key in keys])  # ValueError if a key is bad

    def encrypt(self, *, user_id: UUID, provider: str, token: str) -> str:
        # The owner travels inside the encrypted payload, so a row can't be moved to a new owner.
        payload = json.dumps({"u": str(user_id), "p": provider, "t": token})
        return self._fernet.encrypt(payload.encode()).decode()

    def decrypt(self, *, user_id: UUID, provider: str, blob: str) -> str:
        try:
            data = json.loads(self._fernet.decrypt(blob.encode()))
        except (InvalidToken, ValueError):
            raise TokenDecryptError("stored token cannot be decrypted") from None
        if data.get("u") != str(user_id) or data.get("p") != provider:
            raise TokenDecryptError("stored token belongs to a different user or provider")
        return str(data["t"])


def build_cipher(settings: Settings) -> TokenCipher:
    """Production wiring. TOKEN_ENCRYPTION_KEY may list several keys, comma-separated."""
    if settings.token_encryption_key is None:
        raise RuntimeError(
            "TOKEN_ENCRYPTION_KEY is not set. Generate one with: python -c "
            '"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'
        )
    keys = [k.strip() for k in settings.token_encryption_key.get_secret_value().split(",")]
    return TokenCipher([k for k in keys if k])


async def save_refresh_token(
    cipher: TokenCipher, *, user_id: UUID, provider: str, refresh_token: str, scopes: str
) -> None:
    blob = cipher.encrypt(user_id=user_id, provider=provider, token=refresh_token)
    async with user_session(user_id) as session:
        await session.execute(
            UPSERT, {"user_id": user_id, "provider": provider, "scopes": scopes, "blob": blob}
        )
        await record_audit(session, user_id=user_id, action="oauth.token_saved", target=provider)


async def get_refresh_token(cipher: TokenCipher, *, user_id: UUID, provider: str) -> str | None:
    async with user_session(user_id) as session:
        blob = (await session.execute(SELECT_TOKEN, {"provider": provider})).scalar_one_or_none()
    if blob is None:
        return None
    return cipher.decrypt(user_id=user_id, provider=provider, blob=blob)


async def delete_refresh_token(*, user_id: UUID, provider: str) -> None:
    async with user_session(user_id) as session:
        await session.execute(DELETE_TOKEN, {"provider": provider})
        await record_audit(session, user_id=user_id, action="oauth.token_deleted", target=provider)

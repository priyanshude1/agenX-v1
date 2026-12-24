"""Linking a Telegram chat to a user.

create_link_code()   the signed-in user asks for a code (shown on the web)
redeem_link_code()   the bot receives the code from a chat and links that chat
user_for_chat()      the bot asks "which user is this chat?" for every message
unlink_telegram()    the user removes the link
"""

import hashlib
import re
import secrets
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from agenx.audit import record_audit
from agenx.db import user_session

# 32 characters, none that look alike (no I, O, 0, 1). 32^8 is about 10^12 possible
# codes, so guessing one through the bot is not realistic, and a code lives 10 minutes.
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8
CODE_TTL_MINUTES = 10

DELETE_MY_CODES = text("DELETE FROM telegram_link_codes")  # row-level security: only mine
INSERT_CODE = text(
    "INSERT INTO telegram_link_codes (code_hash, user_id, expires_at) "
    "VALUES (:code_hash, :user_id, now() + make_interval(mins => :minutes))"
)
REDEEM = text("SELECT redeem_link_code(:code_hash, :chat_id)")
USER_FOR_CHAT = text("SELECT user_for_chat(:chat_id)")
DELETE_MY_LINK = text("DELETE FROM telegram_links")


def _hash(code: str) -> str:
    """Forgiving on input (case, dash, spaces), then SHA-256 so only a hash is ever stored."""
    cleaned = re.sub(r"[^A-Za-z0-9]", "", code).upper()
    return hashlib.sha256(cleaned.encode()).hexdigest()


async def create_link_code(user_id: UUID) -> str:
    """A new one-time code for this user, e.g. 'K7QM-2XPA'. Replaces any earlier unused code."""
    code = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
    async with user_session(user_id) as session:
        await session.execute(DELETE_MY_CODES)
        await session.execute(
            INSERT_CODE,
            {"code_hash": _hash(code), "user_id": user_id, "minutes": CODE_TTL_MINUTES},
        )
        await record_audit(session, user_id=user_id, action="telegram.link_code_created")
    return f"{code[:4]}-{code[4:]}"


async def redeem_link_code(session: AsyncSession, *, code: str, chat_id: int) -> UUID | None:
    """Link `chat_id` to whoever the code was issued to. None if it is wrong, used or expired.

    `session` is a plain (anonymous) session: the bot doesn't know the user yet.
    The database function does the linking and the audit row in one transaction.
    """
    user_id: UUID | None = (
        await session.execute(REDEEM, {"code_hash": _hash(code), "chat_id": chat_id})
    ).scalar_one()
    await session.commit()
    return user_id


async def user_for_chat(session: AsyncSession, *, chat_id: int) -> UUID | None:
    """Which user owns this chat? None if it isn't linked or the user is disabled."""
    user_id: UUID | None = (await session.execute(USER_FOR_CHAT, {"chat_id": chat_id})).scalar_one()
    return user_id


async def unlink_telegram(user_id: UUID) -> None:
    async with user_session(user_id) as session:
        await session.execute(DELETE_MY_LINK)
        await record_audit(session, user_id=user_id, action="telegram.unlinked")

"""Signing in: turn a verified Google account into one of our user ids."""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

FIND_OR_CREATE = text("SELECT find_or_create_user(:google_sub, :email)")


async def login_user(session: AsyncSession, *, google_sub: str, email: str) -> UUID | None:
    """Find this Google account's user, creating the user on first sign-in.

    `session` is a plain (anonymous) session, because at this point we don't know
    who the person is yet. Returns the user id, or None if the account is disabled.
    Commits, since a first sign-in writes a row.

    The caller must pass a google_sub and email that Google has already verified;
    this function trusts them.
    """
    user_id: UUID | None = (
        await session.execute(FIND_OR_CREATE, {"google_sub": google_sub, "email": email})
    ).scalar_one()
    await session.commit()
    return user_id

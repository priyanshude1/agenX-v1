from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from agenx.config import get_settings

_engine: AsyncEngine | None = None
_sessions: async_sessionmaker[AsyncSession] | None = None


def _sessionmaker() -> async_sessionmaker[AsyncSession]:
    global _engine, _sessions
    if _sessions is None:
        # The limited login, never the owner: row-level security must apply to the app.
        _engine = create_async_engine(get_settings().app_database_url, pool_pre_ping=True)
        _sessions = async_sessionmaker(_engine, expire_on_commit=False)
    return _sessions


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: a plain session with NO user identity.

    Only for routes that touch no user data (/health, /ping-db). Row-level
    security makes user tables return nothing here. For user data, use
    user_session().
    """
    async with _sessionmaker()() as session:
        yield session


@asynccontextmanager
async def user_session(user_id: UUID) -> AsyncGenerator[AsyncSession]:
    """A session already scoped to one user: the way to touch user data.

    Opens a transaction, announces the user to Postgres, hands the session
    over, then commits (or rolls back if the block raised). Callers cannot
    forget the identity step because it happens here, before they get the session.
    """
    async with _sessionmaker().begin() as session:
        await set_current_user(session, user_id)
        yield session


async def set_current_user(conn: AsyncSession | AsyncConnection, user_id: UUID) -> None:
    """Tell Postgres who is asking, for the current transaction only.

    Row-level security policies read this value (`app.user_id`). The `true`
    in set_config means "local to this transaction": it is cleared at commit
    or rollback, so a pooled connection never carries one user's identity
    over to the next request.

    Must be called inside a transaction, before any query on user data.
    """
    await conn.execute(
        text("SELECT set_config('app.user_id', :uid, true)"),
        {"uid": str(user_id)},
    )


async def dispose_engine() -> None:
    """Close pooled connections and forget the engine. Called on app shutdown."""
    global _engine, _sessions
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _sessions = None

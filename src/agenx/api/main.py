import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Response
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.middleware.sessions import SessionMiddleware

from agenx.api.auth import router as auth_router
from agenx.api.telegram import router as telegram_router
from agenx.config import get_settings
from agenx.db import dispose_engine, get_session
from agenx.keys import HEARTBEAT_KEY
from agenx.logging import setup_logging

log = logging.getLogger(__name__)

Session = Annotated[AsyncSession, Depends(get_session)]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    setup_logging(settings.log_level)
    app.state.redis = Redis.from_url(settings.redis_url)
    yield
    await app.state.redis.aclose()
    await dispose_engine()


app = FastAPI(title="agenX", lifespan=lifespan)

_settings = get_settings()
app.add_middleware(
    SessionMiddleware,
    secret_key=_settings.session_secret.get_secret_value(),
    max_age=14 * 24 * 3600,  # stay signed in for two weeks
    same_site="lax",  # sent on link clicks and Google's redirect back, not cross-site POSTs
    https_only=_settings.public_base_url.startswith("https://"),  # "secure" flag once on https
)
app.include_router(auth_router)
app.include_router(telegram_router)


@app.get("/ping-db")
async def ping_db(session: Session) -> dict[str, int]:
    """Smallest possible proof that browser -> Caddy -> API -> Postgres works."""
    result = await session.execute(text("SELECT 1"))
    return {"result": result.scalar_one()}


@app.get("/health")
async def health(session: Session, response: Response) -> dict[str, bool]:
    checks = {"postgres": False, "redis": False, "worker": False}
    try:
        await session.execute(text("SELECT 1"))
        checks["postgres"] = True
    except Exception:
        log.exception("health: postgres check failed")
    try:
        redis: Redis = app.state.redis
        await redis.ping()
        checks["redis"] = True
        checks["worker"] = bool(await redis.exists(HEARTBEAT_KEY))
    except Exception:
        log.exception("health: redis check failed")
    if not all(checks.values()):
        response.status_code = 503
    return checks

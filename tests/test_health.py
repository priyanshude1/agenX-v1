from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis

from agenx.api.main import app
from agenx.config import get_settings
from agenx.keys import HEARTBEAT_KEY


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    # The lifespan opens the Redis connection the health route uses.
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            yield c


@pytest.fixture
async def redis() -> AsyncIterator[Redis]:
    r = Redis.from_url(get_settings().redis_url)
    yield r
    await r.aclose()


async def test_ping_db(client: AsyncClient) -> None:
    resp = await client.get("/ping-db")
    assert resp.status_code == 200
    assert resp.json() == {"result": 1}


async def test_health_ok_when_worker_alive(client: AsyncClient, redis: Redis) -> None:
    await redis.set(HEARTBEAT_KEY, "1", ex=90)
    resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"postgres": True, "redis": True, "worker": True}


async def test_health_503_when_worker_silent(client: AsyncClient, redis: Redis) -> None:
    await redis.delete(HEARTBEAT_KEY)
    resp = await client.get("/health")
    assert resp.status_code == 503
    assert resp.json()["worker"] is False

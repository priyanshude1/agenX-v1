from unittest.mock import AsyncMock

from agenx.keys import HEARTBEAT_KEY
from agenx.worker.main import heartbeat, ping


async def test_ping_returns_value() -> None:
    assert await ping({}, "x") == "pong:x"


async def test_heartbeat_sets_expiring_key() -> None:
    redis = AsyncMock()
    await heartbeat({"redis": redis})
    redis.set.assert_awaited_once_with(HEARTBEAT_KEY, "1", ex=90)

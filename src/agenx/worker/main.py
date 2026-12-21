from typing import Any

from arq.connections import RedisSettings
from arq.cron import cron

from agenx.config import get_settings
from agenx.keys import HEARTBEAT_KEY
from agenx.logging import setup_logging


async def startup(ctx: dict[str, Any]) -> None:
    setup_logging(get_settings().log_level)


async def heartbeat(ctx: dict[str, Any]) -> None:
    """Runs every 30 s. The key expires after 90 s, so a dead worker shows up in /health."""
    await ctx["redis"].set(HEARTBEAT_KEY, "1", ex=90)


async def ping(ctx: dict[str, Any], value: str) -> str:
    """Dummy job: proves enqueue -> worker -> result works end to end."""
    return f"pong:{value}"


class WorkerSettings:
    functions = [ping]
    cron_jobs = [cron(heartbeat, second={0, 30}, run_at_startup=True)]
    on_startup = startup
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)

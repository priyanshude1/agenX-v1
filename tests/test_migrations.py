import subprocess
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from agenx.config import get_settings


def _alembic(*args: str) -> None:
    subprocess.run([sys.executable, "-m", "alembic", *args], check=True)  # noqa: S603


async def _has_vector() -> bool:
    engine = create_async_engine(get_settings().database_url)
    async with engine.connect() as conn:
        row = await conn.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'"))
        found = row.first() is not None
    await engine.dispose()
    return found


async def test_upgrade_downgrade_upgrade() -> None:
    _alembic("upgrade", "head")
    assert await _has_vector()
    _alembic("downgrade", "base")
    assert not await _has_vector()
    _alembic("upgrade", "head")
    assert await _has_vector()

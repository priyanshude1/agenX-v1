"""The tests must never touch the real dev data.

Running the migration test drops and recreates every table, so it must run against a
throwaway database. These tests fail loudly if the setup ever points at the wrong one.
"""

import os

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from agenx.config import get_settings


async def _database_name(url: str) -> str:
    engine = create_async_engine(url)
    async with engine.connect() as conn:
        name = (await conn.execute(text("SELECT current_database()"))).scalar_one()
    await engine.dispose()
    return str(name)


async def test_the_owner_login_points_at_the_throwaway_test_database() -> None:
    assert await _database_name(get_settings().database_url) == "agenx_test"


async def test_the_app_login_points_at_the_throwaway_test_database() -> None:
    assert await _database_name(get_settings().app_database_url) == "agenx_test"


def test_the_tests_do_not_use_the_dev_redis_database() -> None:
    assert get_settings().redis_url.endswith("/15")


def test_a_shell_setting_cannot_redirect_the_tests_to_real_data() -> None:
    # conftest forces its own URLs; the test database name is what makes that safe
    assert os.environ["DATABASE_URL"].endswith("/agenx_test")
    assert os.environ["APP_DATABASE_URL"].endswith("/agenx_test")

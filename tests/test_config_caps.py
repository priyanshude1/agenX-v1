"""CAPS_ENABLED setting, the production guard, and its wiring into build_llm_wrapper.

Every Settings here ignores .env and sets each value the test cares about, so the results
do not depend on the developer's .env or on variables exported by CI.
"""

import uuid
from decimal import Decimal
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from agenx.config import Settings
from agenx.llm.anthropic_provider import AnthropicProvider, build_llm_wrapper
from agenx.llm.wrapper import BudgetExceeded, ProviderResult


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "database_url": "x",
        "app_database_url": "x",
        "redis_url": "x",
        "session_secret": SecretStr("s"),
        "environment": "local",
        "caps_enabled": True,
        "anthropic_api_key": SecretStr("sk-ant-fake"),
        "langsmith_tracing": False,
        "langsmith_api_key": None,
        "_env_file": None,
    }
    return Settings(**{**base, **overrides})


def test_production_with_caps_off_is_refused_and_names_the_setting() -> None:
    with pytest.raises(ValidationError, match="(?i)caps_enabled"):
        _settings(environment="production", caps_enabled=False)


@pytest.mark.parametrize("spelling", ["Production", "PRODUCTION", "production"])
def test_production_is_refused_whatever_the_capitalisation(spelling: str) -> None:
    with pytest.raises(ValidationError):
        _settings(environment=spelling, caps_enabled=False)


def test_local_with_caps_off_is_accepted() -> None:
    assert _settings(environment="local", caps_enabled=False).caps_enabled is False


def test_production_with_caps_on_is_accepted() -> None:
    assert _settings(environment="production", caps_enabled=True).caps_enabled is True


def test_caps_are_enabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CAPS_ENABLED", raising=False)
    settings = Settings(
        database_url="x",
        app_database_url="x",
        redis_url="x",
        session_secret=SecretStr("s"),
        _env_file=None,  # type: ignore[call-arg]
    )
    assert settings.caps_enabled is True


# ------------------------------------------------------- wiring into the wrapper ----


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace the real provider call; records each time it would have been reached."""
    reached: list[str] = []

    async def fake_complete(self: AnthropicProvider, *, model: str, prompt: str, max_tokens: int):
        reached.append(model)
        return ProviderResult(text="ok", input_tokens=10, output_tokens=5)

    monkeypatch.setattr(AnthropicProvider, "complete", fake_complete)
    return reached


_ZERO = {"user_daily_cap_usd": Decimal("0"), "global_monthly_cap_usd": Decimal("0")}


async def test_caps_off_wrapper_does_not_refuse_an_over_cap_user(
    users: tuple[uuid.UUID, uuid.UUID], no_network: list[str]
) -> None:
    a, _ = users
    llm = build_llm_wrapper(_settings(caps_enabled=False, **_ZERO))
    result = await llm.call(user_id=a, module="test", prompt="hi")
    assert result.text == "ok"
    assert len(no_network) == 1


async def test_default_wrapper_enforces_caps(
    users: tuple[uuid.UUID, uuid.UUID], no_network: list[str]
) -> None:
    a, _ = users
    llm = build_llm_wrapper(_settings(**_ZERO))
    with pytest.raises(BudgetExceeded):
        await llm.call(user_id=a, module="test", prompt="hi")
    assert no_network == []

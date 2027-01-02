"""The usage wrapper: every model call goes through it, is priced, recorded, and capped.

A FakeProvider stands in for the real model API, so these tests cost nothing.
"""

import logging
import uuid
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import text

from agenx.db import user_session
from agenx.llm import wrapper as wrapper_module
from agenx.llm.pricing import HAIKU, SONNET, UnknownModelError, compute_cost
from agenx.llm.wrapper import (
    BudgetExceeded,
    ChatProviderResult,
    GlobalBudgetExceeded,
    LLMProviderError,
    LLMWrapper,
    ProviderResult,
    ToolSpec,
)

# ---------------------------------------------------------------- pricing ----


def test_haiku_cost() -> None:
    # 1000 in * $0.10/M + 500 out * $0.50/M = 0.0001 + 0.00025
    assert compute_cost(HAIKU, 1000, 500) == Decimal("0.00035")


def test_sonnet_cost() -> None:
    assert compute_cost(SONNET, 1_000_000, 1_000_000) == Decimal("12")  # $2 + $10


def test_haiku_long_prompt_uses_the_higher_tier() -> None:
    # Over 100K input tokens: $0.50/M in, $2.50/M out -> 0.1 + 0.25
    assert compute_cost(HAIKU, 200_000, 100_000) == Decimal("0.35")


def test_unknown_model_is_an_error_not_free() -> None:
    with pytest.raises(UnknownModelError):
        compute_cost("some-future-model", 10, 10)


# ---------------------------------------------------------------- fixtures ----


class FakeProvider:
    """Stands in for the model API. Remembers which models it was asked for."""

    def __init__(self, input_tokens: int = 1000, output_tokens: int = 500, fail: bool = False):
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.fail = fail
        self.models_called: list[str] = []

    async def complete(self, *, model: str, prompt: str, max_tokens: int) -> ProviderResult:
        self.models_called.append(model)
        if self.fail:
            raise RuntimeError("provider is down")
        return ProviderResult(
            text="ok", input_tokens=self.input_tokens, output_tokens=self.output_tokens
        )


async def usage_rows(user_id: uuid.UUID) -> list[tuple[str, int, int, Decimal]]:
    async with user_session(user_id) as session:
        rows = await session.execute(
            text("SELECT model, input_tokens, output_tokens, cost_usd FROM llm_usage ORDER BY id")
        )
        return [(r[0], r[1], r[2], r[3]) for r in rows]


BIG_CAP = Decimal("100")


def make_llm(
    provider: FakeProvider, user_cap: Decimal = BIG_CAP, global_cap: Decimal = BIG_CAP
) -> LLMWrapper:
    return LLMWrapper(provider, user_daily_cap_usd=user_cap, global_monthly_cap_usd=global_cap)


# ------------------------------------------------------------------ tests ----


async def test_call_is_recorded_with_its_cost(users: tuple[uuid.UUID, uuid.UUID]) -> None:
    a, _ = users
    llm = make_llm(FakeProvider(1000, 500))
    result = await llm.call(user_id=a, module="test", prompt="hi")
    assert result.text == "ok"
    assert await usage_rows(a) == [(HAIKU, 1000, 500, Decimal("0.000350"))]


async def test_default_model_is_haiku_and_sonnet_needs_a_named_hard_step(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    a, _ = users
    provider = FakeProvider()
    llm = make_llm(provider)
    await llm.call(user_id=a, module="test", prompt="easy")
    await llm.call(user_id=a, module="test", prompt="hard", hard_step="grounding_critic")
    assert provider.models_called == [HAIKU, SONNET]


async def test_cap_refuses_the_next_call_and_never_reaches_the_provider(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    """The stage 1 exit test: the cap refuses the next call."""
    a, _ = users
    provider = FakeProvider(1000, 500)  # each call costs 0.00035
    llm = make_llm(provider, user_cap=Decimal("0.0003"))
    await llm.call(user_id=a, module="test", prompt="first")  # 0 spent so far: allowed
    with pytest.raises(BudgetExceeded) as err:
        await llm.call(user_id=a, module="test", prompt="second")  # 0.00035 >= 0.0003
    assert len(provider.models_called) == 1  # the second call never left the building
    assert "limit" in err.value.user_message.lower()  # a plain message for the user


async def test_cap_is_per_user(users: tuple[uuid.UUID, uuid.UUID]) -> None:
    a, b = users
    llm = make_llm(FakeProvider(1000, 500), user_cap=Decimal("0.0003"))
    await llm.call(user_id=a, module="test", prompt="a uses up the cap")
    with pytest.raises(BudgetExceeded):
        await llm.call(user_id=a, module="test", prompt="a is refused")
    await llm.call(user_id=b, module="test", prompt="b is unaffected")  # no exception


async def test_provider_failure_is_typed_and_costs_nothing(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    a, _ = users
    llm = make_llm(FakeProvider(fail=True))
    with pytest.raises(LLMProviderError):
        await llm.call(user_id=a, module="test", prompt="hi")
    assert await usage_rows(a) == []


async def test_global_monthly_cap_stops_everyone(users: tuple[uuid.UUID, uuid.UUID]) -> None:
    """User a spends the platform's whole budget; user b, who spent nothing, is refused too."""
    a, b = users
    provider = FakeProvider(1000, 500)  # each call costs 0.00035
    llm = make_llm(provider, global_cap=Decimal("0.0003"))
    await llm.call(user_id=a, module="test", prompt="a spends the platform budget")
    with pytest.raises(GlobalBudgetExceeded) as err:
        await llm.call(user_id=b, module="test", prompt="b is refused although b spent nothing")
    assert len(provider.models_called) == 1
    assert "daily" not in err.value.user_message.lower()  # it is not the user's own cap
    assert await usage_rows(b) == []


async def test_global_total_is_visible_to_the_app_but_other_rows_still_are_not(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    """The helper function sees every user's spend; a plain query still sees only your own."""
    a, b = users
    llm = make_llm(FakeProvider(1000, 500))
    await llm.call(user_id=a, module="test", prompt="x")
    await llm.call(user_id=b, module="test", prompt="y")
    async with user_session(a) as session:
        total = (await session.execute(text("SELECT global_spend_this_month()"))).scalar_one()
        own = (await session.execute(text("SELECT SUM(cost_usd) FROM llm_usage"))).scalar_one()
    assert total == Decimal("0.000700")  # a + b
    assert own == Decimal("0.000350")  # only a


# ------------------------------------------------------- caps switch (off) ----


class CapsOffProvider(FakeProvider):
    """FakeProvider that also has chat(), so chat() can be tested with the caps off."""

    async def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        system: str | None,
        tools: tuple[ToolSpec, ...],
        forced_tool: str | None,
        max_tokens: int,
    ) -> ChatProviderResult:
        self.models_called.append(model)
        return ChatProviderResult(
            text="ok",
            tool_calls=(),
            stop_reason="end_turn",
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
        )


def make_uncapped(provider: FakeProvider) -> LLMWrapper:
    # Both caps are zero, so any enforced check would refuse.
    return LLMWrapper(
        provider,
        user_daily_cap_usd=Decimal("0"),
        global_monthly_cap_usd=Decimal("0"),
        caps_enforced=False,
    )


async def test_caps_off_call_and_chat_succeed_over_the_cap_and_are_recorded(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    a, _ = users
    provider = CapsOffProvider(1000, 500)
    llm = make_uncapped(provider)
    await llm.call(user_id=a, module="test", prompt="over the cap")
    await llm.chat(user_id=a, module="test", messages=[{"role": "user", "content": "hi"}])
    assert len(provider.models_called) == 2
    assert len(await usage_rows(a)) == 2


async def test_caps_off_skips_both_cap_queries(
    users: tuple[uuid.UUID, uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    a, _ = users
    boom = text("SELECT 1/0")  # would raise if either cap query were executed
    monkeypatch.setattr(wrapper_module, "SPENT_TODAY", boom)
    monkeypatch.setattr(wrapper_module, "GLOBAL_SPENT_THIS_MONTH", boom)
    await make_uncapped(FakeProvider()).call(user_id=a, module="test", prompt="hi")
    assert len(await usage_rows(a)) == 1


async def test_caps_are_enforced_by_default(users: tuple[uuid.UUID, uuid.UUID]) -> None:
    a, _ = users
    llm = LLMWrapper(
        FakeProvider(), user_daily_cap_usd=Decimal("0"), global_monthly_cap_usd=BIG_CAP
    )
    with pytest.raises(BudgetExceeded):
        await llm.call(user_id=a, module="test", prompt="hi")


async def test_caps_off_is_logged_once_not_per_call(
    users: tuple[uuid.UUID, uuid.UUID], caplog: pytest.LogCaptureFixture
) -> None:
    a, _ = users
    with caplog.at_level(logging.INFO, logger="agenx.llm.wrapper"):
        llm = make_uncapped(FakeProvider())
        await llm.call(user_id=a, module="test", prompt="one")
        await llm.call(user_id=a, module="test", prompt="two")
    off = [r for r in caplog.records if "caps are off" in r.getMessage().lower()]
    assert len(off) == 1

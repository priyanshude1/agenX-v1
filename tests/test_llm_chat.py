"""LLMWrapper.chat(): multi-turn messages, tools and structured (pydantic) output.

Same rules as the old single-prompt call: capped before, recorded after. A fake
provider stands in for the model API, so these tests cost nothing.
"""

import uuid
from decimal import Decimal
from typing import Any

import pytest
from pydantic import BaseModel
from sqlalchemy import text

from agenx.db import user_session
from agenx.llm.pricing import HAIKU, SONNET
from agenx.llm.wrapper import (
    BudgetExceeded,
    ChatProviderResult,
    LLMOutputInvalid,
    LLMProviderError,
    LLMWrapper,
    ProviderResult,
    ToolCall,
    ToolSpec,
)


class Summary(BaseModel):
    role: str
    score: int


class FakeChatProvider:
    """Stands in for the model API. Remembers what it was asked and replays a canned reply."""

    def __init__(
        self,
        *,
        reply_text: str = "ok",
        tool_calls: tuple[ToolCall, ...] = (),
        stop_reason: str = "end_turn",
        fail: bool = False,
    ) -> None:
        self.reply_text = reply_text
        self.tool_calls = tool_calls
        self.stop_reason = stop_reason
        self.fail = fail
        self.requests: list[dict[str, Any]] = []

    async def complete(self, *, model: str, prompt: str, max_tokens: int) -> ProviderResult:
        raise AssertionError("chat() must not use complete()")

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
        self.requests.append(
            {
                "model": model,
                "messages": messages,
                "system": system,
                "tools": tools,
                "forced_tool": forced_tool,
            }
        )
        if self.fail:
            raise RuntimeError("provider is down")
        return ChatProviderResult(
            text=self.reply_text,
            tool_calls=self.tool_calls,
            stop_reason=self.stop_reason,
            input_tokens=1000,
            output_tokens=500,
        )


class CompleteOnlyProvider:
    """An older provider that has no chat(). The wrapper must say so, not crash oddly."""

    async def complete(self, *, model: str, prompt: str, max_tokens: int) -> ProviderResult:
        return ProviderResult(text="ok", input_tokens=1, output_tokens=1)


BIG_CAP = Decimal("100")


def make_llm(provider: Any, user_cap: Decimal = BIG_CAP) -> LLMWrapper:
    return LLMWrapper(provider, user_daily_cap_usd=user_cap, global_monthly_cap_usd=BIG_CAP)


async def usage_count(user_id: uuid.UUID) -> int:
    async with user_session(user_id) as session:
        return (await session.execute(text("SELECT count(*) FROM llm_usage"))).scalar_one()


USER_TURN = [{"role": "user", "content": "hello"}]


async def test_chat_returns_text_and_records_cost(users: tuple[uuid.UUID, uuid.UUID]) -> None:
    a, _ = users
    result = await make_llm(FakeChatProvider(reply_text="hi there")).chat(
        user_id=a, module="test", messages=USER_TURN
    )
    assert result.text == "hi there"
    assert result.model == HAIKU
    assert result.cost_usd == Decimal("0.00035")
    assert await usage_count(a) == 1


async def test_messages_system_and_hard_step_reach_the_provider(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    a, _ = users
    provider = FakeChatProvider()
    turns = [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "second"},
        {"role": "user", "content": "third"},
    ]
    await make_llm(provider).chat(
        user_id=a, module="test", messages=turns, system="be brief", hard_step="drafter"
    )
    sent = provider.requests[0]
    assert sent["messages"] == turns
    assert sent["system"] == "be brief"
    assert sent["model"] == SONNET


async def test_tool_calls_come_back_and_a_tool_only_reply_is_fine(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    a, _ = users
    call = ToolCall(id="t1", name="search_facts", arguments={"query": "python"})
    tool = ToolSpec(
        name="search_facts",
        description="Search the user's facts",
        input_schema={"type": "object", "properties": {"query": {"type": "string"}}},
    )
    provider = FakeChatProvider(reply_text="", tool_calls=(call,), stop_reason="tool_use")
    result = await make_llm(provider).chat(
        user_id=a, module="test", messages=USER_TURN, tools=(tool,)
    )
    assert result.tool_calls == (call,)
    assert result.stop_reason == "tool_use"
    assert provider.requests[0]["tools"] == (tool,)
    assert provider.requests[0]["forced_tool"] is None


async def test_structured_output_is_parsed_into_the_schema(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    a, _ = users
    call = ToolCall(id="t1", name="submit_answer", arguments={"role": "Data Engineer", "score": 82})
    provider = FakeChatProvider(reply_text="", tool_calls=(call,), stop_reason="tool_use")
    result = await make_llm(provider).chat(
        user_id=a, module="test", messages=USER_TURN, response_schema=Summary
    )
    assert result.parsed == Summary(role="Data Engineer", score=82)
    # The schema was offered as one tool the model is forced to use.
    sent = provider.requests[0]
    assert sent["forced_tool"] == "submit_answer"
    assert [t.name for t in sent["tools"]] == ["submit_answer"]
    assert sent["tools"][0].input_schema["properties"]["score"]["type"] == "integer"


async def test_invalid_structured_output_is_an_error_but_the_tokens_are_still_recorded(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    a, _ = users
    bad = ToolCall(id="t1", name="submit_answer", arguments={"role": "Data Engineer"})  # no score
    provider = FakeChatProvider(reply_text="", tool_calls=(bad,), stop_reason="tool_use")
    with pytest.raises(LLMOutputInvalid):
        await make_llm(provider).chat(
            user_id=a, module="test", messages=USER_TURN, response_schema=Summary
        )
    assert await usage_count(a) == 1  # the model call happened and cost money


async def test_structured_output_without_the_forced_tool_call_is_invalid(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    a, _ = users
    provider = FakeChatProvider(reply_text="I would rather chat")
    with pytest.raises(LLMOutputInvalid):
        await make_llm(provider).chat(
            user_id=a, module="test", messages=USER_TURN, response_schema=Summary
        )
    assert await usage_count(a) == 1


async def test_cap_refuses_chat_before_the_provider_is_reached(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    a, _ = users
    provider = FakeChatProvider()
    llm = make_llm(provider, user_cap=Decimal("0.0003"))
    await llm.chat(user_id=a, module="test", messages=USER_TURN)  # 0 spent: allowed
    with pytest.raises(BudgetExceeded):
        await llm.chat(user_id=a, module="test", messages=USER_TURN)  # 0.00035 >= 0.0003
    assert len(provider.requests) == 1


async def test_provider_failure_in_chat_is_typed_and_costs_nothing(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    a, _ = users
    with pytest.raises(LLMProviderError):
        await make_llm(FakeChatProvider(fail=True)).chat(
            user_id=a, module="test", messages=USER_TURN
        )
    assert await usage_count(a) == 0


async def test_a_provider_without_chat_is_refused_clearly(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    a, _ = users
    with pytest.raises(LLMProviderError, match="chat"):
        await make_llm(CompleteOnlyProvider()).chat(user_id=a, module="test", messages=USER_TURN)

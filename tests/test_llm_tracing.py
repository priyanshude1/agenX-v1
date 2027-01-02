"""Optional LangSmith tracing of model calls: off by default, and private when on.

Traces would copy prompts and answers (which can hold expenses, mail, notes) to a third
party. So: nothing is sent unless tracing is switched on, and even then the text itself
stays home unless LANGSMITH_SEND_CONTENT is also set. These tests capture what WOULD be
sent over the network, so nothing real is contacted.
"""

import uuid
from decimal import Decimal
from typing import Any

import pytest
import requests
from sqlalchemy import text

from agenx.config import Settings
from agenx.db import user_session
from agenx.llm.anthropic_provider import AnthropicProvider, build_llm_wrapper
from agenx.llm.tracing import TracedProvider, build_tracing_client
from agenx.llm.wrapper import (
    ChatProviderResult,
    LLMWrapper,
    ProviderResult,
    ToolCall,
    ToolSpec,
    user_hash,
)

SECRET_PROMPT = "my salary is 123456"  # noqa: S105 (fake test text)
SECRET_ANSWER = "your salary is 123456"  # noqa: S105 (fake test text)


SECRET_TOOL_ARG = "account 987654321"  # noqa: S105 (fake test text)
SECRET_SYSTEM = "you are a private bank helper"  # noqa: S105 (fake test text)
TURNS = [{"role": "user", "content": SECRET_PROMPT}]
TOOLS = (ToolSpec(name="lookup", description="find a thing", input_schema={"type": "object"}),)


class CaptureSession(requests.Session):
    """Stands in for the network: remembers every request body instead of sending it."""

    def __init__(self) -> None:
        super().__init__()
        self.bodies: list[bytes] = []

    def request(self, method, url, *args, **kwargs):  # type: ignore[no-untyped-def,override]
        data = kwargs.get("data")
        if isinstance(data, str):
            data = data.encode()
        if isinstance(data, bytes):
            self.bodies.append(data)
        response = requests.Response()
        response.status_code = 200
        response._content = b"{}"
        response.url = url
        return response

    @property
    def sent(self) -> bytes:
        return b"".join(self.bodies)


class Echo:
    """A provider that answers instantly, or fails when told to."""

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    async def complete(self, *, model: str, prompt: str, max_tokens: int) -> ProviderResult:
        if self.fail:
            raise RuntimeError("provider is down")
        return ProviderResult(text=SECRET_ANSWER, input_tokens=11, output_tokens=7)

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
        if self.fail:
            raise RuntimeError("provider is down")
        return ChatProviderResult(
            text=SECRET_ANSWER,
            tool_calls=(ToolCall(id="t1", name="lookup", arguments={"q": SECRET_TOOL_ARG}),),
            stop_reason="tool_use",
            input_tokens=11,
            output_tokens=7,
        )


def settings(**overrides: object) -> Settings:
    return Settings(**overrides)  # type: ignore[arg-type]  # the rest comes from the environment


def traced(session: CaptureSession, **overrides: object) -> TracedProvider:
    config = settings(langsmith_tracing=True, langsmith_api_key="test-key", **overrides)
    client = build_tracing_client(config, session=session)
    assert client is not None
    return TracedProvider(Echo(), client=client, project=config.langsmith_project)


async def call(provider: TracedProvider) -> ProviderResult:
    result = await provider.complete(model="claude-haiku-5-5", prompt=SECRET_PROMPT, max_tokens=50)
    provider._client.flush()
    return result


def test_tracing_is_off_by_default() -> None:
    assert build_tracing_client(settings()) is None


def test_switching_tracing_on_without_a_key_is_a_clear_error() -> None:
    with pytest.raises(RuntimeError, match="LANGSMITH_API_KEY"):
        build_tracing_client(settings(langsmith_tracing=True, langsmith_api_key=None))


async def test_the_answer_passes_through_untouched() -> None:
    result = await call(traced(CaptureSession()))
    assert (result.text, result.input_tokens, result.output_tokens) == (SECRET_ANSWER, 11, 7)
    assert result.trace_id  # the traced call now says which trace it was


async def test_by_default_the_text_stays_home_but_the_facts_are_sent() -> None:
    session = CaptureSession()
    await call(traced(session))
    assert session.sent  # something was reported...
    assert SECRET_PROMPT.encode() not in session.sent  # ...but never the prompt
    assert SECRET_ANSWER.encode() not in session.sent  # ...or the answer
    assert b"claude-haiku-5-5" in session.sent  # the model is visible
    assert b"input_tokens" in session.sent  # and so are the token counts


async def test_text_is_sent_only_when_explicitly_allowed() -> None:
    session = CaptureSession()
    await call(traced(session, langsmith_send_content=True))
    assert SECRET_PROMPT.encode() in session.sent
    assert SECRET_ANSWER.encode() in session.sent


async def test_a_failing_provider_still_fails_the_same_way() -> None:
    session = CaptureSession()
    config = settings(langsmith_tracing=True, langsmith_api_key="test-key")
    client = build_tracing_client(config, session=session)
    assert client is not None
    provider = TracedProvider(Echo(fail=True), client=client, project="p")
    with pytest.raises(RuntimeError, match="provider is down"):
        await provider.complete(model="claude-haiku-5-5", prompt=SECRET_PROMPT, max_tokens=50)


def test_the_production_wiring_traces_only_when_switched_on() -> None:
    plain = build_llm_wrapper(settings(anthropic_api_key="test-key"))
    assert isinstance(plain._provider, AnthropicProvider)  # type: ignore[attr-defined]

    on = build_llm_wrapper(
        settings(anthropic_api_key="test-key", langsmith_tracing=True, langsmith_api_key="k")
    )
    assert isinstance(on._provider, TracedProvider)  # type: ignore[attr-defined]


# ------------------------------------------------------------ chat() tracing ----

META = {"module": "jobs", "user_hash": "abc123def456", "agent": "scorer", "application_id": "7"}


async def chat_call(provider: TracedProvider) -> ChatProviderResult:
    result = await provider.chat(
        model="claude-haiku-5-5",
        messages=TURNS,
        system=SECRET_SYSTEM,
        tools=TOOLS,
        forced_tool=None,
        max_tokens=50,
        trace_meta=META,
    )
    provider.flush()
    return result


async def test_chat_by_default_hides_text_and_tool_arguments_but_keeps_the_facts() -> None:
    session = CaptureSession()
    result = await chat_call(traced(session))
    assert result.trace_id
    assert session.sent
    for secret in (SECRET_PROMPT, SECRET_ANSWER, SECRET_TOOL_ARG, SECRET_SYSTEM):
        assert secret.encode() not in session.sent
    for fact in (b"claude-haiku-5-5", b"input_tokens", b"output_tokens", b"tool_use"):
        assert fact in session.sent
    for tag in (b"module:jobs", b"user_hash:abc123def456", b"agent:scorer", b"application_id:7"):
        assert tag in session.sent


async def test_chat_sends_messages_and_tool_calls_only_when_explicitly_allowed() -> None:
    session = CaptureSession()
    await chat_call(traced(session, langsmith_send_content=True))
    for visible in (SECRET_PROMPT, SECRET_ANSWER, SECRET_TOOL_ARG, "lookup"):
        assert visible.encode() in session.sent


async def test_the_tag_is_a_hash_of_the_user_not_the_user() -> None:
    uid = uuid.uuid4()
    tag = user_hash(uid)
    assert tag == user_hash(uid)
    assert str(uid) not in tag
    assert len(tag) == 12


async def traced_wrapper(session: CaptureSession, **overrides: object) -> LLMWrapper:
    return LLMWrapper(
        traced(session, **overrides),
        user_daily_cap_usd=Decimal("100"),
        global_monthly_cap_usd=Decimal("100"),
    )


async def trace_ids(user_id: uuid.UUID) -> list[str | None]:
    async with user_session(user_id) as s:
        rows = await s.execute(text("SELECT trace_id FROM llm_usage ORDER BY id"))
        return [r[0] for r in rows]


async def test_a_traced_chat_stores_its_trace_id_and_tags_only_the_hash(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    a, _ = users
    session = CaptureSession()
    llm = await traced_wrapper(session)
    await llm.chat(
        user_id=a,
        module="jobs",
        messages=TURNS,
        tools=TOOLS,
        agent="scorer",
        application_id=uuid.uuid4(),
    )
    await llm.flush()
    (stored,) = await trace_ids(a)
    assert stored
    assert stored.encode() in session.sent  # it is the id LangSmith was given
    assert f"user_hash:{user_hash(a)}".encode() in session.sent
    assert str(a).encode() not in session.sent  # never the raw user id
    assert b"agent:scorer" in session.sent


async def test_a_traced_single_prompt_call_also_stores_its_trace_id(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    a, _ = users
    llm = await traced_wrapper(CaptureSession())
    await llm.call(user_id=a, module="jobs", prompt=SECRET_PROMPT)
    (stored,) = await trace_ids(a)
    assert stored


async def test_without_tracing_the_trace_id_stays_empty(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    a, _ = users
    llm = LLMWrapper(
        Echo(), user_daily_cap_usd=Decimal("100"), global_monthly_cap_usd=Decimal("100")
    )
    await llm.chat(user_id=a, module="jobs", messages=TURNS)
    assert await trace_ids(a) == [None]


async def test_flush_does_nothing_when_the_provider_cannot_flush() -> None:
    llm = LLMWrapper(Echo(), user_daily_cap_usd=Decimal("1"), global_monthly_cap_usd=Decimal("1"))
    await llm.flush()  # must not raise


async def test_a_broken_tracing_backend_does_not_break_the_model_call(
    users: tuple[uuid.UUID, uuid.UUID],
) -> None:
    class Down(requests.Session):
        def request(self, *args, **kwargs):  # type: ignore[no-untyped-def,override]
            raise requests.ConnectionError("langsmith unreachable")

    a, _ = users
    config = settings(langsmith_tracing=True, langsmith_api_key="test-key")
    client = build_tracing_client(config, session=Down())
    assert client is not None
    llm = LLMWrapper(
        TracedProvider(Echo(), client=client, project="p"),
        user_daily_cap_usd=Decimal("100"),
        global_monthly_cap_usd=Decimal("100"),
    )
    result = await llm.chat(user_id=a, module="jobs", messages=TURNS, tools=TOOLS)
    await llm.flush()
    assert result.text == SECRET_ANSWER

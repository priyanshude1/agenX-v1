"""Optional LangSmith tracing of model calls: off by default, and private when on.

Traces would copy prompts and answers (which can hold expenses, mail, notes) to a third
party. So: nothing is sent unless tracing is switched on, and even then the text itself
stays home unless LANGSMITH_SEND_CONTENT is also set. These tests capture what WOULD be
sent over the network, so nothing real is contacted.
"""

import pytest
import requests

from agenx.config import Settings
from agenx.llm.anthropic_provider import AnthropicProvider, build_llm_wrapper
from agenx.llm.tracing import TracedProvider, build_tracing_client
from agenx.llm.wrapper import ProviderResult

SECRET_PROMPT = "my salary is 123456"  # noqa: S105 (fake test text)
SECRET_ANSWER = "your salary is 123456"  # noqa: S105 (fake test text)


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
        build_tracing_client(settings(langsmith_tracing=True))


async def test_the_answer_passes_through_untouched() -> None:
    result = await call(traced(CaptureSession()))
    assert result == ProviderResult(text=SECRET_ANSWER, input_tokens=11, output_tokens=7)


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

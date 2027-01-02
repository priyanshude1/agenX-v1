"""The real Claude provider, tested against a fake SDK client (free), plus one opt-in live test.

The live test spends a fraction of a cent. It only runs when RUN_LIVE_LLM=1 is set.
"""

import os
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import SecretStr

from agenx.config import Settings
from agenx.llm.anthropic_provider import AnthropicProvider, build_llm_wrapper
from agenx.llm.pricing import HAIKU
from agenx.llm.wrapper import LLMProviderError

# ------------------------------------------------------------ a fake SDK client ----


def reply(*blocks: tuple[str, str], stop: str = "end_turn", tokens: tuple[int, int] = (12, 7)):
    """Shaped like the SDK's response: .content blocks, .usage token counts, .stop_reason."""
    return SimpleNamespace(
        content=[SimpleNamespace(type=kind, text=body) for kind, body in blocks],
        usage=SimpleNamespace(input_tokens=tokens[0], output_tokens=tokens[1]),
        stop_reason=stop,
    )


class FakeClient:
    """Mimics client.messages.create(...) and remembers what it was asked."""

    def __init__(self, response: Any) -> None:
        self.sent: dict[str, Any] = {}
        self.messages = SimpleNamespace(create=self._create)
        self._response = response

    async def _create(self, **kwargs: Any) -> Any:
        self.sent = kwargs
        return self._response


# ------------------------------------------------------------------ unit tests ----


async def test_text_and_token_counts_come_back_as_a_provider_result() -> None:
    client = FakeClient(reply(("text", "hello"), tokens=(12, 7)))
    result = await AnthropicProvider(client).complete(model=HAIKU, prompt="hi", max_tokens=50)  # type: ignore[arg-type]
    assert (result.text, result.input_tokens, result.output_tokens) == ("hello", 12, 7)


async def test_request_carries_model_prompt_and_limit() -> None:
    client = FakeClient(reply(("text", "ok")))
    await AnthropicProvider(client).complete(model=HAIKU, prompt="the question", max_tokens=77)  # type: ignore[arg-type]
    assert client.sent["model"] == HAIKU
    assert client.sent["max_tokens"] == 77
    assert client.sent["messages"] == [{"role": "user", "content": "the question"}]


async def test_thinking_blocks_are_not_part_of_the_answer() -> None:
    client = FakeClient(reply(("thinking", "secret musings"), ("text", "the answer")))
    result = await AnthropicProvider(client).complete(model=HAIKU, prompt="q", max_tokens=50)  # type: ignore[arg-type]
    assert result.text == "the answer"


async def test_a_refusal_is_an_error_not_an_empty_answer() -> None:
    client = FakeClient(reply(stop="refusal"))
    with pytest.raises(LLMProviderError):
        await AnthropicProvider(client).complete(model=HAIKU, prompt="q", max_tokens=50)  # type: ignore[arg-type]


async def test_running_out_of_tokens_before_any_text_is_an_error() -> None:
    client = FakeClient(reply(("thinking", "still thinking..."), stop="max_tokens"))
    with pytest.raises(LLMProviderError):
        await AnthropicProvider(client).complete(model=HAIKU, prompt="q", max_tokens=5)  # type: ignore[arg-type]


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "database_url": "x",
        "app_database_url": "x",
        "redis_url": "x",
        "anthropic_api_key": None,  # live CI exports the real key; these tests must ignore it
        "_env_file": None,
    }
    return Settings(**{**base, **overrides})


def test_building_the_wrapper_without_an_api_key_fails_loudly() -> None:
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        build_llm_wrapper(_settings())


def test_building_the_wrapper_with_a_key_works() -> None:
    assert build_llm_wrapper(_settings(anthropic_api_key=SecretStr("sk-ant-fake"))) is not None


def test_the_api_key_never_shows_up_in_logs_or_repr() -> None:
    settings = _settings(anthropic_api_key=SecretStr("sk-ant-very-secret"))
    assert "very-secret" not in repr(settings)
    assert "very-secret" not in str(settings)


# ------------------------------------------------------- live test (opt-in) ----


@pytest.mark.skipif(
    os.environ.get("RUN_LIVE_LLM") != "1", reason="set RUN_LIVE_LLM=1 to spend money"
)
async def test_live_haiku_round_trip() -> None:
    """One real call: proves the key, the model id and the response shape all work."""
    from agenx.config import get_settings

    key = get_settings().anthropic_api_key
    assert key is not None, "put ANTHROPIC_API_KEY in .env"
    provider = AnthropicProvider.from_api_key(key.get_secret_value())
    result = await provider.complete(
        model=HAIKU, prompt="Reply with the single word: ok", max_tokens=300
    )
    assert result.text.strip() != ""
    assert result.input_tokens > 0 and result.output_tokens > 0

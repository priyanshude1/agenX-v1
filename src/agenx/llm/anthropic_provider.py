"""The real model provider: talks to Claude through the official Anthropic SDK.

This is the only file that imports the SDK. Everything else reaches the model
through LLMWrapper, so the cap and the usage record can't be skipped.
"""

from typing import Any, Literal, Self

from anthropic import AsyncAnthropic

from agenx.config import Settings
from agenx.llm.pricing import HAIKU, SONNET
from agenx.llm.tracing import TracedProvider, build_tracing_client
from agenx.llm.wrapper import (
    ChatProviderResult,
    LLMProvider,
    LLMProviderError,
    LLMWrapper,
    ProviderResult,
    ToolCall,
    ToolSpec,
)

# How hard each model thinks. Thinking tokens are billed as output tokens, so this
# is a cost lever as much as a quality one. Haiku does the routine work; Sonnet is
# only used for a named hard step, so it gets more room. Tune with real usage data.
Effort = Literal["low", "medium"]
EFFORT: dict[str, Effort] = {HAIKU: "low", SONNET: "medium"}


class AnthropicProvider:
    def __init__(self, client: AsyncAnthropic) -> None:
        self._client = client

    @classmethod
    def from_api_key(cls, api_key: str) -> Self:
        # The SDK retries transient failures itself (2 tries by default); the
        # timeout stops one stuck request from hanging a worker slot.
        return cls(AsyncAnthropic(api_key=api_key, timeout=60.0, max_retries=2))

    async def complete(self, *, model: str, prompt: str, max_tokens: int) -> ProviderResult:
        response = await self._client.messages.create(
            model=model,
            max_tokens=max_tokens,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": EFFORT.get(model, "medium")},
        )
        if response.stop_reason == "refusal":
            raise LLMProviderError("the model declined this request")

        # The reply is a list of blocks. Keep the text ones; skip thinking blocks.
        answer = "".join(block.text for block in response.content if block.type == "text")
        if not answer:
            # E.g. max_tokens ran out while the model was still thinking.
            raise LLMProviderError(f"no text in the reply (stop_reason={response.stop_reason})")
        return ProviderResult(
            text=answer,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
        )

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
        kwargs: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": messages,
        }
        if system is not None:
            kwargs["system"] = system
        if tools:
            kwargs["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": dict(t.input_schema)}
                for t in tools
            ]
        if forced_tool is not None:
            kwargs["tool_choice"] = {"type": "tool", "name": forced_tool}
        else:
            # NOTE: the API does not allow a forced tool call together with extended
            # thinking, so the effort setting (which drives thinking) is only sent when
            # no tool is forced. Not verified against the live API; see story 01.
            kwargs["output_config"] = {"effort": EFFORT.get(model, "medium")}

        response = await self._client.messages.create(**kwargs)
        if response.stop_reason == "refusal":
            raise LLMProviderError("the model declined this request")

        answer = "".join(b.text for b in response.content if b.type == "text")
        calls = tuple(
            ToolCall(id=b.id, name=b.name, arguments=dict(b.input))
            for b in response.content
            if b.type == "tool_use"
        )
        if not answer and not calls:
            raise LLMProviderError(f"no text in the reply (stop_reason={response.stop_reason})")
        return ChatProviderResult(
            text=answer,
            tool_calls=calls,
            stop_reason=response.stop_reason,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
        )


def build_llm_wrapper(settings: Settings) -> LLMWrapper:
    """Production wiring: the real provider plus the configured caps."""
    if settings.anthropic_api_key is None:
        raise RuntimeError("ANTHROPIC_API_KEY is not set; the LLM wrapper cannot be built")
    provider: LLMProvider = AnthropicProvider.from_api_key(
        settings.anthropic_api_key.get_secret_value()
    )
    tracing_client = build_tracing_client(settings)  # None unless LANGSMITH_TRACING=true
    if tracing_client is not None:
        provider = TracedProvider(
            provider, client=tracing_client, project=settings.langsmith_project
        )
    return LLMWrapper(
        provider,
        user_daily_cap_usd=settings.user_daily_cap_usd,
        global_monthly_cap_usd=settings.global_monthly_cap_usd,
        caps_enforced=settings.caps_enabled,
    )

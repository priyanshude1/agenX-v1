"""Optional LangSmith tracing of model calls. Off unless LANGSMITH_TRACING=true.

A trace shows one model call: which model, how long, how many tokens, and whether it
failed, so you can see what an agent really did. Traces go to a third party (LangSmith), so:
  * nothing is created unless tracing is switched on, and
  * the prompt and answer text are NOT sent unless LANGSMITH_SEND_CONTENT=true as well.
    Prompts can hold expenses, mail and notes; the default keeps them at home.
"""

from dataclasses import replace
from typing import TYPE_CHECKING, Any

import langsmith as ls
from langsmith import Client

from agenx.config import Settings
from agenx.llm.wrapper import (
    ChatProviderResult,
    LLMProvider,
    ProviderResult,
    ToolSpec,
)

if TYPE_CHECKING:
    import requests


def build_tracing_client(
    settings: Settings, *, session: "requests.Session | None" = None
) -> Client | None:
    """The LangSmith client, or None when tracing is off. `session` is a seam for tests."""
    if not settings.langsmith_tracing:
        return None
    if settings.langsmith_api_key is None:
        raise RuntimeError("LANGSMITH_TRACING is on but LANGSMITH_API_KEY is not set")
    hide_text = not settings.langsmith_send_content
    return Client(
        api_key=settings.langsmith_api_key.get_secret_value(),
        session=session,
        hide_inputs=hide_text,  # LangSmith replaces hidden inputs/outputs with nothing
        hide_outputs=hide_text,
    )


class TracedProvider:
    """Wraps any provider and reports each call to LangSmith. Behaves exactly like the inner one."""

    accepts_trace_meta = True  # the wrapper passes tags only to providers that say so

    def __init__(self, inner: LLMProvider, *, client: Client, project: str) -> None:
        self._inner = inner
        self._client = client
        self._project = project

    async def complete(self, *, model: str, prompt: str, max_tokens: int) -> ProviderResult:
        with ls.tracing_context(enabled=True):
            async with ls.trace(
                name="llm.complete",
                run_type="llm",
                inputs={"prompt": prompt},
                metadata={"model": model, "max_tokens": max_tokens},
                project_name=self._project,
                client=self._client,
            ) as run:
                result = await self._inner.complete(
                    model=model, prompt=prompt, max_tokens=max_tokens
                )
                # Token counts are numbers, not content: they stay visible even when text is hidden.
                run.add_metadata(
                    {"input_tokens": result.input_tokens, "output_tokens": result.output_tokens}
                )
                run.end(outputs={"text": result.text})
                trace_id = str(run.id)
        return replace(result, trace_id=trace_id)

    async def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        system: str | None,
        tools: tuple[ToolSpec, ...],
        forced_tool: str | None,
        max_tokens: int,
        trace_meta: dict[str, str] | None = None,
    ) -> ChatProviderResult:
        chat_fn = getattr(self._inner, "chat", None)
        if chat_fn is None:
            raise RuntimeError("the inner provider does not support chat")
        meta: dict[str, Any] = {"model": model, "max_tokens": max_tokens, **(trace_meta or {})}
        tags = [f"{k}:{v}" for k, v in (trace_meta or {}).items()]
        tool_specs = [
            {"name": t.name, "description": t.description, "input_schema": dict(t.input_schema)}
            for t in tools
        ]
        with ls.tracing_context(enabled=True):
            async with ls.trace(
                name="llm.chat",
                run_type="llm",
                inputs={"messages": messages, "system": system, "tools": tool_specs},
                metadata=meta,
                tags=tags,
                project_name=self._project,
                client=self._client,
            ) as run:
                result: ChatProviderResult = await chat_fn(
                    model=model,
                    messages=messages,
                    system=system,
                    tools=tools,
                    forced_tool=forced_tool,
                    max_tokens=max_tokens,
                )
                run.add_metadata(
                    {
                        "input_tokens": result.input_tokens,
                        "output_tokens": result.output_tokens,
                        "stop_reason": result.stop_reason,
                    }
                )
                calls = [
                    {"id": c.id, "name": c.name, "arguments": dict(c.arguments)}
                    for c in result.tool_calls
                ]
                run.end(outputs={"text": result.text, "tool_calls": calls})
                trace_id = str(run.id)
        return replace(result, trace_id=trace_id)

    def flush(self) -> None:
        self._client.flush()

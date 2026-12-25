"""Optional LangSmith tracing of model calls. Off unless LANGSMITH_TRACING=true.

A trace shows one model call: which model, how long, how many tokens, and whether it
failed, so you can see what an agent really did. Traces go to a third party (LangSmith), so:
  * nothing is created unless tracing is switched on, and
  * the prompt and answer text are NOT sent unless LANGSMITH_SEND_CONTENT=true as well.
    Prompts can hold expenses, mail and notes; the default keeps them at home.
"""

from typing import TYPE_CHECKING

import langsmith as ls
from langsmith import Client

from agenx.config import Settings
from agenx.llm.wrapper import LLMProvider, ProviderResult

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
        return result

"""The one door to the model provider.

Every model call in the platform goes through LLMWrapper.call(). It:
  1. picks the model (Haiku by default; Sonnet only for a named hard step),
  2. refuses if the user hit their daily cap or the platform hit its monthly cap,
  3. calls the provider,
  4. prices the call and records it in llm_usage.

No module imports a provider directly, so none can skip the cap or the record.
"""

import asyncio
import hashlib
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID

from pydantic import BaseModel, ValidationError
from sqlalchemy import text

from agenx.db import user_session
from agenx.errors import AgenxError
from agenx.llm.pricing import HAIKU, SONNET, compute_cost

log = logging.getLogger(__name__)

# Spend so far today (UTC day). No "WHERE user_id" on purpose: this runs inside
# user_session(), so row-level security already limits it to the calling user.
SPENT_TODAY = text(
    "SELECT COALESCE(SUM(cost_usd), 0) FROM llm_usage "
    "WHERE created_at >= date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"
)

# Platform-wide spend this month. The app cannot read other users' rows, so this goes
# through a SECURITY DEFINER function (migration 0003) that returns just the total.
GLOBAL_SPENT_THIS_MONTH = text("SELECT global_spend_this_month()")

RECORD_USAGE = text(
    "INSERT INTO llm_usage "
    "(user_id, module, model, input_tokens, output_tokens, cost_usd, trace_id, "
    "application_id, agent) "
    "VALUES (:user_id, :module, :model, :input_tokens, :output_tokens, :cost_usd, :trace_id, "
    ":application_id, :agent)"
)


def user_hash(user_id: UUID) -> str:
    """A short one-way tag for a user, safe to put in third-party traces."""
    return hashlib.sha256(str(user_id).encode()).hexdigest()[:12]


@dataclass(frozen=True)
class ProviderResult:
    """What a provider hands back: the text and how many tokens it used."""

    text: str
    input_tokens: int
    output_tokens: int
    trace_id: str | None = None  # set by a tracing provider; stored in llm_usage


@dataclass(frozen=True)
class ToolSpec:
    """A tool the model may call: a name, a description and a JSON schema for its arguments."""

    name: str
    description: str
    input_schema: Mapping[str, Any]


@dataclass(frozen=True)
class ToolCall:
    """One tool call the model asked for. The caller runs it; the wrapper never does."""

    id: str
    name: str
    arguments: Mapping[str, Any]


@dataclass(frozen=True)
class ChatProviderResult:
    """What a provider's chat() hands back. Text is empty for a tool-only reply."""

    text: str
    tool_calls: tuple[ToolCall, ...]
    stop_reason: str | None
    input_tokens: int
    output_tokens: int
    trace_id: str | None = None  # set by a tracing provider; stored in llm_usage


@dataclass(frozen=True)
class LLMResult:
    """What callers get back from the wrapper."""

    text: str
    model: str
    cost_usd: Decimal
    tool_calls: tuple[ToolCall, ...] = ()
    stop_reason: str | None = None
    parsed: BaseModel | None = None


class LLMProvider(Protocol):
    """Anything that can complete a prompt. The real Claude client and the test fake both fit."""

    async def complete(self, *, model: str, prompt: str, max_tokens: int) -> ProviderResult: ...


class BudgetExceeded(AgenxError):
    """The user's cap is reached. Always refuses; never silently switches to a worse model."""

    user_message = "You've reached today's AI usage limit. It resets at midnight UTC."

    def __init__(self, spent: Decimal, cap: Decimal) -> None:
        super().__init__(f"daily cap reached: spent {spent} of {cap}")
        self.spent = spent
        self.cap = cap


class GlobalBudgetExceeded(BudgetExceeded):
    """The whole platform's monthly budget is used up, so every user is refused."""

    user_message = "The AI budget for this month has been used up. It resets on the 1st (UTC)."

    def __init__(self, spent: Decimal, cap: Decimal) -> None:
        AgenxError.__init__(self, f"global monthly cap reached: spent {spent} of {cap}")
        self.spent = spent
        self.cap = cap


class LLMProviderError(AgenxError):
    """The model provider failed (down, timeout, rejected). Nothing was charged or recorded."""


class LLMOutputInvalid(AgenxError):
    """The reply did not match the requested schema. The tokens were still spent and recorded."""


SUBMIT_ANSWER = "submit_answer"


class LLMWrapper:
    def __init__(
        self,
        provider: LLMProvider,
        *,
        user_daily_cap_usd: Decimal,
        global_monthly_cap_usd: Decimal,
        caps_enforced: bool = True,
    ) -> None:
        # Both caps are required on purpose: a forgotten cap would mean "no limit".
        self._provider = provider
        self._user_daily_cap = user_daily_cap_usd
        self._global_monthly_cap = global_monthly_cap_usd
        self._caps_enforced = caps_enforced
        if not caps_enforced:
            # Once per wrapper (process start), not per call. Usage is still recorded.
            log.info("LLM spend caps are off; usage is still recorded")

    async def call(
        self,
        *,
        user_id: UUID,
        module: str,
        prompt: str,
        hard_step: str | None = None,
        max_tokens: int = 1024,
        trace_id: str | None = None,
        agent: str | None = None,
        application_id: UUID | None = None,
    ) -> LLMResult:
        # 1. Model policy: Haiku unless the caller names a hard step.
        model = SONNET if hard_step else HAIKU
        if hard_step:
            log.info("sonnet requested", extra={"app_module": module, "trace_id": trace_id})

        # 2. Cap checks (shared with chat()).
        await self._check_caps(user_id)

        # 3. The actual model call.
        try:
            result = await self._provider.complete(
                model=model, prompt=prompt, max_tokens=max_tokens
            )
        except Exception as exc:
            raise LLMProviderError(f"{type(exc).__name__} from provider") from exc

        # 4. Price it and record it.
        cost = await self._record(
            user_id,
            module,
            model,
            result.input_tokens,
            result.output_tokens,
            result.trace_id or trace_id,
            agent,
            application_id,
        )
        return LLMResult(text=result.text, model=model, cost_usd=cost)

    async def chat(
        self,
        *,
        user_id: UUID,
        module: str,
        messages: list[dict[str, Any]],
        system: str | None = None,
        tools: tuple[ToolSpec, ...] = (),
        response_schema: type[BaseModel] | None = None,
        hard_step: str | None = None,
        max_tokens: int = 1024,
        trace_id: str | None = None,
        agent: str | None = None,
        application_id: UUID | None = None,
    ) -> LLMResult:
        """Multi-turn call with optional tools and optional structured (pydantic) output."""
        model = SONNET if hard_step else HAIKU
        if hard_step:
            log.info("sonnet requested", extra={"app_module": module, "trace_id": trace_id})

        # Structured output = one extra tool the model is forced to call.
        forced_tool: str | None = None
        if response_schema is not None:
            tools = (
                *tools,
                ToolSpec(
                    name=SUBMIT_ANSWER,
                    description="Submit the final answer in this exact structure.",
                    input_schema=response_schema.model_json_schema(),
                ),
            )
            forced_tool = SUBMIT_ANSWER

        await self._check_caps(user_id)

        chat_fn = getattr(self._provider, "chat", None)
        if chat_fn is None:
            raise LLMProviderError("this provider does not support chat")
        extra: dict[str, Any] = {}
        if getattr(self._provider, "accepts_trace_meta", False):
            # Only tracing providers take tags; plain providers keep the old signature.
            meta = {"module": module, "user_hash": user_hash(user_id)}
            if agent:
                meta["agent"] = agent
            if application_id:
                meta["application_id"] = str(application_id)
            extra["trace_meta"] = meta
        try:
            result: ChatProviderResult = await chat_fn(
                model=model,
                messages=messages,
                system=system,
                tools=tools,
                forced_tool=forced_tool,
                max_tokens=max_tokens,
                **extra,
            )
        except Exception as exc:
            raise LLMProviderError(f"{type(exc).__name__} from provider") from exc

        # Record first: the tokens are spent even if the answer turns out unusable.
        cost = await self._record(
            user_id,
            module,
            model,
            result.input_tokens,
            result.output_tokens,
            result.trace_id or trace_id,
            agent,
            application_id,
        )

        parsed: BaseModel | None = None
        if response_schema is not None:
            call = next((c for c in result.tool_calls if c.name == SUBMIT_ANSWER), None)
            if call is None:
                raise LLMOutputInvalid("the model did not return the structured answer")
            try:
                parsed = response_schema.model_validate(call.arguments)
            except ValidationError as exc:
                raise LLMOutputInvalid("the structured answer failed validation") from exc

        return LLMResult(
            text=result.text,
            model=model,
            cost_usd=cost,
            tool_calls=result.tool_calls,
            stop_reason=result.stop_reason,
            parsed=parsed,
        )

    async def flush(self) -> None:
        """Send any queued traces now (call before a short-lived process exits)."""
        flush_fn = getattr(self._provider, "flush", None)
        if flush_fn is not None:
            await asyncio.to_thread(flush_fn)

    async def _check_caps(self, user_id: UUID) -> None:
        if not self._caps_enforced:
            return
        # Cap checks, in one short transaction. The slow provider call must NOT happen
        # inside a transaction: it would hold a database connection open for the wait.
        async with user_session(user_id) as session:
            spent: Decimal = (await session.execute(SPENT_TODAY)).scalar_one()
            global_spent: Decimal = (await session.execute(GLOBAL_SPENT_THIS_MONTH)).scalar_one()
        if global_spent >= self._global_monthly_cap:
            raise GlobalBudgetExceeded(global_spent, self._global_monthly_cap)
        if spent >= self._user_daily_cap:
            raise BudgetExceeded(spent, self._user_daily_cap)

    async def _record(
        self,
        user_id: UUID,
        module: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        trace_id: str | None,
        agent: str | None,
        application_id: UUID | None,
    ) -> Decimal:
        cost = compute_cost(model, input_tokens, output_tokens)
        async with user_session(user_id) as session:
            await session.execute(
                RECORD_USAGE,
                {
                    "user_id": user_id,
                    "module": module,
                    "model": model,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "cost_usd": cost,
                    "trace_id": trace_id,
                    "application_id": application_id,
                    "agent": agent,
                },
            )
        return cost

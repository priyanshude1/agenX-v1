"""The one door to the model provider.

Every model call in the platform goes through LLMWrapper.call(). It:
  1. picks the model (Haiku by default; Sonnet only for a named hard step),
  2. refuses if the user hit their daily cap or the platform hit its monthly cap,
  3. calls the provider,
  4. prices the call and records it in llm_usage.

No module imports a provider directly, so none can skip the cap or the record.
"""

import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol
from uuid import UUID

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
    "(user_id, module, model, input_tokens, output_tokens, cost_usd, trace_id) "
    "VALUES (:user_id, :module, :model, :input_tokens, :output_tokens, :cost_usd, :trace_id)"
)


@dataclass(frozen=True)
class ProviderResult:
    """What a provider hands back: the text and how many tokens it used."""

    text: str
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class LLMResult:
    """What callers get back from the wrapper."""

    text: str
    model: str
    cost_usd: Decimal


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


class LLMWrapper:
    def __init__(
        self,
        provider: LLMProvider,
        *,
        user_daily_cap_usd: Decimal,
        global_monthly_cap_usd: Decimal,
    ) -> None:
        # Both caps are required on purpose: a forgotten cap would mean "no limit".
        self._provider = provider
        self._user_daily_cap = user_daily_cap_usd
        self._global_monthly_cap = global_monthly_cap_usd

    async def call(
        self,
        *,
        user_id: UUID,
        module: str,
        prompt: str,
        hard_step: str | None = None,
        max_tokens: int = 1024,
        trace_id: str | None = None,
    ) -> LLMResult:
        # 1. Model policy: Haiku unless the caller names a hard step.
        model = SONNET if hard_step else HAIKU
        if hard_step:
            log.info("sonnet requested", extra={"app_module": module, "trace_id": trace_id})

        # 2. Cap checks, in one short transaction. The slow provider call below
        #    must NOT happen inside a transaction: it would hold a database
        #    connection open for the whole (possibly 20 s) wait.
        async with user_session(user_id) as session:
            spent: Decimal = (await session.execute(SPENT_TODAY)).scalar_one()
            global_spent: Decimal = (await session.execute(GLOBAL_SPENT_THIS_MONTH)).scalar_one()
        if global_spent >= self._global_monthly_cap:
            raise GlobalBudgetExceeded(global_spent, self._global_monthly_cap)
        if spent >= self._user_daily_cap:
            raise BudgetExceeded(spent, self._user_daily_cap)

        # 3. The actual model call.
        try:
            result = await self._provider.complete(
                model=model, prompt=prompt, max_tokens=max_tokens
            )
        except Exception as exc:
            raise LLMProviderError(f"{type(exc).__name__} from provider") from exc

        # 4. Price it and record it.
        cost = compute_cost(model, result.input_tokens, result.output_tokens)
        async with user_session(user_id) as session:
            await session.execute(
                RECORD_USAGE,
                {
                    "user_id": user_id,
                    "module": module,
                    "model": model,
                    "input_tokens": result.input_tokens,
                    "output_tokens": result.output_tokens,
                    "cost_usd": cost,
                    "trace_id": trace_id,
                },
            )
        return LLMResult(text=result.text, model=model, cost_usd=cost)

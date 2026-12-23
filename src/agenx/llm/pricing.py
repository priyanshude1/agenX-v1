"""What each model costs, so every call can be priced in dollars.

VERIFY BEFORE RELYING ON THESE: prices below are USD per 1,000,000 tokens, from the
Claude API reference's price table cached 2026-11-03. Prices change; check the
official pricing page before going live and whenever the spend caps look wrong.
Caps are only as accurate as this table.
"""

from dataclasses import dataclass
from decimal import Decimal

from agenx.errors import AgenxError

HAIKU = "claude-haiku-5-5"  # default model for everything
SONNET = "claude-sonnet-5-5"  # only for named hard steps

MILLION = Decimal(1_000_000)


class UnknownModelError(AgenxError):
    """A model with no known price. Refusing is safer than treating it as free."""


@dataclass(frozen=True)
class ModelPrice:
    input_per_mtok: Decimal
    output_per_mtok: Decimal
    # Some models charge more when the prompt is very long. When input_tokens is
    # above `long_threshold`, the whole request uses the "long" prices.
    long_threshold: int | None = None
    long_input_per_mtok: Decimal | None = None
    long_output_per_mtok: Decimal | None = None


PRICES: dict[str, ModelPrice] = {
    HAIKU: ModelPrice(
        Decimal("0.10"),
        Decimal("0.50"),
        long_threshold=100_000,
        long_input_per_mtok=Decimal("0.50"),
        long_output_per_mtok=Decimal("2.50"),
    ),
    SONNET: ModelPrice(Decimal("2.00"), Decimal("10.00")),
}


def compute_cost(model: str, input_tokens: int, output_tokens: int) -> Decimal:
    """Dollar cost of one call. Decimal, not float, so money never picks up rounding noise."""
    price = PRICES.get(model)
    if price is None:
        raise UnknownModelError(f"no price known for model {model!r}")

    in_rate, out_rate = price.input_per_mtok, price.output_per_mtok
    if (
        price.long_threshold is not None
        and price.long_input_per_mtok is not None
        and price.long_output_per_mtok is not None
        and input_tokens > price.long_threshold
    ):
        in_rate, out_rate = price.long_input_per_mtok, price.long_output_per_mtok

    return (Decimal(input_tokens) * in_rate + Decimal(output_tokens) * out_rate) / MILLION

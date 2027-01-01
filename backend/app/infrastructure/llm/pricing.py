"""What a call would cost at list price.

Free keys bill nothing. We still show the list price, as an estimate of what the service
would cost a bank. Thinking tokens count as output, as they do on the bill.
"""

import logging
from decimal import Decimal

log = logging.getLogger(__name__)

# US dollars per million tokens: (input, output). Standard tier, all read on 1 January 2027.
# Gemini: https://ai.google.dev/gemini-api/docs/pricing
# Groq:   https://console.groq.com/docs/models
_USD_PER_MILLION: dict[str, tuple[Decimal, Decimal]] = {
    "gemini-3.5-flash-lite": (Decimal("0.30"), Decimal("2.50")),
    "gemini-3.1-flash-lite": (Decimal("0.25"), Decimal("1.50")),
    "openai/gpt-oss-120b": (Decimal("0.33"), Decimal("0.71")),
}
_MILLION = Decimal(1_000_000)


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> Decimal:
    """Zero for a model without a known price, with a warning, because a cost is never fatal."""
    prices = _USD_PER_MILLION.get(model)
    if prices is None:
        log.warning("no price known for a model", extra={"model": model})
        return Decimal(0)
    return (input_tokens * prices[0] + output_tokens * prices[1]) / _MILLION

"""USD prices per million tokens, used to turn provider-reported usage into money.

Prices change; every entry records where it came from and when it was read.
Override or extend with `register_price` or a `BudgetPolicy(prices=...)`.
A `prices` mapping is merged on top of the default table: listed models override,
the rest of the defaults stay in place.

DeepSeek's published rates depend on the clock: peak hours (01:00-04:00 and
06:00-10:00 UTC, Monday to Friday) are double the off-peak list price stored in
`DEFAULT_PRICES`. `price_for` applies that doubling for the built-in DeepSeek
entries unless the caller replaced them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class Price:
    input_per_m: float
    output_per_m: float
    cached_input_per_m: float | None = None
    source: str = ""
    # Long-context tier: when one call's prompt exceeds the threshold, the whole call
    # is billed at the long rates (Anthropic Haiku 5.5: prompts over 100K tokens).
    long_context_threshold: int | None = None
    long_input_per_m: float | None = None
    long_output_per_m: float | None = None
    long_cached_input_per_m: float | None = None
    cache_write_multiplier: float = 1.25

    def rates(self, input_tokens: int) -> tuple[float, float, float]:
        if self.long_context_threshold is not None and input_tokens > self.long_context_threshold:
            i = self.long_input_per_m if self.long_input_per_m is not None else self.input_per_m
            o = self.long_output_per_m if self.long_output_per_m is not None else self.output_per_m
            c = self.long_cached_input_per_m if self.long_cached_input_per_m is not None else i
            return i, o, c
        c = self.cached_input_per_m if self.cached_input_per_m is not None else self.input_per_m
        return self.input_per_m, self.output_per_m, c

    def cost(self, input_tokens: int, output_tokens: int, cached_input_tokens: int = 0,
             cache_write_tokens: int = 0) -> float:
        i, o, c = self.rates(input_tokens)
        fresh = max(input_tokens - cached_input_tokens - cache_write_tokens, 0)
        return (fresh * i + cached_input_tokens * c + cache_write_tokens * i * self.cache_write_multiplier
                + output_tokens * o) / 1_000_000


DEFAULT_PRICES: dict[str, Price] = {
    # Prompts under 100K tokens. Anthropic changelog, read 2026-12-17.
    "claude-haiku-5-5": Price(0.10, 0.50, 0.01, "anthropic.com/pricing + docs.claude.com pricing (read 2026-12-17)",
                              long_context_threshold=100_000, long_input_per_m=0.50, long_output_per_m=2.50,
                              long_cached_input_per_m=0.05),
    "claude-haiku-4-5": Price(1.00, 5.00, 0.10, "Anthropic pricing via spendline.ai (2026-12-17)"),
    "gpt-5-mini": Price(0.25, 2.00, 0.025, "LiteLLM price list (2026-12-17)"),
    # DeepSeek official pricing (api-docs.deepseek.com/quick_start/pricing, read 2026-12-17):
    # off-peak is half of peak; peak = 01:00-04:00 and 06:00-10:00 UTC Mon-Fri.
    # deepseek-chat is a legacy alias served and billed as deepseek-flash (V4.1-Flash-1214).
    "deepseek-flash": Price(0.15, 0.60, 0.003, "api-docs.deepseek.com pricing, off-peak (2026-12-17)"),
    "deepseek-chat": Price(0.15, 0.60, 0.003, "api-docs.deepseek.com pricing, off-peak; alias of deepseek-flash"),
    # The offline deterministic provider used by tests: it costs nothing.
    "scripted": Price(0.0, 0.0, 0.0, "offline test provider"),
}

# Used when a model is unknown, so an unpriced model never silently counts as free.
FALLBACK_PRICE = Price(1.00, 5.00, None, "conservative fallback for unknown models")

# Built-in DeepSeek list prices. Peak is double off-peak (same source as DEFAULT_PRICES).
_DEEPSEEK_OFF_PEAK = {
    "deepseek-flash": DEFAULT_PRICES["deepseek-flash"],
    "deepseek-chat": DEFAULT_PRICES["deepseek-chat"],
}
_DEEPSEEK_PEAK = {
    "deepseek-flash": Price(0.30, 1.20, 0.006, "api-docs.deepseek.com pricing, peak (2026-12-17)"),
    "deepseek-chat": Price(0.30, 1.20, 0.006,
                           "api-docs.deepseek.com pricing, peak; alias of deepseek-flash"),
}


def utcnow() -> datetime:
    """Current UTC time. Tests monkeypatch this so peak-hour pricing stays deterministic."""
    return datetime.now(timezone.utc)


def is_deepseek_peak(now: datetime | None = None) -> bool:
    """DeepSeek peak: 01:00-04:00 and 06:00-10:00 UTC, Monday to Friday."""
    now = (now or utcnow()).astimezone(timezone.utc)
    return now.weekday() < 5 and (1 <= now.hour < 4 or 6 <= now.hour < 10)


def register_price(model: str, price: Price) -> None:
    DEFAULT_PRICES[model] = price


def _merged_prices(prices: dict[str, Price] | None) -> dict[str, Price]:
    if not prices:
        return DEFAULT_PRICES
    table = dict(DEFAULT_PRICES)
    table.update(prices)
    return table


def _lookup(model: str, table: dict[str, Price]) -> tuple[str | None, Price]:
    if model in table:
        return model, table[model]
    for name, price in table.items():  # tolerate dated ids like claude-haiku-4-5-20251001
        if model.startswith(name):
            return name, price
    return None, FALLBACK_PRICE


_OFFICIAL_DEEPSEEK_RATES = frozenset({
    (0.15, 0.60, 0.003),  # off-peak
    (0.30, 1.20, 0.006),  # peak
})


def _is_official_deepseek_price(price: Price) -> bool:
    return (price.input_per_m, price.output_per_m, price.cached_input_per_m) in _OFFICIAL_DEEPSEEK_RATES


def _with_deepseek_peak(matched: str | None, price: Price, prices: dict[str, Price] | None,
                        now: datetime | None) -> Price:
    """Apply DeepSeek peak hours to the official list price. Caller overrides stay as given.

    The arena (and register_price) may write the current hour's official rate into
    DEFAULT_PRICES. Treat both official rates as the built-in entry and pick peak or
    off-peak from the clock, so a leftover registration cannot freeze the wrong hour.
    """
    if matched not in _DEEPSEEK_OFF_PEAK:
        return price
    if prices and matched in prices:
        return price
    if not _is_official_deepseek_price(price):
        return price  # register_price installed a custom rate
    if is_deepseek_peak(now):
        return _DEEPSEEK_PEAK[matched]
    return _DEEPSEEK_OFF_PEAK[matched]


def price_for(model: str, prices: dict[str, Price] | None = None, *,
              now: datetime | None = None) -> Price:
    table = _merged_prices(prices)
    matched, price = _lookup(model, table)
    return _with_deepseek_peak(matched, price, prices, now)

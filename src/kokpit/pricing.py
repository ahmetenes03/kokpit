"""Model prices, USD per **million** tokens. Editable by hand; approximate by design.

Kokpit never calls a network, so it cannot know today's real price list. The table below
is a snapshot the owner is expected to maintain:

    APPROXIMATE, AS OF AUGUST 2026 — NOT AUTHORITATIVE.
    Verify against your provider's current pricing page before trusting any cost figure,
    and edit ``PRICES_USD_PER_MTOK`` in place when it drifts. Kokpit reports estimated
    cost separately from cost recorded in the source data, so a stale row here can
    never silently corrupt a recorded number.

A model matches by substring, longest key wins, case-insensitively — session files carry
names like ``claude-opus-5``, ``claude-haiku-4-5`` or vendor-prefixed variants, and a
family key ("opus") should keep working when a new dated suffix appears. No match means
*unknown*, and unknown is reported as unknown: ``None``, never a guessed zero.
"""
from __future__ import annotations

import math
from typing import Any

# The four billable token classes, in report order.
TOKEN_CLASSES = ("input", "output", "cache_read", "cache_write")

# Label reports show next to estimated figures.
PRICES_AS_OF = "2026-08 (approximate)"


def _family(input_usd: float, output_usd: float) -> dict[str, float]:
    """One family's four prices from its two headline ones.

    Cache prices are derived, not looked up: a cache *read* costs 0.1x the input price and
    a (5-minute) cache *write* 1.25x it. Ratios stated once, here, so editing a family
    means editing two numbers.
    """
    return {
        "input": float(input_usd),
        "output": float(output_usd),
        "cache_read": round(0.1 * input_usd, 6),
        "cache_write": round(1.25 * input_usd, 6),
    }


# Edit me. Keys are lowercase substrings of model names; values are USD per 1M tokens.
PRICES_USD_PER_MTOK: dict[str, dict[str, float]] = {
    "opus": _family(5.0, 25.0),
    "sonnet": _family(2.0, 10.0),
    "haiku": _family(1.0, 5.0),
    # Legacy, and cheaper than the current Haiku — also why matching takes the longest key.
    "claude-3-haiku": _family(0.25, 1.25),
}

# Token-count key aliases: raw_claude_events names first, runlog/fact_runs names second.
_TOKEN_KEYS: dict[str, tuple[str, ...]] = {
    "input": ("input_tokens", "tokens_in"),
    "output": ("output_tokens", "tokens_out"),
    "cache_read": ("cache_read_tokens", "cache_read"),
    "cache_write": ("cache_write_tokens", "cache_write"),
}


def price_for_model(model: str) -> dict[str, float] | None:
    """Prices for a model name, or None when nothing in the table matches.

    Longest matching key wins, so ``claude-3-haiku`` beats ``haiku`` for a Haiku-3 name
    while ``claude-haiku-4-5`` still falls back to the family price.
    """
    if not isinstance(model, str):
        return None
    name = model.strip().lower()
    if not name:
        return None
    hits = [key for key in PRICES_USD_PER_MTOK if key in name]
    if not hits:
        return None
    return PRICES_USD_PER_MTOK[max(hits, key=len)]


def estimate_cost(row_tokens: dict[str, Any], model: str) -> float | None:
    """USD for one row (or one aggregate) of token counts, or None if the model is unknown.

    ``row_tokens`` may use either naming convention (``input_tokens``/``tokens_in``, …);
    absent or non-numeric counts are treated as zero, so a partially-filled aggregate
    still prices the part it knows.
    """
    prices = price_for_model(model)
    if prices is None:
        return None
    total = 0.0
    for cls, keys in _TOKEN_KEYS.items():
        total += _tokens(row_tokens, keys) * prices[cls] / 1_000_000
    return total


def _tokens(row_tokens: dict[str, Any], keys: tuple[str, ...]) -> int:
    """First usable count among the alias keys; anything unusable counts as 0.

    Unusable includes NaN and infinity: ``int(nan)`` raises, and a non-finite count would
    turn the whole estimate into ``nan`` — an unknown count must cost nothing, not poison
    the bucket it lands in.
    """
    if not isinstance(row_tokens, dict):
        return 0
    for key in keys:
        value = row_tokens.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        if isinstance(value, float) and not math.isfinite(value):
            continue
        return int(value)
    return 0

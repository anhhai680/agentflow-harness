"""Token counts and price rows: the arithmetic `agents.py` prices a stream with. It reads no file, clock or process."""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any


def price_row(prices: dict[str, dict[str, float]], model: str | None) -> dict[str, float] | None:
    """The price row of `model`: its own, else the first listed row whose name it starts with."""
    if not model:
        return None
    if model in prices:
        return prices[model]
    return next((row for name, row in prices.items() if model.startswith(name)), None)


def number(value: Any) -> float | None:
    """A finite number from the stream (never a bool), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        parsed = float(value)  # an int past the float range raises OverflowError
    except OverflowError:
        return None
    return parsed if math.isfinite(parsed) else None


def count(value: Any) -> int:
    """A token count from the stream: a non-negative whole number, else 0."""
    parsed = number(value)
    return max(0, int(parsed)) if parsed is not None else 0


def camel(usage: Mapping[str, Any]) -> dict[str, int]:
    """One message's snake-case `usage` in the camel-case shape of a result's per-model usage."""
    created = usage.get("cache_creation") if isinstance(usage.get("cache_creation"), dict) else {}
    return {
        "inputTokens": count(usage.get("input_tokens")),
        "outputTokens": count(usage.get("output_tokens")),
        "cacheReadInputTokens": count(usage.get("cache_read_input_tokens")),
        "cacheCreationInputTokens": count(usage.get("cache_creation_input_tokens")),
        "cacheCreationEphemeral5mInputTokens": count(created.get("ephemeral_5m_input_tokens")),
        "cacheCreationEphemeral1hInputTokens": count(created.get("ephemeral_1h_input_tokens")),
    }


def entry_split(entry: Mapping[str, Any]) -> dict[str, int]:
    """One model's tokens by class. Creation the two TTL fields don't cover is a 5-minute write."""
    write_5m = count(entry.get("cacheCreationEphemeral5mInputTokens"))
    write_1h = count(entry.get("cacheCreationEphemeral1hInputTokens"))
    write_5m += max(0, count(entry.get("cacheCreationInputTokens")) - write_5m - write_1h)
    return {
        "input": count(entry.get("inputTokens")),
        "output": count(entry.get("outputTokens")),
        "cache_read": count(entry.get("cacheReadInputTokens")),
        "cache_write_5m": write_5m,
        "cache_write_1h": write_1h,
    }


def usd(row: Mapping[str, float], split: Mapping[str, int]) -> dict[str, float]:
    return {
        "input": split["input"] * row.get("input", 0.0) / 1_000_000,
        "output": split["output"] * row.get("output", 0.0) / 1_000_000,
        "cache_read": split["cache_read"] * row.get("cache_read", 0.0) / 1_000_000,
        "cache_write": (split["cache_write_5m"] * row.get("cache_write_5m", 0.0)
                        + split["cache_write_1h"] * row.get("cache_write_1h", 0.0)) / 1_000_000,
    }


def codex_usage(usage: Mapping[str, Any]) -> dict[str, int]:
    """A Codex `turn.completed` usage in the Claude `usage` columns `camel` reads: Codex counts its cached tokens inside
    `input_tokens`, so the uncached input is the difference; it reports no cache writes."""
    cached = count(usage.get("cached_input_tokens"))
    return {
        "input_tokens": max(0, count(usage.get("input_tokens")) - cached),
        "cache_read_input_tokens": cached,
        "output_tokens": count(usage.get("output_tokens")),
    }

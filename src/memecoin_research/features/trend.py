"""Deterministic trend feature calculations for completed candles."""
from __future__ import annotations

from collections.abc import Sequence


def ema_series(values: Sequence[float], period: int) -> list[float | None]:
    """Return EMA values; entries before ``period`` samples are ``None``."""
    if period <= 0:
        raise ValueError("period must be positive")
    if not values:
        return []
    alpha = 2.0 / (period + 1.0)
    result: list[float | None] = []
    ema: float | None = None
    for index, value in enumerate(values):
        if index < period - 1:
            result.append(None)
            continue
        if ema is None:
            seed = sum(float(v) for v in values[:period]) / period
            ema = seed
            if index == period - 1:
                result.append(ema)
                continue
        ema = alpha * float(value) + (1.0 - alpha) * ema
        result.append(ema)
    return result


def ema_alignment_up(fast: float | None, mid: float | None) -> bool:
    return fast is not None and mid is not None and fast > mid

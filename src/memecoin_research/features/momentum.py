"""Momentum feature calculations for completed candles."""
from __future__ import annotations

from collections.abc import Sequence


def rate_of_change(values: Sequence[float], lookback: int) -> float | None:
    if lookback <= 0 or len(values) <= lookback:
        return None
    prior = float(values[-1 - lookback])
    if prior <= 0:
        return None
    return float(values[-1]) / prior - 1.0

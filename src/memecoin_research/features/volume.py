"""Volume and buy/sell pressure feature calculations."""
from __future__ import annotations

from collections.abc import Sequence


def rolling_median(values: Sequence[float], lookback: int) -> float | None:
    if lookback <= 0 or len(values) < lookback:
        return None
    window = sorted(float(v) for v in values[-lookback:])
    mid = lookback // 2
    if lookback % 2:
        return window[mid]
    return (window[mid - 1] + window[mid]) / 2.0


def volume_surge(
    volumes: Sequence[float], *, lookback: int, multiple: float
) -> bool:
    """True when the latest completed volume exceeds ``multiple`` x median."""
    if len(volumes) < lookback + 1:
        return False
    median = rolling_median(volumes[:-1], lookback)
    return median is not None and median > 0 and float(volumes[-1]) > multiple * median


def buying_pressure(candle: dict) -> float:
    buy = float(candle.get("buy_volume_sol") or 0.0)
    sell = float(candle.get("sell_volume_sol") or 0.0)
    total = buy + sell
    if total <= 0:
        return 0.0
    return (buy - sell) / total

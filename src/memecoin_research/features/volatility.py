"""Volatility feature calculations, including ATR for trailing exits."""
from __future__ import annotations

from collections.abc import Sequence


def true_ranges(candles: Sequence[dict]) -> list[float]:
    ranges: list[float] = []
    previous_close: float | None = None
    for candle in candles:
        high = candle.get("high")
        low = candle.get("low")
        if high is None or low is None:
            ranges.append(0.0)
            previous_close = None
            continue
        high_f, low_f = float(high), float(low)
        if previous_close is None:
            ranges.append(high_f - low_f)
        else:
            ranges.append(
                max(
                    high_f - low_f,
                    abs(high_f - previous_close),
                    abs(low_f - previous_close),
                )
            )
        previous_close = float(candle["close"])
    return ranges


def atr(candles: Sequence[dict], period: int = 14) -> float | None:
    if period <= 0 or len(candles) < period:
        return None
    ranges = true_ranges(candles[-period:])
    return sum(ranges) / period


def atr_series(candles: Sequence[dict], period: int = 14) -> list[float | None]:
    """ATR series using the rolling mean of the last ``period`` true ranges."""
    ranges = true_ranges(candles)
    result: list[float | None] = []
    for index in range(len(ranges)):
        if index < period - 1:
            result.append(None)
            continue
        window = ranges[index - period + 1 : index + 1]
        if any(candles[j].get("status") == "missing" for j in range(index - period + 1, index + 1)):
            result.append(None)
        else:
            result.append(sum(window) / period)
    return result

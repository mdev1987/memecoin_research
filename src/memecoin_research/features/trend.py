"""Deterministic trend feature calculations for completed candles."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any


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


def ema_series_status_aware(
    candles: Sequence[dict[str, Any]],
    period: int,
    *,
    interval_seconds: int | None = None,
) -> list[float | None]:
    """Return EMA values using approved candle status semantics.

    - ``valid`` candles update the EMA and count as warm-up observations.
    - ``no_trade`` candles hold the previous EMA and do not advance warm-up.
    - ``missing`` candles (or gaps when ``interval_seconds`` is supplied) reset
      the EMA calculation window and observation counter.
    - After a reset, ``period`` new valid observations are required before the
      next EMA value becomes available.
    """
    if period <= 0:
        raise ValueError("period must be positive")
    if not candles:
        return []
    alpha = 2.0 / (period + 1.0)
    result: list[float | None] = []
    ema: float | None = None
    valid_count = 0
    seed_sum = 0.0
    previous_start: int | None = None
    for candle in candles:
        start_raw = candle.get("bucket_start_epoch")
        start = int(start_raw) if isinstance(start_raw, (int, float)) else None
        if (
            interval_seconds is not None
            and previous_start is not None
            and start is not None
            and start != previous_start + interval_seconds
        ):
            ema = None
            valid_count = 0
            seed_sum = 0.0
        if start is not None:
            previous_start = start

        status = candle.get("status")
        close = candle.get("close")
        if status == "valid" and close is not None:
            value = float(close)
            valid_count += 1
            if valid_count < period:
                seed_sum += value
                result.append(None)
            elif valid_count == period:
                seed_sum += value
                ema = seed_sum / period
                result.append(ema)
            else:
                assert ema is not None
                ema = alpha * value + (1.0 - alpha) * ema
                result.append(ema)
        elif status == "no_trade":
            # EMA state and observation counter are preserved.
            result.append(ema)
        else:
            # Missing, malformed, or unexpected states fail closed/reset.
            ema = None
            valid_count = 0
            seed_sum = 0.0
            result.append(None)
    return result


def ema_alignment_up(fast: float | None, mid: float | None) -> bool:
    return fast is not None and mid is not None and fast > mid

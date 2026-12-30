"""Strategy 2: Breakout + Retest (exploratory deterministic baseline)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from memecoin_research.features.volume import rolling_median

from .base import Signal, candle_end, is_bullish, is_missing


def generate_signals(
    pool: str,
    mint: str,
    candles_1m: list[dict[str, Any]],
    candles_5m: list[dict[str, Any]],
    params: dict[str, Any],
    eligibility_check: Callable[[str, int], bool] | None = None,
) -> list[Signal]:
    lookback = int(params["resistance_lookback_5m"])
    max_wait = int(params["max_retest_wait_minutes"]) * 60
    retest_tol = float(params["retest_tolerance_fraction"])
    min_buffer = float(params["min_breakout_buffer_fraction"])
    min_vol_mult = float(params["min_volume_confirmation_multiple"])
    vol_lookback = int(params.get("volume_lookback_5m", 20))
    stop_buffer = float(params["stop_buffer_fraction"])
    invalidation_tol = float(params["invalidation_tolerance_fraction"])
    cooldown = int(params.get("signal_cooldown_seconds", 300))

    volumes = [float(row.get("volume_sol") or 0.0) for row in candles_5m]
    highs = [float(row["high"]) if row.get("high") is not None else None for row in candles_5m]
    setups: dict[int, dict[str, Any]] = {}
    for idx in range(len(candles_5m)):
        if idx < max(lookback, vol_lookback):
            continue
        window = candles_5m[idx - lookback : idx]
        if any(is_missing(row) or row.get("high") is None for row in window):
            continue
        resistance = max(float(row["high"]) for row in window)
        if highs[idx] is None or is_missing(candles_5m[idx]):
            continue
        prior_volumes = volumes[idx - vol_lookback : idx]
        median = rolling_median(prior_volumes, vol_lookback)
        volume_ok = median is not None and median > 0 and volumes[idx] >= min_vol_mult * median
        close_p = float(candles_5m[idx]["close"])
        if volume_ok and close_p > resistance * (1.0 + min_buffer):
            setups[candle_end(candles_5m[idx])] = {
                "resistance": resistance,
                "breakout_ts": candle_end(candles_5m[idx]),
            }

    signals: list[Signal] = []
    last_signal_ts = -10**12
    setup: dict[str, Any] | None = None
    prev_bar: dict[str, Any] | None = None
    for bar in candles_1m:
        if is_missing(bar):
            prev_bar = None
            continue
        end_ts = candle_end(bar)
        # New completed 5m breakout becomes active only after its 5m close.
        if end_ts in setups:
            setup = dict(setups[end_ts])
            prev_bar = bar
            continue
        if setup is not None:
            if end_ts <= setup["breakout_ts"]:
                prev_bar = bar
                continue
            if end_ts - setup["breakout_ts"] > max_wait:
                setup = None
            else:
                resistance = float(setup["resistance"])
                low = bar.get("low")
                close_p = bar.get("close")
                if low is not None and close_p is not None:
                    low_f, close_f = float(low), float(close_p)
                    invalid = close_f < resistance * (1.0 - invalidation_tol)
                    if invalid:
                        setup = None
                    else:
                        touched = low_f <= resistance * (1.0 + retest_tol)
                        rebound = (
                            is_bullish(bar)
                            and close_f >= resistance * (1.0 - invalidation_tol)
                            and (prev_bar is None or close_f > float(prev_bar.get("close") or 0.0))
                        )
                        if touched and rebound and end_ts - last_signal_ts >= cooldown:
                            prev_low = (
                                float(prev_bar["low"])
                                if prev_bar is not None and prev_bar.get("low") is not None
                                else low_f
                            )
                            retest_low = min(low_f, prev_low)
                            stop = min(retest_low, resistance) * (1.0 - stop_buffer)
                            eligible = (
                                eligibility_check is None
                                or eligibility_check(pool, end_ts)
                            )
                            if 0 < stop < close_f and eligible:
                                signals.append(
                                    Signal(
                                        strategy="breakout_retest",
                                        pool=pool,
                                        mint=mint,
                                        signal_ts=end_ts,
                                        reference_price=close_f,
                                        stop_price=stop,
                                        invalidation_price=resistance * (1.0 - invalidation_tol),
                                        reason="breakout_retest_bullish_1m_confirmation",
                                    )
                                )
                                last_signal_ts = end_ts
                                setup = None
        prev_bar = bar
    return signals

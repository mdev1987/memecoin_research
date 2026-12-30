"""Strategy 3: Volume + Momentum (exploratory deterministic baseline)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from memecoin_research.features.momentum import rate_of_change
from memecoin_research.features.trend import ema_series_status_aware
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
    lookback = int(params["volume_median_lookback"])
    multiple = float(params["volume_multiple_threshold"])
    confirm_n = int(params["volume_confirmation_consecutive_candles"])
    pressure_n = int(params["buying_pressure_persistence_candles"])
    roc_lookback = int(params["roc_lookback_5m"])
    min_roc = float(params["min_roc_fraction"])
    max_ext = float(params["excessive_extension_fraction"])
    stop_buffer = float(params["stop_buffer_fraction"])
    cooldown = int(params.get("signal_cooldown_seconds", 300))
    ema_fast_p = int(params.get("ema_fast", 9))
    ema_mid_p = int(params.get("ema_mid", 21))

    # Status-aware EMAs: valid updates, no_trade holds, missing resets.
    ema_fast_all = ema_series_status_aware(candles_5m, ema_fast_p, interval_seconds=300)
    ema_mid_all = ema_series_status_aware(candles_5m, ema_mid_p, interval_seconds=300)

    closes = [float(row["close"]) if row.get("close") is not None else None for row in candles_5m]
    volumes = [float(row.get("volume_sol") or 0.0) for row in candles_5m]
    setups: dict[int, dict[str, Any]] = {}
    for idx in range(len(candles_5m)):
        if idx < max(lookback, ema_mid_p - 1) or idx + 1 <= roc_lookback:
            continue
        if is_missing(candles_5m[idx]) or ema_fast_all[idx] is None or ema_mid_all[idx] is None:
            continue
        if closes[idx] is None:
            continue
        ef, em = float(ema_fast_all[idx]), float(ema_mid_all[idx])
        close_p = float(closes[idx])
        surge = True
        for back in range(confirm_n):
            j = idx - back
            if j < lookback or is_missing(candles_5m[j]):
                surge = False
                break
            median = rolling_median(volumes[j - lookback : j], lookback)
            if median is None or median <= 0 or volumes[j] <= multiple * median:
                surge = False
                break
        if not surge:
            continue
        pressure = True
        for back in range(pressure_n):
            j = idx - back
            if j < 0 or is_missing(candles_5m[j]):
                pressure = False
                break
            row = candles_5m[j]
            buy = float(row.get("buy_volume_sol") or 0.0)
            sell = float(row.get("sell_volume_sol") or 0.0)
            if buy <= sell or buy <= 0:
                pressure = False
                break
        if not pressure:
            continue
        roc_window = closes[idx - roc_lookback : idx + 1]
        if any(value is None for value in roc_window):
            continue
        if any(
            is_missing(candles_5m[j])
            for j in range(idx - roc_lookback, idx + 1)
        ):
            continue
        roc = rate_of_change([float(value) for value in roc_window], roc_lookback)
        momentum_ok = (
            roc is not None
            and roc >= min_roc
            and close_p > ef
            and ef > em
            and close_p <= ef * (1.0 + max_ext)
        )
        if momentum_ok and candles_5m[idx].get("low") is not None:
            setups[candle_end(candles_5m[idx])] = {
                "setup_bar_end": candle_end(candles_5m[idx]),
                "signal_bar_low": float(candles_5m[idx]["low"]),
            }

    signals: list[Signal] = []
    last_signal_ts = -10**12
    active_setup: dict[str, Any] | None = None
    for bar in candles_1m:
        if is_missing(bar):
            continue
        end_ts = candle_end(bar)
        if end_ts in setups:
            active_setup = setups[end_ts]
        if active_setup is None:
            continue
        if end_ts <= active_setup["setup_bar_end"]:
            continue
        if end_ts - active_setup["setup_bar_end"] > 300:
            active_setup = None
            continue
        buy = float(bar.get("buy_volume_sol") or 0.0)
        sell = float(bar.get("sell_volume_sol") or 0.0)
        if is_bullish(bar) and buy > sell and buy > 0:
            close_p = float(bar["close"])
            if end_ts - last_signal_ts >= cooldown:
                structural_low = min(float(bar["low"]), float(active_setup["signal_bar_low"]))
                stop = structural_low * (1.0 - stop_buffer)
                eligible = (
                    eligibility_check is None
                    or eligibility_check(pool, end_ts)
                )
                if 0 < stop < close_p and eligible:
                    signals.append(
                        Signal(
                            strategy="volume_momentum",
                            pool=pool,
                            mint=mint,
                            signal_ts=end_ts,
                            reference_price=close_p,
                            stop_price=stop,
                            invalidation_price=structural_low,
                            reason="volume_surge_buying_pressure_momentum_1m_confirmation",
                        )
                    )
                    last_signal_ts = end_ts
                    active_setup = None
    return signals

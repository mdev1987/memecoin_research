"""Strategy 1: Trend Following + Pullback (exploratory deterministic baseline)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from memecoin_research.features.trend import ema_series_status_aware

from .base import Signal, candle_end, is_bullish, is_missing


def generate_signals(
    pool: str,
    mint: str,
    candles_1m: list[dict[str, Any]],
    candles_5m: list[dict[str, Any]],
    params: dict[str, Any],
    eligibility_check: Callable[[str, int], bool] | None = None,
) -> list[Signal]:
    fast = int(params["ema_fast"])
    mid = int(params["ema_mid"])
    tol = float(params["pullback_tolerance_fraction"])
    stop_buffer = float(params["stop_buffer_fraction"])
    max_ext = float(params["excessive_extension_fraction"])
    cooldown = int(params.get("signal_cooldown_seconds", 300))

    # Status-aware EMA: valid updates, no_trade holds, missing resets.
    ema_fast = ema_series_status_aware(candles_5m, fast, interval_seconds=300)
    ema_mid = ema_series_status_aware(candles_5m, mid, interval_seconds=300)

    # Latest completed 5m context at each 1m bar end.
    context: list[tuple[int, dict[str, Any], float, float] | None] = []
    five_idx = -1
    for bar in candles_1m:
        end_ts = candle_end(bar)
        while five_idx + 1 < len(candles_5m) and candle_end(candles_5m[five_idx + 1]) <= end_ts:
            five_idx += 1
        if five_idx < 0:
            context.append(None)
            continue
        row5 = candles_5m[five_idx]
        ef, em = ema_fast[five_idx], ema_mid[five_idx]
        if ef is None or em is None or is_missing(row5):
            context.append(None)
            continue
        context.append((five_idx, row5, ef, em))

    signals: list[Signal] = []
    last_signal_ts = -10**12
    prev_bar: dict[str, Any] | None = None
    for bar_index, (bar, ctx) in enumerate(zip(candles_1m, context, strict=True)):
        if is_missing(bar):
            prev_bar = None
            continue
        end_ts = candle_end(bar)
        if ctx is not None and is_bullish(bar):
            _, row5, ef, em = ctx
            close5 = row5.get("close")
            low5 = row5.get("low")
            if close5 is not None and low5 is not None:
                close5_f, low5_f = float(close5), float(low5)
                trend_up = ef > em and close5_f > em
                pulled_back = low5_f <= em * (1.0 + tol) and close5_f >= em * (1.0 - tol)
                not_extended = close5_f <= em * (1.0 + max_ext)
                prev_high = prev_bar.get("high") if prev_bar is not None else None
                confirmation = (
                    prev_high is not None
                    and float(bar["close"]) > float(prev_high)
                    and float(bar["close"]) >= float(bar.get("open") or 0.0)
                )
                if trend_up and pulled_back and not_extended and confirmation:
                    if end_ts - last_signal_ts >= cooldown:
                        recent = candles_1m[max(0, bar_index - 2) : bar_index + 1]
                        lows = [float(r["low"]) for r in recent if r.get("low") is not None]
                        pullback_low = min(lows) if lows else float(bar["low"])
                        stop = pullback_low * (1.0 - stop_buffer)
                        reference = float(bar["close"])
                        eligible = (
                            eligibility_check is None
                            or eligibility_check(pool, end_ts)
                        )
                        if 0 < stop < reference and eligible:
                            signals.append(
                                Signal(
                                    strategy="trend_pullback",
                                    pool=pool,
                                    mint=mint,
                                    signal_ts=end_ts,
                                    reference_price=reference,
                                    stop_price=stop,
                                    invalidation_price=pullback_low,
                                    reason="ema_trend_pullback_bullish_1m_confirmation",
                                )
                            )
                            last_signal_ts = end_ts
        prev_bar = bar
    return signals

import pytest

from memecoin_research.backtest.benchmark import (
    build_random_entry_signal,
    sample_random_entry_times,
)
from memecoin_research.strategies.breakout_retest import generate_signals as breakout_signals
from memecoin_research.strategies.trend_pullback import generate_signals as trend_signals
from memecoin_research.strategies.volume_momentum import generate_signals as volume_signals
from memecoin_research.validation.bootstrap import cluster_bootstrap_mean
from memecoin_research.validation.split import assign_partitions


def _bar(start, *, open_=1.0, high=1.0, low=0.99, close=1.0, volume=0.0, buy=0.0, sell=0.0, sec=60):
    return {
        "bucket_start_epoch": start,
        "interval_seconds": sec,
        "status": "valid",
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume_sol": volume,
        "buy_volume_sol": buy,
        "sell_volume_sol": sell,
    }


def _five_min_bars(count):
    return [_bar(i * 300, sec=300) for i in range(count)]


def test_trend_pullback_generates_deterministic_signal():
    bars_5m = []
    for i in range(28):
        price = 1.0 if i < 21 else 1.0 + 0.02 * (i - 20)
        if i == 27:
            bars_5m.append(
                _bar(i * 300, open_=price, high=price + 0.01, low=1.005, close=price, sec=300)
            )
        else:
            bars_5m.append(
                _bar(
                    i * 300,
                    open_=price,
                    high=price + 0.01,
                    low=price - 0.005,
                    close=price,
                    sec=300,
                )
            )
    last_end = 27 * 300 + 300
    bars_1m = [
        _bar(last_end - 60, open_=1.1, high=1.2, low=1.05, close=1.15),
        _bar(last_end, open_=1.16, high=1.25, low=1.14, close=1.24),
    ]
    params = {
        "ema_fast": 9,
        "ema_mid": 21,
        "pullback_tolerance_fraction": 0.25,
        "stop_buffer_fraction": 0.02,
        "excessive_extension_fraction": 0.25,
        "signal_cooldown_seconds": 300,
    }
    first = trend_signals("pool", "mint", bars_1m, bars_5m, params)
    second = trend_signals("pool", "mint", bars_1m, bars_5m, params)
    assert first == second and len(first) >= 1
    assert first[0].signal_ts == last_end + 60
    assert 0 < first[0].stop_price < first[0].reference_price
    assert (
        trend_signals(
            "pool",
            "mint",
            bars_1m,
            bars_5m,
            params,
            eligibility_check=lambda pool, ts: False,
        )
        == []
    )


def test_breakout_retest_generates_signal():
    bars_5m = []
    for i in range(20):
        bars_5m.append(_bar(i * 300, high=1.0, low=0.9, close=0.95, volume=100.0, sec=300))
    bars_5m.append(
        _bar(20 * 300, open_=0.95, high=1.2, low=0.94, close=1.15, volume=500.0, sec=300)
    )
    breakout_end = 20 * 300 + 300
    bars_1m = [
        _bar(breakout_end - 60, open_=0.95, high=0.97, low=0.94, close=0.96),
        _bar(breakout_end, open_=1.01, high=1.06, low=0.995, close=1.05),
    ]
    params = {
        "resistance_lookback_5m": 12,
        "max_retest_wait_minutes": 15,
        "retest_tolerance_fraction": 0.015,
        "min_breakout_buffer_fraction": 0.01,
        "min_volume_confirmation_multiple": 1.5,
        "volume_lookback_5m": 20,
        "stop_buffer_fraction": 0.02,
        "invalidation_tolerance_fraction": 0.02,
        "signal_cooldown_seconds": 300,
    }
    signals = breakout_signals("pool", "mint", bars_1m, bars_5m, params)
    assert len(signals) == 1
    assert signals[0].signal_ts == breakout_end + 60
    assert 0 < signals[0].stop_price < signals[0].reference_price
    assert (
        breakout_signals(
            "pool",
            "mint",
            bars_1m,
            bars_5m,
            params,
            eligibility_check=lambda pool, ts: False,
        )
        == []
    )


def test_volume_momentum_generates_signal():
    bars_5m = []
    for i in range(20):
        bars_5m.append(_bar(i * 300, high=1.0, low=0.99, close=1.0, volume=10.0, sec=300))
    bars_5m.append(
        _bar(
            20 * 300,
            open_=1.0,
            high=1.03,
            low=1.0,
            close=1.02,
            volume=100.0,
            buy=80.0,
            sell=20.0,
            sec=300,
        )
    )
    bars_5m.append(
        _bar(
            21 * 300,
            open_=1.02,
            high=1.05,
            low=1.01,
            close=1.04,
            volume=120.0,
            buy=100.0,
            sell=20.0,
            sec=300,
        )
    )
    setup_end = 21 * 300 + 300
    bars_1m = [
        _bar(setup_end - 60, open_=1.03, high=1.04, low=1.02, close=1.03),
        _bar(setup_end, open_=1.03, high=1.06, low=1.02, close=1.05, buy=5.0, sell=1.0),
    ]
    params = {
        "volume_median_lookback": 20,
        "volume_multiple_threshold": 2.0,
        "volume_confirmation_consecutive_candles": 2,
        "buying_pressure_persistence_candles": 2,
        "roc_lookback_5m": 3,
        "min_roc_fraction": 0.01,
        "excessive_extension_fraction": 0.05,
        "stop_buffer_fraction": 0.02,
        "signal_cooldown_seconds": 300,
        "ema_fast": 9,
        "ema_mid": 21,
    }
    signals = volume_signals("pool", "mint", bars_1m, bars_5m, params)
    assert len(signals) == 1
    assert signals[0].signal_ts == setup_end + 60
    assert 0 < signals[0].stop_price < signals[0].reference_price
    assert (
        volume_signals(
            "pool",
            "mint",
            bars_1m,
            bars_5m,
            params,
            eligibility_check=lambda pool, ts: False,
        )
        == []
    )


def test_random_entry_split_and_bootstrap_helpers():
    rows = []
    start = 0
    for i in range(30):
        ts = start + i * 60
        rows.append(
            {
                "bucket_start_epoch": ts,
                "status": "valid",
                "open": 1.0,
                "high": 1.1,
                "low": 0.95 + i * 0.001,
                "close": 1.02,
                "volume_sol": 1.0,
                "buy_volume_sol": 0.6,
                "sell_volume_sol": 0.4,
            }
        )
    signal = build_random_entry_signal(
        pool="pool",
        mint="mint",
        signal_ts=30 * 60,
        rows_1m=rows,
        stop_distance_fraction=0.02,
    )
    assert signal is not None and signal.strategy == "random_entry"
    assert signal.stop_price == pytest.approx(signal.reference_price * 0.98)
    eligible = [(60, "a"), (120, "b"), (180, "c")]
    picks = sample_random_entry_times(eligible, count=2, seed=7)
    assert picks == sample_random_entry_times(eligible, count=2, seed=7)
    assert all((ts, pool) in eligible for ts, pool in picks)
    parts = assign_partitions(
        [
            {"mint": "m1", "timestamp": 0},
            {"mint": "m2", "timestamp": 600},
            {"mint": "m3", "timestamp": 900},
        ],
        dataset_start_ts=0,
        dataset_end_ts=1000,
    )
    assert parts == {"m1": "train", "m2": "validation", "m3": "test"}
    trades = [
        {"mint": "m1", "pnl_sol": 1.0},
        {"mint": "m1", "pnl_sol": -0.5},
        {"mint": "m2", "pnl_sol": 0.2},
    ]
    result = cluster_bootstrap_mean(trades, iterations=100, seed=1)
    assert result["clusters"] == 2 and result["trades"] == 3

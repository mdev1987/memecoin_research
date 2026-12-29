from memecoin_research.backtest.engine import EngineConfig, run_backtest
from memecoin_research.backtest.metrics import compute_metrics
from memecoin_research.execution.costs import CostModel
from memecoin_research.features.volatility import atr_series
from memecoin_research.strategies.base import Signal


class FakeStore:
    def __init__(self, rows_1m, rows_5m, swaps):
        self._1m = rows_1m
        self._5m = rows_5m
        self._swaps = swaps
        self._atr = {pool: atr_series(rows, 14) for pool, rows in rows_5m.items()}

    def rows_1m(self, pool):
        return self._1m.get(pool, [])

    def rows_5m(self, pool):
        return self._5m.get(pool, [])

    def atr_5m_series(self, pool):
        return self._atr.get(pool, [])

    def first_swap_at_or_after(self, pool, earliest, latest):
        for swap in self._swaps.get(pool, []):
            if earliest <= swap["ts"] <= latest:
                return swap
        return None

    def swaps_between(self, pool, start, end):
        return [s for s in self._swaps.get(pool, []) if start <= s["ts"] <= end]


def _cfg(**overrides):
    base = dict(
        initial_capital_sol=10.0,
        max_open_positions=2,
        max_order_size_sol=0.2,
        max_risk_per_trade_fraction=0.0025,
        max_portfolio_drawdown_fraction=0.10,
        max_portfolio_drawdown_sol=1.0,
        min_pool_wsol_sol=10.0,
        entry_delay_seconds=2,
        exit_delay_seconds=2,
        max_entry_wait_seconds=10,
        max_exit_wait_seconds=30,
        max_entry_chase_fraction=0.02,
        max_pool_share_fraction=0.01,
        partial_take_profit_r=2.0,
        partial_take_profit_fraction=0.5,
        trailing_stop_multiplier=2.0,
        trailing_stop_period=14,
        time_exit_seconds=60,
        emergency_liquidity_min_sol=10.0,
        costs=CostModel(0.0125, 0.0125, 0.0025, 0.0001, 0.0),
    )
    base.update(overrides)
    return EngineConfig(**base)


def _swap(ts, side="buy", quote=50.0, token=50.0, delta=0.1):
    return {
        "ts": ts,
        "side": side,
        "quote_reserve": quote,
        "token_reserve": token,
        "quote_delta": delta,
    }


def _bar(start, *, open_=1.0, high=1.01, low=0.99, close=1.0, status="valid"):
    return {
        "bucket_start_epoch": start,
        "status": status,
        "open": open_ if status != "missing" else None,
        "high": high if status != "missing" else None,
        "low": low if status != "missing" else None,
        "close": close if status != "missing" else None,
    }


def test_engine_time_exit_reserve_based_and_metrics():
    pool = "pool"
    rows_1m = [_bar(6000), _bar(6060), _bar(6120)]
    rows_5m = [_bar(6000), _bar(6300)]
    swaps = [
        _swap(6062, "buy"),
        _swap(6124, "sell", quote=50.2, token=49.9, delta=0.05),
    ]
    store = FakeStore({pool: rows_1m}, {pool: rows_5m}, {pool: swaps})
    signal = Signal("trend_pullback", pool, "mint", 6060, 1.0, 0.9, 0.9, "test")
    result = run_backtest([signal], store, _cfg())
    assert len(result["trades"]) == 1
    trade = result["trades"][0]
    assert trade["status"] == "closed"
    assert trade["exit_reason"] == "time_exit"
    assert trade["entry_ts"] == 6062
    assert trade["exit_ts"] == 6124
    assert trade["pnl_sol"] < 0
    metrics = compute_metrics(
        result["trades"],
        result["rejections"],
        initial_capital_sol=10.0,
        signals_total=1,
        delay_seconds=2,
    )
    assert metrics["accepted_trades"] == 1
    assert metrics["completed_trades"] == 1
    assert metrics["net_expectancy_sol"] == trade["pnl_sol"]


def test_engine_stop_loss_and_no_entry_swap_rejection():
    pool = "pool"
    rows_1m = [_bar(6000), _bar(6060), _bar(6120, low=0.5)]
    rows_5m = [_bar(6000), _bar(6300)]
    swaps = [
        _swap(6062, "buy"),
        _swap(6184, "sell", quote=50.0, token=50.0, delta=0.05),
    ]
    store = FakeStore({pool: rows_1m}, {pool: rows_5m}, {pool: swaps})
    signal = Signal("trend_pullback", pool, "mint", 6060, 1.0, 0.9, 0.9, "test")
    result = run_backtest([signal], store, _cfg(time_exit_seconds=600))
    trade = result["trades"][0]
    assert trade["exit_reason"] == "stop_loss"
    assert trade["exit_ts"] == 6184
    no_swap_store = FakeStore({pool: rows_1m}, {pool: rows_5m}, {pool: []})
    rejected = run_backtest([signal], no_swap_store, _cfg())
    assert rejected["trades"] == []
    assert rejected["rejections"][0]["reason"] == "entry_no_swap_within_wait"


def test_engine_partial_take_profit_and_partial_entry_fill():
    pool = "pool"
    rows_1m = [_bar(6000), _bar(6060), _bar(6120, high=3.0, low=0.99), _bar(6180), _bar(6240)]
    rows_5m = [_bar(6000), _bar(6300)]
    swaps = [
        _swap(6062, "buy", quote=10.0, token=10.0, delta=0.05),
        _swap(6184, "sell", quote=10.1, token=9.95, delta=0.02),
        _swap(6244, "sell", quote=10.0, token=9.9, delta=0.02),
    ]
    store = FakeStore({pool: rows_1m}, {pool: rows_5m}, {pool: swaps})
    signal = Signal("trend_pullback", pool, "mint", 6060, 1.0, 0.5, 0.5, "test")
    result = run_backtest(
        [signal], store, _cfg(time_exit_seconds=180, max_pool_share_fraction=0.001)
    )
    trade = result["trades"][0]
    assert trade["entry_partial_fill"] is True
    assert trade["partial_taken"] is True
    assert trade["tx_count"] == 3
    assert trade["status"] == "closed"

import sqlite3
from pathlib import Path

import pytest
import yaml

from memecoin_research.backtest.benchmark import (
    build_random_entry_signal,
    collect_strategy_stop_distances,
)
from memecoin_research.backtest.engine import EngineConfig, run_backtest
from memecoin_research.backtest.metrics import compute_metrics
from memecoin_research.eligibility import (
    SharedEligibilityEvaluator,
    first_warmup_ready_ts,
    warmup_states,
)
from memecoin_research.execution.costs import CostModel
from memecoin_research.features.trend import ema_series_status_aware
from memecoin_research.risk.portfolio import PortfolioState
from memecoin_research.risk.position_sizing import position_size
from memecoin_research.strategies.base import Signal


def _status_bar(start, status="valid", close=1.0, *, sec=300, high=None, low=None):
    return {
        "bucket_start_epoch": start,
        "interval_seconds": sec,
        "status": status,
        "open": close if status != "missing" else None,
        "high": (high if high is not None else close) if status != "missing" else None,
        "low": (low if low is not None else close) if status != "missing" else None,
        "close": close if status != "missing" else None,
        "volume_sol": 0.0 if status == "no_trade" else 1.0,
        "buy_volume_sol": 0.0,
        "sell_volume_sol": 0.0,
    }


def test_status_aware_ema_holds_no_trade_and_resets_on_missing():
    candles = [_status_bar(i * 300, close=float(i + 1)) for i in range(21)]
    values = ema_series_status_aware(candles, 21, interval_seconds=300)
    assert values[:20] == [None] * 20
    assert values[20] == pytest.approx(11.0)
    candles.append(_status_bar(21 * 300, status="no_trade", close=21.0))
    values = ema_series_status_aware(candles, 21, interval_seconds=300)
    assert values[21] == pytest.approx(values[20])
    # Missing resets the EMA and requires a fresh 21-observation warm-up.
    candles.append(_status_bar(22 * 300, status="missing", close=1.0))
    candles.extend(_status_bar((22 + i) * 300, close=2.0) for i in range(1, 21))
    values = ema_series_status_aware(candles, 21, interval_seconds=300)
    assert values[22] is None
    assert all(value is None for value in values[22:43])
    candles.append(_status_bar(43 * 300, close=3.0))
    values = ema_series_status_aware(candles, 21, interval_seconds=300)
    assert values[43] is not None


def test_warmup_counts_only_valid_candles_and_resets_after_missing():
    rows = [_status_bar(i * 300, close=1.0) for i in range(20)]
    rows.append(_status_bar(20 * 300, status="no_trade", close=1.0))
    states = warmup_states(rows, 0, required_valid=21, interval_seconds=300)
    assert states and not any(ready for _, ready in states)
    assert first_warmup_ready_ts(rows, 0, required_valid=21, interval_seconds=300) is None
    rows.append(_status_bar(21 * 300, close=1.0))
    assert first_warmup_ready_ts(
        rows, 0, required_valid=21, interval_seconds=300
    ) == 21 * 300 + 300
    rows.append(_status_bar(22 * 300, status="missing", close=1.0))
    assert warmup_states(rows, 0, required_valid=21)[-1] == (
        22 * 300 + 300,
        False,
    )
    rows.extend(_status_bar((23 + i) * 300, close=1.0) for i in range(20))
    assert warmup_states(rows, 0, required_valid=21)[-1][1] is False
    rows.append(_status_bar(43 * 300, close=1.0))
    assert warmup_states(rows, 0, required_valid=21)[-1][1] is True


class _EligibilityStore:
    def __init__(self, rows_1m, rows_5m):
        self._1m = rows_1m
        self._5m = rows_5m

    def rows_1m(self, pool):
        return self._1m.get(pool, [])

    def rows_5m(self, pool):
        return self._5m.get(pool, [])


def test_shared_eligibility_is_used_for_signals_and_random_entry():
    pool = "pool"
    rows_1m = []
    for i in range(151):
        status = "missing" if i == 106 else "valid"
        close = 2.5 if i == 104 else 1.0
        rows_1m.append(_status_bar(i * 60, status=status, close=close, sec=60))
    rows_5m = [_status_bar(i * 300, close=1.0) for i in range(21)]
    store = _EligibilityStore({pool: rows_1m}, {pool: rows_5m})
    connection = sqlite3.connect(":memory:")
    connection.execute(
        """
        CREATE TABLE swaps(
            pool TEXT, ts INTEGER, side TEXT, notional REAL,
            quote_reserve REAL, quote_delta REAL,
            block INTEGER, tx_index INTEGER, ix_index INTEGER,
            inner_index INTEGER, breakdown_index INTEGER
        )
        """
    )
    connection.executemany(
        "INSERT INTO swaps VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [
            (pool, 5000, "buy", 2.0, 50.0, 1.0, 1, 0, 0, 0, 0),
            (pool, 8000, "buy", 2.0, 50.0, 1.0, 2, 0, 0, 0, 0),
        ],
    )
    cfg = {
        "universe": {
            "min_pool_wsol_sol": 10.0,
            "min_window_volume_sol": 1.0,
            "volume_window_minutes": 30,
            "coverage_window_minutes": 30,
            "warmup_5m_candles": 21,
            "max_signal_wait_before_end_seconds": 0,
        }
    }
    migrations = [
        {
            "pool": pool,
            "mint": "mint",
            "migration_ts": 0,
            "opening_quote_reserve_sol": 50.0,
        }
    ]
    evaluator = SharedEligibilityEvaluator(
        store=store,
        connection=connection,
        migrations=migrations,
        cfg=cfg,
        start_ts=0,
        end_ts=9000,
    )
    assert evaluator.is_eligible(pool, 6240) is False
    assert evaluator.is_eligible(pool, 6300) is True
    assert evaluator.reference_price_for(pool, 6300) == pytest.approx(2.5)
    # Missing 1m bar at start=6360 resets the 30-minute coverage window.
    assert evaluator.is_eligible(pool, 6420) is False
    assert evaluator.is_eligible(pool, 8160) is False
    assert evaluator.is_eligible(pool, 8220) is True
    stats = evaluator.stats()
    assert stats["tokens_total"] == 1
    assert stats["tokens_with_eligible_minutes"] == 1
    signal = build_random_entry_signal(
        pool=pool,
        mint="mint",
        signal_ts=6300,
        stop_distance_fraction=0.05,
        eligibility_check=evaluator.is_eligible,
        reference_price=evaluator.reference_price_for(pool, 6300),
    )
    assert signal is not None
    assert signal.stop_price == pytest.approx(2.5 * 0.95)
    assert (
        build_random_entry_signal(
            pool=pool,
            mint="mint",
            signal_ts=6240,
            stop_distance_fraction=0.05,
            eligibility_check=evaluator.is_eligible,
            reference_price=1.0,
        )
        is None
    )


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
        time_exit_seconds=3600,
        emergency_liquidity_min_sol=10.0,
        costs=CostModel(0.0125, 0.0125, 0.0025, 0.0001, 0.0),
    )
    base.update(overrides)
    return EngineConfig(**base)


def _bar(start, *, high=1.0, low=0.99, close=1.0, status="valid"):
    return {
        "bucket_start_epoch": start,
        "status": status,
        "open": close if status != "missing" else None,
        "high": high if status != "missing" else None,
        "low": low if status != "missing" else None,
        "close": close if status != "missing" else None,
    }


def _swap(ts, side="buy", quote=50.0, token=50.0, delta=0.1):
    return {
        "ts": ts,
        "side": side,
        "quote_reserve": quote,
        "token_reserve": token,
        "quote_delta": delta,
    }


class _EngineStore:
    def __init__(self, rows_1m, rows_5m, swaps, atr=None):
        self._1m = rows_1m
        self._5m = rows_5m
        self._swaps = swaps
        self._atr = atr or {}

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


def test_trailing_stop_not_applied_retroactively_and_exit_delay_enforced():
    pool = "pool"
    rows_1m = [
        _bar(6000 + 60 * i, low=0.99, close=1.0)
        for i in range(12)
    ]
    # Final 1m bar inside the 6300-6600 5m candle dips to 0.7, which is below
    # the new trailing stop (0.8) but above the old stop (0.5).
    rows_1m[9] = _bar(6540, low=0.7, close=1.0)
    rows_1m[10] = _bar(6600, low=0.75, close=1.0)
    rows_5m = [
        _bar(6000, high=1.0, low=0.9, close=1.0),
        _bar(6300, high=1.8, low=0.9, close=1.0),
    ]
    swaps = [
        _swap(6002, "buy", quote=50.0, token=50.0, delta=0.1),
        _swap(6605, "sell", quote=50.0, token=50.0, delta=0.05),
        _swap(6665, "sell", quote=50.0, token=50.0, delta=0.05),
    ]
    store = _EngineStore(
        {pool: rows_1m},
        {pool: rows_5m},
        {pool: swaps},
        atr={pool: [None, 0.5]},
    )
    signal = Signal("trend_pullback", pool, "mint", 6000, 1.0, 0.5, 0.5, "test")
    result = run_backtest(
        [signal],
        store,
        _cfg(entry_delay_seconds=2, exit_delay_seconds=5, time_exit_seconds=3600),
    )
    trade = result["trades"][0]
    assert trade["entry_ts"] == 6002
    assert trade["exit_reason"] == "stop_loss"
    # The new 5m trailing stop became effective at 6600 and could first trigger
    # on the 6600-6660 1m bar; the 5s exit delay then resolves at 6665.
    assert trade["exit_ts"] == 6665
    assert trade["stop_price"] == pytest.approx(0.8)


def test_trailing_stop_ignores_missing_5m_atr():
    pool = "pool"
    rows_1m = [_bar(6000 + 60 * i, low=0.99, close=1.0) for i in range(11)]
    rows_1m[-1] = _bar(6600, low=0.55, close=1.0)
    rows_5m = [
        _bar(6000, high=1.0, low=0.9, close=1.0),
        _bar(6300, high=2.0, low=0.1, close=1.0, status="missing"),
    ]
    swaps = [_swap(6002, "buy", quote=50.0, token=50.0, delta=0.1)]
    store = _EngineStore(
        {pool: rows_1m},
        {pool: rows_5m},
        {pool: swaps},
        atr={pool: [None, 0.2]},
    )
    signal = Signal("trend_pullback", pool, "mint", 6000, 1.0, 0.5, 0.5, "test")
    result = run_backtest(
        [signal],
        store,
        _cfg(entry_delay_seconds=2, exit_delay_seconds=2, time_exit_seconds=3600),
    )
    trade = result["trades"][0]
    assert trade["status"] == "unresolved"
    assert trade["exit_reason"] == "dataset_end_unresolved"
    assert trade["stop_price"] == pytest.approx(0.5)


def test_position_sizing_uses_executable_entry_price_and_costs():
    pool = "pool"
    rows_1m = [_bar(6000), _bar(6060), _bar(6120)]
    rows_5m = [_bar(6000), _bar(6300)]
    swaps = [
        _swap(6062, "buy", quote=100.0, token=100.0, delta=0.1),
        _swap(6184, "sell", quote=100.0, token=100.0, delta=0.05),
    ]
    store = _EngineStore(
        {pool: rows_1m}, {pool: rows_5m}, {pool: swaps}, atr={pool: [None, None]}
    )
    signal = Signal("trend_pullback", pool, "mint", 6060, 1.0, 0.9, 0.9, "test")
    cfg = _cfg(
        max_order_size_sol=1.0,
        max_pool_share_fraction=0.1,
        entry_delay_seconds=2,
        exit_delay_seconds=2,
        time_exit_seconds=60,
    )
    trade = run_backtest([signal], store, cfg)["trades"][0]
    entry_price = trade["entry_price"]
    assert entry_price > signal.reference_price
    stop_distance = (entry_price - signal.stop_price) / entry_price
    assert trade["sizing_stop_distance_fraction"] == pytest.approx(stop_distance)
    expected = position_size(
        equity_sol=10.0,
        stop_distance_fraction=stop_distance,
        max_order_size_sol=cfg.max_order_size_sol,
        max_risk_per_trade_fraction=cfg.max_risk_per_trade_fraction,
        fixed_round_trip_cost_sol=cfg.costs.fixed_round_trip_cost_sol,
        variable_round_trip_cost_fraction=cfg.costs.variable_round_trip_cost_fraction,
    )
    assert trade["entry_size_requested_sol"] == pytest.approx(expected.size_sol)
    reference_based = position_size(
        equity_sol=10.0,
        stop_distance_fraction=(1.0 - 0.9) / 1.0,
        max_order_size_sol=cfg.max_order_size_sol,
        max_risk_per_trade_fraction=cfg.max_risk_per_trade_fraction,
        fixed_round_trip_cost_sol=cfg.costs.fixed_round_trip_cost_sol,
        variable_round_trip_cost_fraction=cfg.costs.variable_round_trip_cost_fraction,
    )
    assert trade["entry_size_requested_sol"] < reference_based.size_sol


def test_portfolio_open_risk_and_simultaneous_position_enforcement():
    p = PortfolioState(10.0, 2, 0.10, 0.30)
    assert p.can_open(0.2) == (True, "ok")
    p.open_count = 1
    p.add_open_exposure(0.2)
    # Realized drawdown is zero, but worst-case open + proposed exposure is 0.4.
    assert p.can_open(0.2) == (False, "drawdown_limit")
    assert not p.blocked_by_drawdown
    p.release_open_exposure(0.2)
    assert p.can_open(0.2) == (True, "ok")

    rows_1m = [_bar(6000), _bar(6060), _bar(6120)]
    rows_5m = [_bar(6000), _bar(6300)]
    swaps = {
        "p1": [
            _swap(6062, "buy"),
            _swap(6184, "sell", quote=50.0, token=50.0, delta=0.05),
        ],
        "p2": [
            _swap(6062, "buy"),
            _swap(6184, "sell", quote=50.0, token=50.0, delta=0.05),
        ],
    }
    store = _EngineStore(
        {"p1": rows_1m, "p2": rows_1m},
        {"p1": rows_5m, "p2": rows_5m},
        swaps,
        atr={"p1": [None, None], "p2": [None, None]},
    )
    signals = [
        Signal("trend_pullback", "p1", "m1", 6060, 1.0, 0.9, 0.9, "test"),
        Signal("trend_pullback", "p2", "m2", 6060, 1.0, 0.9, 0.9, "test"),
    ]
    cfg_one = _cfg(
        max_open_positions=1,
        entry_delay_seconds=2,
        exit_delay_seconds=2,
        time_exit_seconds=60,
    )
    one = run_backtest(signals, store, cfg_one)
    assert len(one["trades"]) == 1
    assert one["rejections"][0]["reason"] == "max_open_positions"

    cfg_risk = _cfg(
        max_open_positions=2,
        max_portfolio_drawdown_sol=0.30,
        entry_delay_seconds=2,
        exit_delay_seconds=2,
        time_exit_seconds=60,
    )
    risked = run_backtest(signals, store, cfg_risk)
    assert len(risked["trades"]) == 1
    assert risked["rejections"][0]["reason"] == "drawdown_limit"


def test_mtm_peak_and_reversal_trigger_drawdown_block_for_new_entries():
    portfolio = PortfolioState(10.0, 2, 0.10, 0.55)
    portfolio.update_mark_to_market(11.0)
    assert portfolio.peak_equity_sol == pytest.approx(11.0)
    assert not portfolio.blocked_by_drawdown
    portfolio.update_mark_to_market(10.2)
    assert portfolio.blocked_by_drawdown
    assert portfolio.drawdown_sol == pytest.approx(0.8)
    assert portfolio.can_open() == (False, "drawdown_limit")

    pool = "pool"
    rows_1m = [
        _bar(6000 + 60 * i, high=1.0, low=0.9, close=1.0)
        for i in range(22)
    ]
    rows_1m[1] = _bar(6060, high=1.2, low=0.9, close=1.2)
    rows_1m[2] = _bar(6120, high=2.5, low=0.9, close=2.5)
    rows_1m[3] = _bar(6180, high=1.1, low=0.9, close=1.0)
    rows_1m[4] = _bar(6240, high=1.0, low=0.9, close=1.0)
    rows_5m = [_bar(6000, high=1.0, low=0.9, close=1.0)]
    swaps = [
        _swap(6002, "buy", quote=1000.0, token=1000.0, delta=0.1),
        _swap(6302, "buy", quote=1000.0, token=1000.0, delta=0.1),
        _swap(7204, "sell", quote=1000.0, token=1000.0, delta=0.05),
    ]
    store = _EngineStore(
        {pool: rows_1m},
        {pool: rows_5m},
        {pool: swaps},
        atr={pool: [None]},
    )
    signals = [
        Signal("trend_pullback", pool, "mint", 6000, 1.0, 0.5, 0.5, "first"),
        Signal("trend_pullback", pool, "mint", 6240, 1.0, 0.5, 0.5, "second"),
    ]
    cfg = _cfg(
        max_order_size_sol=0.5,
        max_risk_per_trade_fraction=0.5,
        max_portfolio_drawdown_sol=0.55,
        max_portfolio_drawdown_fraction=0.10,
        max_entry_chase_fraction=0.05,
        partial_take_profit_r=10.0,
        entry_delay_seconds=2,
        exit_delay_seconds=2,
        time_exit_seconds=1200,
    )
    result = run_backtest(signals, store, cfg)

    assert len(result["trades"]) == 1
    trade = result["trades"][0]
    assert result["blocked_by_drawdown"] is True
    assert result["max_mtm_drawdown_sol_seen_by_risk"] >= 0.55
    assert result["max_realized_drawdown_sol_seen_by_risk"] < 0.55
    assert any(
        r["reason"] == "drawdown_limit" and r["pool"] == pool
        for r in result["rejections"]
    )
    # The peak came from unrealized gain on the open trade; realized equity
    # alone never came close to the limit before the reversal. The existing
    # position is not force-liquidated at breach: it follows its shared
    # 60-minute time exit, while the later entry is blocked.
    assert result["peak_equity_sol"] > 10.0
    assert trade["exit_reason"] == "time_exit"
    assert trade["status"] == "closed"
    assert trade["exit_ts"] == 7204
    assert result["final_realized_equity_sol"] < 10.0
    metrics = compute_metrics(
        result["trades"],
        result["rejections"],
        initial_capital_sol=10.0,
        signals_total=result["signals_total"],
        delay_seconds=2.0,
        store=store,
    )
    assert metrics["max_mtm_drawdown_sol"] >= 0.55
    assert metrics["max_realized_drawdown_sol"] < 0.55


def test_unresolved_writeoffs_count_in_win_rate_gross_loss_and_remain_visible():
    trades = [
        {
            "mint": "a",
            "status": "closed",
            "pnl_sol": 0.2,
            "return_fraction": 0.2,
            "holding_seconds": 60,
            "exit_ts": 100,
        },
        {
            "mint": "b",
            "status": "closed",
            "pnl_sol": -0.1,
            "return_fraction": -0.1,
            "holding_seconds": 60,
            "exit_ts": 200,
        },
        {
            "mint": "c",
            "status": "unresolved",
            "pnl_sol": -0.3,
            "return_fraction": -0.3,
            "holding_seconds": 60,
            "exit_ts": 300,
        },
    ]
    metrics = compute_metrics(
        trades,
        [],
        initial_capital_sol=10.0,
        signals_total=3,
        delay_seconds=2,
    )
    assert metrics["completed_trades"] == 2
    assert metrics["unresolved_trades"] == 1
    assert metrics["unresolved_net_pnl_sol"] == pytest.approx(-0.3)
    assert metrics["win_rate"] == pytest.approx(1 / 3)
    assert metrics["completed_win_rate"] == pytest.approx(1 / 2)
    assert metrics["gross_profit_sol"] == pytest.approx(0.2)
    assert metrics["gross_loss_sol"] == pytest.approx(0.4)
    assert metrics["unresolved_gross_loss_sol"] == pytest.approx(0.3)
    assert metrics["profit_factor"] == pytest.approx(0.5)


def test_metrics_report_realized_and_mark_to_market_drawdown():
    rows = [
        {
            "bucket_start_epoch": 0,
            "status": "valid",
            "open": 1.0,
            "high": 1.0,
            "low": 1.0,
            "close": 1.0,
        },
        {
            "bucket_start_epoch": 60,
            "status": "valid",
            "open": 1.0,
            "high": 1.0,
            "low": 0.2,
            "close": 0.2,
        },
        {
            "bucket_start_epoch": 120,
            "status": "valid",
            "open": 1.0,
            "high": 1.0,
            "low": 1.0,
            "close": 1.0,
        },
    ]
    store = _EngineStore({"p": rows}, {"p": []}, {"p": []})
    trade = {
        "mint": "m",
        "pool": "p",
        "status": "closed",
        "entry_ts": 60,
        "exit_ts": 180,
        "entry_size_filled_sol": 1.0,
        "entry_fee_sol": 0.001,
        "tx_fees_sol": 0.002,
        "partial_taken": False,
        "partial_ts": None,
        "partial_proceeds_sol": 0.0,
        "exit_proceeds_sol": 1.0,
        "tokens_initial": 1.0,
        "tokens_remaining": 1.0,
        "entry_price": 1.0,
        "reference_price": 1.0,
        "pnl_sol": -0.002,
        "return_fraction": -0.002,
        "holding_seconds": 120,
    }
    metrics = compute_metrics(
        [trade],
        [],
        initial_capital_sol=10.0,
        signals_total=1,
        delay_seconds=2,
        store=store,
    )
    assert metrics["max_realized_drawdown_sol"] == pytest.approx(0.002)
    assert metrics["max_mtm_drawdown_sol"] == pytest.approx(0.801)
    assert metrics["max_mtm_drawdown_fraction"] == pytest.approx(0.0801)
    assert metrics["max_drawdown_sol"] == pytest.approx(0.801)


def test_random_entry_stop_distances_come_from_strategy_trades():
    trades = [
        {
            "entry_price": 1.0,
            "initial_stop_price": 0.9,
            "sizing_stop_distance_fraction": 0.1,
        },
        {
            "entry_price": 2.0,
            "initial_stop_price": 1.5,
            "sizing_stop_distance_fraction": 0.25,
        },
    ]
    assert collect_strategy_stop_distances(trades) == pytest.approx([0.1, 0.25])


def test_exploratory_config_declares_independent_delay_matrix_and_coverage():
    cfg = yaml.safe_load(
        (Path(__file__).resolve().parents[1] / "config/exploratory_72h.yaml").read_text(
            encoding="utf-8"
        )
    )
    assert cfg["schema_version"] == "exploratory_72h_screening_v3"
    assert cfg["execution"]["entry_delays_seconds"] == [2, 5, 10]
    assert cfg["execution"]["exit_delays_seconds"] == [2, 5, 10]
    assert cfg["universe"]["coverage_window_minutes"] == 30

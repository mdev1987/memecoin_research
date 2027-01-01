#!/usr/bin/env python3
"""Reproduce the exploratory 72-hour slow-accumulation pattern screening.

Read-only exploratory analysis over the approved local 72-hour market cache
(``experiments/stage1_phase_72h/analysis/exploratory_72h/market.sqlite``).
This script does not modify raw, normalized, or candle data, does not touch
final Validation/Test partitions, and does not promote any strategy.

Output: compact JSON summary on stdout. Diagnostics go to stderr.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sqlite3
import statistics
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

import yaml

from memecoin_research.backtest.benchmark import (
    collect_strategy_stop_distances,
    sample_stop_distance,
)
from memecoin_research.backtest.engine import EngineConfig, run_backtest
from memecoin_research.backtest.metrics import compute_metrics
from memecoin_research.backtest.store import SQLiteMarketStore
from memecoin_research.data.fetch import parse_hour_label
from memecoin_research.eligibility import SharedEligibilityEvaluator
from memecoin_research.execution.costs import CostModel
from memecoin_research.strategies.base import Signal

DEFAULT_DB = "experiments/stage1_phase_72h/analysis/exploratory_72h/market.sqlite"
DEFAULT_MIGRATIONS = "experiments/stage1_phase_72h/analysis/exploratory_72h/migrations.json"
DEFAULT_CONFIG = "config/exploratory_72h.yaml"
DAY0_TS = 1796450400  # 2026-12-05 06:00 UTC (approved window start)


def _log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _percentile(values: list[float], fraction: float) -> float:
    return values[int(fraction * (len(values) - 1))]


def load_eligibility(
    db_path: Path, migrations_path: Path, config_path: Path
) -> tuple[dict[str, Any], dict[str, list[int]], dict[str, dict[str, Any]]]:
    cfg = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    migrations = json.loads(migrations_path.read_text(encoding="utf-8"))
    start_ts = parse_hour_label(cfg["window"]["start_hour"]).start_epoch
    end_ts = parse_hour_label(cfg["window"]["end_hour"]).start_epoch + 3600
    store = SQLiteMarketStore(db_path, cache_pools=512, cache_pools_5m=2500)
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    evaluator = SharedEligibilityEvaluator(
        store=store,
        connection=connection,
        migrations=migrations,
        cfg=cfg,
        start_ts=start_ts,
        end_ts=end_ts,
    )
    stats = evaluator.stats()
    eligible = evaluator.eligible_pool_minutes()
    by_pool: dict[str, list[int]] = defaultdict(list)
    for ts, pool in eligible:
        by_pool[pool].append(ts)
    for timestamps in by_pool.values():
        timestamps.sort()
    migrations_by_pool = {record["pool"]: record for record in migrations}
    _log(f"eligibility: {len(eligible)} pool-minutes across {len(by_pool)} pools")
    return cfg, dict(by_pool), {
        "migrations_by_pool": migrations_by_pool,
        "eligibility_stats": stats,
        "start_ts": start_ts,
        "end_ts": end_ts,
    }


def build_records(
    db_path: Path,
    eligible_by_pool: dict[str, list[int]],
    migrations_by_pool: dict[str, dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    eligible_sets = {pool: set(times) for pool, times in eligible_by_pool.items()}
    pools = list(eligible_by_pool)
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    placeholders = ",".join("?" * len(pools))
    rows = connection.execute(
        "SELECT pool, ts, status, close, volume_sol, buy_volume_sol, sell_volume_sol "
        f"FROM candles_5m WHERE pool IN ({placeholders}) ORDER BY pool, ts",
        pools,
    ).fetchall()
    bars_by_pool: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        bars_by_pool[row["pool"]].append(dict(row))

    horizons = {"1h": 12, "2h": 24, "4h": 48, "6h": 72}
    records_by_pool: dict[str, list[dict[str, Any]]] = {}
    for pool, bars in bars_by_pool.items():
        eligible_times = eligible_sets.get(pool, set())
        migration_ts = migrations_by_pool[pool]["migration_ts"]
        records = []
        for index, bar in enumerate(bars):
            ts_end = int(bar["ts"]) + 300
            if ts_end not in eligible_times:
                continue
            if bar["status"] == "missing" or bar["close"] is None:
                continue
            close = float(bar["close"])
            if close <= 0:
                continue

            def valid_bar(
                position: int, _bars: list[dict[str, Any]] = bars
            ) -> dict[str, Any] | None:
                if position < 0 or position >= len(_bars):
                    return None
                candidate = _bars[position]
                if candidate["status"] == "missing":
                    return None
                return candidate

            def ret_back(
                steps: int,
                _bars: list[dict[str, Any]] = bars,
                _index: int = index,
                _close: float = close,
            ) -> float | None:
                position = _index - steps
                if position < 0:
                    return None
                prior = _bars[position]
                if (
                    prior["status"] == "missing"
                    or prior["close"] is None
                    or float(prior["close"]) <= 0
                ):
                    return None
                return _close / float(prior["close"]) - 1.0

            def volume_sum(
                steps: int,
                _bars: list[dict[str, Any]] = bars,
                _index: int = index,
            ) -> tuple[float, float, float] | None:
                total = buy = sell = 0.0
                present = 0
                for position in range(max(0, _index - steps + 1), _index + 1):
                    candidate = _bars[position]
                    if candidate["status"] == "missing":
                        continue
                    present += 1
                    if candidate["status"] == "valid":
                        total += float(candidate["volume_sol"] or 0.0)
                        buy += float(candidate["buy_volume_sol"] or 0.0)
                        sell += float(candidate["sell_volume_sol"] or 0.0)
                if present < steps:
                    return None
                return total, buy, sell

            v24 = volume_sum(24)
            if v24 is None:
                continue
            total_volume, buy_volume, sell_volume = v24
            total_buy_sell = buy_volume + sell_volume
            bf24 = buy_volume / total_buy_sell if total_buy_sell > 0 else None
            nvalid24 = sum(
                1
                for position in range(max(0, index - 23), index + 1)
                if bars[position]["status"] == "valid"
            )
            record: dict[str, Any] = {
                "pool": pool,
                "ts": ts_end,
                "age_h": (ts_end - int(migration_ts)) / 3600.0,
                "close": close,
                "r12": ret_back(12),
                "nvalid24": nvalid24,
                "bf24": bf24,
                "day": int((ts_end - DAY0_TS) // 86400) + 1,
            }
            for name, steps in horizons.items():
                position = index + steps
                if (
                    position < len(bars)
                    and bars[position]["status"] != "missing"
                    and bars[position]["close"] is not None
                ):
                    record[f"f_{name}"] = float(bars[position]["close"]) / close - 1.0
                else:
                    record[f"f_{name}"] = None
            records.append(record)
        if records:
            records_by_pool[pool] = records
    record_count = sum(len(v) for v in records_by_pool.values())
    _log(f"records: {record_count} across {len(records_by_pool)} pools")
    return records_by_pool


def base_ok(record: dict[str, Any]) -> bool:
    return (
        record.get("r12") is not None
        and 0.01 <= record["r12"] <= 0.08
        and record.get("nvalid24", 0) >= 22
        and record.get("bf24") is not None
        and record["bf24"] > 0.55
    )


def candidate_ok(record: dict[str, Any]) -> bool:
    return (
        base_ok(record)
        and record.get("age_h", 0.0) >= 18.0
        and (record.get("bf24") or 0.0) >= 0.60
    )


def make_filter(
    *,
    age_min: float = 18.0,
    bf_min: float = 0.60,
    r12_lo: float = 0.01,
    r12_hi: float = 0.08,
    nvalid_min: int = 22,
) -> Callable[[dict[str, Any]], bool]:
    """Build a parameterized version of the candidate filter for sensitivity tests."""

    def predicate(record: dict[str, Any]) -> bool:
        r12 = record.get("r12")
        bf24 = record.get("bf24")
        if r12 is None or not (r12_lo <= r12 <= r12_hi):
            return False
        if record.get("nvalid24", 0) < nvalid_min:
            return False
        if bf24 is None or bf24 < bf_min:
            return False
        if record.get("age_h", 0.0) < age_min:
            return False
        return True

    return predicate


def record_screen_summary(
    records: list[dict[str, Any]], predicate: Any, label: str
) -> dict[str, Any]:
    subset = [record for record in records if predicate(record)]
    by_pool: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in subset:
        by_pool[record["pool"]].append(record)
    horizon_summary: dict[str, Any] = {}
    for horizon in ("1h", "2h", "4h", "6h"):
        values = [
            record[f"f_{horizon}"]
            for record in subset
            if record.get(f"f_{horizon}") is not None
        ]
        if not values:
            continue
        ordered = sorted(values)
        count = len(ordered)
        winsorized = [max(-1.0, min(1.0, value)) for value in ordered]
        horizon_summary[horizon] = {
            "n": count,
            "missing": len(subset) - count,
            "median": statistics.median(ordered),
            "mean": statistics.fmean(ordered),
            "winsorized_mean_cap_pm100pct": statistics.fmean(winsorized),
            "p10": ordered[int(0.10 * (count - 1))],
            "p90": ordered[int(0.90 * (count - 1))],
            "fraction_below_minus_80pct": sum(v < -0.8 for v in ordered) / count,
        }
    pool_rows = []
    for pool, pool_records in by_pool.items():
        f4 = [r["f_4h"] for r in pool_records if r.get("f_4h") is not None]
        if len(f4) < 3:
            continue
        pool_rows.append((pool, len(pool_records), statistics.median(f4), statistics.fmean(f4),
                          sum(v < -0.8 for v in f4) / len(f4)))
    pool_count = len(pool_rows)
    return {
        "label": label,
        "records": len(subset),
        "pools": len(by_pool),
        "horizons": horizon_summary,
        "pool_level_f4h": {
            "pools_with_at_least_3_f4h": pool_count,
            "fraction_pools_positive_median": (
                sum(row[2] > 0 for row in pool_rows) / pool_count if pool_count else None
            ),
            "fraction_pools_positive_mean": (
                sum(row[3] > 0 for row in pool_rows) / pool_count if pool_count else None
            ),
            "equal_weight_mean_of_pool_medians": (
                statistics.fmean([row[2] for row in pool_rows]) if pool_count else None
            ),
            "equal_weight_mean_of_pool_means": (
                statistics.fmean([row[3] for row in pool_rows]) if pool_count else None
            ),
            "mean_pool_catastrophe_rate": (
                statistics.fmean([row[4] for row in pool_rows]) if pool_count else None
            ),
        },
    }


def generate_signals(
    records_by_pool: dict[str, list[dict[str, Any]]],
    migrations_by_pool: dict[str, dict[str, Any]],
    *,
    cooldown_minutes: int,
    cross_only: bool,
    predicate: Callable[[dict[str, Any]], bool] = candidate_ok,
    stop_fraction: float = 0.15,
    strategy_name: str = "slow_accumulation_exploratory",
) -> list[Signal]:
    signals = []
    for pool, records in records_by_pool.items():
        last_signal_ts = -10**18
        earlier_ok = False
        mint = migrations_by_pool[pool]["mint"]
        for record in records:
            ok = predicate(record)
            if (
                ok
                and (not cross_only or not earlier_ok)
                and (record["ts"] - last_signal_ts >= cooldown_minutes * 60)
            ):
                stop_price = record["close"] * (1.0 - stop_fraction)
                if 0 < stop_price < record["close"]:
                    signals.append(
                        Signal(
                            strategy=strategy_name,
                            pool=pool,
                            mint=mint,
                            signal_ts=int(record["ts"]),
                            reference_price=float(record["close"]),
                            stop_price=float(stop_price),
                            invalidation_price=float(stop_price),
                            reason="slow_accumulation_filter",
                        )
                    )
                    last_signal_ts = int(record["ts"])
            earlier_ok = ok
    signals.sort(key=lambda signal: (signal.signal_ts, signal.pool))
    return signals


def build_engine_config(
    cfg: dict[str, Any],
    *,
    max_open_positions: int,
    entry_delay: float,
    exit_delay: float,
    time_exit_minutes: int = 480,
    trailing_multiplier: float = 2.0,
    partial_take_profit_r: float = 999.0,
) -> EngineConfig:
    execution = cfg["execution"]
    risk = cfg["risk"]
    exits = cfg["exits"]
    costs = CostModel(
        float(execution["buy_fee_fraction"]),
        float(execution["sell_fee_fraction"]),
        float(execution["slippage_fraction"]),
        float(execution["priority_fee_sol"]),
        float(execution["tip_sol"]),
    )
    return EngineConfig(
        initial_capital_sol=float(risk["initial_capital_sol"]),
        max_open_positions=int(max_open_positions),
        max_order_size_sol=float(risk["max_order_size_sol"]),
        max_risk_per_trade_fraction=float(risk["max_risk_per_trade_fraction"]),
        max_portfolio_drawdown_fraction=float(risk["max_portfolio_drawdown_fraction"]),
        max_portfolio_drawdown_sol=float(risk["max_portfolio_drawdown_sol"]),
        min_pool_wsol_sol=float(risk["min_pool_wsol_sol"]),
        entry_delay_seconds=float(entry_delay),
        exit_delay_seconds=float(exit_delay),
        max_entry_wait_seconds=int(execution["max_entry_wait_seconds"]),
        max_exit_wait_seconds=int(execution["max_exit_wait_seconds"]),
        max_entry_chase_fraction=float(execution["max_entry_chase_fraction"]),
        max_pool_share_fraction=float(execution["max_pool_share_fraction"]),
        partial_take_profit_r=float(partial_take_profit_r),
        partial_take_profit_fraction=float(exits["partial_take_profit_fraction"]),
        trailing_stop_multiplier=float(trailing_multiplier),
        trailing_stop_period=int(exits["trailing_stop_period"]),
        time_exit_seconds=int(time_exit_minutes * 60),
        emergency_liquidity_min_sol=float(exits["emergency_liquidity_min_sol"]),
        costs=costs,
    )


def summarize_result(
    label: str,
    signals: list[Signal],
    store: SQLiteMarketStore,
    cfg: dict[str, Any],
    *,
    max_open: int,
    entry: float = 2.0,
    exit: float = 2.0,
    time_exit_minutes: int = 480,
    trailing_multiplier: float = 2.0,
    partial_take_profit_r: float = 999.0,
) -> tuple[dict[str, Any], dict[str, Any]]:
    engine_cfg = build_engine_config(
        cfg,
        max_open_positions=max_open,
        entry_delay=entry,
        exit_delay=exit,
        time_exit_minutes=time_exit_minutes,
        trailing_multiplier=trailing_multiplier,
        partial_take_profit_r=partial_take_profit_r,
    )
    result = run_backtest(signals, store, engine_cfg)
    trades = result["trades"]
    metrics = compute_metrics(
        trades,
        result["rejections"],
        initial_capital_sol=float(cfg["risk"]["initial_capital_sol"]),
        signals_total=result["signals_total"],
        delay_seconds=entry,
        store=store,
        entry_delay_seconds=entry,
        exit_delay_seconds=exit,
    )
    pnls = [float(trade["pnl_sol"]) for trade in trades]
    day_pnl: Counter[int] = Counter()
    for trade in trades:
        day = int((trade["signal_ts"] - DAY0_TS) // 86400) + 1
        day_pnl[day] += float(trade["pnl_sol"])
    pool_pnl: defaultdict[str, float] = defaultdict(float)
    pool_count: Counter[str] = Counter()
    for trade in trades:
        pool_pnl[trade["pool"]] += float(trade["pnl_sol"])
        pool_count[trade["pool"]] += 1
    sorted_trade_pnls = sorted(pnls, reverse=True)
    sorted_pool_pnls = sorted(pool_pnl.values(), reverse=True)
    summary = {
        "label": label,
        "signals": len(signals),
        "accepted_trades": len(trades),
        "completed_trades": metrics.get("completed_trades"),
        "unresolved_trades": metrics.get("unresolved_trades"),
        "pools_traded": len(pool_pnl),
        "win_rate": metrics["win_rate"],
        "mean_return_fraction": metrics["mean_return_fraction"],
        "net_expectancy_sol": metrics["net_expectancy_sol"],
        "net_pnl_sol": metrics["net_pnl_sol"],
        "profit_factor": metrics["profit_factor"],
        "max_mtm_drawdown_sol": metrics.get("max_mtm_drawdown_sol"),
        "max_realized_drawdown_sol": metrics.get("max_realized_drawdown_sol"),
        "blocked_by_drawdown": result.get("blocked_by_drawdown"),
        "top_pool_trade_share": (
            max(pool_count.values()) / len(trades) if trades else 0.0
        ),
        "pnl_excluding_top_3_trades": (
            sum(sorted_trade_pnls[3:]) if sorted_trade_pnls else 0.0
        ),
        "pnl_excluding_top_3_pools": (
            sum(pnls) - sum(sorted_pool_pnls[:3]) if sorted_pool_pnls else 0.0
        ),
        "day_pnl_sol": {int(day): value for day, value in sorted(day_pnl.items())},
        "exit_reason_counts": metrics["exit_reason_counts"],
        "rejection_reason_counts": metrics["rejection_reason_counts"],
    }
    return summary, result


def cluster_bootstrap(
    result: dict[str, Any], *, iterations: int = 20000, seed: int = 12345
) -> dict[str, Any]:
    trades = result["trades"]
    by_pool: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    for trade in trades:
        by_pool[trade["pool"]].append(trade)
    groups = list(by_pool.values())
    rng = random.Random(seed)
    mean_returns = []
    pnls = []
    for _ in range(iterations):
        sampled = [groups[rng.randrange(len(groups))] for _ in range(len(groups))]
        returns = [trade["return_fraction"] for group in sampled for trade in group]
        mean_returns.append(statistics.fmean(returns))
        pnls.append(sum(trade["pnl_sol"] for group in sampled for trade in group))
    mean_returns.sort()
    pnls.sort()
    return {
        "iterations": iterations,
        "pools": len(groups),
        "return_mean_p05": _percentile(mean_returns, 0.05),
        "return_mean_p50": _percentile(mean_returns, 0.50),
        "return_mean_p95": _percentile(mean_returns, 0.95),
        "return_prob_le_zero": sum(value <= 0 for value in mean_returns) / iterations,
        "pnl_p05": _percentile(pnls, 0.05),
        "pnl_p50": _percentile(pnls, 0.50),
        "pnl_p95": _percentile(pnls, 0.95),
        "pnl_prob_le_zero": sum(value <= 0 for value in pnls) / iterations,
    }


def concentration_diagnostics(result: dict[str, Any]) -> dict[str, Any]:
    trades = result["trades"]
    returns = [float(trade["return_fraction"]) for trade in trades]
    pnls = [float(trade["pnl_sol"]) for trade in trades]
    pool_pnls: defaultdict[str, float] = defaultdict(float)
    pool_counts: Counter[str] = Counter()
    for trade in trades:
        pool_pnls[trade["pool"]] += float(trade["pnl_sol"])
        pool_counts[trade["pool"]] += 1
    sorted_trade_pnls = sorted(pnls, reverse=True)
    sorted_pool_pnls = sorted(pool_pnls.values(), reverse=True)
    return_values = (
        statistics.fmean(returns) / (statistics.stdev(returns) / math.sqrt(len(returns)))
        if len(returns) > 1 and statistics.stdev(returns) > 0
        else None
    )
    leave_one_pool_out = []
    for pool in pool_pnls:
        remaining = [trade for trade in trades if trade["pool"] != pool]
        leave_one_pool_out.append(
            {
                "excluded_pool": pool,
                "excluded_pool_trades": pool_counts[pool],
                "remaining_pnl_sol": sum(float(trade["pnl_sol"]) for trade in remaining),
                "remaining_mean_return_fraction": statistics.fmean(
                    [float(trade["return_fraction"]) for trade in remaining]
                )
                if remaining
                else 0.0,
            }
        )
    leave_one_pool_out.sort(key=lambda row: row["remaining_pnl_sol"])
    return {
        "naive_t_stat_return": return_values,
        "pools_traded": len(pool_pnls),
        "pools_with_positive_pnl": sum(value > 0 for value in pool_pnls.values()),
        "top_pool_trade_share": (
            max(pool_counts.values()) / len(trades) if trades else 0.0
        ),
        "pnl_excluding_top_1_trade": (
            sum(sorted_trade_pnls[1:]) if sorted_trade_pnls else 0.0
        ),
        "pnl_excluding_top_3_trades": (
            sum(sorted_trade_pnls[3:]) if sorted_trade_pnls else 0.0
        ),
        "pnl_excluding_top_1_pool": (
            sum(pnls) - sorted_pool_pnls[0] if sorted_pool_pnls else 0.0
        ),
        "pnl_excluding_top_3_pools": (
            sum(pnls) - sum(sorted_pool_pnls[:3]) if sorted_pool_pnls else 0.0
        ),
        "worst_leave_one_pool_out": leave_one_pool_out[:3],
    }


def build_reference_prices(
    db_path: Path, eligible_by_pool: dict[str, list[int]]
) -> tuple[list[tuple[int, str]], dict[tuple[str, int], float]]:
    eligible = sorted(
        (ts, pool) for pool, timestamps in eligible_by_pool.items() for ts in timestamps
    )
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    reference_prices: dict[tuple[str, int], float] = {}
    for pool, timestamps in eligible_by_pool.items():
        wanted = set(timestamps)
        if not wanted:
            continue
        rows = connection.execute(
            "SELECT ts, close FROM candles_1m WHERE pool = ? AND ts BETWEEN ? AND ?",
            (pool, min(wanted) - 60, max(wanted) - 60),
        )
        for ts, close in rows:
            signal_ts = int(ts) + 60
            if signal_ts in wanted and close is not None and float(close) > 0:
                reference_prices[(pool, signal_ts)] = float(close)
    return eligible, reference_prices


def random_entry_benchmark(
    *,
    store: SQLiteMarketStore,
    cfg: dict[str, Any],
    strategy_result: dict[str, Any],
    eligible: list[tuple[int, str]],
    reference_prices: dict[tuple[str, int], float],
    migrations_by_pool: dict[str, dict[str, Any]],
    max_open: int,
    seeds: int,
    seed_base: int = 0,
) -> dict[str, Any]:
    trades = strategy_result["trades"]
    target = len(trades)
    stop_distances = collect_strategy_stop_distances(trades)
    n_eligible = len(eligible)
    matched: list[dict[str, Any]] = []
    unmatched = 0
    entry_cache: dict[Any, Any] = {}
    started = time.time()
    for seed_index in range(seeds):
        seed = seed_base + seed_index
        rng = random.Random(seed)
        used: set[int] = set()
        sampled: dict[tuple[int, str], Signal | None] = {}
        target_size = min(n_eligible, max(target * 10, target + 20))
        matched_flag = False
        while True:
            while len(sampled) < target_size and len(used) < n_eligible:
                index = rng.randrange(n_eligible)
                if index in used:
                    continue
                used.add(index)
                ts, pool = eligible[index]
                reference = reference_prices.get((pool, ts))
                signal = None
                if reference is not None:
                    stop_distance = sample_stop_distance(stop_distances, rng)
                    if stop_distance is not None and 0.0 < stop_distance < 1.0:
                        stop_price = reference * (1.0 - stop_distance)
                        if 0.0 < stop_price < reference:
                            signal = Signal(
                                strategy="random_entry",
                                pool=pool,
                                mint=migrations_by_pool[pool]["mint"],
                                signal_ts=ts,
                                reference_price=reference,
                                stop_price=stop_price,
                                invalidation_price=stop_price,
                                reason="random_eligible_entry_sampled_stop_distance",
                            )
                sampled[(ts, pool)] = signal
            ordered = sorted(sampled)
            valid_signals = [sampled[key] for key in ordered if sampled[key] is not None]
            engine_cfg = build_engine_config(
                cfg,
                max_open_positions=max_open,
                entry_delay=2.0,
                exit_delay=2.0,
                time_exit_minutes=480,
                trailing_multiplier=2.0,
                partial_take_profit_r=999.0,
            )
            result = run_backtest(
                valid_signals,
                store,
                engine_cfg,
                trade_cache=entry_cache,
                max_accepted_trades=target,
                presorted=True,
            )
            if len(result["trades"]) == target:
                matched_flag = True
                break
            if result.get("blocked_by_drawdown"):
                break
            if len(sampled) >= n_eligible or target_size >= n_eligible:
                break
            target_size = min(n_eligible, max(target_size * 2, target_size + 1))
        seed_trades = result["trades"]
        seed_pnls = [float(trade["pnl_sol"]) for trade in seed_trades]
        seed_returns = [float(trade["return_fraction"]) for trade in seed_trades]
        if matched_flag:
            matched.append(
                {
                    "seed": seed,
                    "n": len(seed_trades),
                    "pnl": sum(seed_pnls),
                    "exp": statistics.fmean(seed_pnls),
                    "meanret": statistics.fmean(seed_returns),
                    "ncat": sum(value < -0.5 for value in seed_returns),
                }
            )
        else:
            unmatched += 1
        if (seed_index + 1) % 200 == 0:
            _log(
                f"random benchmark seed {seed_index + 1}/{seeds} "
                f"matched={len(matched)} elapsed={time.time() - started:.1f}s"
            )
    candidate_pnls = [float(trade["pnl_sol"]) for trade in trades]
    candidate_exp = statistics.fmean(candidate_pnls) if candidate_pnls else 0.0
    candidate_pnl = sum(candidate_pnls)
    if not matched:
        return {
            "target_trades": target,
            "seeds_requested": seeds,
            "matched_seeds": 0,
            "unmatched_seeds": unmatched,
        }
    exps = sorted(row["exp"] for row in matched)
    pnls = sorted(row["pnl"] for row in matched)
    return {
        "target_trades": target,
        "seeds_requested": seeds,
        "matched_seeds": len(matched),
        "unmatched_seeds": unmatched,
        "candidate_exp_sol": candidate_exp,
        "candidate_pnl_sol": candidate_pnl,
        "random_exp_p05": _percentile(exps, 0.05),
        "random_exp_p25": _percentile(exps, 0.25),
        "random_exp_p50": _percentile(exps, 0.50),
        "random_exp_p75": _percentile(exps, 0.75),
        "random_exp_p95": _percentile(exps, 0.95),
        "random_exp_max": exps[-1],
        "candidate_exp_percentile": sum(value < candidate_exp for value in exps) / len(exps),
        "random_pnl_p05": _percentile(pnls, 0.05),
        "random_pnl_p50": _percentile(pnls, 0.50),
        "random_pnl_p95": _percentile(pnls, 0.95),
        "random_pnl_max": pnls[-1],
        "candidate_pnl_percentile": sum(value < candidate_pnl for value in pnls) / len(pnls),
        "random_catastrophe_trades_total": sum(row["ncat"] for row in matched),
    }


def time_matched_random_benchmark(
    *,
    store: SQLiteMarketStore,
    cfg: dict[str, Any],
    strategy_result: dict[str, Any],
    eligible: list[tuple[int, str]],
    reference_prices: dict[tuple[str, int], float],
    migrations_by_pool: dict[str, dict[str, Any]],
    max_open: int,
    seeds: int,
) -> dict[str, Any]:
    """Random eligible pool at each strategy accepted signal timestamp."""
    trades = strategy_result["trades"]
    stop_distances = collect_strategy_stop_distances(trades)
    trade_timestamps = [int(trade["signal_ts"]) for trade in trades]
    pools_by_ts: defaultdict[int, list[str]] = defaultdict(list)
    for ts, pool in eligible:
        pools_by_ts[ts].append(pool)
    engine_cfg = build_engine_config(
        cfg,
        max_open_positions=max_open,
        entry_delay=2.0,
        exit_delay=2.0,
        time_exit_minutes=480,
        trailing_multiplier=2.0,
        partial_take_profit_r=999.0,
    )
    trials: list[dict[str, Any]] = []
    started = time.time()
    for seed in range(seeds):
        rng = random.Random(seed + 9999)
        signals = []
        seen: set[tuple[int, str]] = set()
        for ts in trade_timestamps:
            valid_pools = [
                pool
                for pool in pools_by_ts.get(ts, [])
                if (pool, ts) in reference_prices
            ]
            if not valid_pools:
                continue
            chosen = valid_pools[0]
            for _ in range(20):
                candidate = rng.choice(valid_pools)
                if (candidate, ts) not in seen:
                    chosen = candidate
                    break
            seen.add((chosen, ts))
            reference = reference_prices[(chosen, ts)]
            distance = sample_stop_distance(stop_distances, rng)
            if distance is None or not (0.0 < distance < 1.0):
                continue
            stop = reference * (1.0 - distance)
            if 0.0 < stop < reference:
                signals.append(
                    Signal(
                        strategy="random_entry_time_matched",
                        pool=chosen,
                        mint=migrations_by_pool[chosen]["mint"],
                        signal_ts=ts,
                        reference_price=reference,
                        stop_price=stop,
                        invalidation_price=stop,
                        reason="time_matched_random_eligible_pool",
                    )
                )
        signals.sort(key=lambda signal: (signal.signal_ts, signal.pool))
        result = run_backtest(signals, store, engine_cfg, presorted=True)
        seed_trades = result["trades"]
        if not seed_trades:
            continue
        pnls = [float(trade["pnl_sol"]) for trade in seed_trades]
        returns = [float(trade["return_fraction"]) for trade in seed_trades]
        trials.append(
            {
                "seed": seed,
                "n": len(seed_trades),
                "pnl": sum(pnls),
                "exp": statistics.fmean(pnls),
                "meanret": statistics.fmean(returns),
                "ncat": sum(value < -0.5 for value in returns),
                "npools": len({trade["pool"] for trade in seed_trades}),
            }
        )
        if (seed + 1) % 200 == 0:
            _log(
                f"time-matched random seed {seed + 1}/{seeds} "
                f"trials={len(trials)} elapsed={time.time() - started:.1f}s"
            )
    if not trials:
        return {"seeds_requested": seeds, "trials": 0}
    candidate_pnls = [float(trade["pnl_sol"]) for trade in trades]
    candidate_returns = [float(trade["return_fraction"]) for trade in trades]
    candidate_exp = statistics.fmean(candidate_pnls)
    candidate_pnl = sum(candidate_pnls)
    candidate_meanret = statistics.fmean(candidate_returns)
    exps = sorted(row["exp"] for row in trials)
    pnls = sorted(row["pnl"] for row in trials)
    meanrets = sorted(row["meanret"] for row in trials)
    return {
        "seeds_requested": seeds,
        "trials": len(trials),
        "candidate_exp_sol": candidate_exp,
        "candidate_pnl_sol": candidate_pnl,
        "candidate_mean_return_fraction": candidate_meanret,
        "random_exp_p05": _percentile(exps, 0.05),
        "random_exp_p25": _percentile(exps, 0.25),
        "random_exp_p50": _percentile(exps, 0.50),
        "random_exp_p75": _percentile(exps, 0.75),
        "random_exp_p95": _percentile(exps, 0.95),
        "random_exp_max": exps[-1],
        "candidate_exp_percentile": sum(value < candidate_exp for value in exps)
        / len(exps),
        "random_pnl_p05": _percentile(pnls, 0.05),
        "random_pnl_p25": _percentile(pnls, 0.25),
        "random_pnl_p50": _percentile(pnls, 0.50),
        "random_pnl_p75": _percentile(pnls, 0.75),
        "random_pnl_p95": _percentile(pnls, 0.95),
        "random_pnl_max": pnls[-1],
        "candidate_pnl_percentile": sum(value < candidate_pnl for value in pnls)
        / len(pnls),
        "random_mean_return_p05": _percentile(meanrets, 0.05),
        "random_mean_return_p50": _percentile(meanrets, 0.50),
        "random_mean_return_p95": _percentile(meanrets, 0.95),
        "candidate_mean_return_percentile": sum(
            value < candidate_meanret for value in meanrets
        )
        / len(meanrets),
        "random_catastrophe_trades_total": sum(row["ncat"] for row in trials),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--market-db", default=DEFAULT_DB)
    parser.add_argument("--migrations", default=DEFAULT_MIGRATIONS)
    parser.add_argument("--config", default=DEFAULT_CONFIG)
    parser.add_argument("--random-seeds", type=int, default=1000)
    parser.add_argument("--skip-random", action="store_true")
    parser.add_argument("--skip-grids", action="store_true")
    args = parser.parse_args()

    db_path = Path(args.market_db)
    cfg, eligible_by_pool, metadata = load_eligibility(
        db_path, Path(args.migrations), Path(args.config)
    )
    migrations_by_pool = metadata["migrations_by_pool"]
    records_by_pool = build_records(db_path, eligible_by_pool, migrations_by_pool)
    all_records = [record for records in records_by_pool.values() for record in records]

    screen = [
        record_screen_summary(all_records, base_ok, "base_moderate_momentum_buy_pressure"),
        record_screen_summary(
            all_records, candidate_ok, "candidate_age18_bf60_moderate_momentum"
        ),
    ]

    store = SQLiteMarketStore(db_path, cache_pools=512, cache_pools_5m=2500)
    started = time.time()
    with redirect_stdout(sys.stderr):
        store.preload_for_simulation(list(eligible_by_pool))
    _log(f"store preload: {time.time() - started:.1f}s")

    baseline_signals = generate_signals(
        records_by_pool,
        migrations_by_pool,
        cooldown_minutes=120,
        cross_only=True,
    )
    variant_b_signals = generate_signals(
        records_by_pool,
        migrations_by_pool,
        cooldown_minutes=60,
        cross_only=False,
    )
    baseline_summary, baseline_result = summarize_result(
        "baseline_crossover_cd120_max_open2",
        baseline_signals,
        store,
        cfg,
        max_open=2,
    )
    variant_b_summary, variant_b_result = summarize_result(
        "variant_b_no_cross_cd60_max_open5",
        variant_b_signals,
        store,
        cfg,
        max_open=5,
    )

    delay_sensitivity = {}
    for label, signals, max_open, entry_delays, exit_delays in (
        (
            "baseline",
            baseline_signals,
            2,
            [1, 2, 5, 10, 15, 20, 30, 45, 60, 75, 90, 120, 180, 300],
            [2, 5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 300],
        ),
        (
            "variant_b",
            variant_b_signals,
            5,
            [1, 2, 5, 10, 15, 20, 30, 45, 60, 75, 90, 120, 180, 300, 600, 900, 1200, 1800],
            [2, 5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 300],
        ),
    ):
        entry_rows = []
        for delay in entry_delays:
            summary, _ = summarize_result(
                f"{label}_entry_{delay}s_exit_2s",
                signals,
                store,
                cfg,
                max_open=max_open,
                entry=float(delay),
                exit=2.0,
            )
            entry_rows.append(
                {
                    "entry_delay_seconds": delay,
                    "accepted_trades": summary["accepted_trades"],
                    "net_expectancy_sol": summary["net_expectancy_sol"],
                    "mean_return_fraction": summary["mean_return_fraction"],
                    "net_pnl_sol": summary["net_pnl_sol"],
                    "day_pnl_sol": summary["day_pnl_sol"],
                }
            )
        exit_rows = []
        for delay in exit_delays:
            summary, _ = summarize_result(
                f"{label}_entry_2s_exit_{delay}s",
                signals,
                store,
                cfg,
                max_open=max_open,
                entry=2.0,
                exit=float(delay),
            )
            exit_rows.append(
                {
                    "exit_delay_seconds": delay,
                    "accepted_trades": summary["accepted_trades"],
                    "net_expectancy_sol": summary["net_expectancy_sol"],
                    "mean_return_fraction": summary["mean_return_fraction"],
                    "net_pnl_sol": summary["net_pnl_sol"],
                }
            )
        delay_sensitivity[label] = {
            "entry_delay_rows": entry_rows,
            "exit_delay_rows": exit_rows,
        }

    capacity_sensitivity: dict[str, list[dict[str, Any]]] = {}
    for label, signals in (
        ("baseline", baseline_signals),
        ("variant_b", variant_b_signals),
    ):
        rows = []
        for max_open in (1, 2, 3, 4, 5, 8, 12):
            summary, _ = summarize_result(
                f"{label}_max_open_{max_open}",
                signals,
                store,
                cfg,
                max_open=max_open,
            )
            rows.append(
                {
                    "max_open_positions": max_open,
                    "accepted_trades": summary["accepted_trades"],
                    "pools_traded": summary["pools_traded"],
                    "net_expectancy_sol": summary["net_expectancy_sol"],
                    "net_pnl_sol": summary["net_pnl_sol"],
                    "pnl_excluding_top_3_pools": summary["pnl_excluding_top_3_pools"],
                    "day_pnl_sol": summary["day_pnl_sol"],
                }
            )
        capacity_sensitivity[label] = rows

    filter_sensitivity: list[dict[str, Any]] = []
    if not args.skip_grids:
        grid: list[dict[str, Any]] = []
        base_params = {
            "age_min": 18.0,
            "bf_min": 0.60,
            "r12_lo": 0.01,
            "r12_hi": 0.08,
            "nvalid_min": 22,
        }
        for age_min in (12.0, 15.0, 18.0, 20.0, 24.0, 30.0):
            grid.append({**base_params, "age_min": age_min})
        for bf_min in (0.55, 0.58, 0.59, 0.60, 0.61, 0.62, 0.65):
            grid.append({**base_params, "bf_min": bf_min})
        for r12_lo, r12_hi in (
            (0.0, 0.08),
            (0.005, 0.08),
            (0.01, 0.08),
            (0.015, 0.08),
            (0.01, 0.05),
            (0.01, 0.06),
            (0.01, 0.10),
            (0.02, 0.08),
        ):
            grid.append({**base_params, "r12_lo": r12_lo, "r12_hi": r12_hi})
        for nvalid_min in (18, 20, 21, 22, 23, 24):
            grid.append({**base_params, "nvalid_min": nvalid_min})
        for age_min, bf_min in (
            (12.0, 0.58),
            (12.0, 0.60),
            (12.0, 0.62),
            (18.0, 0.58),
            (18.0, 0.60),
            (18.0, 0.62),
            (24.0, 0.58),
            (24.0, 0.60),
            (24.0, 0.62),
        ):
            grid.append({**base_params, "age_min": age_min, "bf_min": bf_min})
        seen_params: set[tuple[Any, ...]] = set()
        for params in grid:
            key = tuple(params[name] for name in sorted(params))
            if key in seen_params:
                continue
            seen_params.add(key)
            signals = generate_signals(
                records_by_pool,
                migrations_by_pool,
                cooldown_minutes=120,
                cross_only=True,
                predicate=make_filter(**params),
                strategy_name="slow_accumulation_filter_sensitivity",
            )
            summary, _ = summarize_result(
                "filter_sensitivity", signals, store, cfg, max_open=2
            )
            filter_sensitivity.append(
                {
                    **params,
                    "signals": summary["signals"],
                    "accepted_trades": summary["accepted_trades"],
                    "pools_traded": summary["pools_traded"],
                    "win_rate": summary["win_rate"],
                    "net_expectancy_sol": summary["net_expectancy_sol"],
                    "net_pnl_sol": summary["net_pnl_sol"],
                    "pnl_excluding_top_3_trades": summary[
                        "pnl_excluding_top_3_trades"
                    ],
                    "pnl_excluding_top_3_pools": summary[
                        "pnl_excluding_top_3_pools"
                    ],
                    "day_pnl_sol": summary["day_pnl_sol"],
                }
            )

    exit_sensitivity: dict[str, list[dict[str, Any]]] = {
        "baseline": [],
        "variant_b": [],
    }
    if not args.skip_grids:
        for time_exit in (240, 360, 480, 600, 720):
            for trailing in (1.5, 2.0, 2.5, 3.0):
                for partial_r in (2.0, 999.0):
                    summary, _ = summarize_result(
                        f"baseline_t{time_exit}_tr{trailing}_pr{partial_r}",
                        baseline_signals,
                        store,
                        cfg,
                        max_open=2,
                        time_exit_minutes=time_exit,
                        trailing_multiplier=trailing,
                        partial_take_profit_r=partial_r,
                    )
                    exit_sensitivity["baseline"].append(
                        {
                            "time_exit_minutes": time_exit,
                            "trailing_multiplier": trailing,
                            "partial_take_profit_r": partial_r,
                            "accepted_trades": summary["accepted_trades"],
                            "net_expectancy_sol": summary["net_expectancy_sol"],
                            "net_pnl_sol": summary["net_pnl_sol"],
                            "day_pnl_sol": summary["day_pnl_sol"],
                        }
                    )
        for time_exit in (120, 180, 240, 300, 360, 480, 600, 720):
            for trailing in (1.5, 2.0, 2.5, 3.0, 4.0, 999.0):
                summary, _ = summarize_result(
                    f"variant_b_t{time_exit}_tr{trailing}",
                    variant_b_signals,
                    store,
                    cfg,
                    max_open=5,
                    time_exit_minutes=time_exit,
                    trailing_multiplier=trailing,
                )
                exit_sensitivity["variant_b"].append(
                    {
                        "time_exit_minutes": time_exit,
                        "trailing_multiplier": trailing,
                        "accepted_trades": summary["accepted_trades"],
                        "net_expectancy_sol": summary["net_expectancy_sol"],
                        "net_pnl_sol": summary["net_pnl_sol"],
                        "day_pnl_sol": summary["day_pnl_sol"],
                    }
                )

    random_entry = {}
    if not args.skip_random and args.random_seeds > 0:
        eligible, reference_prices = build_reference_prices(db_path, eligible_by_pool)
        random_entry["baseline"] = random_entry_benchmark(
            store=store,
            cfg=cfg,
            strategy_result=baseline_result,
            eligible=eligible,
            reference_prices=reference_prices,
            migrations_by_pool=migrations_by_pool,
            max_open=2,
            seeds=args.random_seeds,
        )
        random_entry["variant_b"] = random_entry_benchmark(
            store=store,
            cfg=cfg,
            strategy_result=variant_b_result,
            eligible=eligible,
            reference_prices=reference_prices,
            migrations_by_pool=migrations_by_pool,
            max_open=5,
            seeds=args.random_seeds,
        )
        random_entry["time_matched_baseline"] = time_matched_random_benchmark(
            store=store,
            cfg=cfg,
            strategy_result=baseline_result,
            eligible=eligible,
            reference_prices=reference_prices,
            migrations_by_pool=migrations_by_pool,
            max_open=2,
            seeds=args.random_seeds,
        )

    output = {
        "status": "exploratory_only_not_formal_validation_or_test",
        "window": {
            "start_hour": cfg["window"]["start_hour"],
            "end_hour": cfg["window"]["end_hour"],
            "start_ts": metadata["start_ts"],
            "end_ts": metadata["end_ts"],
        },
        "eligibility": metadata["eligibility_stats"],
        "eligible_pool_minutes": sum(len(v) for v in eligible_by_pool.values()),
        "eligible_pools": len(eligible_by_pool),
        "record_universe": {
            "records": len(all_records),
            "pools": len(records_by_pool),
        },
        "pattern_definition": {
            "feature_windows_5m_bars": {
                "r12": "12 completed 5m bars = 60-minute close-to-close return",
                "bf24": "buy / (buy + sell) volume over last 24 completed 5m bars = 120 minutes",
                "nvalid24": "count of valid 5m bars in last 24 completed bars = 120 minutes",
                "age_h": "hours since migration_ts",
            },
            "base_filter": {
                "r12_range": [0.01, 0.08],
                "nvalid24_min": 22,
                "bf24_min_exclusive": 0.55,
            },
            "candidate_filter": {
                "age_hours_min": 18,
                "bf24_min": 0.60,
                "inherits": "base_filter",
            },
            "signal_rule": (
                "5m completed bar close; stop reference = -15% (used for sizing and "
                "initial stop); prototype exits: 8h time exit, trailing 2.0x ATR on "
                "5m bars, partial take-profit disabled."
            ),
            "entry_and_exit_delays_prototype_seconds": [2, 2],
        },
        "record_screen": screen,
        "prototype_results": {
            "baseline": baseline_summary,
            "variant_b": variant_b_summary,
            "baseline_concentration": concentration_diagnostics(baseline_result),
            "variant_b_concentration": concentration_diagnostics(variant_b_result),
            "baseline_cluster_bootstrap": cluster_bootstrap(baseline_result),
            "variant_b_cluster_bootstrap": cluster_bootstrap(variant_b_result),
        },
        "delay_sensitivity": delay_sensitivity,
        "filter_threshold_sensitivity": filter_sensitivity,
        "capacity_sensitivity": capacity_sensitivity,
        "exit_sensitivity": exit_sensitivity,
        "random_entry_benchmark": random_entry,
        "approval_boundaries": {
            "formal_strategy_promotion": False,
            "stage1_full_acceptance": False,
            "extension_120h_coverage_approved": False,
            "extension_168h_status": "raw_materialization_only",
            "final_validation_test_partitions_touched": False,
            "frozen_thresholds_changed": False,
            "raw_normalized_candle_data_modified": False,
        },
    }
    print(json.dumps(output, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()

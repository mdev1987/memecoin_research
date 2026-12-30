#!/usr/bin/env python3
"""Run initial survival eligibility and exploratory 72-hour screening.

This script requires the validated 72-hour Stage 1 phase outputs. It is an
exploratory early-window screening exercise, not formal Stage 2/3 or final
Validation/Test evidence.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import random
import sqlite3
import statistics
import subprocess
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import yaml

from memecoin_research.backtest.benchmark import (
    build_random_entry_signal,
    collect_strategy_stop_distances,
    sample_stop_distance,
)
from memecoin_research.backtest.engine import EngineConfig, run_backtest
from memecoin_research.backtest.metrics import compute_metrics
from memecoin_research.backtest.store import SQLiteMarketStore
from memecoin_research.data.fetch import parse_hour_label
from memecoin_research.data.io import ZstdJsonlWriter
from memecoin_research.eligibility import SharedEligibilityEvaluator, first_warmup_ready_ts
from memecoin_research.execution.costs import CostModel
from memecoin_research.strategies.breakout_retest import generate_signals as breakout_signals
from memecoin_research.strategies.trend_pullback import generate_signals as trend_signals
from memecoin_research.strategies.volume_momentum import generate_signals as volume_signals
from memecoin_research.survival.analysis import (
    ALIVE,
    DEAD,
    HorizonObservation,
    classify_horizon,
    summarize_survival,
)
from memecoin_research.validation.bootstrap import cluster_bootstrap_mean
from memecoin_research.validation.reports import exploratory_gate_status

STRATEGIES = ("trend_pullback", "breakout_retest", "volume_momentum")
SEED_BASE = 20261229
_RANDOM_WORKER_STATE: dict[str, Any] | None = None


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _dump(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _git_provenance(repo: Path) -> dict[str, Any]:
    def run(*args: str) -> str | None:
        try:
            proc = subprocess.run(
                ["git", *args],
                cwd=repo,
                check=True,
                capture_output=True,
                text=True,
            )
        except (OSError, subprocess.CalledProcessError):
            return None
        return proc.stdout.strip()

    head = run("rev-parse", "HEAD")
    status = run("status", "--porcelain", "--untracked-files=no")
    clean = status == "" if status is not None else None
    return {
        "screening_code_commit": head,
        "screening_code_worktree_clean": clean,
        "screening_code_worktree_status": status,
        "current_repository_head": head,
        "current_repository_worktree_clean": clean,
        "current_repository_worktree_status": status,
    }


def _assert_data_gate(root: Path, hour_count: int) -> dict[str, Any]:
    reports = sorted((root / "data/reports/stage1_v1_2").glob("phase_candles_*.json"))
    if len(reports) != 1:
        raise SystemExit(f"expected one phase candle report, got {reports}")
    phase = _load_json(reports[0])
    validation = phase["validation"]
    expected = {
        "all_hour_reports_present": True,
        "all_interval_validations_passed": True,
        "continuous_carry_across_hours": True,
        "hour_count": hour_count,
        "hour_partitioned_output": True,
    }
    if validation != expected:
        raise SystemExit(f"72h candle validation not passing: {validation}")
    normalized = list((root / "data/normalized/stage1_v1_1").glob("*.jsonl.zst"))
    migrations = list((root / "data/reports/stage1_v1_1").glob("*.migrations.json"))
    if len(normalized) != hour_count or len(migrations) != hour_count:
        raise SystemExit("phase root does not contain complete normalized/migration hours")
    summary_path = root / "data/reports/stage1_v1_2/manifest_verification.json"
    manifest = _load_json(summary_path)
    if not manifest.get("all_verified"):
        raise SystemExit("archive manifest verification failed")
    return {
        "phase_report": str(reports[0].relative_to(root).as_posix()),
        "phase_validation": validation,
        "normalized_hours": len(normalized),
        "migration_reports": len(migrations),
        "archive_manifest_all_verified": True,
        "archives_verified": len(manifest["archives"]),
    }


def _survival_analysis(
    store: SQLiteMarketStore,
    connection: sqlite3.Connection,
    migrations: list[dict[str, Any]],
    cfg: dict[str, Any],
    start_ts: int,
    end_ts: int,
) -> dict[str, Any]:
    survival_cfg = cfg["survival"]
    horizons = [int(v) for v in survival_cfg["horizons_minutes"]]
    min_liq = float(survival_cfg["min_pool_wsol_sol"])
    min_vol = float(survival_cfg["min_window_volume_sol"])
    vol_window = int(survival_cfg["volume_window_minutes"]) * 60
    required_valid = int(cfg["universe"].get("warmup_5m_candles", 21))
    tokens: list[dict[str, Any]] = []
    for index, migration in enumerate(migrations):
        pool = migration["pool"]
        migration_ts = int(migration["migration_ts"])
        rows_1m = store.rows_1m(pool)
        starts = [int(r["bucket_start_epoch"]) for r in rows_1m]
        rows_5m = store.rows_5m(pool)
        warmup_ready_ts = first_warmup_ready_ts(
            rows_5m,
            migration_ts,
            required_valid=required_valid,
            interval_seconds=300,
        )
        horizons_out: dict[str, Any] = {}
        for minutes in horizons:
            eval_ts = migration_ts + minutes * 60
            coverage = eval_ts <= end_ts and _coverage_ok(rows_1m, starts, eval_ts)
            cursor = connection.execute(
                """
                SELECT side, quote_reserve, quote_delta FROM swaps
                WHERE pool = ? AND ts <= ?
                ORDER BY ts DESC, block DESC, tx_index DESC, ix_index DESC, inner_index DESC,
                         breakdown_index DESC LIMIT 1
                """,
                (pool, eval_ts),
            )
            row = cursor.fetchone()
            if row is not None:
                quote = float(row[1])
                delta = float(row[2])
                liquidity = quote + delta if row[0] == "buy" else max(0.0, quote - delta)
            else:
                liquidity = migration.get("opening_quote_reserve_sol")
            vol_cursor = connection.execute(
                "SELECT COALESCE(SUM(notional), 0.0) FROM swaps "
                "WHERE pool = ? AND ts > ? AND ts <= ?",
                (pool, eval_ts - vol_window, eval_ts),
            )
            volume = float(vol_cursor.fetchone()[0])
            status = classify_horizon(
                HorizonObservation(minutes, eval_ts, coverage, liquidity, volume),
                migration_ts=migration_ts,
                dataset_end_ts=end_ts,
                min_liquidity_sol=min_liq,
                min_volume_sol=min_vol,
            )
            horizons_out[f"{minutes}m"] = {
                "evaluation_ts": eval_ts,
                "status": status,
                "coverage_ok": bool(coverage),
                "liquidity_sol": liquidity,
                "trailing_volume_sol": volume,
            }
        valid_token = any(
            item["status"] in (ALIVE, DEAD) for item in horizons_out.values()
        )
        tokens.append(
            {
                "pool": pool,
                "mint": migration["mint"],
                "migration_ts": migration_ts,
                "source_hour": migration.get("source_hour"),
                "opening_quote_reserve_sol": migration.get("opening_quote_reserve_sol"),
                "warmup_ready_ts": warmup_ready_ts,
                "warmup_sufficient": warmup_ready_ts is not None,
                "valid_token": valid_token,
                "horizons": horizons_out,
            }
        )
        if (index + 1) % 250 == 0:
            print(f"survival {index + 1}/{len(migrations)} tokens", flush=True)
    summary = summarize_survival(tokens, horizons)
    return {
        "schema_version": "exploratory_72h_survival_v2",
        "pipeline": "stage1_v1_2",
        "status": "exploratory_initial_eligibility_not_final_stage2_gate",
        "policy": {
            "alive": (
                "pool WSOL liquidity >= min_pool_wsol_sol and trailing 30m "
                "valid volume >= min_window_volume_sol"
            ),
            "dead": "valid coverage but eligibility conditions fail",
            "unknown": "incomplete data coverage",
            "right_censored": "evaluation horizon exceeds dataset end",
            "warmup": (
                "21 valid completed 5m observations after migration; no_trade "
                "holds EMA without counting toward warm-up; missing resets the "
                "EMA window and requires 21 new valid observations"
            ),
            "horizons_minutes": horizons,
            "min_pool_wsol_sol": min_liq,
            "min_window_volume_sol": min_vol,
            "volume_window_minutes": int(survival_cfg["volume_window_minutes"]),
            "warmup_valid_5m_candles": required_valid,
        },
        "summary": summary,
        "tokens": tokens,
    }


def _coverage_ok(rows_1m: list[dict[str, Any]], starts: list[int], eval_ts: int) -> bool:
    bucket = (eval_ts // 60) * 60
    from bisect import bisect_left

    idx = bisect_left(starts, bucket)
    if idx >= len(rows_1m) or starts[idx] != bucket:
        return False
    if rows_1m[idx].get("status") == "missing":
        return False
    lo = bisect_left(starts, eval_ts - 1800)
    hi = bisect_left(starts, eval_ts - 60)
    for row in rows_1m[lo:hi]:
        if row.get("status") == "missing":
            return False
    return True


def _generate_all_signals(
    store: SQLiteMarketStore,
    migrations: list[dict[str, Any]],
    cfg: dict[str, Any],
    evaluator: SharedEligibilityEvaluator,
) -> dict[str, list[Any]]:
    signals: dict[str, list[Any]] = {name: [] for name in STRATEGIES}
    functions = {
        "trend_pullback": trend_signals,
        "breakout_retest": breakout_signals,
        "volume_momentum": volume_signals,
    }
    checker = evaluator.is_eligible
    for index, migration in enumerate(migrations):
        pool, mint = migration["pool"], migration["mint"]
        rows_1m = store.rows_1m(pool)
        rows_5m = store.rows_5m(pool)
        if len(rows_5m) < 21 or len(rows_1m) < 21:
            continue
        for name in STRATEGIES:
            signals[name].extend(
                functions[name](
                    pool,
                    mint,
                    rows_1m,
                    rows_5m,
                    cfg["strategies"][name],
                    eligibility_check=checker,
                )
            )
        if (index + 1) % 250 == 0:
            print(f"signals {index + 1}/{len(migrations)} pools", flush=True)
    return signals


def _engine_config(
    cfg: dict[str, Any], entry_delay: float, exit_delay: float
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
        max_open_positions=int(risk["max_open_positions"]),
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
        partial_take_profit_r=float(exits["partial_take_profit_r"]),
        partial_take_profit_fraction=float(exits["partial_take_profit_fraction"]),
        trailing_stop_multiplier=float(exits["trailing_stop_multiplier"]),
        trailing_stop_period=int(exits["trailing_stop_period"]),
        time_exit_seconds=int(exits["time_exit_minutes"]) * 60,
        emergency_liquidity_min_sol=float(exits["emergency_liquidity_min_sol"]),
        costs=costs,
    )


def _summary(values: list[float]) -> dict[str, Any]:
    if not values:
        return {
            "count": 0,
            "mean": 0.0,
            "min": 0.0,
            "p05": 0.0,
            "median": 0.0,
            "p95": 0.0,
            "max": 0.0,
            "positive_fraction": 0.0,
        }
    ordered = sorted(values)

    def percentile(p: float) -> float:
        index = round(p * (len(ordered) - 1))
        return ordered[index]

    return {
        "count": len(values),
        "mean": statistics.fmean(values),
        "min": ordered[0],
        "p05": percentile(0.05),
        "median": statistics.median(ordered),
        "p95": percentile(0.95),
        "max": ordered[-1],
        "positive_fraction": sum(1 for v in values if v > 0) / len(values),
    }


def _delay_label(value: float) -> str:
    return f"{int(value) if float(value).is_integer() else value}s"


def _cell_key(entry_delay: float, exit_delay: float) -> str:
    return f"entry_{_delay_label(entry_delay)}_exit_{_delay_label(exit_delay)}"


def _parse_delays(values: list[Any]) -> list[float]:
    result: list[float] = []
    for value in values:
        parsed = float(value)
        if parsed <= 0:
            raise SystemExit(f"delay must be positive, got {value!r}")
        result.append(parsed)
    if not result:
        raise SystemExit("delay list must not be empty")
    return result


def _run_random_benchmark_cell(
    *,
    strategy: str,
    entry_delay: float,
    exit_delay: float,
    target_accepted: int,
    strategy_expectancy_sol: float,
    stop_distances: list[float],
    eligible: list[tuple[int, str]],
    evaluator: SharedEligibilityEvaluator,
    mint_by_pool: dict[str, str],
    store: SQLiteMarketStore,
    cfg: dict[str, Any],
    seeds: int,
    cell_seed_base: int,
    price_series_cache: dict[str, tuple[list[int], list[float]]] | None = None,
) -> dict[str, Any]:
    engine_cfg = _engine_config(cfg, entry_delay, exit_delay)
    initial_capital = float(cfg["risk"]["initial_capital_sol"])
    n_eligible = len(eligible)
    max_candidates = min(n_eligible, max(target_accepted * 60, 200))

    def empty_stop_summary() -> dict[str, Any]:
        return {
            "source": "accepted strategy trades for this strategy/cell",
            "definition": "(entry_price - initial_stop_price) / entry_price",
            "count": 0,
            "min": 0.0,
            "p05": 0.0,
            "median": 0.0,
            "p95": 0.0,
            "max": 0.0,
            "mean": 0.0,
        }

    if target_accepted == 0:
        records = [
            {
                "seed": cell_seed_base + seed_index,
                "matched": True,
                "selected_opportunities": 0,
                "sampled_opportunities": 0,
                "valid_signals": 0,
                "accepted_trades": 0,
                "closed_trades": 0,
                "unresolved_trades": 0,
                "blocked_by_drawdown": False,
                "net_pnl_sol": 0.0,
                "net_expectancy_sol": 0.0,
            }
            for seed_index in range(seeds)
        ]
        return {
            "status": "completed",
            "seeds": seeds,
            "seed_base": cell_seed_base,
            "matched_trade_count": 0,
            "matched_seeds": seeds,
            "unmatched_seeds": 0,
            "matched_fraction": 1.0 if seeds else 0.0,
            "eligible_pool_minutes": n_eligible,
            "stop_distance_distribution": empty_stop_summary(),
            "pnl_sol_distribution": _summary([0.0] * seeds),
            "expectancy_sol_distribution": _summary([0.0] * seeds),
            "mean_return_distribution": _summary([0.0] * seeds),
            "max_drawdown_sol_distribution": _summary([0.0] * seeds),
            "max_realized_drawdown_sol_distribution": _summary([0.0] * seeds),
            "max_mtm_drawdown_sol_distribution": _summary([0.0] * seeds),
            "win_rate_distribution": _summary([0.0] * seeds),
            "accepted_trade_count_distribution": {
                "count": seeds,
                "mean": 0.0,
                "min": 0,
                "max": 0,
            },
            "strategy_expectancy_sol": strategy_expectancy_sol,
            "strategy_expectancy_percentile_vs_random": 0.0,
            "seed_records": records,
        }

    matched_pnls: list[float] = []
    matched_expectancies: list[float] = []
    matched_returns: list[float] = []
    matched_drawdowns: list[float] = []
    matched_realized_drawdowns: list[float] = []
    matched_mtm_drawdowns: list[float] = []
    matched_win_rates: list[float] = []
    matched_accepted_counts: list[float] = []
    records: list[dict[str, Any]] = []
    matched_seeds = 0

    for seed_index in range(seeds):
        seed = cell_seed_base + seed_index
        rng = random.Random(seed)
        used_indices: set[int] = set()
        sampled: dict[tuple[int, str], Any] = {}
        trade_cache: dict[Any, Any] = {}
        target_size = min(
            max_candidates,
            max(target_accepted * 10, target_accepted + 20, 1),
        )
        matched = False
        result: dict[str, Any] | None = None
        selected = 0
        valid_count = 0
        sampled_total = 0
        while True:
            while len(sampled) < target_size and len(used_indices) < n_eligible:
                while True:
                    index = rng.randrange(n_eligible)
                    if index not in used_indices:
                        used_indices.add(index)
                        break
                signal_ts, pool = eligible[index]
                reference_price = evaluator.reference_price_for(pool, signal_ts)
                signal = None
                if reference_price is not None:
                    stop_distance = sample_stop_distance(stop_distances, rng)
                    if stop_distance is not None:
                        signal = build_random_entry_signal(
                            pool=pool,
                            mint=mint_by_pool.get(pool, ""),
                            signal_ts=signal_ts,
                            rows_1m=None,
                            reference_price=reference_price,
                            stop_distance_fraction=stop_distance,
                            eligibility_check=evaluator.is_eligible,
                        )
                sampled[(signal_ts, pool)] = signal
            sampled_total = len(sampled)
            ordered_keys = sorted(sampled)
            rank_by_key = {key: i for i, key in enumerate(ordered_keys)}
            valid_signals = [
                sampled[key] for key in ordered_keys if sampled[key] is not None
            ]
            # Signals are already in the engine's canonical chronological
            # ordering (signal_ts, pool, constant reason). Stopping exactly at
            # the target-th accepted trade yields the chronological prefix of
            # this fixed sample whose accepted count is exactly the target.
            result = run_backtest(
                valid_signals,
                store,
                engine_cfg,
                trade_cache=trade_cache,
                max_accepted_trades=target_accepted,
                presorted=True,
            )
            accepted = len(result["trades"])
            if accepted == target_accepted:
                matched = True
                cutoff = result["trades"][-1]
                cutoff_key = (int(cutoff["signal_ts"]), cutoff["pool"])
                selected = rank_by_key[cutoff_key] + 1
                valid_count = int(result["signals_total"])
                break
            valid_count = int(result["signals_total"])
            selected = len(sampled)
            if result.get("blocked_by_drawdown"):
                # A latched drawdown block permanently rejects every later
                # signal, so expanding the eligible sample cannot increase the
                # accepted trade count to the target.
                break
            if len(sampled) >= n_eligible or target_size >= n_eligible:
                break
            target_size = min(n_eligible, max(target_size * 2, target_size + 1))
        assert result is not None
        accepted = len(result["trades"])
        closed = sum(1 for t in result["trades"] if t.get("status") == "closed")
        unresolved = sum(
            1 for t in result["trades"] if t.get("status") == "unresolved"
        )
        final_metrics = compute_metrics(
            result["trades"],
            result["rejections"],
            initial_capital_sol=initial_capital,
            signals_total=int(result["signals_total"]),
            delay_seconds=entry_delay,
            entry_delay_seconds=entry_delay,
            exit_delay_seconds=exit_delay,
            store=store,
            price_series_cache=price_series_cache,
        )
        record = {
            "seed": seed,
            "matched": matched,
            "selected_opportunities": selected,
            "sampled_opportunities": sampled_total,
            "valid_signals": valid_count,
            "accepted_trades": accepted,
            "closed_trades": closed,
            "unresolved_trades": unresolved,
            "blocked_by_drawdown": bool(result.get("blocked_by_drawdown")),
            "net_pnl_sol": final_metrics["net_pnl_sol"],
            "net_expectancy_sol": final_metrics["net_expectancy_sol"],
        }
        records.append(record)
        if matched:
            matched_seeds += 1
            matched_pnls.append(final_metrics["net_pnl_sol"])
            matched_expectancies.append(final_metrics["net_expectancy_sol"])
            matched_returns.append(final_metrics["mean_return_fraction"])
            matched_drawdowns.append(final_metrics["max_drawdown_sol"])
            matched_realized_drawdowns.append(
                final_metrics["max_realized_drawdown_sol"]
            )
            matched_mtm_drawdowns.append(final_metrics["max_mtm_drawdown_sol"])
            matched_win_rates.append(final_metrics["win_rate"])
            matched_accepted_counts.append(float(accepted))
        if (seed_index + 1) % 100 == 0:
            print(
                f"  {strategy} {_cell_key(entry_delay, exit_delay)} "
                f"seeds {seed_index + 1}/{seeds} matched={matched_seeds}",
                flush=True,
            )

    if stop_distances:
        sorted_distances = sorted(stop_distances)

        def _pct(p: float) -> float:
            return sorted_distances[round(p * (len(sorted_distances) - 1))]

        stop_summary = {
            "source": "accepted strategy trades for this strategy/cell",
            "definition": "(entry_price - initial_stop_price) / entry_price",
            "count": len(sorted_distances),
            "min": sorted_distances[0],
            "p05": _pct(0.05),
            "median": statistics.median(sorted_distances),
            "p95": _pct(0.95),
            "max": sorted_distances[-1],
            "mean": statistics.fmean(sorted_distances),
        }
    else:
        stop_summary = empty_stop_summary()
    accepted_distribution = (
        {
            "count": len(matched_accepted_counts),
            "mean": statistics.fmean(matched_accepted_counts),
            "min": int(min(matched_accepted_counts)),
            "max": int(max(matched_accepted_counts)),
        }
        if matched_accepted_counts
        else {"count": 0, "mean": 0.0, "min": 0, "max": 0}
    )
    return {
        "status": "completed",
        "seeds": seeds,
        "seed_base": cell_seed_base,
        "matched_trade_count": target_accepted,
        "matched_seeds": matched_seeds,
        "unmatched_seeds": seeds - matched_seeds,
        "matched_fraction": matched_seeds / seeds if seeds else 0.0,
        "eligible_pool_minutes": n_eligible,
        "stop_distance_distribution": stop_summary,
        "pnl_sol_distribution": _summary(matched_pnls),
        "expectancy_sol_distribution": _summary(matched_expectancies),
        "mean_return_distribution": _summary(matched_returns),
        "max_drawdown_sol_distribution": _summary(matched_drawdowns),
        "max_realized_drawdown_sol_distribution": _summary(
            matched_realized_drawdowns
        ),
        "max_mtm_drawdown_sol_distribution": _summary(matched_mtm_drawdowns),
        "win_rate_distribution": _summary(matched_win_rates),
        "accepted_trade_count_distribution": accepted_distribution,
        "strategy_expectancy_sol": strategy_expectancy_sol,
        "strategy_expectancy_percentile_vs_random": (
            sum(1 for v in matched_expectancies if v < strategy_expectancy_sol)
            / len(matched_expectancies)
            if matched_expectancies
            else 0.0
        ),
        "seed_records": records,
    }

def _run_random_cell_task(task: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    state = _RANDOM_WORKER_STATE
    if state is None:
        raise RuntimeError("random benchmark worker state not initialized")
    payload = _run_random_benchmark_cell(
        strategy=task["strategy"],
        entry_delay=float(task["entry_delay"]),
        exit_delay=float(task["exit_delay"]),
        target_accepted=int(task["target_accepted"]),
        strategy_expectancy_sol=float(task["strategy_expectancy_sol"]),
        stop_distances=task["stop_distances"],
        eligible=state["eligible"],
        evaluator=state["evaluator"],
        mint_by_pool=state["mint_by_pool"],
        store=state["store"],
        cfg=state["cfg"],
        seeds=int(task["seeds"]),
        cell_seed_base=int(task["cell_seed_base"]),
        price_series_cache=state["price_series_cache"],
    )
    return task["strategy"], task["cell"], payload


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default="experiments/stage1_phase_72h")
    parser.add_argument(
        "--analysis-dir",
        default="experiments/stage1_phase_72h/analysis/exploratory_72h",
    )
    parser.add_argument("--config", default="config/exploratory_72h.yaml")
    parser.add_argument("--random-seeds", type=int, default=None)
    parser.add_argument("--random-workers", type=int, default=None)
    parser.add_argument("--skip-random", action="store_true")
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[1]
    root = (
        (repo / args.root).resolve()
        if not Path(args.root).is_absolute()
        else Path(args.root)
    )
    analysis_dir = (
        (repo / args.analysis_dir).resolve()
        if not Path(args.analysis_dir).is_absolute()
        else Path(args.analysis_dir)
    )
    config_path = (
        Path(args.config) if Path(args.config).is_absolute() else repo / args.config
    )
    cfg = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    hour_count = int(cfg["window"]["hours"])
    gate = _assert_data_gate(root, hour_count)
    db_path = analysis_dir / "market.sqlite"
    migrations = _load_json(analysis_dir / "migrations.json")
    start_ts = parse_hour_label(cfg["window"]["start_hour"]).start_epoch
    end_ts = parse_hour_label(cfg["window"]["end_hour"]).start_epoch + 3600
    entry_delays = _parse_delays(cfg["execution"]["entry_delays_seconds"])
    exit_delays = _parse_delays(cfg["execution"]["exit_delays_seconds"])
    store = SQLiteMarketStore(db_path, cache_pools=512, cache_pools_5m=2500)
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    price_series_cache: dict[str, tuple[list[int], list[float]]] = {}
    try:
        evaluator = SharedEligibilityEvaluator(
            store=store,
            connection=connection,
            migrations=migrations,
            cfg=cfg,
            start_ts=start_ts,
            end_ts=end_ts,
        )
        print("running survival analysis", flush=True)
        survival = _survival_analysis(
            store, connection, migrations, cfg, start_ts, end_ts
        )
        _dump(analysis_dir / "reports/survival_analysis.json", survival)
        print(
            "survival summary",
            json.dumps(survival["summary"], sort_keys=True),
            flush=True,
        )

        print("generating strategy signals", flush=True)
        signals = _generate_all_signals(store, migrations, cfg, evaluator)
        signal_counts = {name: len(signals[name]) for name in STRATEGIES}
        print("signal counts", json.dumps(signal_counts, sort_keys=True), flush=True)
        print("computing shared eligibility universe", flush=True)
        eligibility_stats = evaluator.stats()
        _dump(analysis_dir / "reports/eligibility_stats.json", eligibility_stats)
        print("preloading compact simulation market data", flush=True)
        store.preload_for_simulation([m["pool"] for m in migrations])

        strategy_results: dict[str, Any] = {}
        strategy_trades_by_cell: dict[str, dict[str, list[dict[str, Any]]]] = {}
        trades_store: dict[str, list[dict[str, Any]]] = {}
        for strategy in STRATEGIES:
            strategy_results[strategy] = {}
            strategy_trades_by_cell[strategy] = {}
            for entry_delay in entry_delays:
                for exit_delay in exit_delays:
                    cell = _cell_key(entry_delay, exit_delay)
                    print(
                        f"backtest {strategy} entry={entry_delay} exit={exit_delay}",
                        flush=True,
                    )
                    cfg_engine = _engine_config(cfg, entry_delay, exit_delay)
                    result = run_backtest(signals[strategy], store, cfg_engine)
                    metrics = compute_metrics(
                        result["trades"],
                        result["rejections"],
                        initial_capital_sol=float(cfg["risk"]["initial_capital_sol"]),
                        signals_total=result["signals_total"],
                        delay_seconds=entry_delay,
                        entry_delay_seconds=entry_delay,
                        exit_delay_seconds=exit_delay,
                        store=store,
                        price_series_cache=price_series_cache,
                    )
                    bootstrap_pnl = cluster_bootstrap_mean(
                        result["trades"], value_key="pnl_sol"
                    )
                    bootstrap_ret = cluster_bootstrap_mean(
                        result["trades"], value_key="return_fraction"
                    )
                    trades_key = f"{strategy}_{cell}"
                    trades_store[trades_key] = result["trades"]
                    strategy_trades_by_cell[strategy][cell] = result["trades"]
                    strategy_results[strategy][cell] = {
                        "entry_delay_seconds": entry_delay,
                        "exit_delay_seconds": exit_delay,
                        "metrics": metrics,
                        "blocked_by_drawdown": result["blocked_by_drawdown"],
                        "final_realized_equity_sol": result[
                            "final_realized_equity_sol"
                        ],
                        "final_mtm_equity_sol": result["final_mtm_equity_sol"],
                        "peak_equity_sol": result["peak_equity_sol"],
                        "max_mtm_drawdown_sol_seen_by_risk": result[
                            "max_mtm_drawdown_sol_seen_by_risk"
                        ],
                        "max_realized_drawdown_sol_seen_by_risk": result[
                            "max_realized_drawdown_sol_seen_by_risk"
                        ],
                        "final_open_exposure_sol": result[
                            "final_open_exposure_sol"
                        ],
                        "cluster_bootstrap_pnl_sol": bootstrap_pnl,
                        "cluster_bootstrap_return_fraction": bootstrap_ret,
                        "rejections_sample": result["rejections"][:20],
                    }
                    print(
                        f"  trades={metrics['accepted_trades']} "
                        f"completed={metrics['completed_trades']} "
                        f"unresolved={metrics['unresolved_trades']} "
                        f"expectancy={metrics['net_expectancy_sol']:.8f}",
                        flush=True,
                    )

        random_results: dict[str, Any] = {}
        random_config = cfg["random_entry"]
        seeds = int(
            args.random_seeds
            if args.random_seeds is not None
            else random_config["seeds"]
        )
        if args.skip_random or seeds <= 0:
            random_results = {"status": "skipped"}
        else:
            eligible = evaluator.eligible_pool_minutes()
            print(f"random-entry eligible pool-minutes={len(eligible)}", flush=True)
            mint_by_pool = {m["pool"]: m["mint"] for m in migrations}
            tasks: list[dict[str, Any]] = []
            for strategy_index, strategy in enumerate(STRATEGIES):
                random_results[strategy] = {}
                for entry_index, entry_delay in enumerate(entry_delays):
                    for exit_index, exit_delay in enumerate(exit_delays):
                        cell = _cell_key(entry_delay, exit_delay)
                        metrics = strategy_results[strategy][cell]["metrics"]
                        target_accepted = int(metrics["accepted_trades"])
                        stop_distances = collect_strategy_stop_distances(
                            strategy_trades_by_cell[strategy][cell]
                        )
                        cell_index = entry_index * len(exit_delays) + exit_index
                        cell_seed_base = (
                            SEED_BASE
                            + strategy_index * 10_000_000
                            + cell_index * 100_000
                        )
                        tasks.append(
                            {
                                "strategy": strategy,
                                "cell": cell,
                                "entry_delay": entry_delay,
                                "exit_delay": exit_delay,
                                "target_accepted": target_accepted,
                                "strategy_expectancy_sol": float(
                                    metrics["net_expectancy_sol"]
                                ),
                                "stop_distances": stop_distances,
                                "seeds": seeds,
                                "cell_seed_base": cell_seed_base,
                            }
                        )
            workers = (
                int(args.random_workers)
                if args.random_workers is not None
                else min(8, os.cpu_count() or 1)
            )
            workers = max(1, min(workers, len(tasks) if tasks else 1))
            print(
                f"random-entry benchmark cells={len(tasks)} seeds={seeds} "
                f"workers={workers}",
                flush=True,
            )
            if workers == 1:
                for task in tasks:
                    print(
                        f"random-entry benchmark {task['strategy']} {task['cell']} "
                        f"matched_count={task['target_accepted']} seeds={seeds} "
                        f"stop_distance_samples={len(task['stop_distances'])}",
                        flush=True,
                    )
                    random_results[task["strategy"]][task["cell"]] = (
                        _run_random_benchmark_cell(
                            strategy=task["strategy"],
                            entry_delay=float(task["entry_delay"]),
                            exit_delay=float(task["exit_delay"]),
                            target_accepted=int(task["target_accepted"]),
                            strategy_expectancy_sol=float(
                                task["strategy_expectancy_sol"]
                            ),
                            stop_distances=task["stop_distances"],
                            eligible=eligible,
                            evaluator=evaluator,
                            mint_by_pool=mint_by_pool,
                            store=store,
                            cfg=cfg,
                            seeds=seeds,
                            cell_seed_base=int(task["cell_seed_base"]),
                            price_series_cache=price_series_cache,
                        )
                    )
            else:
                global _RANDOM_WORKER_STATE
                _RANDOM_WORKER_STATE = {
                    "eligible": eligible,
                    "evaluator": evaluator,
                    "mint_by_pool": mint_by_pool,
                    "store": store,
                    "cfg": cfg,
                    "price_series_cache": {},
                }
                context = multiprocessing.get_context("fork")
                with ProcessPoolExecutor(
                    max_workers=workers, mp_context=context
                ) as executor:
                    future_map = {
                        executor.submit(_run_random_cell_task, task): task
                        for task in tasks
                    }
                    for future in as_completed(future_map):
                        task = future_map[future]
                        strategy, cell, payload = future.result()
                        random_results[strategy][cell] = payload
                        print(
                            f"random-entry done {strategy} {cell} "
                            f"matched_seeds={payload.get('matched_seeds')}/"
                            f"{payload.get('seeds')}",
                            flush=True,
                        )

        # Save local trades for audit (compressed), removing stale prior cells.
        trades_dir = analysis_dir / "trades"
        trades_dir.mkdir(parents=True, exist_ok=True)
        for old in trades_dir.glob("*.jsonl.zst"):
            old.unlink()
        for key, trades in trades_store.items():
            with ZstdJsonlWriter(trades_dir / f"{key}.jsonl.zst") as writer:
                for trade in trades:
                    writer.write(trade)

        sample_counts = {
            "valid_tokens": survival["summary"]["valid_tokens"],
            "warmup_sufficient_tokens": survival["summary"][
                "warmup_sufficient_tokens"
            ],
        }
        report = {
            "schema_version": "exploratory_72h_screening_report_v3",
            "pipeline": "stage1_v1_2",
            "status": "exploratory_only_not_formal_validation_or_test",
            "provenance": _git_provenance(repo),
            "dataset_window": {
                "start_hour": cfg["window"]["start_hour"],
                "end_hour": cfg["window"]["end_hour"],
                "hours": hour_count,
                "start_ts": start_ts,
                "end_ts": end_ts,
            },
            "data_quality_gate": gate,
            "config_path": (
                config_path.relative_to(repo).as_posix()
                if repo in config_path.parents
                else str(config_path)
            ),
            "config_schema_version": cfg["schema_version"],
            "config_status": cfg["status"],
            "config": cfg,
            "delay_matrix": {
                "entry_delays_seconds": entry_delays,
                "exit_delays_seconds": exit_delays,
                "cells": [
                    {
                        "cell_key": _cell_key(entry_delay, exit_delay),
                        "entry_delay_seconds": entry_delay,
                        "exit_delay_seconds": exit_delay,
                    }
                    for entry_delay in entry_delays
                    for exit_delay in exit_delays
                ],
                "independent_entry_and_exit_delays": True,
                "cell_key_format": "entry_<entry_delay>s_exit_<exit_delay>s",
            },
            "stop_distance_definition": (
                "StopDistance is stop distance as a fraction of entry price: "
                "(entry_price - initial_stop_price) / entry_price"
            ),
            "risk_model": {
                "sizing_entry_price": "expected executable entry price from actual reserves/costs",
                "equity_valuation": "mark_to_market_including_open_positions",
                "drawdown_control_metric": "mark_to_market_equity_drawdown_from_actual_peak",
                "drawdown_peak": "highest actual portfolio equity including unrealized gains",
                "drawdown_limits": {
                    "max_portfolio_drawdown_fraction": float(
                        cfg["risk"]["max_portfolio_drawdown_fraction"]
                    ),
                    "max_portfolio_drawdown_sol": float(
                        cfg["risk"]["max_portfolio_drawdown_sol"]
                    ),
                },
                "existing_positions_after_breach": (
                    "not force-liquidated; existing open positions continue to follow "
                    "shared exits while all subsequent entries are blocked"
                ),
                "drawdown_includes_open_risk": True,
                "open_exposure_sol": (
                    "held position notional plus fixed and variable round-trip costs "
                    "reserved conservatively as worst-case loss"
                ),
                "drawdown_reports": ["realized", "mark_to_market"],
                "unresolved_policy": (
                    "written off conservatively to zero remaining value; included in "
                    "gross loss and win-rate denominator; separately visible"
                ),
            },
            "eligibility": eligibility_stats,
            "survival": {
                "status": survival["status"],
                "policy": survival["policy"],
                "summary": survival["summary"],
            },
            "signal_counts": signal_counts,
            "strategy_results": strategy_results,
            "random_entry_results": random_results,
            "exploratory_feasibility": exploratory_gate_status(sample_counts),
            "limitations": [
                "72-hour window is far below the 240-hour maximum and lies in "
                "early Train-equivalent time only.",
                "Initial Survival Analysis is an eligibility check, not the formal "
                "10-day Stage 2 gate.",
                "Exploratory screening does not touch final Validation/Test and "
                "cannot prove strategy performance.",
                "Minimum thresholds remain unchanged; formal acceptance requires full "
                "Stage 1 and 10-day feasibility.",
                "Reserve-based execution uses actual pre-trade reserves and explicit "
                "conservative fee/slippage assumptions.",
                "Unresolvable/failed exits are conservatively written off to zero remaining value.",
            ],
        }
        _dump(analysis_dir / "reports/exploratory_72h_report.json", report)
        print("wrote exploratory report", flush=True)
    finally:
        connection.close()
        store.close()


if __name__ == "__main__":
    main()

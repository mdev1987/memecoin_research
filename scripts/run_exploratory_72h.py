#!/usr/bin/env python3
"""Run initial survival eligibility and exploratory 72-hour screening.

This script requires the validated 72-hour Stage 1 phase outputs. It is an
exploratory early-window screening exercise, not formal Stage 2/3 or final
Validation/Test evidence.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
from pathlib import Path
from typing import Any

import yaml

from memecoin_research.backtest.benchmark import (
    build_random_entry_signal,
    sample_random_entry_times,
)
from memecoin_research.backtest.engine import EngineConfig, run_backtest
from memecoin_research.backtest.metrics import compute_metrics
from memecoin_research.backtest.store import SQLiteMarketStore
from memecoin_research.data.fetch import parse_hour_label
from memecoin_research.data.io import ZstdJsonlWriter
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


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _dump(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )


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


def _post_reserve(swap: dict[str, Any]) -> float:
    quote = float(swap["quote_reserve"])
    delta = float(swap["quote_delta"])
    if swap.get("side") == "buy":
        return quote + delta
    if swap.get("side") == "sell":
        return max(0.0, quote - delta)
    return quote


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
    tokens: list[dict[str, Any]] = []
    for index, migration in enumerate(migrations):
        pool = migration["pool"]
        migration_ts = int(migration["migration_ts"])
        rows_1m = store.rows_1m(pool)
        starts = [int(r["bucket_start_epoch"]) for r in rows_1m]
        rows_5m = store.rows_5m(pool)
        eligible_5m = [
            r
            for r in rows_5m
            if int(r["bucket_start_epoch"]) >= migration_ts
            and r.get("status") != "missing"
        ]
        warmup_ready_ts = (
            int(eligible_5m[20]["bucket_start_epoch"]) + 300 if len(eligible_5m) >= 21 else None
        )
        horizons_out: dict[str, Any] = {}
        for minutes in horizons:
            eval_ts = migration_ts + minutes * 60
            coverage = (
                eval_ts <= end_ts
                and _coverage_ok(rows_1m, starts, eval_ts)
            )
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
        "schema_version": "exploratory_72h_survival_v1",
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
            "warmup": "21 completed 5m candles after migration (EMA21 warm-up estimate)",
            "horizons_minutes": horizons,
            "min_pool_wsol_sol": min_liq,
            "min_window_volume_sol": min_vol,
            "volume_window_minutes": int(survival_cfg["volume_window_minutes"]),
        },
        "summary": summary,
        "tokens": tokens,
    }


def _generate_all_signals(
    store: SQLiteMarketStore,
    migrations: list[dict[str, Any]],
    cfg: dict[str, Any],
) -> dict[str, list[Any]]:
    signals: dict[str, list[Any]] = {name: [] for name in STRATEGIES}
    functions = {
        "trend_pullback": trend_signals,
        "breakout_retest": breakout_signals,
        "volume_momentum": volume_signals,
    }
    for index, migration in enumerate(migrations):
        pool, mint = migration["pool"], migration["mint"]
        rows_1m = store.rows_1m(pool)
        rows_5m = store.rows_5m(pool)
        if len(rows_5m) < 21 or len(rows_1m) < 21:
            continue
        for name in STRATEGIES:
            signals[name].extend(
                functions[name](pool, mint, rows_1m, rows_5m, cfg["strategies"][name])
            )
        if (index + 1) % 250 == 0:
            print(f"signals {index + 1}/{len(migrations)} pools", flush=True)
    return signals


def _engine_config(cfg: dict[str, Any], delay: float) -> EngineConfig:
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
        entry_delay_seconds=float(delay),
        exit_delay_seconds=float(delay),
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


def _eligible_random_entries(
    connection: sqlite3.Connection,
    store: SQLiteMarketStore,
    survival: dict[str, Any],
    cfg: dict[str, Any],
    start_ts: int,
    end_ts: int,
) -> list[tuple[int, str]]:
    universe = cfg["universe"]
    min_liq = float(universe["min_pool_wsol_sol"])
    min_vol = float(universe["min_window_volume_sol"])
    window = int(universe["volume_window_minutes"]) * 60
    max_signal_ts = end_ts - int(universe["max_signal_wait_before_end_seconds"])
    eligible: list[tuple[int, str]] = []
    tokens = survival["tokens"]
    for index, token in enumerate(tokens):
        pool = token["pool"]
        ready_ts = token.get("warmup_ready_ts")
        if ready_ts is None:
            continue
        rows = store.rows_1m(pool)
        if not rows:
            continue
        cursor = connection.execute(
            """
            SELECT ts, side, notional, quote_reserve, quote_delta FROM swaps
            WHERE pool = ? ORDER BY ts, block, tx_index, ix_index, inner_index, breakdown_index
            """,
            (pool,),
        )
        swaps = [
            (int(r[0]), r[1], float(r[2]), float(r[3]), float(r[4])) for r in cursor.fetchall()
        ]
        sidx = 0
        left = 0
        vol_sum = 0.0
        last_post = token.get("opening_quote_reserve_sol")
        for row in rows:
            if row.get("status") == "missing":
                continue
            ts = int(row["bucket_start_epoch"]) + 60
            if ts < ready_ts or ts > max_signal_ts:
                continue
            while sidx < len(swaps) and swaps[sidx][0] <= ts:
                _, side, notional, quote_res, delta = swaps[sidx]
                last_post = quote_res + delta if side == "buy" else max(0.0, quote_res - delta)
                vol_sum += notional
                sidx += 1
            while left < sidx and swaps[left][0] <= ts - window:
                vol_sum -= swaps[left][2]
                left += 1
            if last_post is not None and last_post >= min_liq and vol_sum >= min_vol:
                eligible.append((ts, pool))
        if (index + 1) % 250 == 0:
            print(f"random grid {index + 1}/{len(tokens)} tokens", flush=True)
    eligible.sort(key=lambda item: (item[0], item[1]))
    return eligible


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


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default="experiments/stage1_phase_72h")
    parser.add_argument(
        "--analysis-dir",
        default="experiments/stage1_phase_72h/analysis/exploratory_72h",
    )
    parser.add_argument("--config", default="config/exploratory_72h.yaml")
    parser.add_argument("--random-seeds", type=int, default=None)
    parser.add_argument("--skip-random", action="store_true")
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[1]
    root = (repo / args.root).resolve() if not Path(args.root).is_absolute() else Path(args.root)
    analysis_dir = (
        (repo / args.analysis_dir).resolve()
        if not Path(args.analysis_dir).is_absolute()
        else Path(args.analysis_dir)
    )
    config_path = Path(args.config) if Path(args.config).is_absolute() else repo / args.config
    cfg = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    hour_count = int(cfg["window"]["hours"])
    gate = _assert_data_gate(root, hour_count)
    db_path = analysis_dir / "market.sqlite"
    migrations = _load_json(analysis_dir / "migrations.json")
    start_ts = parse_hour_label(cfg["window"]["start_hour"]).start_epoch
    end_ts = parse_hour_label(cfg["window"]["end_hour"]).start_epoch + 3600
    store = SQLiteMarketStore(db_path)
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        print("running survival analysis", flush=True)
        survival = _survival_analysis(store, connection, migrations, cfg, start_ts, end_ts)
        _dump(analysis_dir / "reports/survival_analysis.json", survival)
        print("survival summary", json.dumps(survival["summary"], sort_keys=True), flush=True)

        print("generating strategy signals", flush=True)
        signals = _generate_all_signals(store, migrations, cfg)
        signal_counts = {name: len(signals[name]) for name in STRATEGIES}
        print("signal counts", json.dumps(signal_counts, sort_keys=True), flush=True)

        delays = [
            int(v) if float(v).is_integer() else float(v)
            for v in cfg["execution"]["entry_delays_seconds"]
        ]
        strategy_results: dict[str, Any] = {}
        trades_store: dict[str, list[dict[str, Any]]] = {}
        for strategy in STRATEGIES:
            strategy_results[strategy] = {}
            for delay in delays:
                print(f"backtest {strategy} delay={delay}", flush=True)
                cfg_engine = _engine_config(cfg, float(delay))
                result = run_backtest(signals[strategy], store, cfg_engine)
                metrics = compute_metrics(
                    result["trades"],
                    result["rejections"],
                    initial_capital_sol=float(cfg["risk"]["initial_capital_sol"]),
                    signals_total=result["signals_total"],
                    delay_seconds=float(delay),
                )
                bootstrap_pnl = cluster_bootstrap_mean(result["trades"], value_key="pnl_sol")
                bootstrap_ret = cluster_bootstrap_mean(
                    result["trades"], value_key="return_fraction"
                )
                key = f"{strategy}_{delay}s"
                trades_store[key] = result["trades"]
                strategy_results[strategy][f"{delay}s"] = {
                    "metrics": metrics,
                    "cluster_bootstrap_pnl_sol": bootstrap_pnl,
                    "cluster_bootstrap_return_fraction": bootstrap_ret,
                    "rejections_sample": result["rejections"][:20],
                }
                print(
                    f"  trades={metrics['accepted_trades']} "
                    f"completed={metrics['completed_trades']} "
                    f"expectancy={metrics['net_expectancy_sol']:.8f}",
                    flush=True,
                )

        random_results: dict[str, Any] = {}
        random_config = cfg["random_entry"]
        seeds = int(args.random_seeds if args.random_seeds is not None else random_config["seeds"])
        if args.skip_random or seeds <= 0:
            random_results = {"status": "skipped"}
        else:
            print("building eligible random-entry grid", flush=True)
            eligible = _eligible_random_entries(
                connection, store, survival, cfg, start_ts, end_ts
            )
            print(f"random-entry eligible pool-minutes={len(eligible)}", flush=True)
            signal_cache: dict[tuple[str, int], Any] = {}
            mint_by_pool = {m["pool"]: m["mint"] for m in migrations}
            stop_buffer = float(cfg["strategies"]["trend_pullback"]["stop_buffer_fraction"])
            random_cache: dict[tuple[float, int], dict[str, Any]] = {}
            for strategy in STRATEGIES:
                random_results[strategy] = {}
                for delay in delays:
                    metrics = strategy_results[strategy][f"{delay}s"]["metrics"]
                    matched_count = int(metrics["accepted_trades"])
                    cache_key = (float(delay), matched_count)
                    if cache_key in random_cache:
                        random_results[strategy][f"{delay}s"] = random_cache[cache_key]
                        continue
                    print(
                        f"random-entry benchmark delay={delay} "
                        f"matched_count={matched_count} seeds={seeds}",
                        flush=True,
                    )
                    pnls: list[float] = []
                    expectancies: list[float] = []
                    returns: list[float] = []
                    drawdowns: list[float] = []
                    win_rates: list[float] = []
                    for seed_index in range(seeds):
                        seed = SEED_BASE + int(delay) * 100000 + seed_index
                        picks = sample_random_entry_times(
                            eligible, count=matched_count, seed=seed
                        )
                        random_signals = []
                        for ts, pool in picks:
                            cache_key_sig = (pool, ts)
                            if cache_key_sig not in signal_cache:
                                signal_cache[cache_key_sig] = build_random_entry_signal(
                                    pool=pool,
                                    mint=mint_by_pool.get(pool, ""),
                                    signal_ts=ts,
                                    rows_1m=store.rows_1m(pool),
                                    stop_buffer_fraction=stop_buffer,
                                )
                            signal = signal_cache[cache_key_sig]
                            if signal is not None:
                                random_signals.append(signal)
                        cfg_engine = _engine_config(cfg, float(delay))
                        result = run_backtest(random_signals, store, cfg_engine)
                        metric = compute_metrics(
                            result["trades"],
                            result["rejections"],
                            initial_capital_sol=float(cfg["risk"]["initial_capital_sol"]),
                            signals_total=result["signals_total"],
                            delay_seconds=float(delay),
                        )
                        pnls.append(metric["net_pnl_sol"])
                        expectancies.append(metric["net_expectancy_sol"])
                        returns.append(metric["mean_return_fraction"])
                        drawdowns.append(metric["max_drawdown_sol"])
                        win_rates.append(metric["win_rate"])
                        if (seed_index + 1) % 100 == 0:
                            print(f"  seeds {seed_index + 1}/{seeds}", flush=True)
                    payload = {
                        "status": "completed",
                        "seeds": seeds,
                        "seed_base": SEED_BASE,
                        "matched_trade_count": matched_count,
                        "eligible_pool_minutes": len(eligible),
                        "pnl_sol_distribution": _summary(pnls),
                        "expectancy_sol_distribution": _summary(expectancies),
                        "mean_return_distribution": _summary(returns),
                        "max_drawdown_sol_distribution": _summary(drawdowns),
                        "win_rate_distribution": _summary(win_rates),
                        "strategy_expectancy_sol": metrics["net_expectancy_sol"],
                        "strategy_expectancy_percentile_vs_random": (
                            sum(1 for v in expectancies if v < metrics["net_expectancy_sol"])
                            / len(expectancies)
                            if expectancies
                            else 0.0
                        ),
                    }
                    random_cache[cache_key] = payload
                    random_results[strategy][f"{delay}s"] = payload

        # Save local trades for audit (compressed).
        trades_dir = analysis_dir / "trades"
        trades_dir.mkdir(parents=True, exist_ok=True)
        for key, trades in trades_store.items():
            with ZstdJsonlWriter(trades_dir / f"{key}.jsonl.zst") as writer:
                for trade in trades:
                    writer.write(trade)

        sample_counts = {
            "valid_tokens": survival["summary"]["valid_tokens"],
            "warmup_sufficient_tokens": survival["summary"]["warmup_sufficient_tokens"],
        }
        report = {
            "schema_version": "exploratory_72h_screening_report_v1",
            "pipeline": "stage1_v1_2",
            "status": "exploratory_only_not_formal_validation_or_test",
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

"""Chronological replay engine with shared exits and execution constraints."""
from __future__ import annotations

import math
from bisect import bisect_left
from dataclasses import dataclass
from typing import Any

from memecoin_research.execution.costs import CostModel
from memecoin_research.execution.simulator import simulate_buy, simulate_sell
from memecoin_research.risk.portfolio import PortfolioState
from memecoin_research.risk.position_sizing import position_size
from memecoin_research.strategies.base import Signal


@dataclass(frozen=True, slots=True)
class EngineConfig:
    initial_capital_sol: float
    max_open_positions: int
    max_order_size_sol: float
    max_risk_per_trade_fraction: float
    max_portfolio_drawdown_fraction: float
    max_portfolio_drawdown_sol: float
    min_pool_wsol_sol: float
    entry_delay_seconds: float
    exit_delay_seconds: float
    max_entry_wait_seconds: int
    max_exit_wait_seconds: int
    max_entry_chase_fraction: float
    max_pool_share_fraction: float
    partial_take_profit_r: float
    partial_take_profit_fraction: float
    trailing_stop_multiplier: float
    trailing_stop_period: int
    time_exit_seconds: int
    emergency_liquidity_min_sol: float
    costs: CostModel


def _first_swap(store: Any, pool: str, earliest: float, latest: float) -> dict[str, Any] | None:
    return store.first_swap_at_or_after(pool, int(math.ceil(earliest)), int(math.floor(latest)))


def _post_quote_reserve(swap: dict[str, Any]) -> float:
    quote = float(swap["quote_reserve"])
    delta = float(swap.get("quote_delta") or 0.0)
    side = swap.get("side")
    if side == "buy":
        return quote + delta
    if side == "sell":
        return max(0.0, quote - delta)
    return quote


def _find_exit_swap(
    swaps: list[dict[str, Any]],
    trigger_ts: int,
    delay: float,
    max_wait: int,
) -> dict[str, Any] | None:
    earliest = trigger_ts + int(math.ceil(delay))
    latest = earliest + max_wait
    timestamps = [int(s["ts"]) for s in swaps]
    index = bisect_left(timestamps, earliest)
    if index < len(swaps) and int(swaps[index]["ts"]) <= latest:
        return swaps[index]
    return None


def _new_trade_record(signal: Signal, cfg: EngineConfig) -> dict[str, Any]:
    return {
        "strategy": signal.strategy,
        "pool": signal.pool,
        "mint": signal.mint,
        "signal_ts": signal.signal_ts,
        "delay_seconds": cfg.entry_delay_seconds,
        "reference_price": signal.reference_price,
        "initial_stop_price": signal.stop_price,
        "reason": signal.reason,
        "status": "pending",
        "entry_ts": None,
        "entry_price": None,
        "entry_size_requested_sol": None,
        "entry_size_filled_sol": None,
        "entry_partial_fill": False,
        "entry_fee_sol": 0.0,
        "stop_price": signal.stop_price,
        "partial_taken": False,
        "partial_ts": None,
        "partial_proceeds_sol": 0.0,
        "exit_ts": None,
        "exit_price": None,
        "exit_reason": None,
        "exit_proceeds_sol": 0.0,
        "unresolved_exit": False,
        "tx_count": 0,
        "tx_fees_sol": 0.0,
        "pnl_sol": 0.0,
        "return_fraction": 0.0,
        "holding_seconds": 0,
    }


def _reject(record: dict[str, Any], status: str, reason: str) -> dict[str, Any]:
    record["status"] = status
    record["reason"] = reason
    return record


def run_backtest(
    signals: list[Signal],
    store: Any,
    cfg: EngineConfig,
) -> dict[str, Any]:
    ordered = sorted(signals, key=lambda s: (s.signal_ts, s.pool, s.reason))
    portfolio = PortfolioState(
        cfg.initial_capital_sol,
        cfg.max_open_positions,
        cfg.max_portfolio_drawdown_fraction,
        cfg.max_portfolio_drawdown_sol,
    )
    trades: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []
    open_trades: list[dict[str, Any]] = []

    def close_matured(current_ts: int) -> None:
        still_open = []
        for trade in open_trades:
            exit_ts = trade.get("exit_ts")
            if exit_ts is not None and exit_ts <= current_ts:
                portfolio.apply_realized_pnl(float(trade["pnl_sol"]))
                portfolio.open_count = max(0, portfolio.open_count - 1)
            else:
                still_open.append(trade)
        open_trades[:] = still_open

    for signal in ordered:
        close_matured(signal.signal_ts)
        can_open, reason = portfolio.can_open()
        if not can_open:
            rejections.append(
                {
                    "strategy": signal.strategy,
                    "pool": signal.pool,
                    "signal_ts": signal.signal_ts,
                    "delay_seconds": cfg.entry_delay_seconds,
                    "status": "rejected",
                    "reason": reason,
                }
            )
            continue
        if signal.stop_price <= 0 or signal.stop_price >= signal.reference_price:
            rejections.append(
                {
                    "strategy": signal.strategy,
                    "pool": signal.pool,
                    "signal_ts": signal.signal_ts,
                    "delay_seconds": cfg.entry_delay_seconds,
                    "status": "rejected",
                    "reason": "invalid_signal_stop",
                }
            )
            continue

        record = _new_trade_record(signal, cfg)
        entry_swap = _first_swap(
            store,
            signal.pool,
            signal.signal_ts + cfg.entry_delay_seconds,
            signal.signal_ts + cfg.entry_delay_seconds + cfg.max_entry_wait_seconds,
        )
        if entry_swap is None:
            rejections.append(_reject(record, "rejected", "entry_no_swap_within_wait"))
            continue
        stop_distance = (signal.reference_price - signal.stop_price) / signal.reference_price
        sizing = position_size(
            equity_sol=portfolio.equity_sol,
            stop_distance_fraction=stop_distance,
            max_order_size_sol=cfg.max_order_size_sol,
            max_risk_per_trade_fraction=cfg.max_risk_per_trade_fraction,
            fixed_round_trip_cost_sol=cfg.costs.fixed_round_trip_cost_sol,
            variable_round_trip_cost_fraction=cfg.costs.variable_round_trip_cost_fraction,
        )
        if not sizing.allowed:
            rejections.append(_reject(record, "rejected", f"sizing_{sizing.reason}"))
            continue
        buy = simulate_buy(
            requested_size_sol=sizing.size_sol,
            quote_reserve_sol=float(entry_swap["quote_reserve"]),
            token_reserve=float(entry_swap["token_reserve"]),
            costs=cfg.costs,
            max_pool_share_fraction=cfg.max_pool_share_fraction,
            min_pool_liquidity_sol=cfg.min_pool_wsol_sol,
        )
        if buy.failed:
            rejections.append(_reject(record, "failed_entry", buy.reason))
            continue
        if (
            buy.execution_price_sol <= signal.stop_price
            or buy.execution_price_sol
            > signal.reference_price * (1.0 + cfg.max_entry_chase_fraction)
        ):
            rejections.append(_reject(record, "canceled", "invalidated_during_delay"))
            continue

        entry_ts = int(entry_swap["ts"])
        entry_price = buy.execution_price_sol
        record.update(
            {
                "status": "open",
                "entry_ts": entry_ts,
                "entry_price": entry_price,
                "entry_size_requested_sol": buy.requested_size_sol,
                "entry_size_filled_sol": buy.filled_size_sol,
                "entry_partial_fill": buy.partial,
                "entry_fee_sol": cfg.costs.transaction_fee_sol,
                "stop_price": signal.stop_price,
                "tx_count": 1,
                "tx_fees_sol": cfg.costs.transaction_fee_sol,
            }
        )
        tokens_remaining = buy.tokens
        tokens_initial = buy.tokens
        initial_risk = entry_price - signal.stop_price
        if initial_risk <= 0:
            rejections.append(_reject(record, "canceled", "non_positive_entry_risk"))
            continue
        partial_target = entry_price + cfg.partial_take_profit_r * initial_risk
        time_limit_ts = entry_ts + cfg.time_exit_seconds
        window_end = time_limit_ts + cfg.max_exit_wait_seconds + int(cfg.exit_delay_seconds) + 5
        swaps = store.swaps_between(signal.pool, entry_ts + 1, window_end)
        rows_1m = store.rows_1m(signal.pool)
        rows_5m = store.rows_5m(signal.pool)
        atr_values = store.atr_5m_series(signal.pool)
        starts_1m = [int(row["bucket_start_epoch"]) for row in rows_1m]
        start_index = bisect_left(starts_1m, entry_ts)
        active_stop = signal.stop_price
        highest_high = entry_price
        last_5m_index = -1
        partial_attempted = False
        partial_proceeds = 0.0
        final_proceeds = 0.0
        final_exit_ts = None
        final_exit_price = None
        exit_reason = None
        unresolved = False
        last_swap_index = -1

        # Locate latest swap at or before entry for liquidity state.
        for idx, swap in enumerate(swaps):
            if int(swap["ts"]) <= entry_ts:
                last_swap_index = idx
            else:
                break

        exit_bar_index = start_index
        while exit_bar_index < len(rows_1m):
            bar = rows_1m[exit_bar_index]
            bar_end = int(bar["bucket_start_epoch"]) + 60
            if bar_end <= entry_ts:
                exit_bar_index += 1
                continue
            # Update completed 5m trailing state at or before this 1m bar end.
            while (
                last_5m_index + 1 < len(rows_5m)
                and int(rows_5m[last_5m_index + 1]["bucket_start_epoch"]) + 300 <= bar_end
            ):
                last_5m_index += 1
                if int(rows_5m[last_5m_index]["bucket_start_epoch"]) < entry_ts:
                    continue
                bar5 = rows_5m[last_5m_index]
                if bar5.get("high") is not None and bar5.get("status") != "missing":
                    highest_high = max(highest_high, float(bar5["high"]))
                atr_val = atr_values[last_5m_index]
                if atr_val is not None:
                    candidate = highest_high - cfg.trailing_stop_multiplier * float(atr_val)
                    if candidate > active_stop:
                        active_stop = candidate
            record["stop_price"] = active_stop
            status = bar.get("status")
            if status == "missing":
                trigger_ts = bar_end
                exit_reason = "missing_data_exit"
                swap = _find_exit_swap(
                    swaps, trigger_ts, cfg.exit_delay_seconds, cfg.max_exit_wait_seconds
                )
                if swap is None:
                    unresolved = True
                    final_exit_ts = trigger_ts
                    break
                sell = simulate_sell(
                    requested_tokens=tokens_remaining,
                    quote_reserve_sol=float(swap["quote_reserve"]),
                    token_reserve=float(swap["token_reserve"]),
                    costs=cfg.costs,
                    min_pool_liquidity_sol=cfg.min_pool_wsol_sol,
                )
                if sell.failed:
                    unresolved = True
                    final_exit_ts = int(swap["ts"])
                    break
                final_proceeds = sell.quote_sol
                final_exit_ts = int(swap["ts"])
                final_exit_price = sell.execution_price_sol
                record["tx_count"] += 1
                record["tx_fees_sol"] += cfg.costs.transaction_fee_sol
                break

            # Emergency liquidity: latest known post-trade quote reserve at bar end.
            while (
                last_swap_index + 1 < len(swaps)
                and int(swaps[last_swap_index + 1]["ts"]) <= bar_end
            ):
                last_swap_index += 1
            latest_swap = swaps[last_swap_index] if last_swap_index >= 0 else entry_swap
            liquidity_sol = _post_quote_reserve(latest_swap)
            emergency = liquidity_sol < cfg.emergency_liquidity_min_sol
            low = bar.get("low")
            high = bar.get("high")
            time_due = bar_end >= time_limit_ts
            stop_hit = low is not None and float(low) <= active_stop

            if time_due or emergency or stop_hit:
                if time_due:
                    trigger_ts = time_limit_ts
                    exit_reason = "time_exit"
                elif emergency:
                    trigger_ts = bar_end
                    exit_reason = "emergency_liquidity_exit"
                else:
                    trigger_ts = bar_end
                    exit_reason = "stop_loss"
                swap = _find_exit_swap(
                    swaps, trigger_ts, cfg.exit_delay_seconds, cfg.max_exit_wait_seconds
                )
                if swap is None:
                    unresolved = True
                    final_exit_ts = trigger_ts
                    break
                sell = simulate_sell(
                    requested_tokens=tokens_remaining,
                    quote_reserve_sol=float(swap["quote_reserve"]),
                    token_reserve=float(swap["token_reserve"]),
                    costs=cfg.costs,
                    min_pool_liquidity_sol=cfg.min_pool_wsol_sol,
                )
                if sell.failed:
                    unresolved = True
                    final_exit_ts = int(swap["ts"])
                    break
                final_proceeds = sell.quote_sol
                final_exit_ts = int(swap["ts"])
                final_exit_price = sell.execution_price_sol
                record["tx_count"] += 1
                record["tx_fees_sol"] += cfg.costs.transaction_fee_sol
                break

            if (
                not partial_attempted
                and high is not None
                and float(high) >= partial_target
            ):
                partial_attempted = True
                swap = _find_exit_swap(
                    swaps, bar_end, cfg.exit_delay_seconds, cfg.max_exit_wait_seconds
                )
                if swap is not None:
                    sell_tokens = tokens_remaining * cfg.partial_take_profit_fraction
                    sell = simulate_sell(
                        requested_tokens=sell_tokens,
                        quote_reserve_sol=float(swap["quote_reserve"]),
                        token_reserve=float(swap["token_reserve"]),
                        costs=cfg.costs,
                        min_pool_liquidity_sol=cfg.min_pool_wsol_sol,
                    )
                    if not sell.failed:
                        partial_proceeds += sell.quote_sol
                        tokens_remaining -= sell_tokens
                        record["partial_taken"] = True
                        record["partial_ts"] = int(swap["ts"])
                        record["partial_proceeds_sol"] = partial_proceeds
                        record["tx_count"] += 1
                        record["tx_fees_sol"] += cfg.costs.transaction_fee_sol
            exit_bar_index += 1

        if final_exit_ts is None and not unresolved:
            # No completed bar produced a trigger; conservative unresolved write-off.
            unresolved = True
            exit_reason = "dataset_end_unresolved"
            final_exit_ts = time_limit_ts

        pnl = partial_proceeds + final_proceeds - buy.filled_size_sol - record["tx_fees_sol"]
        holding = max(0, int(final_exit_ts) - entry_ts) if final_exit_ts is not None else 0
        record.update(
            {
                "status": "unresolved" if unresolved else "closed",
                "exit_ts": final_exit_ts,
                "exit_price": final_exit_price,
                "exit_reason": exit_reason,
                "exit_proceeds_sol": final_proceeds,
                "unresolved_exit": unresolved,
                "pnl_sol": pnl,
                "return_fraction": pnl / buy.filled_size_sol if buy.filled_size_sol > 0 else 0.0,
                "holding_seconds": holding,
                "tokens_initial": tokens_initial,
                "tokens_remaining": tokens_remaining,
            }
        )
        trades.append(record)
        open_trades.append(record)
        portfolio.open_count += 1

    for trade in open_trades:
        if trade.get("exit_ts") is not None:
            portfolio.apply_realized_pnl(float(trade["pnl_sol"]))
            portfolio.open_count = max(0, portfolio.open_count - 1)

    return {
        "strategy": ordered[0].strategy if ordered else None,
        "delay_seconds": cfg.entry_delay_seconds,
        "signals_total": len(ordered),
        "trades": trades,
        "rejections": rejections,
        "final_realized_equity_sol": portfolio.equity_sol,
        "blocked_by_drawdown": portfolio.blocked_by_drawdown,
    }

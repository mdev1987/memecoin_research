"""Net expectancy, profit factor, drawdown, holding time, and latency metrics."""
from __future__ import annotations

import math
from bisect import bisect_right
from typing import Any


def _group_realized_curve(
    trades: list[dict[str, Any]],
    initial_capital_sol: float,
) -> tuple[float, float]:
    events: dict[int, float] = {}
    for trade in trades:
        exit_ts = trade.get("exit_ts")
        if exit_ts is None:
            continue
        ts = int(exit_ts)
        events[ts] = events.get(ts, 0.0) + float(trade.get("pnl_sol", 0.0))
    equity = float(initial_capital_sol)
    peak = equity
    max_dd = 0.0
    max_dd_fraction = 0.0
    for ts in sorted(events):
        equity += events[ts]
        peak = max(peak, equity)
        dd = peak - equity
        max_dd = max(max_dd, dd)
        if peak > 0:
            max_dd_fraction = max(max_dd_fraction, dd / peak)
    return max_dd, max_dd_fraction


def _compute_mtm_drawdown(
    trades: list[dict[str, Any]],
    store: Any | None,
    initial_capital_sol: float,
    price_series_cache: dict[str, tuple[list[int], list[float]]] | None = None,
) -> tuple[float, float]:
    """Compute realized portfolio equity marked to 1m closes.

    A trade's open position is marked to the latest available 1m close at each
    price event; cash flows (entry, optional partial sale, final exit/write-off)
    and transaction fees are applied at their event timestamps.
    """
    if not trades:
        return 0.0, 0.0
    if price_series_cache is None:
        price_series_cache = {}

    def price_series(pool: str) -> tuple[Any, Any]:
        cached = price_series_cache.get(pool)
        if cached is not None:
            return cached
        if store is not None and hasattr(store, "price_series_arrays"):
            compact = store.price_series_arrays(pool)
            if compact is not None:
                price_series_cache[pool] = compact
                return compact
        starts: list[int] = []
        closes: list[float] = []
        if store is not None:
            rows = store.rows_1m(pool)
            for row in rows:
                close = row.get("close")
                if row.get("status") == "missing" or close is None:
                    continue
                starts.append(int(row["bucket_start_epoch"]) + 60)
                closes.append(float(close))
        price_series_cache[pool] = (starts, closes)
        return starts, closes

    def mark_at(pool: str, ts: int, fallback: float) -> float:
        starts, closes = price_series(pool)
        if not starts:
            return fallback
        index = bisect_right(starts, ts) - 1
        if index < 0:
            return fallback
        return closes[index]

    price_events: dict[int, list[tuple[str, float]]] = {}
    flow_events: dict[int, list[dict[str, Any]]] = {}
    for trade in trades:
        entry_ts = trade.get("entry_ts")
        exit_ts = trade.get("exit_ts")
        if entry_ts is None or exit_ts is None:
            continue
        entry_ts = int(entry_ts)
        exit_ts = int(exit_ts)
        filled = float(trade.get("entry_size_filled_sol") or 0.0)
        entry_fee = float(trade.get("entry_fee_sol") or 0.0)
        total_fees = float(trade.get("tx_fees_sol") or 0.0)
        partial_taken = bool(trade.get("partial_taken"))
        partial_ts = trade.get("partial_ts")
        partial_proceeds = float(trade.get("partial_proceeds_sol") or 0.0)
        exit_proceeds = float(trade.get("exit_proceeds_sol") or 0.0)
        tokens_initial = float(trade.get("tokens_initial") or 0.0)
        tokens_remaining = float(trade.get("tokens_remaining") or tokens_initial)
        status = trade.get("status")
        remaining_fees = max(0.0, total_fees - entry_fee)
        partial_fee = 0.0
        if partial_taken and partial_ts is not None:
            partial_fee = min(entry_fee, remaining_fees)
            remaining_fees = max(0.0, remaining_fees - partial_fee)
        final_fee = remaining_fees
        entry_event = {
            "kind": "entry",
            "pool": trade["pool"],
            "tokens_initial": tokens_initial,
            "filled": filled,
            "entry_fee": entry_fee,
            "entry_price": float(trade.get("entry_price") or 0.0),
        }
        flow_events.setdefault(entry_ts, []).append(entry_event)
        if partial_taken and partial_ts is not None:
            flow_events.setdefault(int(partial_ts), []).append(
                {
                    "kind": "partial",
                    "pool": trade["pool"],
                    "tokens_reduction": max(0.0, tokens_initial - tokens_remaining),
                    "cash": partial_proceeds - partial_fee,
                }
            )
        flow_events.setdefault(exit_ts, []).append(
            {
                "kind": "exit",
                "pool": trade["pool"],
                "tokens_reduction": tokens_remaining,
                "cash": (exit_proceeds if status == "closed" else 0.0) - final_fee,
            }
        )
        starts, closes = price_series(trade["pool"])
        if starts:
            left = bisect_right(starts, entry_ts)
            right = bisect_right(starts, exit_ts)
            for index in range(left, right):
                price_events.setdefault(starts[index], []).append(
                    (trade["pool"], closes[index])
                )

    all_timestamps = sorted(set(price_events) | set(flow_events))
    cash = float(initial_capital_sol)
    # Portfolio position value is tracked incrementally by pool.
    pool_tokens: dict[str, float] = {}
    pool_mark: dict[str, float] = {}
    position_value = 0.0
    peak = float(initial_capital_sol)
    max_dd = 0.0
    max_dd_fraction = 0.0
    for ts in all_timestamps:
        # Price closes are known before/at management at this timestamp.
        for pool, close in price_events.get(ts, []):
            previous_mark = pool_mark.get(pool)
            tokens = pool_tokens.get(pool, 0.0)
            if previous_mark is None:
                pool_mark[pool] = close
            elif tokens:
                position_value += tokens * (close - previous_mark)
                pool_mark[pool] = close
            else:
                pool_mark[pool] = close
        for event in flow_events.get(ts, []):
            pool = event["pool"]
            kind = event["kind"]
            if kind == "entry":
                tokens = event["tokens_initial"]
                mark = mark_at(pool, ts, event["entry_price"])
                previous_mark = pool_mark.get(pool)
                existing_tokens = pool_tokens.get(pool, 0.0)
                if previous_mark is not None and existing_tokens:
                    position_value += existing_tokens * (mark - previous_mark)
                pool_mark[pool] = mark
                pool_tokens[pool] = existing_tokens + tokens
                position_value += tokens * mark
                cash -= event["filled"] + event["entry_fee"]
            elif kind == "partial":
                tokens = event["tokens_reduction"]
                pool_tokens[pool] = max(0.0, pool_tokens.get(pool, 0.0) - tokens)
                position_value -= tokens * pool_mark.get(pool, 0.0)
                cash += event["cash"]
            elif kind == "exit":
                tokens = event["tokens_reduction"]
                pool_tokens[pool] = max(0.0, pool_tokens.get(pool, 0.0) - tokens)
                position_value -= tokens * pool_mark.get(pool, 0.0)
                cash += event["cash"]
        equity = cash + position_value
        peak = max(peak, equity)
        dd = peak - equity
        max_dd = max(max_dd, dd)
        if peak > 0:
            max_dd_fraction = max(max_dd_fraction, dd / peak)
    return max_dd, max_dd_fraction


def compute_metrics(
    trades: list[dict[str, Any]],
    rejections: list[dict[str, Any]],
    *,
    initial_capital_sol: float,
    signals_total: int,
    delay_seconds: float,
    store: Any | None = None,
    entry_delay_seconds: float | None = None,
    exit_delay_seconds: float | None = None,
    price_series_cache: dict[str, tuple[list[int], list[float]]] | None = None,
) -> dict[str, Any]:
    completed = [t for t in trades if t.get("status") == "closed"]
    unresolved = [t for t in trades if t.get("status") == "unresolved"]
    pnls = [float(t["pnl_sol"]) for t in trades]
    completed_pnls = [float(t["pnl_sol"]) for t in completed]
    unresolved_pnls = [float(t["pnl_sol"]) for t in unresolved]
    wins = [p for p in completed_pnls if p > 0]
    completed_losses = [p for p in completed_pnls if p < 0]
    gross_profit = sum(wins)
    # Conservative write-off policy: unresolved trades never count as wins and
    # their write-off losses are included in gross loss and win-rate denominator.
    unresolved_losses = [max(0.0, -p) for p in unresolved_pnls]
    unresolved_gross_loss = sum(unresolved_losses)
    completed_gross_loss = -sum(completed_losses)
    gross_loss = completed_gross_loss + unresolved_gross_loss
    profit_factor = (
        gross_profit / gross_loss
        if gross_loss > 0
        else (math.inf if gross_profit > 0 else 0.0)
    )
    loss_outcomes = len(completed) - len(wins) + len(unresolved)
    win_rate_denominator = len(completed) + len(unresolved)
    win_rate = len(wins) / win_rate_denominator if win_rate_denominator else 0.0
    completed_win_rate = len(wins) / len(completed) if completed else 0.0
    realized_dd, realized_dd_fraction = _group_realized_curve(
        trades, initial_capital_sol
    )
    mtm_dd, mtm_dd_fraction = _compute_mtm_drawdown(
        trades, store, initial_capital_sol, price_series_cache
    )
    total_pnl = sum(pnls)
    count = len(trades)
    rejection_reasons: dict[str, int] = {}
    for item in rejections:
        key = str(item.get("reason") or "unknown")
        rejection_reasons[key] = rejection_reasons.get(key, 0) + 1
    return {
        "delay_seconds": delay_seconds,
        "entry_delay_seconds": (
            float(entry_delay_seconds)
            if entry_delay_seconds is not None
            else float(delay_seconds)
        ),
        "exit_delay_seconds": (
            float(exit_delay_seconds)
            if exit_delay_seconds is not None
            else float(delay_seconds)
        ),
        "signals_total": signals_total,
        "accepted_trades": count,
        "completed_trades": len(completed),
        "unresolved_trades": len(unresolved),
        "rejected_or_canceled_signals": len(rejections),
        "rejection_reason_counts": dict(sorted(rejection_reasons.items())),
        "partial_fill_entries": sum(1 for t in trades if t.get("entry_partial_fill")),
        "partial_take_profits": sum(1 for t in trades if t.get("partial_taken")),
        "net_pnl_sol": total_pnl,
        "completed_net_pnl_sol": sum(completed_pnls),
        "unresolved_net_pnl_sol": sum(unresolved_pnls),
        "net_expectancy_sol": total_pnl / count if count else 0.0,
        "mean_return_fraction": (
            sum(float(t["return_fraction"]) for t in trades) / count if count else 0.0
        ),
        # Conservative win rate counts unresolved write-offs in the denominator
        # as non-wins; completed-only win rate remains separately visible.
        "win_rate": win_rate,
        "completed_win_rate": completed_win_rate,
        "win_rate_denominator": win_rate_denominator,
        "loss_outcomes": loss_outcomes,
        "profit_factor": profit_factor if math.isfinite(profit_factor) else None,
        "profit_factor_infinite": math.isinf(profit_factor),
        "gross_profit_sol": gross_profit,
        "gross_loss_sol": gross_loss,
        "completed_gross_loss_sol": completed_gross_loss,
        "unresolved_gross_loss_sol": unresolved_gross_loss,
        # Backwards-compatible max_drawdown_* now reports the binding
        # Mark-to-Market drawdown; realized drawdown is separately reported.
        "max_drawdown_sol": mtm_dd,
        "max_drawdown_fraction": mtm_dd_fraction,
        "max_mtm_drawdown_sol": mtm_dd,
        "max_mtm_drawdown_fraction": mtm_dd_fraction,
        "max_realized_drawdown_sol": realized_dd,
        "max_realized_drawdown_fraction": realized_dd_fraction,
        "final_realized_equity_sol": initial_capital_sol + total_pnl,
        "average_holding_seconds": (
            sum(int(t["holding_seconds"]) for t in trades) / count if count else 0.0
        ),
        "avg_entry_price_deterioration_fraction": (
            sum(
                (float(t["entry_price"]) / float(t["reference_price"]) - 1.0)
                for t in trades
                if t.get("entry_price") and t.get("reference_price")
            )
            / count
            if count
            else 0.0
        ),
        "exit_reason_counts": _count_by(trades, "exit_reason"),
    }


def _count_by(items: list[dict[str, Any]], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        value = str(item.get(key))
        counts[value] = counts.get(value, 0) + 1
    return dict(sorted(counts.items()))

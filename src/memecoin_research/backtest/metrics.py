"""Net expectancy, profit factor, drawdown, holding time, and latency metrics."""
from __future__ import annotations

import math
from typing import Any


def compute_metrics(
    trades: list[dict[str, Any]],
    rejections: list[dict[str, Any]],
    *,
    initial_capital_sol: float,
    signals_total: int,
    delay_seconds: float,
) -> dict[str, Any]:
    completed = [t for t in trades if t.get("status") == "closed"]
    unresolved = [t for t in trades if t.get("status") == "unresolved"]
    pnls = [float(t["pnl_sol"]) for t in trades]
    completed_pnls = [float(t["pnl_sol"]) for t in completed]
    wins = [p for p in completed_pnls if p > 0]
    losses = [p for p in completed_pnls if p < 0]
    gross_profit = sum(wins)
    gross_loss = -sum(losses)
    profit_factor = (
        gross_profit / gross_loss
        if gross_loss > 0
        else (math.inf if gross_profit > 0 else 0.0)
    )
    # Realized equity curve ordered by final exit timestamp.
    curve = sorted(
        (int(t["exit_ts"]), float(t["pnl_sol"]))
        for t in trades
        if t.get("exit_ts") is not None
    )
    equity = initial_capital_sol
    peak = equity
    max_dd = 0.0
    max_dd_fraction = 0.0
    for _, pnl in curve:
        equity += pnl
        peak = max(peak, equity)
        dd = peak - equity
        max_dd = max(max_dd, dd)
        if peak > 0:
            max_dd_fraction = max(max_dd_fraction, dd / peak)
    total_pnl = sum(pnls)
    count = len(trades)
    rejection_reasons: dict[str, int] = {}
    for item in rejections:
        key = str(item.get("reason") or "unknown")
        rejection_reasons[key] = rejection_reasons.get(key, 0) + 1
    return {
        "delay_seconds": delay_seconds,
        "signals_total": signals_total,
        "accepted_trades": count,
        "completed_trades": len(completed),
        "unresolved_trades": len(unresolved),
        "rejected_or_canceled_signals": len(rejections),
        "rejection_reason_counts": dict(sorted(rejection_reasons.items())),
        "partial_fill_entries": sum(1 for t in trades if t.get("entry_partial_fill")),
        "partial_take_profits": sum(1 for t in trades if t.get("partial_taken")),
        "net_pnl_sol": total_pnl,
        "net_expectancy_sol": total_pnl / count if count else 0.0,
        "mean_return_fraction": (
            sum(float(t["return_fraction"]) for t in trades) / count if count else 0.0
        ),
        "win_rate": len(wins) / len(completed) if completed else 0.0,
        "profit_factor": profit_factor if math.isfinite(profit_factor) else None,
        "profit_factor_infinite": math.isinf(profit_factor),
        "gross_profit_sol": gross_profit,
        "gross_loss_sol": gross_loss,
        "max_drawdown_sol": max_dd,
        "max_drawdown_fraction": max_dd_fraction,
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

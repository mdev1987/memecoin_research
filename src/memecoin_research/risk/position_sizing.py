"""Risk-based position sizing formula and constraints."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SizingResult:
    size_sol: float
    raw_size_sol: float
    capped_by_max_order: bool
    allowed: bool
    reason: str


def position_size(
    *,
    equity_sol: float,
    stop_distance_fraction: float,
    max_order_size_sol: float,
    max_risk_per_trade_fraction: float,
    fixed_round_trip_cost_sol: float,
    variable_round_trip_cost_fraction: float,
) -> SizingResult:
    numerator = max_risk_per_trade_fraction * equity_sol - fixed_round_trip_cost_sol
    denominator = stop_distance_fraction + variable_round_trip_cost_fraction
    if numerator <= 0 or denominator <= 0:
        return SizingResult(0.0, 0.0, False, False, "non_positive_risk_budget_or_stop")
    raw = numerator / denominator
    if raw <= 0:
        return SizingResult(0.0, raw, False, False, "non_positive_raw_size")
    size = min(max_order_size_sol, raw)
    return SizingResult(size, raw, raw > max_order_size_sol, True, "ok")

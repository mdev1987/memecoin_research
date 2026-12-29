"""Fees, slippage, price impact, priority fees, and tips."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CostModel:
    buy_fee_fraction: float
    sell_fee_fraction: float
    slippage_fraction: float
    priority_fee_sol: float
    tip_sol: float

    @property
    def transaction_fee_sol(self) -> float:
        return self.priority_fee_sol + self.tip_sol

    @property
    def fixed_round_trip_cost_sol(self) -> float:
        return 2.0 * self.transaction_fee_sol

    @property
    def variable_round_trip_cost_fraction(self) -> float:
        return (
            2.0 * self.buy_fee_fraction
            if self.buy_fee_fraction == self.sell_fee_fraction
            else self.buy_fee_fraction + self.sell_fee_fraction
        ) + 2.0 * self.slippage_fraction

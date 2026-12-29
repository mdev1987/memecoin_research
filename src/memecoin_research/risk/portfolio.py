"""Portfolio exposure, open-position, and realized-drawdown controls."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class PortfolioState:
    initial_capital_sol: float
    max_open_positions: int
    max_drawdown_fraction: float
    max_drawdown_sol: float
    realized_equity_sol: float | None = None
    peak_equity_sol: float | None = None
    open_count: int = 0
    blocked_by_drawdown: bool = False

    def __post_init__(self) -> None:
        if self.realized_equity_sol is None:
            self.realized_equity_sol = self.initial_capital_sol
        if self.peak_equity_sol is None:
            self.peak_equity_sol = self.initial_capital_sol

    @property
    def equity_sol(self) -> float:
        return float(self.realized_equity_sol)

    @property
    def drawdown_sol(self) -> float:
        return float(self.peak_equity_sol) - float(self.realized_equity_sol)

    @property
    def drawdown_fraction(self) -> float:
        if self.peak_equity_sol <= 0:
            return 0.0
        return self.drawdown_sol / float(self.peak_equity_sol)

    def can_open(self) -> tuple[bool, str]:
        if self.blocked_by_drawdown:
            return False, "drawdown_limit"
        if self.open_count >= self.max_open_positions:
            return False, "max_open_positions"
        if (
            self.drawdown_sol >= self.max_drawdown_sol
            or self.drawdown_fraction >= self.max_drawdown_fraction
        ):
            self.blocked_by_drawdown = True
            return False, "drawdown_limit"
        return True, "ok"

    def apply_realized_pnl(self, pnl_sol: float) -> None:
        self.realized_equity_sol = float(self.realized_equity_sol) + pnl_sol
        self.peak_equity_sol = max(float(self.peak_equity_sol), float(self.realized_equity_sol))
        if (
            self.drawdown_sol >= self.max_drawdown_sol
            or self.drawdown_fraction >= self.max_drawdown_fraction
        ):
            self.blocked_by_drawdown = True

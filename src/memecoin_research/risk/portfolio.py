"""Portfolio exposure, open-position, and mark-to-market drawdown controls."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class PortfolioState:
    initial_capital_sol: float
    max_open_positions: int
    max_drawdown_fraction: float
    max_drawdown_sol: float
    realized_equity_sol: float | None = None
    mtm_equity_sol: float | None = None
    peak_equity_sol: float | None = None
    realized_peak_equity_sol: float | None = None
    open_count: int = 0
    open_exposure_sol: float = 0.0
    blocked_by_drawdown: bool = False
    max_mtm_drawdown_sol: float = 0.0
    max_mtm_drawdown_fraction: float = 0.0
    max_realized_drawdown_sol: float = 0.0
    max_realized_drawdown_fraction: float = 0.0

    def __post_init__(self) -> None:
        if self.realized_equity_sol is None:
            self.realized_equity_sol = self.initial_capital_sol
        if self.peak_equity_sol is None:
            self.peak_equity_sol = self.initial_capital_sol
        if self.realized_peak_equity_sol is None:
            self.realized_peak_equity_sol = self.initial_capital_sol
        if self.mtm_equity_sol is None:
            self.mtm_equity_sol = self.realized_equity_sol

    @property
    def equity_sol(self) -> float:
        """Current portfolio equity including open-position marks."""
        return float(self.mtm_equity_sol)

    @property
    def drawdown_sol(self) -> float:
        """Current mark-to-market drawdown from the actual equity peak."""
        return float(self.peak_equity_sol) - float(self.mtm_equity_sol)

    @property
    def drawdown_fraction(self) -> float:
        if self.peak_equity_sol <= 0:
            return 0.0
        return self.drawdown_sol / float(self.peak_equity_sol)

    @property
    def realized_drawdown_sol(self) -> float:
        return float(self.realized_peak_equity_sol) - float(
            self.realized_equity_sol
        )

    @property
    def realized_drawdown_fraction(self) -> float:
        if self.realized_peak_equity_sol <= 0:
            return 0.0
        return self.realized_drawdown_sol / float(self.realized_peak_equity_sol)

    def update_mark_to_market(self, equity_sol: float) -> None:
        """Record actual portfolio equity and enforce the binding MTM limit.

        The peak includes unrealized gains. When the MTM drawdown from that
        peak reaches either configured limit, ``blocked_by_drawdown`` latches
        true. Existing open positions are not force-liquidated; they continue
        to follow their shared exits while all subsequent entries are blocked.
        """
        self.mtm_equity_sol = float(equity_sol)
        self.peak_equity_sol = max(
            float(self.peak_equity_sol), float(self.mtm_equity_sol)
        )
        dd = float(self.peak_equity_sol) - float(self.mtm_equity_sol)
        dd_fraction = (
            dd / float(self.peak_equity_sol)
            if float(self.peak_equity_sol) > 0
            else 0.0
        )
        self.max_mtm_drawdown_sol = max(self.max_mtm_drawdown_sol, dd)
        self.max_mtm_drawdown_fraction = max(
            self.max_mtm_drawdown_fraction, dd_fraction
        )
        if (
            dd >= self.max_drawdown_sol
            or dd_fraction >= self.max_drawdown_fraction
        ):
            self.blocked_by_drawdown = True

    def worst_case_drawdown_sol(self, required_exposure_sol: float = 0.0) -> float:
        worst_equity = (
            float(self.realized_equity_sol)
            - float(self.open_exposure_sol)
            - max(0.0, float(required_exposure_sol))
        )
        return float(self.peak_equity_sol) - worst_equity

    def worst_case_drawdown_fraction(
        self, required_exposure_sol: float = 0.0
    ) -> float:
        if self.peak_equity_sol <= 0:
            return 0.0
        return self.worst_case_drawdown_sol(required_exposure_sol) / float(
            self.peak_equity_sol
        )

    def can_open(
        self, required_exposure_sol: float = 0.0
    ) -> tuple[bool, str]:
        if self.blocked_by_drawdown:
            return False, "drawdown_limit"
        if self.open_count >= self.max_open_positions:
            return False, "max_open_positions"
        # Mark-to-market equity is the binding drawdown metric.
        if (
            self.drawdown_sol >= self.max_drawdown_sol
            or self.drawdown_fraction >= self.max_drawdown_fraction
        ):
            self.blocked_by_drawdown = True
            return False, "drawdown_limit"
        # Reserve worst-case loss (full position value plus costs) for every
        # open position and for the proposed new entry before accepting it.
        worst_breach = (
            self.worst_case_drawdown_sol(required_exposure_sol)
            >= self.max_drawdown_sol
            or self.worst_case_drawdown_fraction(required_exposure_sol)
            >= self.max_drawdown_fraction
        )
        if worst_breach:
            return False, "drawdown_limit"
        return True, "ok"

    def add_open_exposure(self, exposure_sol: float) -> None:
        self.open_exposure_sol += max(0.0, float(exposure_sol))

    def release_open_exposure(self, exposure_sol: float) -> None:
        self.open_exposure_sol = max(
            0.0, self.open_exposure_sol - max(0.0, float(exposure_sol))
        )

    def apply_realized_pnl(
        self, pnl_sol: float, *, mark_to_market: bool | None = None
    ) -> None:
        self.realized_equity_sol = float(self.realized_equity_sol) + pnl_sol
        self.realized_peak_equity_sol = max(
            float(self.realized_peak_equity_sol),
            float(self.realized_equity_sol),
        )
        realized_dd = self.realized_drawdown_sol
        self.max_realized_drawdown_sol = max(
            self.max_realized_drawdown_sol, realized_dd
        )
        self.max_realized_drawdown_fraction = max(
            self.max_realized_drawdown_fraction,
            self.realized_drawdown_fraction,
        )
        should_mark = self.open_count == 0 if mark_to_market is None else mark_to_market
        if should_mark:
            self.update_mark_to_market(self.realized_equity_sol)

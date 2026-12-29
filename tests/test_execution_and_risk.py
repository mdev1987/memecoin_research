import pytest

from memecoin_research.execution.costs import CostModel
from memecoin_research.execution.simulator import simulate_buy, simulate_sell
from memecoin_research.risk.portfolio import PortfolioState
from memecoin_research.risk.position_sizing import position_size

COSTS = CostModel(0.01, 0.01, 0.002, 0.0001, 0.0)


def test_cost_model_round_trip():
    assert COSTS.fixed_round_trip_cost_sol == pytest.approx(0.0002)
    assert COSTS.variable_round_trip_cost_fraction == pytest.approx(0.024)


def test_position_sizing_formula_and_constraints():
    res = position_size(
        equity_sol=10.0,
        stop_distance_fraction=0.05,
        max_order_size_sol=0.2,
        max_risk_per_trade_fraction=0.0025,
        fixed_round_trip_cost_sol=0.0002,
        variable_round_trip_cost_fraction=0.024,
    )
    assert res.allowed and res.size_sol == pytest.approx(0.2)
    tiny = position_size(
        equity_sol=10.0,
        stop_distance_fraction=0.5,
        max_order_size_sol=0.2,
        max_risk_per_trade_fraction=0.0025,
        fixed_round_trip_cost_sol=0.0002,
        variable_round_trip_cost_fraction=0.024,
    )
    assert tiny.allowed and 0 < tiny.size_sol < 0.2
    none = position_size(
        equity_sol=0.01,
        stop_distance_fraction=0.05,
        max_order_size_sol=0.2,
        max_risk_per_trade_fraction=0.0025,
        fixed_round_trip_cost_sol=0.0002,
        variable_round_trip_cost_fraction=0.024,
    )
    assert not none.allowed and none.size_sol == 0.0


def test_reserve_based_buy_sell_and_partial_fill():
    buy = simulate_buy(
        requested_size_sol=0.2,
        quote_reserve_sol=10.0,
        token_reserve=1_000_000.0,
        costs=COSTS,
        max_pool_share_fraction=0.01,
        min_pool_liquidity_sol=10.0,
    )
    assert buy.partial and buy.filled_size_sol == pytest.approx(0.1)
    assert not buy.failed and buy.tokens > 0 and buy.execution_price_sol > 0
    failed = simulate_buy(
        requested_size_sol=0.2,
        quote_reserve_sol=9.0,
        token_reserve=1_000_000.0,
        costs=COSTS,
        max_pool_share_fraction=0.01,
        min_pool_liquidity_sol=10.0,
    )
    assert failed.failed and failed.filled_size_sol == 0.0
    sell = simulate_sell(
        requested_tokens=buy.tokens,
        quote_reserve_sol=10.1,
        token_reserve=999_900.0,
        costs=COSTS,
        min_pool_liquidity_sol=10.0,
    )
    assert not sell.failed and sell.quote_sol > 0


def test_portfolio_open_and_drawdown_limits():
    p = PortfolioState(10.0, 2, 0.10, 1.0)
    assert p.can_open() == (True, "ok")
    p.open_count = 2
    assert p.can_open()[1] == "max_open_positions"
    p.open_count = 0
    p.apply_realized_pnl(-1.0)
    assert p.blocked_by_drawdown
    assert p.can_open() == (False, "drawdown_limit")

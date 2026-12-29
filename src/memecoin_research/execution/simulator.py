"""Reserve-based execution simulator using actual historical reserves."""
from __future__ import annotations

from dataclasses import dataclass

from .costs import CostModel


@dataclass(frozen=True, slots=True)
class BuyFill:
    requested_size_sol: float
    filled_size_sol: float
    tokens: float
    execution_price_sol: float
    partial: bool
    failed: bool
    reason: str


@dataclass(frozen=True, slots=True)
class SellFill:
    requested_tokens: float
    sold_tokens: float
    quote_sol: float
    execution_price_sol: float
    failed: bool
    reason: str


def simulate_buy(
    *,
    requested_size_sol: float,
    quote_reserve_sol: float,
    token_reserve: float,
    costs: CostModel,
    max_pool_share_fraction: float,
    min_pool_liquidity_sol: float,
) -> BuyFill:
    if quote_reserve_sol <= 0 or token_reserve <= 0:
        return BuyFill(requested_size_sol, 0.0, 0.0, 0.0, False, True, "invalid_reserves")
    if quote_reserve_sol < min_pool_liquidity_sol:
        return BuyFill(
            requested_size_sol, 0.0, 0.0, 0.0, False, True, "insufficient_liquidity"
        )
    cap = quote_reserve_sol * max_pool_share_fraction
    filled = min(requested_size_sol, cap)
    if filled <= 0:
        return BuyFill(requested_size_sol, 0.0, 0.0, 0.0, False, True, "zero_fill")
    partial = filled < requested_size_sol - 1e-12
    fee_net_in = filled * (1.0 - costs.buy_fee_fraction)
    tokens_before_slippage = (fee_net_in * token_reserve) / (quote_reserve_sol + fee_net_in)
    tokens = tokens_before_slippage * (1.0 - costs.slippage_fraction)
    if tokens <= 0:
        return BuyFill(requested_size_sol, 0.0, 0.0, 0.0, False, True, "zero_tokens")
    price = filled / tokens
    return BuyFill(
        requested_size_sol,
        filled,
        tokens,
        price,
        partial,
        False,
        "partial_fill" if partial else "filled",
    )


def simulate_sell(
    *,
    requested_tokens: float,
    quote_reserve_sol: float,
    token_reserve: float,
    costs: CostModel,
    min_pool_liquidity_sol: float,
) -> SellFill:
    if requested_tokens <= 0:
        return SellFill(requested_tokens, 0.0, 0.0, 0.0, True, "zero_tokens")
    if quote_reserve_sol <= 0 or token_reserve <= 0:
        return SellFill(requested_tokens, 0.0, 0.0, 0.0, True, "invalid_reserves")
    if quote_reserve_sol < min_pool_liquidity_sol:
        return SellFill(requested_tokens, 0.0, 0.0, 0.0, True, "insufficient_liquidity")
    gross_quote = (requested_tokens * quote_reserve_sol) / (token_reserve + requested_tokens)
    net_quote = (
        gross_quote
        * (1.0 - costs.sell_fee_fraction)
        * (1.0 - costs.slippage_fraction)
    )
    if net_quote <= 0:
        return SellFill(requested_tokens, 0.0, 0.0, 0.0, True, "zero_quote")
    return SellFill(
        requested_tokens,
        requested_tokens,
        net_quote,
        net_quote / requested_tokens,
        False,
        "filled",
    )

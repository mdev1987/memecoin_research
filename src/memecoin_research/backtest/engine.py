"""Chronological replay engine with shared exits and execution constraints."""
from __future__ import annotations

import heapq
import math
from bisect import bisect_right
from dataclasses import dataclass
from typing import Any

from memecoin_research.execution.costs import CostModel
from memecoin_research.execution.simulator import BuyFill, simulate_buy, simulate_sell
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
    store: Any,
    pool: str,
    trigger_ts: int,
    delay: float,
    max_wait: int,
) -> dict[str, Any] | None:
    earliest = trigger_ts + int(math.ceil(delay))
    latest = earliest + max_wait
    return store.first_swap_at_or_after(pool, earliest, latest)


def _liquidity_sol_at(
    store: Any,
    pool: str,
    ts: int,
    entry_swap: dict[str, Any],
) -> float:
    """Return latest post-trade quote reserve at or before ``ts``."""
    if hasattr(store, "post_swap_liquidity_at"):
        value = store.post_swap_liquidity_at(pool, int(ts))
        if value is not None:
            return float(value)
    elif hasattr(store, "last_swap_at_or_before"):
        swap = store.last_swap_at_or_before(pool, int(ts))
        if swap is not None:
            return _post_quote_reserve(swap)
    else:
        # Lightweight fallback used by small fake stores in tests.
        candidates = store.swaps_between(pool, 0, int(ts))
        if candidates:
            latest = candidates[0]
            for candidate in candidates[1:]:
                if int(candidate["ts"]) >= int(latest["ts"]):
                    latest = candidate
            return _post_quote_reserve(latest)
    return _post_quote_reserve(entry_swap)


def _lower_bound_bar(rows: list[dict[str, Any]], target_ts: int) -> int:
    """Return first row index whose ``bucket_start_epoch`` is >= target_ts."""
    lo = 0
    hi = len(rows)
    while lo < hi:
        mid = (lo + hi) // 2
        if int(rows[mid]["bucket_start_epoch"]) < target_ts:
            lo = mid + 1
        else:
            hi = mid
    return lo


def _lower_bound_values(values: Any, target_ts: int) -> int:
    lo = 0
    hi = len(values)
    while lo < hi:
        mid = (lo + hi) // 2
        if int(values[mid]) < target_ts:
            lo = mid + 1
        else:
            hi = mid
    return lo


def _new_trade_record(signal: Signal, cfg: EngineConfig) -> dict[str, Any]:
    return {
        "strategy": signal.strategy,
        "pool": signal.pool,
        "mint": signal.mint,
        "signal_ts": signal.signal_ts,
        "delay_seconds": cfg.entry_delay_seconds,
        "entry_delay_seconds": cfg.entry_delay_seconds,
        "exit_delay_seconds": cfg.exit_delay_seconds,
        "reference_price": signal.reference_price,
        "initial_stop_price": signal.stop_price,
        "initial_stop_distance_fraction": (
            (signal.reference_price - signal.stop_price) / signal.reference_price
            if signal.reference_price > 0
            else None
        ),
        "reason": signal.reason,
        "status": "pending",
        "entry_ts": None,
        "entry_price": None,
        "entry_size_requested_sol": None,
        "entry_size_filled_sol": None,
        "entry_partial_fill": False,
        "entry_fee_sol": 0.0,
        "stop_price": signal.stop_price,
        "sizing_stop_distance_fraction": None,
        "reserved_exposure_sol": 0.0,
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


def _reject_signal(signal: Signal, cfg: EngineConfig, reason: str) -> dict[str, Any]:
    return {
        "strategy": signal.strategy,
        "pool": signal.pool,
        "mint": signal.mint,
        "signal_ts": signal.signal_ts,
        "delay_seconds": cfg.entry_delay_seconds,
        "entry_delay_seconds": cfg.entry_delay_seconds,
        "exit_delay_seconds": cfg.exit_delay_seconds,
        "status": "rejected",
        "reason": reason,
    }


def _size_and_simulate_entry(
    *,
    signal: Signal,
    entry_swap: dict[str, Any],
    cfg: EngineConfig,
    equity_sol: float,
) -> tuple[Any, BuyFill] | tuple[None, str]:
    """Find position size using the expected executable entry price and costs.

    The sizing stop distance is measured from the executable entry price (not
    the signal reference close), and the sizing equation includes fixed and
    variable round-trip costs. Because AMM execution price itself depends on
    order size, iterate the deterministic fixed point a few times before
    accepting the fill.
    """
    initial_stop = signal.stop_price
    initial_stop_distance = (
        signal.reference_price - initial_stop
    ) / signal.reference_price
    sizing = position_size(
        equity_sol=equity_sol,
        stop_distance_fraction=initial_stop_distance,
        max_order_size_sol=cfg.max_order_size_sol,
        max_risk_per_trade_fraction=cfg.max_risk_per_trade_fraction,
        fixed_round_trip_cost_sol=cfg.costs.fixed_round_trip_cost_sol,
        variable_round_trip_cost_fraction=cfg.costs.variable_round_trip_cost_fraction,
    )
    if not sizing.allowed:
        return None, f"sizing_{sizing.reason}"

    def simulate(size_sol: float) -> BuyFill:
        return simulate_buy(
            requested_size_sol=size_sol,
            quote_reserve_sol=float(entry_swap["quote_reserve"]),
            token_reserve=float(entry_swap["token_reserve"]),
            costs=cfg.costs,
            max_pool_share_fraction=cfg.max_pool_share_fraction,
            min_pool_liquidity_sol=cfg.min_pool_wsol_sol,
        )

    buy = simulate(sizing.size_sol)
    for _ in range(8):
        if buy.failed:
            return None, "failed_entry"
        entry_price = buy.execution_price_sol
        if entry_price <= initial_stop or entry_price > signal.reference_price * (
            1.0 + cfg.max_entry_chase_fraction
        ):
            return None, "invalidated_during_delay"
        stop_distance = (entry_price - initial_stop) / entry_price
        next_sizing = position_size(
            equity_sol=equity_sol,
            stop_distance_fraction=stop_distance,
            max_order_size_sol=cfg.max_order_size_sol,
            max_risk_per_trade_fraction=cfg.max_risk_per_trade_fraction,
            fixed_round_trip_cost_sol=cfg.costs.fixed_round_trip_cost_sol,
            variable_round_trip_cost_fraction=cfg.costs.variable_round_trip_cost_fraction,
        )
        if not next_sizing.allowed:
            return None, f"sizing_{next_sizing.reason}"
        next_buy = simulate(next_sizing.size_sol)
        converged = (
            abs(next_buy.execution_price_sol - buy.execution_price_sol) <= 1e-12
            and abs(next_sizing.size_sol - sizing.size_sol) <= 1e-12
        )
        sizing = next_sizing
        buy = next_buy
        if converged:
            break
    if buy.failed:
        return None, "failed_entry"
    if (
        buy.execution_price_sol <= initial_stop
        or buy.execution_price_sol
        > signal.reference_price * (1.0 + cfg.max_entry_chase_fraction)
    ):
        return None, "invalidated_during_delay"
    return sizing, buy


def _simulate_trade_path(
    *,
    store: Any,
    cfg: EngineConfig,
    signal: Signal,
    entry_swap: dict[str, Any],
    entry_ts: int,
    entry_price: float,
    buy: BuyFill,
) -> dict[str, Any]:
    """Simulate shared exits for one accepted entry; independent of portfolio."""
    tokens_remaining = buy.tokens
    tokens_initial = buy.tokens
    initial_risk = entry_price - signal.stop_price
    if initial_risk <= 0:
        return {}
    partial_target = entry_price + cfg.partial_take_profit_r * initial_risk
    time_limit_ts = entry_ts + cfg.time_exit_seconds
    compact = store.simulation_arrays(signal.pool) if hasattr(
        store, "simulation_arrays"
    ) else None
    if compact is not None:
        (
            starts_1m,
            missing_1m,
            high_1m,
            low_1m,
            _close_1m,
            liquidity_series,
            starts_5m,
            missing_5m,
            high_5m,
            atr_values,
        ) = compact
        rows_1m = None
        rows_5m = None
        start_index = _lower_bound_values(starts_1m, entry_ts)
        last_5m_index = _lower_bound_values(starts_5m, entry_ts) - 1
        count_1m = len(starts_1m)
        count_5m = len(starts_5m)
    else:
        liquidity_series = None
        if hasattr(store, "rows_1m_range"):
            rows_1m = store.rows_1m_range(signal.pool, entry_ts, time_limit_ts)
        else:
            rows_1m = store.rows_1m(signal.pool)
        rows_5m = store.rows_5m(signal.pool)
        atr_values = store.atr_5m_series(signal.pool)
        starts_1m = None
        missing_1m = None
        high_1m = None
        low_1m = None
        starts_5m = None
        missing_5m = None
        high_5m = None
        count_1m = len(rows_1m)
        count_5m = len(rows_5m)
        start_index = _lower_bound_bar(rows_1m, entry_ts)
        # Only 5m candles that start at/after entry are eligible to raise the
        # trailing stop; initialize the cursor just before the first of them.
        last_5m_index = _lower_bound_bar(rows_5m, entry_ts) - 1
    active_stop = signal.stop_price
    highest_high = entry_price
    partial_attempted = False
    partial_proceeds = 0.0
    final_proceeds = 0.0
    final_exit_ts: int | None = None
    final_exit_price: float | None = None
    exit_reason: str | None = None
    unresolved = False
    tx_count = 1
    tx_fees_sol = cfg.costs.transaction_fee_sol
    partial_taken = False
    partial_ts: int | None = None

    exit_bar_index = start_index
    while exit_bar_index < count_1m:
        if compact is not None:
            bar_start = int(starts_1m[exit_bar_index])
            bar_is_missing = bool(missing_1m[exit_bar_index])
            low_raw = low_1m[exit_bar_index]
            high_raw = high_1m[exit_bar_index]
            low = None if math.isnan(low_raw) else float(low_raw)
            high = None if math.isnan(high_raw) else float(high_raw)
        else:
            bar = rows_1m[exit_bar_index]
            bar_start = int(bar["bucket_start_epoch"])
            bar_is_missing = bar.get("status") == "missing"
            low_raw = bar.get("low")
            high_raw = bar.get("high")
            low = None if low_raw is None else float(low_raw)
            high = None if high_raw is None else float(high_raw)
        bar_end = bar_start + 60
        if bar_end <= entry_ts:
            exit_bar_index += 1
            continue
        # A completed 5m candle becomes effective only for 1m candles that
        # start at or after its close. Never apply a newly raised trailing
        # stop retroactively to the 1m low inside that same 5m candle.
        while last_5m_index + 1 < count_5m:
            if compact is not None:
                next_5m_start = int(starts_5m[last_5m_index + 1])
            else:
                next_5m_start = int(
                    rows_5m[last_5m_index + 1]["bucket_start_epoch"]
                )
            if next_5m_start + 300 > bar_start:
                break
            last_5m_index += 1
            if compact is not None:
                start_5m = int(starts_5m[last_5m_index])
                if start_5m < entry_ts:
                    continue
                high_5m_raw = high_5m[last_5m_index]
                if (
                    not missing_5m[last_5m_index]
                    and not math.isnan(high_5m_raw)
                    and high_5m_raw is not None
                ):
                    highest_high = max(highest_high, float(high_5m_raw))
                atr_val = atr_values[last_5m_index]
                if atr_val is not None and not math.isnan(float(atr_val)):
                    candidate = (
                        highest_high
                        - cfg.trailing_stop_multiplier * float(atr_val)
                    )
                    if candidate > active_stop:
                        active_stop = candidate
            else:
                bar5 = rows_5m[last_5m_index]
                if int(bar5["bucket_start_epoch"]) < entry_ts:
                    continue
                if bar5.get("high") is not None and bar5.get("status") != "missing":
                    highest_high = max(highest_high, float(bar5["high"]))
                atr_val = atr_values[last_5m_index]
                if atr_val is not None and bar5.get("status") != "missing":
                    candidate = (
                        highest_high
                        - cfg.trailing_stop_multiplier * float(atr_val)
                    )
                    if candidate > active_stop:
                        active_stop = candidate
        if bar_is_missing:
            trigger_ts = bar_end
            exit_reason = "missing_data_exit"
            swap = _find_exit_swap(
                store,
                signal.pool,
                trigger_ts,
                cfg.exit_delay_seconds,
                cfg.max_exit_wait_seconds,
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
            tx_count += 1
            tx_fees_sol += cfg.costs.transaction_fee_sol
            break

        # Emergency liquidity: latest known post-trade quote reserve at bar end.
        if liquidity_series is not None:
            liquidity_sol = float(liquidity_series[exit_bar_index])
            if math.isnan(liquidity_sol):
                liquidity_sol = _post_quote_reserve(entry_swap)
        else:
            liquidity_sol = _liquidity_sol_at(store, signal.pool, bar_end, entry_swap)
        emergency = liquidity_sol < cfg.emergency_liquidity_min_sol
        time_due = bar_end >= time_limit_ts
        stop_hit = low is not None and low <= active_stop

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
                store,
                signal.pool,
                trigger_ts,
                cfg.exit_delay_seconds,
                cfg.max_exit_wait_seconds,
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
            tx_count += 1
            tx_fees_sol += cfg.costs.transaction_fee_sol
            break

        if (
            not partial_attempted
            and high is not None
            and high >= partial_target
        ):
            partial_attempted = True
            swap = _find_exit_swap(
                store,
                signal.pool,
                bar_end,
                cfg.exit_delay_seconds,
                cfg.max_exit_wait_seconds,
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
                    partial_taken = True
                    partial_proceeds += sell.quote_sol
                    tokens_remaining -= sell_tokens
                    partial_ts = int(swap["ts"])
                    tx_count += 1
                    tx_fees_sol += cfg.costs.transaction_fee_sol
        exit_bar_index += 1

    if final_exit_ts is None and not unresolved:
        # No completed bar produced a trigger; conservative unresolved write-off.
        unresolved = True
        exit_reason = "dataset_end_unresolved"
        final_exit_ts = time_limit_ts

    pnl = partial_proceeds + final_proceeds - buy.filled_size_sol - tx_fees_sol
    holding = max(0, int(final_exit_ts) - entry_ts) if final_exit_ts is not None else 0
    return {
        "status": "unresolved" if unresolved else "closed",
        "stop_price": active_stop,
        "partial_taken": partial_taken,
        "partial_ts": partial_ts,
        "partial_proceeds_sol": partial_proceeds,
        "tx_count": tx_count,
        "tx_fees_sol": tx_fees_sol,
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


def _price_series_for_pool(
    store: Any,
    pool: str,
    cache: dict[str, tuple[Any, Any]],
) -> tuple[Any, Any]:
    cached = cache.get(pool)
    if cached is not None:
        return cached
    if hasattr(store, "price_series_arrays"):
        compact = store.price_series_arrays(pool)
        if compact is not None:
            cache[pool] = compact
            return compact
    starts: list[int] = []
    closes: list[float] = []
    for row in store.rows_1m(pool):
        close = row.get("close")
        if row.get("status") == "missing" or close is None:
            continue
        starts.append(int(row["bucket_start_epoch"]) + 60)
        closes.append(float(close))
    series = (starts, closes)
    cache[pool] = series
    return series


def _mark_price(starts: Any, closes: Any, ts: int, fallback: float) -> float:
    index = bisect_right(starts, ts) - 1
    if index < 0:
        return float(fallback)
    return float(closes[index])


def _active_mark_contribution(state: dict[str, Any], mark: float) -> float:
    contribution = (
        float(state["tokens_initial"]) * mark
        - float(state["filled"])
        - float(state["entry_fee"])
    )
    if state["partial_applied"]:
        contribution += (
            float(state["partial_proceeds"])
            - float(state["partial_fee"])
            + (float(state["tokens_remaining"]) - float(state["tokens_initial"]))
            * mark
        )
    return contribution


def run_backtest(
    signals: list[Signal],
    store: Any,
    cfg: EngineConfig,
    trade_cache: dict[Any, Any] | None = None,
    *,
    max_accepted_trades: int | None = None,
    presorted: bool = False,
) -> dict[str, Any]:
    ordered = (
        signals
        if presorted
        else sorted(signals, key=lambda s: (s.signal_ts, s.pool, s.reason))
    )
    portfolio = PortfolioState(
        cfg.initial_capital_sol,
        cfg.max_open_positions,
        cfg.max_portfolio_drawdown_fraction,
        cfg.max_portfolio_drawdown_sol,
    )
    trades: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []
    price_cache: dict[str, tuple[Any, Any]] = {}
    mark_states: list[dict[str, Any]] = []
    event_heap: list[tuple[int, int, int, int, str, float | None]] = []
    active_contribution_total = 0.0
    event_sequence = 0

    def advance_marks(target_ts: int | None) -> None:
        nonlocal active_contribution_total
        while event_heap and (
            target_ts is None or event_heap[0][0] <= target_ts
        ):
            timestamp = event_heap[0][0]
            while event_heap and event_heap[0][0] == timestamp:
                (
                    _ts,
                    _priority,
                    _seq,
                    state_id,
                    event_kind,
                    event_value,
                ) = heapq.heappop(event_heap)
                state = mark_states[state_id]
                if state["exited"]:
                    continue
                old_contribution = float(state["contribution"])
                if event_kind == "price":
                    if not state["entered"] or event_value is None:
                        continue
                    state["mark"] = float(event_value)
                    new_contribution = _active_mark_contribution(
                        state, float(event_value)
                    )
                    state["contribution"] = new_contribution
                    active_contribution_total += (
                        new_contribution - old_contribution
                    )
                elif event_kind == "entry":
                    if state["entered"]:
                        continue
                    state["entered"] = True
                    entry_ts = int(state["entry_ts"])
                    mark = _mark_price(
                        state["starts"],
                        state["closes"],
                        entry_ts,
                        float(state["entry_price"]),
                    )
                    state["mark"] = mark
                    new_contribution = _active_mark_contribution(state, mark)
                    state["contribution"] = new_contribution
                    active_contribution_total += new_contribution
                elif event_kind == "partial":
                    if not state["entered"]:
                        continue
                    state["partial_applied"] = True
                    new_contribution = _active_mark_contribution(
                        state, float(state["mark"])
                    )
                    state["contribution"] = new_contribution
                    active_contribution_total += (
                        new_contribution - old_contribution
                    )
                elif event_kind == "exit":
                    if state["entered"]:
                        active_contribution_total -= old_contribution
                    state["contribution"] = 0.0
                    state["entered"] = False
                    state["exited"] = True
                    portfolio.release_open_exposure(
                        float(state["reserved_exposure_sol"])
                    )
                    portfolio.open_count = max(0, portfolio.open_count - 1)
                    portfolio.apply_realized_pnl(
                        float(state["pnl_sol"]), mark_to_market=False
                    )
            portfolio.update_mark_to_market(
                float(portfolio.realized_equity_sol)
                + active_contribution_total
            )

    def schedule_trade_marks(trade: dict[str, Any]) -> None:
        nonlocal event_sequence
        entry_ts = int(trade["entry_ts"])
        exit_ts = int(trade["exit_ts"])
        starts, closes = _price_series_for_pool(
            store, trade["pool"], price_cache
        )
        entry_fee = float(trade.get("entry_fee_sol") or 0.0)
        total_fees = float(trade.get("tx_fees_sol") or 0.0)
        remaining_fees = max(0.0, total_fees - entry_fee)
        partial_taken = bool(trade.get("partial_taken"))
        partial_ts = trade.get("partial_ts")
        partial_fee = 0.0
        if partial_taken and partial_ts is not None:
            partial_fee = min(entry_fee, remaining_fees)
        state_id = len(mark_states)
        state = {
            "entry_ts": entry_ts,
            "exit_ts": exit_ts,
            "entry_price": float(trade["entry_price"]),
            "filled": float(trade.get("entry_size_filled_sol") or 0.0),
            "entry_fee": entry_fee,
            "partial_taken": partial_taken,
            "partial_ts": (
                int(partial_ts) if partial_taken and partial_ts is not None else None
            ),
            "partial_proceeds": float(trade.get("partial_proceeds_sol") or 0.0),
            "partial_fee": partial_fee,
            "tokens_initial": float(trade.get("tokens_initial") or 0.0),
            "tokens_remaining": float(
                trade.get("tokens_remaining")
                if trade.get("tokens_remaining") is not None
                else trade.get("tokens_initial") or 0.0
            ),
            "pnl_sol": float(trade.get("pnl_sol") or 0.0),
            "reserved_exposure_sol": float(
                trade.get("reserved_exposure_sol") or 0.0
            ),
            "starts": starts,
            "closes": closes,
            "entered": False,
            "exited": False,
            "partial_applied": False,
            "mark": float(trade["entry_price"]),
            "contribution": 0.0,
        }
        mark_states.append(state)
        event_sequence += 1
        seq = event_sequence
        heapq.heappush(
            event_heap, (entry_ts, 1, seq, state_id, "entry", None)
        )
        left = bisect_right(starts, entry_ts)
        right = bisect_right(starts, exit_ts)
        for index in range(left, right):
            heapq.heappush(
                event_heap,
                (
                    int(starts[index]),
                    0,
                    seq,
                    state_id,
                    "price",
                    float(closes[index]),
                ),
            )
        if (
            partial_taken
            and partial_ts is not None
            and int(partial_ts) <= exit_ts
        ):
            heapq.heappush(
                event_heap,
                (int(partial_ts), 2, seq, state_id, "partial", None),
            )
        heapq.heappush(
            event_heap, (exit_ts, 3, seq, state_id, "exit", None)
        )

    processed_signals = 0
    for signal in ordered:
        processed_signals += 1
        advance_marks(int(signal.signal_ts))
        # Fail closed on realized/near-realized drawdown and position capacity
        # before doing entry work. Proposed open-risk exposure is checked again
        # after the fill is sized below.
        can_open_now, reason = portfolio.can_open(0.0)
        if not can_open_now:
            rejections.append(_reject_signal(signal, cfg, reason))
            continue
        if signal.stop_price <= 0 or signal.stop_price >= signal.reference_price:
            rejections.append(_reject_signal(signal, cfg, "invalid_signal_stop"))
            continue

        record = _new_trade_record(signal, cfg)
        entry_cache_key = (
            "__entry_swap__",
            signal.pool,
            int(signal.signal_ts),
            float(cfg.entry_delay_seconds),
            cfg.max_entry_wait_seconds,
        )
        if trade_cache is not None and entry_cache_key in trade_cache:
            entry_swap = trade_cache[entry_cache_key]
        else:
            entry_swap = _first_swap(
                store,
                signal.pool,
                signal.signal_ts + cfg.entry_delay_seconds,
                signal.signal_ts + cfg.entry_delay_seconds + cfg.max_entry_wait_seconds,
            )
            if trade_cache is not None:
                trade_cache[entry_cache_key] = entry_swap
        if entry_swap is None:
            rejections.append(_reject(record, "rejected", "entry_no_swap_within_wait"))
            continue
        sizing, buy_or_reason = _size_and_simulate_entry(
            signal=signal,
            entry_swap=entry_swap,
            cfg=cfg,
            equity_sol=portfolio.equity_sol,
        )
        if sizing is None:
            reason = str(buy_or_reason)
            if reason == "failed_entry":
                # Re-simulate only to preserve the simulator's failure reason.
                failed_buy = simulate_buy(
                    requested_size_sol=cfg.max_order_size_sol,
                    quote_reserve_sol=float(entry_swap["quote_reserve"]),
                    token_reserve=float(entry_swap["token_reserve"]),
                    costs=cfg.costs,
                    max_pool_share_fraction=cfg.max_pool_share_fraction,
                    min_pool_liquidity_sol=cfg.min_pool_wsol_sol,
                )
                rejections.append(_reject(record, "failed_entry", failed_buy.reason))
            elif reason == "invalidated_during_delay":
                rejections.append(_reject(record, "canceled", reason))
            else:
                rejections.append(_reject(record, "rejected", reason))
            continue
        buy = buy_or_reason
        assert isinstance(buy, BuyFill)

        entry_ts = int(entry_swap["ts"])
        entry_price = buy.execution_price_sol
        # Reserve a conservative worst-case loss: full position value plus
        # fixed and variable round-trip execution costs while the position is
        # open, so simultaneous entries cannot exceed the portfolio drawdown
        # limit even before mark-to-market losses are realized.
        reserved_exposure = (
            buy.filled_size_sol
            * (1.0 + cfg.costs.variable_round_trip_cost_fraction)
            + cfg.costs.fixed_round_trip_cost_sol
        )
        can_open, reason = portfolio.can_open(reserved_exposure)
        if not can_open:
            rejections.append(_reject_signal(signal, cfg, reason))
            continue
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
                "sizing_stop_distance_fraction": (
                    (entry_price - signal.stop_price) / entry_price
                ),
                "reserved_exposure_sol": reserved_exposure,
                "tx_count": 1,
                "tx_fees_sol": cfg.costs.transaction_fee_sol,
            }
        )
        initial_risk = entry_price - signal.stop_price
        if initial_risk <= 0:
            rejections.append(_reject(record, "canceled", "non_positive_entry_risk"))
            continue
        trade_key = (
            "__trade__",
            signal.pool,
            signal.mint,
            int(signal.signal_ts),
            float(signal.reference_price),
            float(signal.stop_price),
            entry_ts,
            float(entry_price),
            float(buy.requested_size_sol),
            float(buy.filled_size_sol),
            float(buy.tokens),
            float(cfg.entry_delay_seconds),
            float(cfg.exit_delay_seconds),
        )
        outcome = trade_cache.get(trade_key) if trade_cache is not None else None
        if outcome is None:
            outcome = _simulate_trade_path(
                store=store,
                cfg=cfg,
                signal=signal,
                entry_swap=entry_swap,
                entry_ts=entry_ts,
                entry_price=entry_price,
                buy=buy,
            )
            if trade_cache is not None:
                trade_cache[trade_key] = outcome
        record.update(outcome)
        trades.append(record)
        schedule_trade_marks(record)
        portfolio.open_count += 1
        portfolio.add_open_exposure(reserved_exposure)
        if (
            max_accepted_trades is not None
            and len(trades) >= max_accepted_trades
        ):
            break

    advance_marks(None)

    return {
        "strategy": ordered[0].strategy if ordered else None,
        "delay_seconds": cfg.entry_delay_seconds,
        "entry_delay_seconds": cfg.entry_delay_seconds,
        "exit_delay_seconds": cfg.exit_delay_seconds,
        "signals_total": (
            processed_signals
            if max_accepted_trades is not None
            else len(ordered)
        ),
        "signals_processed": processed_signals,
        "trades": trades,
        "rejections": rejections,
        "final_realized_equity_sol": portfolio.realized_equity_sol,
        "final_mtm_equity_sol": portfolio.mtm_equity_sol,
        "final_open_exposure_sol": portfolio.open_exposure_sol,
        "peak_equity_sol": portfolio.peak_equity_sol,
        "max_mtm_drawdown_sol_seen_by_risk": portfolio.max_mtm_drawdown_sol,
        "max_mtm_drawdown_fraction_seen_by_risk": (
            portfolio.max_mtm_drawdown_fraction
        ),
        "max_realized_drawdown_sol_seen_by_risk": (
            portfolio.max_realized_drawdown_sol
        ),
        "blocked_by_drawdown": portfolio.blocked_by_drawdown,
    }

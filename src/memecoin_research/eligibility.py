"""Shared eligibility evaluation for strategies and Random Entry.

Strategies and Random Entry must operate on exactly the same eligible
universe and opportunity set. Eligibility requires:

- migration-known pool,
- status-aware EMA/warm-up readiness (``valid`` 5m observations only,
  ``no_trade`` holds state, ``missing`` resets the window),
- complete non-missing 1m coverage over the configured lookback window,
- minimum post-trade WSOL liquidity, and
- minimum valid swap notional volume over the rolling volume window.
"""
from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass
from typing import Any

from memecoin_research.features.trend import ema_series_status_aware


def warmup_states(
    rows_5m: list[dict[str, Any]],
    migration_ts: int | None,
    *,
    required_valid: int = 21,
    interval_seconds: int = 300,
) -> list[tuple[int, bool]]:
    """Return ``(candle_end_ts, ema_ready)`` for post-migration 5m rows.

    Only ``valid`` candles advance the observation counter. ``no_trade`` holds
    both EMA and counter. ``missing`` or timestamp gaps reset the window.
    """
    if migration_ts is None or required_valid <= 0:
        return []
    filtered = [
        row
        for row in rows_5m
        if int(row["bucket_start_epoch"]) >= int(migration_ts)
    ]
    ema_values = ema_series_status_aware(
        filtered, required_valid, interval_seconds=interval_seconds
    )
    return [
        (
            int(row["bucket_start_epoch"]) + interval_seconds,
            value is not None,
        )
        for row, value in zip(filtered, ema_values, strict=True)
    ]


def first_warmup_ready_ts(
    rows_5m: list[dict[str, Any]],
    migration_ts: int | None,
    *,
    required_valid: int = 21,
    interval_seconds: int = 300,
) -> int | None:
    for candle_end_ts, ready in warmup_states(
        rows_5m,
        migration_ts,
        required_valid=required_valid,
        interval_seconds=interval_seconds,
    ):
        if ready:
            return candle_end_ts
    return None


@dataclass(frozen=True, slots=True)
class EligibilityPolicy:
    min_pool_wsol_sol: float
    min_window_volume_sol: float
    volume_window_seconds: int
    coverage_window_minutes: int
    warmup_valid_5m_candles: int
    start_ts: int
    end_ts: int
    max_signal_ts: int

    @classmethod
    def from_config(
        cls, cfg: dict[str, Any], start_ts: int, end_ts: int
    ) -> EligibilityPolicy:
        universe = cfg["universe"]
        return cls(
            min_pool_wsol_sol=float(universe["min_pool_wsol_sol"]),
            min_window_volume_sol=float(universe["min_window_volume_sol"]),
            volume_window_seconds=int(universe["volume_window_minutes"]) * 60,
            coverage_window_minutes=int(universe.get("coverage_window_minutes", 30)),
            warmup_valid_5m_candles=int(universe.get("warmup_5m_candles", 21)),
            start_ts=int(start_ts),
            end_ts=int(end_ts),
            max_signal_ts=int(end_ts)
            - int(universe["max_signal_wait_before_end_seconds"]),
        )


def _post_swap_liquidity(row: tuple[Any, ...]) -> float:
    quote = float(row[3])
    delta = float(row[4])
    side = row[1]
    if side == "buy":
        return quote + delta
    if side == "sell":
        return max(0.0, quote - delta)
    return quote


class SharedEligibilityEvaluator:
    """Evaluate the single shared signal-time eligibility policy."""

    def __init__(
        self,
        *,
        store: Any,
        connection: sqlite3.Connection,
        migrations: list[dict[str, Any]],
        cfg: dict[str, Any],
        start_ts: int,
        end_ts: int,
    ) -> None:
        self.store = store
        self.connection = connection
        self.migrations = migrations
        self.policy = EligibilityPolicy.from_config(cfg, start_ts, end_ts)
        self._migration_by_pool = {record["pool"]: record for record in migrations}
        self._eligible_times_cache: dict[str, list[int]] = {}
        self._eligible_set_cache: dict[str, set[int]] = {}
        self._reference_price_cache: dict[str, dict[int, float | None]] = {}
        self._pool_minutes_cache: list[tuple[int, str]] | None = None

    @property
    def migration_by_pool(self) -> dict[str, dict[str, Any]]:
        return self._migration_by_pool

    def _eligible_times_for_pool(self, pool: str) -> list[int]:
        cached = self._eligible_times_cache.get(pool)
        if cached is not None:
            return cached
        migration = self._migration_by_pool.get(pool)
        if migration is None:
            self._eligible_times_cache[pool] = []
            self._eligible_set_cache[pool] = set()
            self._reference_price_cache[pool] = {}
            return []
        migration_ts_raw = migration.get("migration_ts")
        if not isinstance(migration_ts_raw, int):
            self._eligible_times_cache[pool] = []
            self._eligible_set_cache[pool] = set()
            self._reference_price_cache[pool] = {}
            return []
        rows_1m = self.store.rows_1m(pool)
        rows_5m = self.store.rows_5m(pool)
        if not rows_1m:
            self._eligible_times_cache[pool] = []
            self._eligible_set_cache[pool] = set()
            self._reference_price_cache[pool] = {}
            return []
        warmup_pairs = warmup_states(
            rows_5m,
            int(migration_ts_raw),
            required_valid=self.policy.warmup_valid_5m_candles,
            interval_seconds=300,
        )
        cursor = self.connection.execute(
            """
            SELECT ts, side, notional, quote_reserve, quote_delta
            FROM swaps
            WHERE pool = ?
            ORDER BY ts, block, tx_index, ix_index, inner_index, breakdown_index
            """,
            (pool,),
        )
        swaps = list(cursor.fetchall())
        opening = migration.get("opening_quote_reserve_sol")
        last_liquidity: float | None = (
            float(opening)
            if isinstance(opening, (int, float)) and float(opening) > 0
            else None
        )
        coverage_bars = max(1, int(math.ceil(self.policy.coverage_window_minutes)))
        coverage_count = 0
        previous_start: int | None = None
        swap_index = 0
        window_left = 0
        rolling_volume = 0.0
        warmup_index = 0
        warmup_ready = False
        eligible: list[int] = []
        reference_prices: dict[int, float | None] = {}
        for row in rows_1m:
            start = int(row["bucket_start_epoch"])
            ts = start + 60
            if previous_start is not None and start != previous_start + 60:
                coverage_count = 0
            previous_start = start
            if row.get("status") == "missing":
                coverage_count = 0
            else:
                coverage_count += 1

            while swap_index < len(swaps) and int(swaps[swap_index][0]) <= ts:
                swap_row = swaps[swap_index]
                last_liquidity = _post_swap_liquidity(swap_row)
                rolling_volume += float(swap_row[2])
                swap_index += 1
            cutoff = ts - self.policy.volume_window_seconds
            while window_left < swap_index and int(swaps[window_left][0]) <= cutoff:
                rolling_volume -= float(swaps[window_left][2])
                window_left += 1

            while (
                warmup_index < len(warmup_pairs)
                and warmup_pairs[warmup_index][0] <= ts
            ):
                warmup_ready = warmup_pairs[warmup_index][1]
                warmup_index += 1

            if ts < self.policy.start_ts or ts > self.policy.max_signal_ts:
                continue
            if coverage_count < coverage_bars or not warmup_ready:
                continue
            if last_liquidity is None or last_liquidity < self.policy.min_pool_wsol_sol:
                continue
            if rolling_volume < self.policy.min_window_volume_sol:
                continue
            eligible.append(ts)
            close_raw = row.get("close")
            reference_prices[ts] = (
                float(close_raw) if isinstance(close_raw, (int, float)) else None
            )
        self._eligible_times_cache[pool] = eligible
        self._eligible_set_cache[pool] = set(eligible)
        self._reference_price_cache[pool] = reference_prices
        return eligible

    def eligible_times_for_pool(self, pool: str) -> list[int]:
        return self._eligible_times_for_pool(pool)

    def reference_price_for(self, pool: str, signal_ts: int) -> float | None:
        if pool not in self._eligible_set_cache:
            self._eligible_times_for_pool(pool)
        return self._reference_price_cache.get(pool, {}).get(int(signal_ts))

    def is_eligible(self, pool: str, signal_ts: int) -> bool:
        if pool not in self._eligible_set_cache:
            self._eligible_times_for_pool(pool)
        return int(signal_ts) in self._eligible_set_cache[pool]

    def eligible_pool_minutes(self) -> list[tuple[int, str]]:
        if self._pool_minutes_cache is None:
            pool_minutes: list[tuple[int, str]] = []
            for pool in self._migration_by_pool:
                for ts in self._eligible_times_for_pool(pool):
                    pool_minutes.append((ts, pool))
            pool_minutes.sort(key=lambda item: (item[0], item[1]))
            self._pool_minutes_cache = pool_minutes
        return self._pool_minutes_cache

    def stats(self) -> dict[str, Any]:
        pool_minutes = self.eligible_pool_minutes()
        return {
            "policy": {
                "min_pool_wsol_sol": self.policy.min_pool_wsol_sol,
                "min_window_volume_sol": self.policy.min_window_volume_sol,
                "volume_window_minutes": self.policy.volume_window_seconds // 60,
                "coverage_window_minutes": self.policy.coverage_window_minutes,
                "warmup_valid_5m_candles": self.policy.warmup_valid_5m_candles,
                "max_signal_ts": self.policy.max_signal_ts,
            },
            "tokens_total": len(self._migration_by_pool),
            "tokens_with_eligible_minutes": sum(
                1
                for pool in self._migration_by_pool
                if self._eligible_times_for_pool(pool)
            ),
            "eligible_pool_minutes": len(pool_minutes),
        }

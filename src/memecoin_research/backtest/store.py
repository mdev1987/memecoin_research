"""Read-only SQLite market cache used by the exploratory backtest engine."""
from __future__ import annotations

import math
import sqlite3
from array import array
from bisect import bisect_left
from collections import OrderedDict
from pathlib import Path
from typing import Any

from memecoin_research.features.volatility import atr_series


class SQLiteMarketStore:
    def __init__(
        self,
        db_path: Path,
        *,
        cache_pools: int = 256,
        cache_pools_5m: int | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self._connection = sqlite3.connect(
            f"file:{self.db_path}?mode=ro", uri=True, check_same_thread=False
        )
        self._connection.row_factory = sqlite3.Row
        self._cache_pools = cache_pools
        self._cache_pools_5m = (
            cache_pools if cache_pools_5m is None else cache_pools_5m
        )
        self._rows_1m_cache: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
        self._rows_5m_cache: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
        self._atr_cache: OrderedDict[str, list[float | None]] = OrderedDict()
        self._compact_1m_cache: dict[str, tuple[array, bytearray, array, array, array, array]] = {}
        self._compact_5m_cache: dict[str, tuple[array, bytearray, array, array]] = {}
        self._swap_compact_cache: dict[str, tuple[array, array, array, array]] = {}
        self._price_series_cache: dict[str, tuple[array, array]] = {}
        self._preloaded = False

    def close(self) -> None:
        self._connection.close()

    def _cache_get(self, cache: OrderedDict, key: str) -> Any:
        if key in cache:
            cache.move_to_end(key)
            return cache[key]
        return None

    def _cache_put(
        self, cache: OrderedDict, key: str, value: Any, *, limit: int | None = None
    ) -> None:
        cache[key] = value
        cache.move_to_end(key)
        max_size = self._cache_pools if limit is None else limit
        while len(cache) > max_size:
            cache.popitem(last=False)

    def preload_for_simulation(self, pools: list[str]) -> None:
        """Load compact simulation data for all pools into typed arrays.

        Intended for the exploratory Random Entry benchmark where thousands of
        deterministic replays repeatedly touch every pool. Compact arrays keep
        memory low enough for forked workers while preserving exact replay
        semantics for the engine and metrics.
        """
        self._rows_1m_cache.clear()
        self._rows_5m_cache.clear()
        self._atr_cache.clear()
        self._compact_1m_cache.clear()
        self._compact_5m_cache.clear()
        self._swap_compact_cache.clear()
        self._price_series_cache.clear()

        seen: set[str] = set()
        unique_pools = []
        for pool in pools:
            if pool not in seen:
                seen.add(pool)
                unique_pools.append(pool)

        def _bar_arrays(
            table: str, pool: str
        ) -> tuple[array, bytearray, array, array, array]:
            starts = array("q")
            missing = bytearray()
            highs = array("d")
            lows = array("d")
            closes = array("d")
            cursor = self._connection.execute(
                f"""
                SELECT ts, status, high, low, close
                FROM {table} WHERE pool = ? ORDER BY ts
                """,
                (pool,),
            )
            nan = math.nan
            for ts, status, high, low, close in cursor:
                starts.append(int(ts))
                missing.append(1 if status == "missing" else 0)
                highs.append(nan if high is None else float(high))
                lows.append(nan if low is None else float(low))
                closes.append(nan if close is None else float(close))
            return starts, missing, highs, lows, closes

        def _compact_atr(
            missing: bytearray,
            highs: array,
            lows: array,
            closes: array,
            period: int = 14,
        ) -> array:
            count = len(highs)
            trs = array("d")
            previous_close: float | None = None
            for index in range(count):
                high = highs[index]
                low = lows[index]
                if math.isnan(high) or math.isnan(low):
                    trs.append(0.0)
                    previous_close = None
                    continue
                if previous_close is None:
                    true_range = high - low
                else:
                    true_range = max(
                        high - low,
                        abs(high - previous_close),
                        abs(low - previous_close),
                    )
                trs.append(true_range)
                close = closes[index]
                previous_close = None if math.isnan(close) else close
            result = array("d", [math.nan]) * count
            window_sum = 0.0
            window_missing = 0
            for index in range(count):
                window_sum += trs[index]
                window_missing += missing[index]
                if index >= period:
                    window_sum -= trs[index - period]
                    window_missing -= missing[index - period]
                if index >= period - 1 and window_missing == 0:
                    result[index] = window_sum / period
            return result

        for index, pool in enumerate(unique_pools):
            starts_1m, missing_1m, high_1m, low_1m, close_1m = _bar_arrays(
                "candles_1m", pool
            )
            starts_5m, missing_5m, high_5m, low_5m, close_5m = _bar_arrays(
                "candles_5m", pool
            )
            atr_5m = _compact_atr(
                missing_5m, high_5m, low_5m, close_5m, period=14
            )

            ts_arr = array("q")
            quote_arr = array("d")
            token_arr = array("d")
            liq_arr = array("d")
            cursor = self._connection.execute(
                """
                SELECT ts, side, quote_reserve, token_reserve, quote_delta
                FROM swaps
                WHERE pool = ?
                ORDER BY ts, block, tx_index, ix_index, inner_index, breakdown_index
                """,
                (pool,),
            )
            for ts, side, quote_raw, token_raw, delta_raw in cursor:
                quote = float(quote_raw)
                delta = float(delta_raw)
                ts_arr.append(int(ts))
                quote_arr.append(quote)
                token_arr.append(float(token_raw))
                if side == "buy":
                    liq_arr.append(quote + delta)
                elif side == "sell":
                    liq_arr.append(max(0.0, quote - delta))
                else:
                    liq_arr.append(quote)
            self._swap_compact_cache[pool] = (
                ts_arr,
                quote_arr,
                token_arr,
                liq_arr,
            )

            liquidity_series = array("d")
            swap_index = 0
            last_liquidity = math.nan
            swap_count = len(ts_arr)
            price_ts = array("q")
            price_close = array("d")
            for bar_index, bar_start in enumerate(starts_1m):
                bar_end = int(bar_start) + 60
                while swap_index < swap_count and ts_arr[swap_index] <= bar_end:
                    last_liquidity = liq_arr[swap_index]
                    swap_index += 1
                liquidity_series.append(last_liquidity)
                if not missing_1m[bar_index] and not math.isnan(close_1m[bar_index]):
                    price_ts.append(bar_end)
                    price_close.append(close_1m[bar_index])

            self._compact_1m_cache[pool] = (
                starts_1m,
                missing_1m,
                high_1m,
                low_1m,
                close_1m,
                liquidity_series,
            )
            self._compact_5m_cache[pool] = (
                starts_5m,
                missing_5m,
                high_5m,
                atr_5m,
            )
            self._price_series_cache[pool] = (price_ts, price_close)
            if (index + 1) % 250 == 0:
                print(
                    f"preloaded compact simulation data {index + 1}/{len(unique_pools)} pools",
                    flush=True,
                )
        self._preloaded = True

    def simulation_arrays(
        self, pool: str
    ) -> tuple[
        array,
        bytearray,
        array,
        array,
        array,
        array,
        array,
        bytearray,
        array,
        array,
    ] | None:
        if not self._preloaded:
            return None
        bars_1m = self._compact_1m_cache.get(pool)
        bars_5m = self._compact_5m_cache.get(pool)
        if bars_1m is None or bars_5m is None:
            return None
        return (*bars_1m, *bars_5m)

    def price_series_arrays(self, pool: str) -> tuple[array, array] | None:
        if not self._preloaded:
            return None
        return self._price_series_cache.get(pool)

    def rows_1m(self, pool: str) -> list[dict[str, Any]]:
        if self._preloaded:
            return self._rows_1m_cache.get(pool, [])
        cached = self._cache_get(self._rows_1m_cache, pool)
        if cached is not None:
            return cached
        rows = self._query_candles("candles_1m", pool)
        self._cache_put(self._rows_1m_cache, pool, rows)
        return rows

    def rows_5m(self, pool: str) -> list[dict[str, Any]]:
        if self._preloaded:
            return self._rows_5m_cache.get(pool, [])
        cached = self._cache_get(self._rows_5m_cache, pool)
        if cached is not None:
            return cached
        rows = self._query_candles("candles_5m", pool)
        self._cache_put(self._rows_5m_cache, pool, rows, limit=self._cache_pools_5m)
        return rows

    def rows_1m_range(
        self, pool: str, start_ts: int, end_ts: int
    ) -> list[dict[str, Any]]:
        """Return compact 1m rows in ``[start_ts, end_ts]`` without full-pool load."""
        cursor = self._connection.execute(
            """
            SELECT ts, status, open, high, low, close, volume_sol,
                   buy_volume_sol, sell_volume_sol
            FROM candles_1m
            WHERE pool = ? AND ts >= ? AND ts <= ?
            ORDER BY ts
            """,
            (pool, int(start_ts), int(end_ts)),
        )
        return [
            {
                "bucket_start_epoch": row["ts"],
                "status": row["status"],
                "open": row["open"],
                "high": row["high"],
                "low": row["low"],
                "close": row["close"],
                "volume_sol": row["volume_sol"],
                "buy_volume_sol": row["buy_volume_sol"],
                "sell_volume_sol": row["sell_volume_sol"],
            }
            for row in cursor
        ]

    def _query_candles(self, table: str, pool: str) -> list[dict[str, Any]]:
        cursor = self._connection.execute(
            f"""
            SELECT ts, status, open, high, low, close, volume_sol, buy_volume_sol, sell_volume_sol
            FROM {table} WHERE pool = ? ORDER BY ts
            """,
            (pool,),
        )
        return [
            {
                "bucket_start_epoch": row["ts"],
                "status": row["status"],
                "open": row["open"],
                "high": row["high"],
                "low": row["low"],
                "close": row["close"],
                "volume_sol": row["volume_sol"],
                "buy_volume_sol": row["buy_volume_sol"],
                "sell_volume_sol": row["sell_volume_sol"],
            }
            for row in cursor
        ]

    def atr_5m_series(self, pool: str) -> list[float | None]:
        if self._preloaded:
            return self._atr_cache.get(pool, [])
        cached = self._cache_get(self._atr_cache, pool)
        if cached is not None:
            return cached
        values = atr_series(self.rows_5m(pool), 14)
        self._cache_put(self._atr_cache, pool, values, limit=self._cache_pools_5m)
        return values

    def _swap_row(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "ts": int(row["ts"]),
            "side": row["side"],
            "price": float(row["price"]),
            "notional": float(row["notional"]),
            "quote_reserve": float(row["quote_reserve"]),
            "token_reserve": float(row["token_reserve"]),
            "quote_delta": float(row["quote_delta"]),
            "block": row["block"],
            "tx_index": row["tx_index"],
            "ix_index": row["ix_index"],
            "inner_index": row["inner_index"],
            "breakdown_index": row["breakdown_index"],
        }

    def first_swap_at_or_after(
        self, pool: str, earliest: int, latest: int
    ) -> dict[str, Any] | None:
        if self._preloaded:
            compact = self._swap_compact_cache.get(pool)
            if compact is None:
                return None
            ts_arr, quote_arr, token_arr, _ = compact
            index = bisect_left(ts_arr, earliest)
            if index >= len(ts_arr) or ts_arr[index] > latest:
                return None
            return {
                "ts": int(ts_arr[index]),
                "quote_reserve": float(quote_arr[index]),
                "token_reserve": float(token_arr[index]),
            }
        cursor = self._connection.execute(
            """
            SELECT ts, side, price, notional, quote_reserve, token_reserve, quote_delta,
                   block, tx_index, ix_index, inner_index, breakdown_index
            FROM swaps
            WHERE pool = ? AND ts >= ? AND ts <= ?
            ORDER BY ts, block, tx_index, ix_index, inner_index, breakdown_index
            LIMIT 1
            """,
            (pool, earliest, latest),
        )
        row = cursor.fetchone()
        return self._swap_row(row) if row is not None else None

    def swaps_between(self, pool: str, start: int, end: int) -> list[dict[str, Any]]:
        cursor = self._connection.execute(
            """
            SELECT ts, side, price, notional, quote_reserve, token_reserve, quote_delta,
                   block, tx_index, ix_index, inner_index, breakdown_index
            FROM swaps
            WHERE pool = ? AND ts >= ? AND ts <= ?
            ORDER BY ts, block, tx_index, ix_index, inner_index, breakdown_index
            """,
            (pool, start, end),
        )
        return [self._swap_row(row) for row in cursor]

    def post_swap_liquidity_at(self, pool: str, ts: int) -> float | None:
        """Return latest post-trade quote reserve at or before ``ts``."""
        if self._preloaded:
            compact = self._swap_compact_cache.get(pool)
            if compact is None:
                return None
            ts_arr, _, _, liq_arr = compact
            index = bisect_left(ts_arr, ts + 1) - 1
            if index < 0:
                return None
            return float(liq_arr[index])
        cursor = self._connection.execute(
            """
            SELECT side, quote_reserve, quote_delta
            FROM swaps
            WHERE pool = ? AND ts <= ?
            ORDER BY ts DESC, block DESC, tx_index DESC, ix_index DESC,
                     inner_index DESC, breakdown_index DESC
            LIMIT 1
            """,
            (pool, ts),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        quote = float(row[1])
        delta = float(row[2])
        if row[0] == "buy":
            return quote + delta
        if row[0] == "sell":
            return max(0.0, quote - delta)
        return quote

    def last_swap_at_or_before(self, pool: str, ts: int) -> dict[str, Any] | None:
        cursor = self._connection.execute(
            """
            SELECT ts, side, price, notional, quote_reserve, token_reserve, quote_delta,
                   block, tx_index, ix_index, inner_index, breakdown_index
            FROM swaps
            WHERE pool = ? AND ts <= ?
            ORDER BY ts DESC, block DESC, tx_index DESC, ix_index DESC, inner_index DESC,
                     breakdown_index DESC
            LIMIT 1
            """,
            (pool, ts),
        )
        row = cursor.fetchone()
        return self._swap_row(row) if row is not None else None

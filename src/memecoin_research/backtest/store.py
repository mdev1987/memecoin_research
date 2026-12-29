"""Read-only SQLite market cache used by the exploratory backtest engine."""
from __future__ import annotations

import sqlite3
from collections import OrderedDict
from pathlib import Path
from typing import Any

from memecoin_research.features.volatility import atr_series


class SQLiteMarketStore:
    def __init__(self, db_path: Path, *, cache_pools: int = 256) -> None:
        self.db_path = Path(db_path)
        self._connection = sqlite3.connect(
            f"file:{self.db_path}?mode=ro", uri=True, check_same_thread=False
        )
        self._connection.row_factory = sqlite3.Row
        self._cache_pools = cache_pools
        self._rows_1m_cache: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
        self._rows_5m_cache: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
        self._atr_cache: OrderedDict[str, list[float | None]] = OrderedDict()

    def close(self) -> None:
        self._connection.close()

    def _cache_get(self, cache: OrderedDict, key: str) -> Any:
        if key in cache:
            cache.move_to_end(key)
            return cache[key]
        return None

    def _cache_put(self, cache: OrderedDict, key: str, value: Any) -> None:
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > self._cache_pools:
            cache.popitem(last=False)

    def rows_1m(self, pool: str) -> list[dict[str, Any]]:
        cached = self._cache_get(self._rows_1m_cache, pool)
        if cached is not None:
            return cached
        rows = self._query_candles("candles_1m", pool)
        self._cache_put(self._rows_1m_cache, pool, rows)
        return rows

    def rows_5m(self, pool: str) -> list[dict[str, Any]]:
        cached = self._cache_get(self._rows_5m_cache, pool)
        if cached is not None:
            return cached
        rows = self._query_candles("candles_5m", pool)
        self._cache_put(self._rows_5m_cache, pool, rows)
        return rows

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
        cached = self._cache_get(self._atr_cache, pool)
        if cached is not None:
            return cached
        values = atr_series(self.rows_5m(pool), 14)
        self._cache_put(self._atr_cache, pool, values)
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

"""Validated 1-minute candles and deterministic 5m/15m derivation.

Candles are keyed by pool and aligned to UTC epoch boundaries. Chain timestamps
are the only market-event clock. An interval is ``valid`` when it contains at
least one economically validated trade, ``no_trade`` when the containing hour
is verified present but has zero trades for the pool, and ``missing`` when the
containing hour is not verified. Missing intervals are never filled.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from .fetch import parse_hour_label
from .io import ZstdJsonlWriter, iter_zstd_json

WSOL = "So11111111111111111111111111111111111111112"


class DataStatus(StrEnum):
    """Per-interval data quality classification."""

    VALID = "valid"
    NO_TRADE = "no_trade"
    MISSING = "missing"


def _iso_utc(epoch_seconds: int) -> str:
    return datetime.fromtimestamp(epoch_seconds, tz=UTC).isoformat().replace("+00:00", "Z")


def _valid_trade_rows(
    normalized_paths: Sequence[Path],
    *,
    pools: set[str] | None,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    trades: list[dict[str, Any]] = []
    metadata: dict[str, dict[str, Any]] = {}
    conflicts: set[str] = set()
    seen_canonical_ids: set[str] = set()
    for path in normalized_paths:
        for _, row in iter_zstd_json(Path(path)):
            if row.get("canonical_duplicate"):
                continue
            if row.get("disposition") != "accepted_research_trade":
                continue
            canonical_id = row.get("canonical_id")
            if not isinstance(canonical_id, str) or not canonical_id:
                continue
            if canonical_id in seen_canonical_ids:
                continue
            seen_canonical_ids.add(canonical_id)
            if row.get("protocol") != "PUMPSWAP":
                continue
            trade = row.get("trade") or {}
            if trade.get("side") not in ("buy", "sell"):
                continue
            if trade.get("normalization_status") != "ok":
                continue
            if trade.get("quote_mint") != WSOL:
                continue
            if trade.get("price_status") != "ok":
                continue
            pool = trade.get("pool")
            mint = trade.get("mint")
            quote_mint = trade.get("quote_mint")
            timestamp = row.get("timestamp")
            price = trade.get("normalized_price_sol")
            notional = trade.get("normalized_notional_sol")
            if not (
                isinstance(pool, str)
                and pool
                and isinstance(mint, str)
                and mint
                and quote_mint == WSOL
                and isinstance(timestamp, int)
                and not isinstance(timestamp, bool)
                and isinstance(price, (int, float))
                and not isinstance(price, bool)
                and price > 0
                and isinstance(notional, (int, float))
                and not isinstance(notional, bool)
                and notional > 0
            ):
                continue
            if pools is not None and pool not in pools:
                continue
            meta = {"pool": pool, "mint": mint, "quote_mint": quote_mint}
            previous_meta = metadata.get(pool)
            if previous_meta is None:
                metadata[pool] = meta
            elif previous_meta != meta:
                conflicts.add(pool)
            trades.append(
                {
                    "pool": pool,
                    "mint": mint,
                    "quote_mint": quote_mint,
                    "side": trade["side"],
                    "timestamp": int(timestamp),
                    "price_sol": float(price),
                    "notional_sol": float(notional),
                    "source_hour": row.get("source_hour"),
                    "source_line": (
                        int(row["source_line"])
                        if isinstance(row.get("source_line"), int)
                        else 0
                    ),
                }
            )
    if conflicts:
        raise ValueError(f"conflicting pool metadata for pools: {sorted(conflicts)}")
    return trades, metadata


def generate_1m_candles(
    normalized_paths: Sequence[Path],
    *,
    window_start_epoch: int,
    window_end_epoch: int,
    covered_hour_starts: Iterable[int],
    pools: set[str] | None = None,
    interval_seconds: int = 60,
) -> list[dict[str, Any]]:
    """Generate completed 1m candles over ``[window_start, window_end)``.

    ``covered_hour_starts`` lists UTC hour-start epochs verified to have
    complete source data. Any minute whose hour is not listed is ``missing``.
    """
    if interval_seconds != 60:
        raise ValueError("base candles must be 1-minute intervals")
    if window_end_epoch <= window_start_epoch:
        raise ValueError("window_end_epoch must be greater than window_start_epoch")
    start_bucket = (window_start_epoch // interval_seconds) * interval_seconds
    end_bucket = (window_end_epoch // interval_seconds) * interval_seconds
    covered = set(covered_hour_starts)

    trades, metadata = _valid_trade_rows(normalized_paths, pools=pools)
    by_pool_minute: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for trade in trades:
        ts = trade["timestamp"]
        bucket = (ts // interval_seconds) * interval_seconds
        if bucket < start_bucket or bucket >= end_bucket:
            continue
        if ts < bucket or ts >= bucket + interval_seconds:
            continue
        by_pool_minute[(trade["pool"], bucket)].append(trade)

    pool_names = sorted(metadata)
    candles: list[dict[str, Any]] = []
    for pool in pool_names:
        meta = metadata[pool]
        for bucket in range(start_bucket, end_bucket, interval_seconds):
            hour_start = (bucket // 3600) * 3600
            trades_in_bucket = by_pool_minute.get((pool, bucket), [])
            base = {
                "schema_version": "stage1_candles_v1",
                "provider": "shrine",
                "interval": "1m",
                "interval_seconds": interval_seconds,
                "bucket_start_epoch": bucket,
                "bucket_start_utc": _iso_utc(bucket),
                "pool": pool,
                "mint": meta["mint"],
                "quote_mint": meta["quote_mint"],
            }
            if hour_start not in covered:
                candles.append(
                    {
                        **base,
                        "status": DataStatus.MISSING.value,
                        "open": None,
                        "high": None,
                        "low": None,
                        "close": None,
                        "volume_sol": None,
                        "buy_volume_sol": None,
                        "sell_volume_sol": None,
                        "trade_count": None,
                        "source_hours": [],
                    }
                )
                continue
            if not trades_in_bucket:
                candles.append(
                    {
                        **base,
                        "status": DataStatus.NO_TRADE.value,
                        "open": None,
                        "high": None,
                        "low": None,
                        "close": None,
                        "volume_sol": 0.0,
                        "buy_volume_sol": 0.0,
                        "sell_volume_sol": 0.0,
                        "trade_count": 0,
                        "source_hours": [],
                    }
                )
                continue
            ordered = sorted(
                trades_in_bucket,
                key=lambda item: (
                    item["timestamp"],
                    item["source_hour"],
                    item["source_line"],
                    item["pool"],
                ),
            )
            prices = [item["price_sol"] for item in ordered]
            buy_volume = sum(
                item["notional_sol"] for item in ordered if item["side"] == "buy"
            )
            sell_volume = sum(
                item["notional_sol"] for item in ordered if item["side"] == "sell"
            )
            candles.append(
                {
                    **base,
                    "status": DataStatus.VALID.value,
                    "open": prices[0],
                    "high": max(prices),
                    "low": min(prices),
                    "close": prices[-1],
                    "volume_sol": buy_volume + sell_volume,
                    "buy_volume_sol": buy_volume,
                    "sell_volume_sol": sell_volume,
                    "trade_count": len(ordered),
                    "source_hours": sorted(
                        {str(item["source_hour"]) for item in ordered}
                    ),
                }
            )
    return candles


def derive_candles(
    candles_1m: Sequence[dict[str, Any]], *, factor: int
) -> list[dict[str, Any]]:
    """Derive deterministic 5m/15m candles only from validated 1m input."""
    if factor <= 1:
        raise ValueError("derivation factor must be greater than 1")
    width_seconds = 60 * factor
    by_pool: dict[str, dict[int, dict[str, Any]]] = defaultdict(dict)
    metadata: dict[str, dict[str, Any]] = {}
    allowed_statuses = {status.value for status in DataStatus}
    for candle in candles_1m:
        if candle.get("interval_seconds") != 60:
            raise ValueError("derive_candles requires 1m candle inputs")
        if candle.get("status") not in allowed_statuses:
            raise ValueError(f"unknown 1m candle status: {candle.get('status')!r}")
        bucket = candle.get("bucket_start_epoch")
        if not isinstance(bucket, int) or isinstance(bucket, bool) or bucket % 60 != 0:
            raise ValueError(f"1m candle bucket is not minute-aligned: {bucket!r}")
        pool = candle["pool"]
        if bucket in by_pool[pool]:
            raise ValueError(f"duplicate 1m candle for pool {pool} at {bucket}")
        by_pool[pool][bucket] = candle
        metadata[pool] = {
            "mint": candle["mint"],
            "quote_mint": candle["quote_mint"],
        }

    derived: list[dict[str, Any]] = []
    for pool in sorted(by_pool):
        minutes = by_pool[pool]
        if not minutes:
            continue
        first_minute = min(minutes)
        last_minute = max(minutes)
        first_bucket = (first_minute // width_seconds) * width_seconds
        last_bucket = (last_minute // width_seconds) * width_seconds
        for bucket in range(first_bucket, last_bucket + width_seconds, width_seconds):
            constituents = [
                minutes.get(bucket + minute_index * 60) for minute_index in range(factor)
            ]
            missing_count = sum(
                1
                for item in constituents
                if item is None or item.get("status") == DataStatus.MISSING.value
            )
            no_trade_count = sum(
                1
                for item in constituents
                if item is not None and item.get("status") == DataStatus.NO_TRADE.value
            )
            valid_items = [
                item
                for item in constituents
                if item is not None and item.get("status") == DataStatus.VALID.value
            ]
            base = {
                "schema_version": "stage1_candles_v1",
                "provider": "shrine",
                "interval": f"{factor}m",
                "interval_seconds": width_seconds,
                "bucket_start_epoch": bucket,
                "bucket_start_utc": _iso_utc(bucket),
                "pool": pool,
                "mint": metadata[pool]["mint"],
                "quote_mint": metadata[pool]["quote_mint"],
                "derived_from": "1m",
                "constituent_minute_count": factor,
                "valid_minute_count": len(valid_items),
                "no_trade_minute_count": no_trade_count,
                "missing_minute_count": missing_count,
            }
            if missing_count:
                derived.append(
                    {
                        **base,
                        "status": DataStatus.MISSING.value,
                        "open": None,
                        "high": None,
                        "low": None,
                        "close": None,
                        "volume_sol": None,
                        "buy_volume_sol": None,
                        "sell_volume_sol": None,
                        "trade_count": None,
                        "source_hours": [],
                    }
                )
                continue
            if not valid_items:
                derived.append(
                    {
                        **base,
                        "status": DataStatus.NO_TRADE.value,
                        "open": None,
                        "high": None,
                        "low": None,
                        "close": None,
                        "volume_sol": 0.0,
                        "buy_volume_sol": 0.0,
                        "sell_volume_sol": 0.0,
                        "trade_count": 0,
                        "source_hours": [],
                    }
                )
                continue
            ordered_valid = sorted(valid_items, key=lambda item: item["bucket_start_epoch"])
            derived.append(
                {
                    **base,
                    "status": DataStatus.VALID.value,
                    "open": ordered_valid[0]["open"],
                    "high": max(item["high"] for item in ordered_valid),
                    "low": min(item["low"] for item in ordered_valid),
                    "close": ordered_valid[-1]["close"],
                    "volume_sol": sum(item["volume_sol"] for item in ordered_valid),
                    "buy_volume_sol": sum(
                        item["buy_volume_sol"] for item in ordered_valid
                    ),
                    "sell_volume_sol": sum(
                        item["sell_volume_sol"] for item in ordered_valid
                    ),
                    "trade_count": sum(item["trade_count"] for item in ordered_valid),
                    "source_hours": sorted(
                        {
                            hour
                            for item in ordered_valid
                            for hour in item.get("source_hours", [])
                        }
                    ),
                }
            )
    return derived


def write_candles(path: Path, candles: Sequence[dict[str, Any]]) -> None:
    """Write candles as deterministic zstd-compressed JSON Lines."""
    path = Path(path)
    temp = path.with_name(f".{path.name}.tmp")
    try:
        with ZstdJsonlWriter(temp) as writer:
            for candle in candles:
                writer.write(candle)
        temp.replace(path)
    except Exception:
        temp.unlink(missing_ok=True)
        raise


def summarize_candles(candles: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Count intervals by status without altering candle rows."""
    by_status: Counter[str] = Counter()
    by_interval_status: dict[str, Counter[str]] = defaultdict(Counter)
    pools: set[str] = set()
    for candle in candles:
        status = str(candle.get("status"))
        interval = str(candle.get("interval"))
        pools.add(str(candle.get("pool")))
        by_status[status] += 1
        by_interval_status[interval][status] += 1
    return {
        "rows": len(candles),
        "pools": len(pools),
        "by_status": dict(sorted(by_status.items())),
        "by_interval_status": {
            interval: dict(sorted(counts.items()))
            for interval, counts in sorted(by_interval_status.items())
        },
    }


def hour_label_for_start(epoch: int) -> str:
    """Convert a UTC hour-start epoch into the project's archive hour label."""
    dt = datetime.fromtimestamp(epoch, tz=UTC)
    return parse_hour_label(dt.strftime("%Y-%m-%d_%H")).label

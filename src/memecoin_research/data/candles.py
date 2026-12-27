"""Validated 1-minute candles and deterministic 5m/15m derivation.

Candles are keyed by pool and aligned to UTC epoch boundaries. Chain timestamps
are the only market-event clock and have second resolution. Individual
PumpSwap breakdown swaps are consumed in canonical chain order
``block -> txIndex -> ixIndex -> innerIndex -> breakdown_index``; archive line
numbers and observation timestamps are provenance only.

A minute is ``valid`` when it contains at least one validated individual swap,
``no_trade`` when the containing hour is verified present but has zero
validated swaps and no quarantined/invalid trade event affects the minute, and
``missing`` when the hour is not verified or a quarantined/invalid trade event
affects that ``(mint, pool, minute)``. Missing intervals are never filled.
``no_trade`` carries the previous valid close into OHLC with zero volume;
``missing`` has null OHLC/volume and breaks carry/EMA continuity.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from .fetch import parse_hour_label
from .io import ZstdJsonlWriter, iter_zstd_json

WSOL = "So11111111111111111111111111111111111111112"
CANDLE_SCHEMA_VERSION = "stage1_candles_v1_1"


class DataStatus(StrEnum):
    """Per-interval data quality classification."""

    VALID = "valid"
    NO_TRADE = "no_trade"
    MISSING = "missing"


def _iso_utc(epoch_seconds: int) -> str:
    return datetime.fromtimestamp(epoch_seconds, tz=UTC).isoformat().replace("+00:00", "Z")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _second_timestamp(value: Any) -> int | None:
    if _is_int(value):
        return int(value)
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    return None


def _parse_raw_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return None
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text[0] == "-":
            return -int(text[1:]) if text[1:].isdigit() else None
        return int(text) if text.isdigit() else None
    return None


def _swap_order_key(
    swap: dict[str, Any], row: dict[str, Any]
) -> tuple[int, int, int, int, int] | None:
    order_key = swap.get("order_key")
    if (
        isinstance(order_key, list)
        and len(order_key) == 5
        and all(_is_int(part) for part in order_key)
    ):
        return tuple(int(part) for part in order_key)  # type: ignore[return-value]
    values = (
        row.get("block"),
        row.get("txIndex"),
        swap.get("ixIndex"),
        swap.get("innerIndex"),
        swap.get("breakdown_index", swap.get("index")),
    )
    if all(_is_int(part) for part in values):
        return tuple(int(part) for part in values)  # type: ignore[return-value]
    return None


def _collect_trades_and_affected(
    normalized_paths: Sequence[Path],
    *,
    pools: set[str] | None,
    window_start_epoch: int,
    window_end_epoch: int,
) -> tuple[
    dict[str, dict[str, Any]],
    dict[tuple[str, int], list[dict[str, Any]]],
    dict[tuple[str, int], set[str]],
]:
    metadata: dict[str, dict[str, Any]] = {}
    candidates: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    affected: dict[tuple[str, int], set[str]] = defaultdict(set)
    seen_canonical_ids: set[str] = set()

    def register_metadata(pool: str, mint: str) -> None:
        meta = {"pool": pool, "mint": mint, "quote_mint": WSOL}
        previous = metadata.get(pool)
        if previous is None:
            metadata[pool] = meta
        elif previous != meta:
            conflicting_pools.add(pool)

    conflicting_pools: set[str] = set()

    for path in normalized_paths:
        for _, row in iter_zstd_json(Path(path)):
            if row.get("canonical_duplicate"):
                continue
            if row.get("disposition") == "malformed":
                continue
            if row.get("protocol") != "PUMPSWAP":
                continue
            if row.get("action") not in ("buy", "sell"):
                continue
            trade = row.get("trade") or {}
            quote_mint = row.get("quoteMint") or trade.get("quote_mint")
            canonical_id = row.get("canonical_id")
            if isinstance(canonical_id, str) and canonical_id:
                if canonical_id in seen_canonical_ids:
                    continue
                seen_canonical_ids.add(canonical_id)
            pool = row.get("pool") or trade.get("pool")
            mint = row.get("mint") or trade.get("mint")
            timestamp = _second_timestamp(row.get("timestamp"))
            if not (
                isinstance(pool, str)
                and pool
                and isinstance(mint, str)
                and mint
                and timestamp is not None
            ):
                continue
            bucket = (timestamp // 60) * 60
            if bucket < window_start_epoch or bucket >= window_end_epoch:
                continue
            if pools is not None and pool not in pools:
                continue
            is_accepted = row.get("disposition") == "accepted_research_trade"
            normalization = row.get("normalization") or {}
            if quote_mint != WSOL:
                # Valid non-WSOL trades are outside the PumpSwap WSOL candle
                # lane and must not invalidate or create WSOL pool candles.
                # Quarantined rows with a missing/invalid quote MINT are
                # treated as invalid trade events for the affected minute.
                if row.get("disposition") != "quarantined":
                    continue
                register_metadata(pool, mint)
                minute_key = (pool, bucket)
                reasons = set(str(item) for item in row.get("quarantine_reasons") or [])
                reasons.update(
                    str(item) for item in normalization.get("reasons") or []
                )
                reasons.add("invalid_or_missing_quote_trade_event")
                affected[minute_key].update(reasons)
                continue
            register_metadata(pool, mint)
            minute_key = (pool, bucket)
            if not is_accepted:
                reasons = set(str(item) for item in row.get("quarantine_reasons") or [])
                reasons.update(
                    str(item) for item in normalization.get("reasons") or []
                )
                if not reasons:
                    reasons.add("non_accepted_trade_event")
                affected[minute_key].update(reasons)
                continue

            failures: list[str] = []
            if trade.get("normalization_status") != "ok":
                failures.append("normalization_status_not_ok")
            if trade.get("price_status") != "ok":
                failures.append("price_status_not_ok")
            swaps = row.get("swaps")
            if not isinstance(swaps, list) or not swaps:
                failures.append("accepted_trade_without_valid_swaps")
                swaps = []
            parsed_swaps: list[dict[str, Any]] = []
            for swap in swaps:
                if not isinstance(swap, dict):
                    failures.append("invalid_swap_record")
                    continue
                if swap.get("valid") is not True:
                    failures.append("swap_not_valid")
                    continue
                if swap.get("price_status") != "ok":
                    failures.append("swap_price_not_ok")
                    continue
                side = swap.get("action")
                if side not in ("buy", "sell"):
                    failures.append("invalid_swap_side")
                    continue
                identity = swap.get("swap_identity") or {}
                swap_id = swap.get("swap_id")
                if not (
                    isinstance(swap_id, str)
                    and swap_id
                    and identity.get("signature") == row.get("signature")
                    and _is_int(identity.get("ixIndex"))
                    and _is_int(identity.get("innerIndex"))
                    and _is_int(identity.get("breakdown_index"))
                ):
                    failures.append("missing_or_invalid_swap_identity")
                    continue
                order_key = _swap_order_key(swap, row)
                if order_key is None:
                    failures.append("missing_or_invalid_swap_order_key")
                    continue
                price = swap.get("pool_price_sol")
                if not _is_number(price) or float(price) <= 0:
                    failures.append("missing_or_invalid_pool_price")
                    continue
                quote_raw = _parse_raw_int(swap.get("trader_quote_amount_raw"))
                if quote_raw is None or quote_raw <= 0:
                    failures.append("missing_or_invalid_trader_quote_amount")
                    continue
                if swap.get("pool") not in (None, pool) or swap.get("mint") not in (
                    None,
                    mint,
                ):
                    failures.append("swap_pool_or_mint_mismatch")
                    continue
                parsed_swaps.append(
                    {
                        "pool": pool,
                        "mint": mint,
                        "quote_mint": WSOL,
                        "side": side,
                        "timestamp": timestamp,
                        "bucket_start_epoch": bucket,
                        "order_key": order_key,
                        "swap_id": swap_id,
                        "price_sol": float(price),
                        "notional_sol": quote_raw / 1e9,
                        "source_hour": row.get("source_hour"),
                        "source_line": (
                            int(row["source_line"])
                            if _is_int(row.get("source_line"))
                            else 0
                        ),
                    }
                )
            if failures:
                affected[minute_key].update(failures)
                continue
            candidates[minute_key].extend(parsed_swaps)

    if conflicting_pools:
        raise ValueError(
            f"conflicting pool metadata for pools: {sorted(conflicting_pools)}"
        )

    # A swap identity must be unique among accepted swaps. If the same identity
    # appears twice, fail closed for every affected minute rather than pick one.
    by_swap_id: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for (pool, bucket), items in candidates.items():
        for item in items:
            by_swap_id[item["swap_id"]].append((pool, bucket))
    for locations in by_swap_id.values():
        if len(locations) > 1:
            for key in locations:
                affected[key].add("duplicate_swap_identity")

    return metadata, candidates, affected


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
    complete source data. Any minute whose hour is not listed, or that is
    affected by a quarantined/invalid trade event, is ``missing``.
    """
    if interval_seconds != 60:
        raise ValueError("base candles must be 1-minute intervals")
    if window_end_epoch <= window_start_epoch:
        raise ValueError("window_end_epoch must be greater than window_start_epoch")
    start_bucket = (window_start_epoch // interval_seconds) * interval_seconds
    end_bucket = (window_end_epoch // interval_seconds) * interval_seconds
    covered = set(covered_hour_starts)

    metadata, by_pool_minute, affected = _collect_trades_and_affected(
        normalized_paths,
        pools=pools,
        window_start_epoch=start_bucket,
        window_end_epoch=end_bucket,
    )

    candles: list[dict[str, Any]] = []
    for pool in sorted(metadata):
        meta = metadata[pool]
        previous_valid_close: float | None = None
        for bucket in range(start_bucket, end_bucket, interval_seconds):
            hour_start = (bucket // 3600) * 3600
            minute_key = (pool, bucket)
            base = {
                "schema_version": CANDLE_SCHEMA_VERSION,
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
                previous_valid_close = None
                candles.append(
                    {
                        **base,
                        "status": DataStatus.MISSING.value,
                        "missing_reason": "hour_not_covered",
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
            if minute_key in affected:
                previous_valid_close = None
                candles.append(
                    {
                        **base,
                        "status": DataStatus.MISSING.value,
                        "missing_reason": "quarantined_or_invalid_trade_event",
                        "missing_reasons": sorted(affected[minute_key]),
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
            trades_in_bucket = by_pool_minute.get(minute_key, [])
            if not trades_in_bucket:
                if previous_valid_close is None:
                    ohlc = {
                        "open": None,
                        "high": None,
                        "low": None,
                        "close": None,
                    }
                else:
                    ohlc = {
                        "open": previous_valid_close,
                        "high": previous_valid_close,
                        "low": previous_valid_close,
                        "close": previous_valid_close,
                    }
                candles.append(
                    {
                        **base,
                        "status": DataStatus.NO_TRADE.value,
                        **ohlc,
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
                key=lambda item: (item["order_key"], item["swap_id"]),
            )
            prices = [item["price_sol"] for item in ordered]
            buy_volume = sum(
                item["notional_sol"] for item in ordered if item["side"] == "buy"
            )
            sell_volume = sum(
                item["notional_sol"] for item in ordered if item["side"] == "sell"
            )
            close = prices[-1]
            previous_valid_close = close
            candles.append(
                {
                    **base,
                    "status": DataStatus.VALID.value,
                    "open": prices[0],
                    "high": max(prices),
                    "low": min(prices),
                    "close": close,
                    "volume_sol": buy_volume + sell_volume,
                    "buy_volume_sol": buy_volume,
                    "sell_volume_sol": sell_volume,
                    "trade_count": len(ordered),
                    "source_hours": sorted(
                        {
                            str(item["source_hour"])
                            for item in ordered
                            if item.get("source_hour") is not None
                        }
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
        if not _is_int(bucket) or bucket % 60 != 0:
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
        previous_valid_close: float | None = None
        window_invalidated = False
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
                "schema_version": CANDLE_SCHEMA_VERSION,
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
                previous_valid_close = None
                window_invalidated = True
                derived.append(
                    {
                        **base,
                        "status": DataStatus.MISSING.value,
                        "missing_reason": "constituent_minute_missing",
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
                carry = previous_valid_close
                if carry is None and not window_invalidated:
                    for item in reversed(constituents):
                        if item is not None and _is_number(item.get("close")):
                            carry = float(item["close"])
                            break
                previous_valid_close = carry
                if carry is None:
                    ohlc = {"open": None, "high": None, "low": None, "close": None}
                else:
                    ohlc = {"open": carry, "high": carry, "low": carry, "close": carry}
                derived.append(
                    {
                        **base,
                        "status": DataStatus.NO_TRADE.value,
                        **ohlc,
                        "volume_sol": 0.0,
                        "buy_volume_sol": 0.0,
                        "sell_volume_sol": 0.0,
                        "trade_count": 0,
                        "source_hours": [],
                    }
                )
                continue
            ordered_valid = sorted(
                valid_items, key=lambda item: item["bucket_start_epoch"]
            )
            close = ordered_valid[-1]["close"]
            previous_valid_close = float(close)
            window_invalidated = False
            derived.append(
                {
                    **base,
                    "status": DataStatus.VALID.value,
                    "open": ordered_valid[0]["open"],
                    "high": max(item["high"] for item in ordered_valid),
                    "low": min(item["low"] for item in ordered_valid),
                    "close": close,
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
    path.parent.mkdir(parents=True, exist_ok=True)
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

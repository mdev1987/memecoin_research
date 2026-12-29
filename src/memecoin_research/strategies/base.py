"""Shared deterministic signal interface for exploratory strategy screening."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class Signal:
    strategy: str
    pool: str
    mint: str
    signal_ts: int
    reference_price: float
    stop_price: float
    invalidation_price: float
    reason: str


def candle_end(candle: dict[str, Any]) -> int:
    return int(candle["bucket_start_epoch"]) + int(candle.get("interval_seconds", 60))


def is_missing(candle: dict[str, Any]) -> bool:
    return candle.get("status") == "missing"


def is_bullish(candle: dict[str, Any]) -> bool:
    if candle.get("status") == "missing":
        return False
    open_p = candle.get("open")
    close_p = candle.get("close")
    if open_p is None or close_p is None:
        return False
    return float(close_p) > float(open_p)

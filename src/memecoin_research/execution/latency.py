"""Entry and exit latency scenario helpers."""
from __future__ import annotations

from collections.abc import Iterable


def normalize_delays(delays: Iterable[int | float]) -> list[float]:
    values = sorted({float(delay) for delay in delays})
    if any(value < 0 for value in values):
        raise ValueError("execution delays must be non-negative")
    return values

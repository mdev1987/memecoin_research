"""Random Entry benchmark helpers using matched universes and exits."""
from __future__ import annotations

import random
from bisect import bisect_right
from typing import Any

from memecoin_research.strategies.base import Signal


def build_random_entry_signal(
    *,
    pool: str,
    mint: str,
    signal_ts: int,
    rows_1m: list[dict[str, Any]],
    stop_buffer_fraction: float,
) -> Signal | None:
    """Create a deterministic structural-stop Random Entry signal at a 1m close."""
    if not rows_1m:
        return None
    starts = [int(row["bucket_start_epoch"]) for row in rows_1m]
    last_index = bisect_right(starts, signal_ts - 60) - 1
    if last_index < 0:
        return None
    last = rows_1m[last_index]
    if (
        int(last["bucket_start_epoch"]) + 60 != signal_ts
        or last.get("status") == "missing"
        or last.get("close") is None
    ):
        return None
    recent: list[dict[str, Any]] = []
    cursor = last_index
    while cursor >= 0 and len(recent) < 15:
        row = rows_1m[cursor]
        if (
            row.get("status") != "missing"
            and row.get("close") is not None
            and row.get("low") is not None
        ):
            recent.append(row)
        cursor -= 1
    if len(recent) < 15:
        return None
    reference = float(last["close"])
    structural_low = min(float(row["low"]) for row in recent)
    stop = structural_low * (1.0 - stop_buffer_fraction)
    if not (0 < stop < reference):
        return None
    return Signal(
        strategy="random_entry",
        pool=pool,
        mint=mint,
        signal_ts=signal_ts,
        reference_price=reference,
        stop_price=stop,
        invalidation_price=structural_low,
        reason="random_eligible_entry_structural_stop",
    )


def sample_random_entry_times(
    eligible_pool_times: list[tuple[str, int]],
    *,
    count: int,
    seed: int,
) -> list[tuple[str, int]]:
    rng = random.Random(seed)
    if count <= 0:
        return []
    if count > len(eligible_pool_times):
        count = len(eligible_pool_times)
    indices = sorted(rng.sample(range(len(eligible_pool_times)), count))
    return [eligible_pool_times[i] for i in indices]

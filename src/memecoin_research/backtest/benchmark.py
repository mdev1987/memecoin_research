"""Random Entry benchmark helpers using matched universes and exits."""
from __future__ import annotations

import random
from bisect import bisect_right
from collections.abc import Callable, Sequence
from typing import Any

from memecoin_research.strategies.base import Signal


def build_random_entry_signal(
    *,
    pool: str,
    mint: str,
    signal_ts: int,
    rows_1m: list[dict[str, Any]] | None = None,
    stop_distance_fraction: float,
    eligibility_check: Callable[[str, int], bool] | None = None,
    reference_price: float | None = None,
) -> Signal | None:
    """Create a deterministic Random Entry signal at a completed 1m close.

    The stop distance is sampled from the matched strategy's actual Train-data
    StopDistance distribution instead of using a fixed structural buffer.
    ``reference_price`` may be supplied by a pre-indexed shared eligibility
    evaluator to avoid rebuilding per-pool candle starts for every sample.
    """
    if not (0.0 < float(stop_distance_fraction) < 1.0):
        return None
    if eligibility_check is not None and not eligibility_check(pool, signal_ts):
        return None
    if reference_price is None:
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
        reference = float(last["close"])
    else:
        reference = float(reference_price)
    if reference <= 0:
        return None
    stop = reference * (1.0 - float(stop_distance_fraction))
    if not (0 < stop < reference):
        return None
    return Signal(
        strategy="random_entry",
        pool=pool,
        mint=mint,
        signal_ts=signal_ts,
        reference_price=reference,
        stop_price=stop,
        invalidation_price=stop,
        reason="random_eligible_entry_sampled_stop_distance",
    )


def sample_random_entry_times(
    eligible_pool_minutes: Sequence[tuple[int, str]],
    *,
    count: int,
    seed: int,
) -> list[tuple[int, str]]:
    """Sample deterministic eligible ``(signal_ts, pool)`` opportunities."""
    rng = random.Random(seed)
    if count <= 0:
        return []
    if count > len(eligible_pool_minutes):
        count = len(eligible_pool_minutes)
    indices = sorted(rng.sample(range(len(eligible_pool_minutes)), count))
    return [eligible_pool_minutes[i] for i in indices]


def collect_strategy_stop_distances(trades: Sequence[dict[str, Any]]) -> list[float]:
    """Return observed strategy StopDistance fractions from accepted trades."""
    distances: list[float] = []
    for trade in trades:
        raw = trade.get("sizing_stop_distance_fraction")
        if raw is not None:
            distance = float(raw)
        else:
            entry_price = trade.get("entry_price")
            stop_price = trade.get("initial_stop_price")
            if entry_price is None or stop_price is None:
                continue
            entry = float(entry_price)
            if entry <= 0:
                continue
            distance = (entry - float(stop_price)) / entry
        if 0.0 < distance < 1.0:
            distances.append(distance)
    distances.sort()
    return distances


def sample_stop_distance(distances: Sequence[float], rng: random.Random) -> float | None:
    if not distances:
        return None
    return float(distances[rng.randrange(len(distances))])

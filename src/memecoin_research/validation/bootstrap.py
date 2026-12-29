"""Mint-cluster bootstrap confidence intervals."""
from __future__ import annotations

import random
from collections import defaultdict
from typing import Any


def cluster_bootstrap_mean(
    trades: list[dict[str, Any]],
    *,
    value_key: str = "pnl_sol",
    cluster_key: str = "mint",
    iterations: int = 2000,
    seed: int = 20261229,
    confidence: float = 0.95,
) -> dict[str, Any]:
    clusters: dict[str, list[float]] = defaultdict(list)
    for trade in trades:
        clusters[str(trade[cluster_key])].append(float(trade[value_key]))
    keys = sorted(clusters)
    if not keys:
        return {
            "clusters": 0,
            "trades": 0,
            "iterations": iterations,
            "mean": 0.0,
            "ci_low": 0.0,
            "ci_high": 0.0,
            "confidence": confidence,
        }
    rng = random.Random(seed)
    means: list[float] = []
    n = len(keys)
    for _ in range(iterations):
        total = 0.0
        count = 0
        for _ in range(n):
            key = keys[rng.randrange(n)]
            values = clusters[key]
            total += sum(values)
            count += len(values)
        means.append(total / count if count else 0.0)
    means.sort()
    alpha = (1.0 - confidence) / 2.0
    low_idx = int(alpha * (iterations - 1))
    high_idx = int((1.0 - alpha) * (iterations - 1))
    all_values = [v for values in clusters.values() for v in values]
    return {
        "clusters": n,
        "trades": len(all_values),
        "iterations": iterations,
        "mean": sum(all_values) / len(all_values),
        "ci_low": means[low_idx],
        "ci_high": means[high_idx],
        "confidence": confidence,
    }

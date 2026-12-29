"""Mint-level chronological 60/20/20 Train, Validation, and Test splits.

For the 10-day (240-hour) final dataset: Days 1-6 Train, Days 7-8 Validation,
Days 9-10 final Test. The 72-hour exploratory screening uses the early
Train-equivalent window only and does not touch final Validation/Test.
"""
from __future__ import annotations

from typing import Any

TRAIN = "train"
VALIDATION = "validation"
TEST = "test"


def assign_partitions(
    migrations: list[dict[str, Any]],
    *,
    dataset_start_ts: int,
    dataset_end_ts: int,
) -> dict[str, str]:
    span = dataset_end_ts - dataset_start_ts
    train_end = dataset_start_ts + 0.6 * span
    validation_end = dataset_start_ts + 0.8 * span
    result: dict[str, str] = {}
    for item in migrations:
        mint = item["mint"]
        ts = int(item["timestamp"])
        if ts < train_end:
            partition = TRAIN
        elif ts < validation_end:
            partition = VALIDATION
        else:
            partition = TEST
        previous = result.get(mint)
        if previous is not None and previous != partition:
            raise ValueError(f"mint spans multiple partitions: {mint}")
        result[mint] = partition
    return result

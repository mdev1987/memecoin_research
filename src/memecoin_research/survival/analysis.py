"""Stage 2-style initial token survival classification at 30, 60, and 240 minutes.

The 72-hour progressive phase uses this initial eligibility analysis as an
exploratory data-quality/population check. It does not replace the formal
10-day Stage 2 feasibility gate.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

ALIVE = "alive"
DEAD = "dead"
UNKNOWN = "unknown"
RIGHT_CENSORED = "right_censored"


@dataclass(frozen=True, slots=True)
class HorizonObservation:
    horizon_minutes: int
    evaluation_ts: int
    coverage_ok: bool
    liquidity_sol: float | None
    trailing_volume_sol: float | None


def classify_horizon(
    observation: HorizonObservation,
    *,
    migration_ts: int,
    dataset_end_ts: int,
    min_liquidity_sol: float = 10.0,
    min_volume_sol: float = 1.0,
) -> str:
    evaluation_ts = migration_ts + observation.horizon_minutes * 60
    if evaluation_ts > dataset_end_ts:
        return RIGHT_CENSORED
    if not observation.coverage_ok:
        return UNKNOWN
    if observation.liquidity_sol is None or observation.trailing_volume_sol is None:
        return UNKNOWN
    if (
        observation.liquidity_sol >= min_liquidity_sol
        and observation.trailing_volume_sol >= min_volume_sol
    ):
        return ALIVE
    return DEAD


def summarize_survival(
    token_records: list[dict[str, Any]],
    horizons_minutes: list[int],
) -> dict[str, Any]:
    per_horizon: dict[str, dict[str, int]] = {}
    for minutes in horizons_minutes:
        counts = {ALIVE: 0, DEAD: 0, UNKNOWN: 0, RIGHT_CENSORED: 0}
        key = f"{minutes}m"
        for record in token_records:
            status = record["horizons"][key]["status"]
            counts[status] = counts.get(status, 0) + 1
        per_horizon[key] = counts
    warmup_tokens = sum(1 for r in token_records if r.get("warmup_sufficient"))
    valid_tokens = sum(1 for r in token_records if r.get("valid_token"))
    return {
        "token_count": len(token_records),
        "valid_tokens": valid_tokens,
        "warmup_sufficient_tokens": warmup_tokens,
        "per_horizon": per_horizon,
        "stage2_minimums": {
            "min_valid_tokens": 300,
            "min_warmup_tokens": 200,
            "passed": valid_tokens >= 300 and warmup_tokens >= 200,
        },
    }

"""Exploratory and formal acceptance report helpers."""
from __future__ import annotations

from typing import Any

EXPLORATORY_NOTE = (
    "72-hour exploratory screening only; not formal Validation or final Test "
    "evidence. Minimum thresholds are unchanged and formal results require the "
    "full Stage 1 dataset and 10-day feasibility gate."
)


def exploratory_gate_status(sample_counts: dict[str, int]) -> dict[str, Any]:
    minimums = {
        "min_valid_tokens": 300,
        "min_warmup_tokens": 200,
        "min_validation_signals_per_strategy": 200,
        "min_final_test_trades": 200,
        "min_final_test_token_clusters": 30,
    }
    checks = {
        "valid_tokens": sample_counts.get("valid_tokens", 0) >= 300,
        "warmup_tokens": sample_counts.get("warmup_sufficient_tokens", 0) >= 200,
        "validation_signals_per_strategy": False,
        "final_test_trades": False,
        "final_test_token_clusters": False,
    }
    return {
        "classification": "insufficient_evidence_for_formal_acceptance",
        "minimums": minimums,
        "checks": checks,
        "note": EXPLORATORY_NOTE,
    }

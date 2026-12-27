#!/usr/bin/env python3
"""Compare corrected stage1_v1_1 outputs with the frozen stage1_v1 baseline.

Writes deterministic evidence under
``data/reports/stage1_v1_1/comparison_vs_stage1_v1.json`` and verifies that the
29 frozen baseline artifacts still match their recorded hashes.
"""

from __future__ import annotations

import argparse
import math
from collections import Counter
from pathlib import Path
from typing import Any

from memecoin_research.data.fetch import parse_hour_label, save_json_atomic
from memecoin_research.data.io import iter_zstd_json
from memecoin_research.data.validate import ArchiveIntegrityError, verify_archive

ROOT = Path(__file__).resolve().parents[1]
BASE_REPORTS = "data/reports"
CORR_REPORTS = "data/reports/stage1_v1_1"
BASE_NORMALIZED = "data/normalized"
CORR_NORMALIZED = "data/normalized/stage1_v1_1"
BASE_CANDLES = "data/candles"
CORR_CANDLES = "data/candles/stage1_v1_1"


def _load_json(path: Path) -> Any:
    import json

    return json.loads(path.read_text(encoding="utf-8"))


def _verify_baseline(root: Path) -> dict[str, Any]:
    baseline_info = _load_json(root / "data/baseline/stage1_v1/baseline.json")
    results = []
    all_verified = True
    for item in baseline_info["artifacts"]:
        path = root / item["path"]
        try:
            verify_archive(
                path,
                expected_sha256=item["sha256"],
                expected_size_bytes=item["size_bytes"],
            )
        except (ArchiveIntegrityError, FileNotFoundError, KeyError) as exc:
            status = "failed"
            error = str(exc)
            all_verified = False
        else:
            status = "verified"
            error = None
        record = {
            "path": item["path"],
            "expected_sha256": item["sha256"],
            "expected_size_bytes": item["size_bytes"],
            "status": status,
        }
        if error is not None:
            record["error"] = error
        results.append(record)
    return {
        "baseline_id": baseline_info.get("baseline_id"),
        "frozen_at_utc": baseline_info.get("frozen_at_utc"),
        "git_commit": baseline_info.get("git_commit"),
        "artifact_count": len(results),
        "all_baseline_artifacts_verified": all_verified,
        "artifacts": results,
    }


def _compare_normalized(root: Path, hour: str) -> dict[str, Any]:
    baseline_report = _load_json(root / BASE_REPORTS / f"{hour}.normalize.json")
    corrected_report = _load_json(root / CORR_REPORTS / f"{hour}.normalize.json")
    transitions: Counter[str] = Counter()
    reason_transitions: Counter[str] = Counter()
    rows_total = 0
    same_disposition = 0
    same_quarantine_reasons = 0
    accepted_to_quarantined = 0
    quarantined_to_accepted = 0
    accepted_rows_both = 0
    status_changed_among_accepted = 0
    baseline_path = root / BASE_NORMALIZED / f"{hour}.jsonl.zst"
    corrected_path = root / CORR_NORMALIZED / f"{hour}.jsonl.zst"
    for (_, base_row), (_, corr_row) in zip(
        iter_zstd_json(baseline_path), iter_zstd_json(corrected_path), strict=True
    ):
        rows_total += 1
        assert base_row["source_line"] == corr_row["source_line"]
        base_disp = str(base_row.get("disposition"))
        corr_disp = str(corr_row.get("disposition"))
        if base_disp == corr_disp:
            same_disposition += 1
        else:
            transitions[f"{base_disp}->{corr_disp}"] += 1
            if base_disp == "accepted_research_trade" and corr_disp == "quarantined":
                accepted_to_quarantined += 1
            if base_disp == "quarantined" and corr_disp == "accepted_research_trade":
                quarantined_to_accepted += 1
        base_reasons = tuple(base_row.get("quarantine_reasons") or [])
        corr_reasons = tuple(corr_row.get("quarantine_reasons") or [])
        if base_reasons == corr_reasons:
            same_quarantine_reasons += 1
        elif base_disp == "accepted_research_trade" and corr_disp == "accepted_research_trade":
            reason_transitions["accepted.warnings_or_net_changed"] += 1
        if base_disp == "accepted_research_trade" and corr_disp == "accepted_research_trade":
            accepted_rows_both += 1
            base_status = (base_row.get("normalization") or {}).get("status")
            corr_status = (corr_row.get("normalization") or {}).get("status")
            if base_status != corr_status:
                status_changed_among_accepted += 1
        for reason in corr_reasons:
            if reason not in base_reasons:
                reason_transitions[f"added:{reason}"] += 1
        for reason in base_reasons:
            if reason not in corr_reasons:
                reason_transitions[f"removed:{reason}"] += 1
    base_pumpswap = baseline_report.get("pumpswap", {})
    corr_pumpswap = corrected_report.get("pumpswap", {})
    return {
        "rows_compared": rows_total,
        "disposition_changes": {
            "same_disposition_rows": same_disposition,
            "transitions": dict(sorted(transitions.items())),
            "accepted_to_quarantined_rows": accepted_to_quarantined,
            "quarantined_to_accepted_rows": quarantined_to_accepted,
        },
        "quarantine_reason_changes": dict(sorted(reason_transitions.items())),
        "accepted_rows_both": accepted_rows_both,
        "accepted_rows_status_changed": status_changed_among_accepted,
        "baseline_dispositions": baseline_report["counts"]["by_disposition"],
        "corrected_dispositions": corrected_report["counts"]["by_disposition"],
        "baseline_pumpswap": {
            key: base_pumpswap.get(key)
            for key in (
                "canonical_trade_rows",
                "wsol_quote_rows",
                "normalization_status",
                "valid_breakdown_swaps",
                "rows_with_multiple_swaps",
                "rows_with_zero_net",
            )
        },
        "corrected_pumpswap": {
            key: corr_pumpswap.get(key)
            for key in (
                "canonical_trade_rows",
                "wsol_quote_rows",
                "normalization_status",
                "valid_breakdown_swaps",
                "rows_with_multiple_swaps",
                "rows_with_zero_net",
                "event_virtual_reserve_statuses",
            )
        },
        "identity": {
            "baseline": baseline_report["identity"],
            "corrected": corrected_report["identity"],
        },
    }


def _close(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(float(a), float(b), rel_tol=1e-12, abs_tol=1e-15)
    return a == b


def _compare_candles(root: Path, hour: str, interval: str) -> dict[str, Any]:
    base_path = root / BASE_CANDLES / f"{hour}.{interval}.jsonl.zst"
    corr_path = root / CORR_CANDLES / f"{hour}.{interval}.jsonl.zst"
    base_rows = {
        (row["pool"], row["bucket_start_epoch"]): row for _, row in iter_zstd_json(base_path)
    }
    corr_rows = {
        (row["pool"], row["bucket_start_epoch"]): row for _, row in iter_zstd_json(corr_path)
    }
    status_transitions: Counter[str] = Counter()
    field_changes: Counter[str] = Counter()
    status_counts: dict[str, Counter[str]] = {
        "baseline": Counter(),
        "corrected": Counter(),
    }
    same_row = 0
    changed_rows = 0
    for key in sorted(set(base_rows) | set(corr_rows)):
        base = base_rows.get(key)
        corr = corr_rows.get(key)
        base_status = str(base["status"]) if base else "absent"
        corr_status = str(corr["status"]) if corr else "absent"
        status_counts["baseline"][base_status] += 1
        status_counts["corrected"][corr_status] += 1
        status_transitions[f"{base_status}->{corr_status}"] += 1
        if base is None or corr is None:
            changed_rows += 1
            continue
        changed = False
        for field in (
            "open",
            "high",
            "low",
            "close",
            "volume_sol",
            "buy_volume_sol",
            "sell_volume_sol",
            "trade_count",
        ):
            if not _close(base.get(field), corr.get(field)):
                field_changes[field] += 1
                changed = True
        if changed:
            changed_rows += 1
        else:
            same_row += 1
    return {
        "bucket_count": len(set(base_rows) | set(corr_rows)),
        "status_counts": {
            name: dict(sorted(counts.items())) for name, counts in status_counts.items()
        },
        "status_transitions": dict(sorted(status_transitions.items())),
        "field_change_rows": dict(sorted(field_changes.items())),
        "same_rows": same_row,
        "changed_rows": changed_rows,
    }


def _compare_migrations(root: Path, hour: str) -> dict[str, Any]:
    base = _load_json(root / BASE_REPORTS / f"{hour}.migrations.json")
    corr = _load_json(root / CORR_REPORTS / f"{hour}.migrations.json")

    def key(decision: dict[str, Any]) -> tuple[Any, ...]:
        return (
            decision.get("signature"),
            decision.get("block"),
            decision.get("txIndex"),
            decision.get("toPool"),
            decision.get("mint"),
            decision.get("line"),
        )

    base_map = {key(item): item for item in base["decisions"]}
    corr_map = {key(item): item for item in corr["decisions"]}
    decision_changes: Counter[str] = Counter()
    examples: list[dict[str, Any]] = []
    for decision_key in sorted(set(base_map) | set(corr_map), key=str):
        base_dec = base_map.get(decision_key)
        corr_dec = corr_map.get(decision_key)
        if base_dec is None or corr_dec is None:
            decision_changes["migration_presence_changed"] += 1
            continue
        if base_dec.get("createPool_match_status") != corr_dec.get("createPool_match_status"):
            decision_changes["createPool_match_status_changed"] += 1
        if base_dec.get("complete_gate") != corr_dec.get("complete_gate"):
            decision_changes["complete_gate_changed"] += 1
        base_buy = (base_dec.get("first_min_notional_buy") or {}).get("signature")
        corr_buy = (corr_dec.get("first_min_notional_buy") or {}).get("signature")
        if base_buy != corr_buy:
            decision_changes["first_min_notional_buy_changed"] += 1
        if base_dec.get("decision_rejection_reasons") != corr_dec.get(
            "decision_rejection_reasons"
        ):
            decision_changes["rejection_reasons_changed"] += 1
            if len(examples) < 10:
                examples.append(
                    {
                        "signature": decision_key[0],
                        "pool": decision_key[3],
                        "mint": decision_key[4],
                        "baseline_match_status": base_dec.get("createPool_match_status"),
                        "corrected_match_status": corr_dec.get("createPool_match_status"),
                        "baseline_rejections": base_dec.get("decision_rejection_reasons"),
                        "corrected_rejections": corr_dec.get("decision_rejection_reasons"),
                        "baseline_complete_gate": base_dec.get("complete_gate"),
                        "corrected_complete_gate": corr_dec.get("complete_gate"),
                    }
                )
    return {
        "baseline_candidate_counts": base["candidate_counts"],
        "corrected_candidate_counts": corr["candidate_counts"],
        "baseline_summary": base["summary"],
        "corrected_summary": corr["summary"],
        "decision_changes": dict(sorted(decision_changes.items())),
        "decision_change_examples": examples,
    }


def compare_hour(root: Path, hour: str) -> dict[str, Any]:
    parse_hour_label(hour)
    return {
        "hour": hour,
        "normalized": _compare_normalized(root, hour),
        "candles": {
            interval: _compare_candles(root, hour, interval)
            for interval in ("1m", "5m", "15m")
        },
        "migrations": _compare_migrations(root, hour),
    }


def build_comparison(root: Path, hours: list[str]) -> dict[str, Any]:
    hour_results = {hour: compare_hour(root, hour) for hour in sorted(set(hours))}
    return {
        "schema_version": "stage1_baseline_comparison_v1_1",
        "pipeline": "stage1_v1_1",
        "baseline_pipeline": "stage1_v1",
        "providers": {
            "primary": "shrine_replay",
            "comparison": "pumpapi_reconciliation_only",
            "merged": False,
        },
        "baseline_integrity": _verify_baseline(root),
        "hours": hour_results,
        "explanations": {
            "normalized_rows": (
                "stage1_v1_1 preserves individual breakdown swaps, raw/trader amounts, fees, "
                "independent actual/virtual reserve records, separated pool/trader prices, and "
                "corrected reorg/conflict fields. Disposition changes are limited to the "
                "corrected contract: same_identity_different_payload conflicts and superseded "
                "reorg rows are quarantined; invalid-reserve/non-canonical rows are excluded "
                "from candidates; zero-net multi-breakdown events with individually valid swaps "
                "remain accepted with an event-net warning instead of being dropped."
            ),
            "candles": (
                "Candles now use canonical swap order block->txIndex->ixIndex->innerIndex->"
                "breakdown_index, individual breakdown swaps instead of event-level nets, "
                "no_trade carry-forward OHLC with zero volume/EMA hold, missing OHLC/volume "
                "for quarantined/invalid trade events, and missing propagation to 5m/15m. "
                "Therefore baseline no_trade rows with null OHLC, multi-swap event-net "
                "aggregation, and minutes affected by quarantined events differ by design."
            ),
            "migrations": (
                "Candidate collections now require canonical, non-quarantined rows with valid "
                "identity/address/reserve data. Invalid-reserve or conflicting createPool rows "
                "are excluded, so affected migrations fail closed instead of using inferred or "
                "ambiguous opening reserves; complete-gate decisions are compared explicitly."
            ),
            "frozen_baseline": (
                "The 29 frozen stage1_v1 report/metadata/raw/normalized/candle artifacts remain "
                "preserved with their recorded SHA-256 hashes; corrected outputs are written to "
                "versioned stage1_v1_1 paths."
            ),
        },
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hours", nargs="+", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = build_comparison(ROOT, list(args.hours))
    save_json_atomic(
        ROOT / CORR_REPORTS / "comparison_vs_stage1_v1.json", report
    )
    print(
        "comparison written hours="
        f"{len(report['hours'])} baseline_verified="
        f"{report['baseline_integrity']['all_baseline_artifacts_verified']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

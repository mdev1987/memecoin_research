#!/usr/bin/env python3
"""Compare versioned phase candle outputs (for example v1_1 -> v1_2).

Reads per-hour candle reports and candle artifacts for the same hours from two
versioned report/candle directories and writes deterministic comparison
evidence without modifying either version.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from memecoin_research.data.fetch import parse_hour_label, save_json_atomic

ROOT = Path(__file__).resolve().parents[1]
INTERVALS = ("1m", "5m", "15m")


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _interval_totals(reports: dict[str, dict[str, Any]]) -> dict[str, Any]:
    totals: dict[str, Any] = {}
    for interval in INTERVALS:
        rows = 0
        by_status: Counter[str] = Counter()
        for report in reports.values():
            summary = report["intervals"][interval]["summary"]
            rows += int(summary.get("rows", 0))
            by_status.update(summary.get("by_status", {}))
        totals[interval] = {
            "rows": rows,
            "by_status": dict(sorted(by_status.items())),
        }
    return totals


def compare_versions(
    root: Path,
    *,
    hours: list[str],
    old_version: str,
    new_version: str,
) -> dict[str, Any]:
    old_report_dir = root / "data/reports" / old_version
    new_report_dir = root / "data/reports" / new_version
    hour_entries: dict[str, Any] = {}
    old_reports: dict[str, dict[str, Any]] = {}
    new_reports: dict[str, dict[str, Any]] = {}
    changed_artifacts = 0
    for hour in hours:
        old_path = old_report_dir / f"{hour}.candles.json"
        new_path = new_report_dir / f"{hour}.candles.json"
        old_report = _load_json(old_path)
        new_report = _load_json(new_path)
        old_reports[hour] = old_report
        new_reports[hour] = new_report
        intervals: dict[str, Any] = {}
        for interval in INTERVALS:
            old_data = old_report["intervals"][interval]
            new_data = new_report["intervals"][interval]
            old_summary = old_data["summary"]
            new_summary = new_data["summary"]
            changed = old_data["sha256"] != new_data["sha256"]
            if changed:
                changed_artifacts += 1
            intervals[interval] = {
                "old_schema_version": old_report["schema_version"],
                "new_schema_version": new_report["schema_version"],
                "old_rows": old_summary["rows"],
                "new_rows": new_summary["rows"],
                "row_delta": new_summary["rows"] - old_summary["rows"],
                "old_pools": old_summary["pools"],
                "new_pools": new_summary["pools"],
                "pool_delta": new_summary["pools"] - old_summary["pools"],
                "old_by_status": old_summary["by_status"],
                "new_by_status": new_summary["by_status"],
                "artifact_changed": changed,
            }
        hour_entries[hour] = {
            "old_report": str(old_path),
            "new_report": str(new_path),
            "intervals": intervals,
            "new_data_quality": new_report.get("data_quality", {}),
        }
    old_totals = _interval_totals(old_reports)
    new_totals = _interval_totals(new_reports)
    return {
        "schema_version": "stage1_phase_candle_comparison_v1_2",
        "hours": hours,
        "old_version": old_version,
        "new_version": new_version,
        "changed_artifacts": changed_artifacts,
        "aggregate": {
            interval: {
                "old": old_totals[interval],
                "new": new_totals[interval],
                "row_delta": new_totals[interval]["rows"]
                - old_totals[interval]["rows"],
            }
            for interval in INTERVALS
        },
        "expected_reasons_for_differences": [
            "Phase-level continuous candles use the complete phase pool universe"
            " instead of independent per-hour pools.",
            "Pools first observed in an earlier hour retain continuous coverage"
            " through phase end (including no_trade/missing caches).",
            "Carry-forward state and missing/unlocalized resets persist across"
            " hour boundaries, so boundary-minute candles can change status.",
            "Schema versions/policies are updated from stage1_candles_v1_1 to"
            " stage1_candles_v1_2 and candle report hashes therefore differ.",
        ],
        "by_hour": hour_entries,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--old-version", default="stage1_v1_1")
    parser.add_argument("--new-version", default="stage1_v1_2")
    parser.add_argument("--output", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = Path(args.root).resolve()
    new_dir = root / "data/reports" / args.new_version
    hours = sorted(
        {
            path.name.removesuffix(".candles.json")
            for path in new_dir.glob("*.candles.json")
        },
        key=lambda item: parse_hour_label(item).start_epoch,
    )
    if not hours:
        raise SystemExit(f"no candle reports found under {new_dir}")
    report = compare_versions(
        root,
        hours=hours,
        old_version=args.old_version,
        new_version=args.new_version,
    )
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    save_json_atomic(output, report)
    print(
        f"compared {len(hours)} hours old={args.old_version} "
        f"new={args.new_version} changed_artifacts={report['changed_artifacts']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

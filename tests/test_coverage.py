from __future__ import annotations

import json
from pathlib import Path

from memecoin_research.data.coverage import (
    build_missing_data_report,
    contiguous_hour_ranges,
    reachable_hour_keys,
    summarize_availability,
    summarize_index,
    summarize_materialization,
)

ROOT = Path(__file__).resolve().parents[1]


def test_coverage_reports_missing_and_unreachable_hours_without_fabrication():
    index = {
        "hours": ["2026/12/05/12", "2026/12/05/13", "2026/12/05/15"],
        "updatedAt": "2026-12-27T00:00:00Z",
    }
    availability = {
        "checked_at_utc": "2026-12-27T00:05:00Z",
        "results": {
            "2026/12/05/12": [200, 100],
            "2026/12/05/13": [404, None],
            "2026/12/05/15": [200, 300],
        },
    }

    index_summary = summarize_index(index)
    assert index_summary["count"] == 3
    assert len(index_summary["gaps_gt_one_hour"]) == 1
    assert index_summary["gaps_gt_one_hour"][0]["missing_hours"] == 1

    availability_summary = summarize_availability(index, availability)
    assert availability_summary["status_counts"] == {"200": 2, "404": 1}
    assert availability_summary["ok_count"] == 2
    assert availability_summary["not_ok_count"] == 1
    assert availability_summary["ok_runs"] == [
        {"first": "2026/12/05/12", "last": "2026/12/05/12", "hours": 1},
        {"first": "2026/12/05/15", "last": "2026/12/05/15", "hours": 1},
    ]

    missing = build_missing_data_report(index, availability)
    assert missing["indexed_unreachable_hours_count"] == 1
    assert missing["indexed_unreachable_hours"] == ["2026/12/05/13"]
    assert missing["indexed_unreachable_ranges"] == [
        {"first": "2026/12/05/13", "last": "2026/12/05/13", "hours": 1}
    ]
    assert missing["gaps_within_reachable_runs"] == []
    assert "non-200" in missing["policy"]
    assert reachable_hour_keys(availability) == ["2026/12/05/12", "2026/12/05/15"]

    materialization = summarize_materialization(
        index, availability, ["2026-12-05_12"]
    )
    assert materialization["reachable_hours_count"] == 2
    assert materialization["indexed_unreachable_hours_count"] == 1
    assert materialization["materialized_hours"] == ["2026-12-05_12"]
    assert materialization["materialized_reachable_hours"] == ["2026-12-05_12"]
    assert materialization["materialized_not_reachable_hours"] == []
    assert materialization["reachable_hours_materialized_count"] == 1
    assert materialization["reachable_hours_not_materialized_count"] == 1
    assert materialization["reachable_hours_not_materialized_ranges"] == [
        {"first": "2026-12-05_15", "last": "2026-12-05_15", "hours": 1}
    ]


def test_contiguous_hour_ranges_normalizes_archive_keys_and_labels():
    ranges = contiguous_hour_ranges(
        ["2026/12/05/12", "2026-12-05_13", "2026-12-05_15"]
    )
    assert ranges == [
        {"first": "2026-12-05_12", "last": "2026-12-05_13", "hours": 2},
        {"first": "2026-12-05_15", "last": "2026-12-05_15", "hours": 1},
    ]


def test_saved_coverage_evidence_identifies_archive_missing_hours():
    index = json.loads(
        (ROOT / "data/metadata/coverage/index.json").read_text(encoding="utf-8")
    )
    availability = json.loads(
        (ROOT / "data/metadata/coverage/availability.json").read_text(
            encoding="utf-8"
        )
    )
    index_summary = summarize_index(index)
    availability_summary = summarize_availability(index, availability)
    missing = build_missing_data_report(index, availability)
    materialization = summarize_materialization(
        index, availability, ["2026-12-05_12", "2026-12-20_12"]
    )

    assert index_summary["count"] == 2472
    assert availability_summary["ok_count"] == 558
    assert availability_summary["not_ok_count"] == 1914
    assert missing["indexed_unreachable_hours_count"] == 1914
    assert len(missing["indexed_unreachable_ranges"]) == 3
    assert availability_summary["ok_runs"] == [
        {"first": "2026/12/03/16", "last": "2026/12/26/21", "hours": 558}
    ]
    assert materialization["reachable_hours_count"] == 558
    assert materialization["reachable_hours_materialized_count"] == 2
    assert materialization["reachable_hours_not_materialized_count"] == 556

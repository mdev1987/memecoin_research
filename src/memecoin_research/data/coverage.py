"""Shrine archive index, direct reachability coverage, and missing-hour reports."""

from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .fetch import (
    DEFAULT_SHRINE_BASE,
    fetch_json,
    head_url,
    parse_hour_label,
    save_json_atomic,
    shrine_hour_url,
    shrine_index_url,
)


def _run_sort_key(hour: str) -> datetime:
    spec = parse_hour_label(hour)
    return datetime.fromtimestamp(spec.start_epoch, tz=UTC)


def _hour_from_start(start: int) -> str:
    dt = datetime.fromtimestamp(start, tz=UTC)
    return dt.strftime("%Y/%m/%d/%H")


def summarize_index(index: dict[str, Any]) -> dict[str, Any]:
    """Summarize the Shrine index without assuming its hours are retrievable."""
    hours = sorted(set(str(hour) for hour in index.get("hours", [])), key=_run_sort_key)
    by_month: Counter[str] = Counter(hour[:7] for hour in hours)
    gaps: list[dict[str, Any]] = []
    for previous, current in zip(hours, hours[1:], strict=False):
        delta = _run_sort_key(current) - _run_sort_key(previous)
        if delta > timedelta(hours=1):
            missing = int(delta.total_seconds() // 3600) - 1
            gaps.append(
                {
                    "after": previous,
                    "before": current,
                    "missing_hours": missing,
                    "before_start": previous,
                    "before_end": current,
                }
            )
    return {
        "count": len(hours),
        "raw_counts": index.get("count"),
        "first": hours[0] if hours else None,
        "last": hours[-1] if hours else None,
        "updated_at": index.get("updatedAt"),
        "base": index.get("base"),
        "pattern": index.get("pattern"),
        "by_month": dict(sorted(by_month.items())),
        "gaps_gt_one_hour": gaps,
    }


def _percentile(sorted_values: list[int], fraction: float) -> int:
    return sorted_values[round((len(sorted_values) - 1) * fraction)]


def _availability_rows(availability: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize saved or freshly-scanned availability payloads to row dicts."""
    raw_results = availability.get("results")
    if isinstance(raw_results, dict):
        rows: list[dict[str, Any]] = []
        for hour in sorted(raw_results, key=_run_sort_key):
            value = raw_results[hour]
            if isinstance(value, dict):
                row = {"hour": str(hour), **value}
            elif isinstance(value, list) and value:
                status = value[0]
                raw_bytes = value[1] if len(value) > 1 else None
                size_bytes: int | None
                try:
                    size_bytes = int(raw_bytes) if raw_bytes is not None else None
                except (TypeError, ValueError):
                    size_bytes = None
                row = {"hour": str(hour), "status": status, "bytes": size_bytes}
            else:
                row = {"hour": str(hour), "status": None}
            rows.append(row)
        return rows
    if isinstance(raw_results, list):
        rows = []
        for item in raw_results:
            if not isinstance(item, dict):
                continue
            row = dict(item)
            row["hour"] = str(row.get("hour"))
            raw_bytes = row.get("bytes")
            if isinstance(raw_bytes, str):
                try:
                    row["bytes"] = int(raw_bytes)
                except ValueError:
                    row["bytes"] = None
            rows.append(row)
        rows.sort(key=lambda item: _run_sort_key(item["hour"]))
        return rows
    return []


def summarize_availability(
    index: dict[str, Any],
    availability: dict[str, Any],
) -> dict[str, Any]:
    """Summarize direct HEAD results and contiguous reachable archive runs."""
    index_hours = sorted(set(str(hour) for hour in index.get("hours", [])), key=_run_sort_key)
    results = _availability_rows(availability)
    by_hour = {str(item["hour"]): item for item in results}
    status_counts: Counter[str] = Counter()
    ok_hours: list[str] = []
    sizes: list[int] = []
    for hour in index_hours:
        item = by_hour.get(hour, {"status": None})
        status = item.get("status")
        key = str(status) if status is not None else "error"
        status_counts[key] += 1
        if status == 200:
            ok_hours.append(hour)
            if isinstance(item.get("bytes"), int):
                sizes.append(item["bytes"])

    runs: list[dict[str, Any]] = []
    for hour in ok_hours:
        if not runs:
            runs.append({"first": hour, "last": hour, "hours": 1})
            continue
        previous = runs[-1]["last"]
        if _run_sort_key(hour) - _run_sort_key(previous) == timedelta(hours=1):
            runs[-1]["last"] = hour
            runs[-1]["hours"] += 1
        else:
            runs.append({"first": hour, "last": hour, "hours": 1})

    sizes_sorted = sorted(sizes)
    size_stats = None
    if sizes_sorted:
        size_stats = {
            "n": len(sizes_sorted),
            "min": sizes_sorted[0],
            "p25": _percentile(sizes_sorted, 0.25),
            "median": _percentile(sizes_sorted, 0.50),
            "p75": _percentile(sizes_sorted, 0.75),
            "max": sizes_sorted[-1],
            "mean": sum(sizes_sorted) / len(sizes_sorted),
        }

    by_day: Counter[str] = Counter()
    for hour in ok_hours:
        item = by_hour.get(hour, {})
        if isinstance(item.get("bytes"), int):
            day = hour[:10].replace("/", "-")
            by_day[day] += item["bytes"]

    return {
        "checked_at_utc": availability.get("checked_at_utc"),
        "index_updated_at": index.get("updatedAt"),
        "index_count": len(index_hours),
        "status_counts": dict(sorted(status_counts.items())),
        "ok_count": len(ok_hours),
        "not_ok_count": len(index_hours) - len(ok_hours),
        "ok_runs": runs,
        "reachable_first": ok_hours[0] if ok_hours else None,
        "reachable_last": ok_hours[-1] if ok_hours else None,
        "reachable_compressed_bytes": size_stats,
        "reachable_compressed_bytes_by_day": dict(sorted(by_day.items())),
        "total_reachable_compressed_bytes": sum(sizes),
    }


def summarize_coverage(index: dict[str, Any], availability: dict[str, Any]) -> dict[str, Any]:
    return {
        "index": summarize_index(index),
        "availability": summarize_availability(index, availability),
    }


def build_missing_data_report(
    index: dict[str, Any],
    availability: dict[str, Any],
) -> dict[str, Any]:
    """Report indexed-but-unreachable hours, index gaps, and gaps in ok runs."""
    index_summary = summarize_index(index)
    availability_summary = summarize_availability(index, availability)
    by_hour = {str(item["hour"]): item for item in _availability_rows(availability)}
    unreachable_hours = sorted(
        (
            hour
            for hour in index.get("hours", [])
            if by_hour.get(str(hour), {}).get("status") != 200
        ),
        key=_run_sort_key,
    )
    unreachable = [
        {
            "hour": str(hour),
            "status": by_hour.get(str(hour), {}).get("status"),
            "error": by_hour.get(str(hour), {}).get("error"),
        }
        for hour in unreachable_hours
    ]
    unreachable_ranges: list[dict[str, Any]] = []
    for hour in [str(item) for item in unreachable_hours]:
        if not unreachable_ranges:
            unreachable_ranges.append({"first": hour, "last": hour, "hours": 1})
            continue
        previous = unreachable_ranges[-1]["last"]
        if _run_sort_key(hour) - _run_sort_key(previous) == timedelta(hours=1):
            unreachable_ranges[-1]["last"] = hour
            unreachable_ranges[-1]["hours"] += 1
        else:
            unreachable_ranges.append({"first": hour, "last": hour, "hours": 1})
    runs = availability_summary["ok_runs"]
    gaps_within_runs: list[dict[str, Any]] = []
    if runs:
        for run in runs:
            current = _run_sort_key(run["first"])
            end = _run_sort_key(run["last"])
            expected = int((end - current).total_seconds() // 3600) + 1
            if expected != run["hours"]:
                gaps_within_runs.append(
                    {
                        "first": run["first"],
                        "last": run["last"],
                        "expected_hours": expected,
                        "reachable_hours": run["hours"],
                    }
                )
    return {
        "index_gaps_gt_one_hour": index_summary["gaps_gt_one_hour"],
        "indexed_unreachable_hours_count": len(unreachable),
        "indexed_unreachable_hours": [str(hour) for hour in unreachable_hours],
        "indexed_unreachable_ranges": unreachable_ranges,
        "indexed_unreachable_examples": unreachable[:20],
        "reachable_runs": runs,
        "gaps_within_reachable_runs": gaps_within_runs,
        "fully_contiguous_reachable_hours": availability_summary["ok_count"]
        if not gaps_within_runs
        else None,
        "policy": (
            "Index entries returning non-200 are treated as missing; direct reachability, "
            "not index membership, defines available Shrine coverage."
        ),
    }


def scan_shrine_coverage(
    *,
    index_url: str = shrine_index_url(),
    index_path: Path,
    availability_path: Path,
    base_url: str = DEFAULT_SHRINE_BASE,
    workers: int = 12,
    timeout: float = 15.0,
    limit: int | None = None,
) -> dict[str, Any]:
    """Fetch the live Shrine index and directly HEAD-check indexed hours."""
    index = fetch_json(index_url)
    save_json_atomic(index_path, index)
    hours = list(index.get("hours", []))
    if limit is not None:
        hours = hours[:limit]

    def check(hour: str) -> tuple[str, dict[str, Any]]:
        result = head_url(shrine_hour_url(hour, base_url), timeout=timeout, retries=1)
        return hour, result

    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(check, hour): hour for hour in hours}
        for future in as_completed(futures):
            hour, result = future.result()
            results.append({"hour": hour, **result})
    results.sort(key=lambda item: _run_sort_key(item["hour"]))
    availability = {
        "checked_at_utc": datetime.now(UTC).isoformat(),
        "index_updated_at": index.get("updatedAt"),
        "index_count": len(hours),
        "limit_applied": limit,
        "results": results,
    }
    save_json_atomic(availability_path, availability)
    return availability


def count_by_reason(items: list[str]) -> dict[str, int]:
    return dict(sorted(Counter(items).items()))


def reachable_hour_keys(availability: dict[str, Any]) -> list[str]:
    """Return archive keys whose direct HEAD check returned HTTP 200."""
    return sorted(
        (
            str(row["hour"])
            for row in _availability_rows(availability)
            if row.get("status") == 200
        ),
        key=_run_sort_key,
    )


def contiguous_hour_ranges(hours: list[str]) -> list[dict[str, Any]]:
    """Group hour labels or archive keys into contiguous UTC hour ranges."""
    ordered = sorted({parse_hour_label(hour).label for hour in hours})
    ranges: list[dict[str, Any]] = []
    for label in ordered:
        current = parse_hour_label(label)
        if not ranges:
            ranges.append({"first": label, "last": label, "hours": 1})
            continue
        previous = parse_hour_label(ranges[-1]["last"])
        if current.start_epoch - previous.start_epoch == 3600:
            ranges[-1]["last"] = label
            ranges[-1]["hours"] += 1
        else:
            ranges.append({"first": label, "last": label, "hours": 1})
    return ranges


def summarize_materialization(
    index: dict[str, Any],
    availability: dict[str, Any],
    materialized_hours: list[str],
) -> dict[str, Any]:
    """Compare locally materialized hours with the direct-HEAD reachable set."""
    index_keys = {
        str(hour) for hour in index.get("hours", [])
    }
    reachable = set(reachable_hour_keys(availability))
    materialized_labels = sorted({parse_hour_label(hour).label for hour in materialized_hours})
    materialized_keys = {parse_hour_label(hour).key for hour in materialized_labels}
    reachable_materialized = sorted(
        (key for key in reachable if key in materialized_keys), key=_run_sort_key
    )
    reachable_not_materialized = sorted(
        (key for key in reachable if key not in materialized_keys), key=_run_sort_key
    )
    return {
        "index_count": len(index_keys),
        "reachable_hours_count": len(reachable),
        "indexed_unreachable_hours_count": len(index_keys - reachable),
        "materialized_hours": materialized_labels,
        "materialized_hours_count": len(materialized_labels),
        "materialized_reachable_hours": [
            parse_hour_label(key).label for key in reachable_materialized
        ],
        "materialized_not_reachable_hours": sorted(
            label
            for label in materialized_labels
            if parse_hour_label(label).key not in reachable
        ),
        "reachable_hours_materialized_count": len(reachable_materialized),
        "reachable_hours_not_materialized_count": len(reachable_not_materialized),
        "reachable_hours_not_materialized_ranges": contiguous_hour_ranges(
            [parse_hour_label(key).label for key in reachable_not_materialized]
        ),
    }

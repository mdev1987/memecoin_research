#!/usr/bin/env python3
"""Resumable, bounded-concurrency Shrine archive materialization.

Downloads a consecutive run of UTC archive hours into ``data/raw/shrine`` with
streaming SHA-256 verification, reuses existing verified archives, records
provenance in a separate Phase manifest (never modifying the frozen source
manifest), and enforces the cumulative 240-hour research cap.

Counting scope:
- ``research`` phases (default) count unique Shrine archive hours across all
  research materialization metadata/phase manifests toward the 240-hour cap.
- ``diagnostic`` phases (for reconciliation/analysis samples outside the
  approved window) are recorded under separate diagnostic metadata/manifests
  and never expand the research dataset count.
- The frozen baseline manifest under ``data/metadata/manifest.json`` and
  ``data/baseline/stage1_v1/`` is never modified or counted as materialized
  research hours unless explicitly listed in a research phase record.
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from memecoin_research.data.fetch import (
    DEFAULT_SHRINE_BASE,
    download_archive,
    load_manifest,
    parse_hour_label,
    record_archive,
    save_json_atomic,
    shrine_hour_url,
)

ROOT = Path(__file__).resolve().parents[1]
MAX_INITIAL_HOURS = 240
ALLOWED_SCOPES = ("research", "diagnostic")


def _consecutive_hours(start_hour: str, count: int) -> list[str]:
    if count <= 0:
        raise ValueError("count must be positive")
    start = parse_hour_label(start_hour)
    start_dt = datetime.fromtimestamp(start.start_epoch, tz=UTC)
    return [
        parse_hour_label(
            (start_dt + timedelta(hours=offset)).strftime("%Y-%m-%d_%H")
        ).label
        for offset in range(count)
    ]


def _metadata_dirs(root: Path, scope: str) -> tuple[Path, Path]:
    if scope == "research":
        return (
            root / "data/metadata/phase_manifests",
            root / "data/metadata/materialization",
        )
    if scope == "diagnostic":
        return (
            root / "data/metadata/diagnostic_manifests",
            root / "data/metadata/diagnostic_materialization",
        )
    raise ValueError(f"unsupported materialization scope: {scope!r}")


def _load_phase_hours_from_record(root: Path, phase_data: dict[str, Any]) -> set[str]:
    """Read unique verified Shrine hours from a phase record/manifest."""
    hours: set[str] = set()
    phase_manifest_rel = phase_data.get("phase_manifest_path")
    manifest_path = root / str(phase_manifest_rel) if phase_manifest_rel else None
    if manifest_path is not None and manifest_path.exists():
        manifest = load_manifest(manifest_path)
        for entry in manifest.get("archives", []):
            if entry.get("provider") != "shrine_replay":
                continue
            hour = entry.get("hour")
            if not isinstance(hour, str):
                continue
            try:
                parsed = parse_hour_label(hour).label
            except ValueError:
                continue
            hours.add(parsed)
    if hours:
        return hours
    for item in phase_data.get("hours", []):
        hour = item.get("hour") if isinstance(item, dict) else item
        if not isinstance(hour, str):
            continue
        try:
            hours.add(parse_hour_label(hour).label)
        except ValueError:
            continue
    return hours


def load_materialized_phase_hours(
    root: Path, *, scope: str = "research"
) -> dict[str, set[str]]:
    """Return {phase_file_name: shrine hours} for the selected scope."""
    if scope not in ALLOWED_SCOPES:
        raise ValueError(f"unsupported materialization scope: {scope!r}")
    _, materialization_dir = _metadata_dirs(root, scope)
    results: dict[str, set[str]] = {}
    if not materialization_dir.exists():
        return results
    for path in sorted(materialization_dir.glob("phase_*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict):
            continue
        payload_scope = payload.get("scope", "research")
        if payload_scope != scope:
            continue
        results[path.name] = _load_phase_hours_from_record(root, payload)
    return results


def validate_cumulative_materialization(
    root: Path,
    requested_hours: list[str],
    *,
    scope: str = "research",
) -> dict[str, Any]:
    """Validate the cumulative research-hour cap before downloading."""
    if scope not in ALLOWED_SCOPES:
        raise ValueError(f"unsupported materialization scope: {scope!r}")
    normalized_requested = sorted(
        {parse_hour_label(hour).label for hour in requested_hours}
    )
    existing_phases = load_materialized_phase_hours(root, scope="research")
    existing_hours: set[str] = set()
    for hours in existing_phases.values():
        existing_hours.update(hours)
    requested_set = set(normalized_requested)
    overlapping = sorted(existing_hours & requested_set)
    new_hours = sorted(requested_set - existing_hours)
    if scope == "diagnostic":
        return {
            "scope": scope,
            "requested_hours": len(normalized_requested),
            "existing_research_hours": len(existing_hours),
            "overlapping_research_hours": overlapping,
            "new_research_hours": 0,
            "cumulative_research_hours": len(existing_hours),
            "max_initial_hours": MAX_INITIAL_HOURS,
            "within_cap": True,
            "diagnostic_samples_not_counted": True,
        }
    combined = existing_hours | requested_set
    if len(combined) > MAX_INITIAL_HOURS:
        raise ValueError(
            "cumulative research materialization would cover "
            f"{len(combined)} unique hours, exceeding the {MAX_INITIAL_HOURS}-hour "
            "maximum approved 10-day research window"
        )
    # Contiguity is recorded for the approved research window; the enforced
    # hard rule is the cumulative unique-hour cap above.
    ordered = sorted(combined, key=lambda item: parse_hour_label(item).start_epoch)
    span_hours = (
        parse_hour_label(ordered[-1]).start_epoch
        - parse_hour_label(ordered[0]).start_epoch
    ) // 3600 + 1 if ordered else 0
    return {
        "scope": scope,
        "requested_hours": len(normalized_requested),
        "existing_research_hours": len(existing_hours),
        "overlapping_research_hours": overlapping,
        "new_research_hours": len(new_hours),
        "cumulative_research_hours": len(combined),
        "research_window_start": ordered[0] if ordered else None,
        "research_window_end": ordered[-1] if ordered else None,
        "research_window_span_hours": span_hours,
        "research_window_contiguous": span_hours == len(combined),
        "max_initial_hours": MAX_INITIAL_HOURS,
        "within_cap": True,
        "diagnostic_samples_not_counted": False,
    }


def materialize_phase(
    root: Path,
    *,
    start_hour: str,
    count: int,
    max_workers: int = 2,
    base_url: str = DEFAULT_SHRINE_BASE,
    timeout: float = 300.0,
    scope: str = "research",
) -> dict[str, Any]:
    if count <= 0:
        raise ValueError("count must be positive")
    if count > MAX_INITIAL_HOURS:
        raise ValueError(
            f"initial research dataset is capped at {MAX_INITIAL_HOURS} consecutive hours"
        )
    if scope not in ALLOWED_SCOPES:
        raise ValueError(f"unsupported materialization scope: {scope!r}")
    hours = _consecutive_hours(start_hour, count)
    validation = validate_cumulative_materialization(root, hours, scope=scope)
    phase_manifest_dir, materialization_dir = _metadata_dirs(root, scope)
    phase_manifest_path = (
        phase_manifest_dir / f"manifest_{hours[0]}_{len(hours)}h.json"
    )
    phase_manifest_dir.mkdir(parents=True, exist_ok=True)
    if not phase_manifest_path.exists():
        # Never copy or mutate the frozen source manifest; Phase provenance is
        # self-contained for the requested hours.
        save_json_atomic(phase_manifest_path, {"version": 1, "archives": []})
    raw_dir = root / "data/raw/shrine"

    def fetch_one(hour: str) -> tuple[dict[str, Any], dict[str, Any]]:
        url = shrine_hour_url(hour, base_url)
        destination = raw_dir / f"{hour}.jsonl.zst"
        result = download_archive(url, destination, timeout=timeout)
        digest = result["digest"]
        return result, {
            "hour": hour,
            "url": url,
            "destination": destination,
            "digest": digest,
            "status": result["status"],
            "headers": result.get("headers"),
        }

    records: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max(1, max_workers)) as executor:
        futures = {executor.submit(fetch_one, hour): hour for hour in hours}
        for future in as_completed(futures):
            _, details = future.result()
            digest = details["digest"]
            record_archive(
                phase_manifest_path,
                provider="shrine_replay",
                hour=details["hour"],
                url=details["url"],
                path=details["destination"].relative_to(root).as_posix(),
                digest=digest,
                source=details["status"],
                headers=details["headers"],
            )
            record = {
                "hour": details["hour"],
                "status": details["status"],
                "path": details["destination"].relative_to(root).as_posix(),
                "size_bytes": digest.size_bytes,
                "sha256": digest.sha256,
            }
            records.append(record)
            print(
                f"materialize {record['hour']} {record['status']} "
                f"bytes={record['size_bytes']}",
                flush=True,
            )
    records.sort(key=lambda item: item["hour"])
    # Persist the cumulative-cap validation result with the Phase manifest.
    phase_manifest = load_manifest(phase_manifest_path)
    if "materialization_validation" not in phase_manifest:
        phase_manifest["materialization_validation"] = validation
    phase_manifest["scope"] = scope
    save_json_atomic(phase_manifest_path, phase_manifest)
    phase = {
        "schema_version": "stage1_materialization_phase_v1_2",
        "scope": scope,
        "phase_manifest_path": str(phase_manifest_path.relative_to(root)),
        "start_hour": hours[0],
        "end_hour": hours[-1],
        "hour_count": len(hours),
        "max_initial_hours": MAX_INITIAL_HOURS,
        "cumulative_validation": validation,
        "total_bytes": sum(item["size_bytes"] for item in records),
        "hours": records,
    }
    phase_path = (
        materialization_dir
        / f"phase_{hours[0]}_{len(hours)}h.json"
    )
    save_json_atomic(phase_path, phase)
    return phase


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-hour", required=True, help="UTC label YYYY-MM-DD_HH")
    parser.add_argument("--hours", type=int, required=True, help="consecutive hour count")
    parser.add_argument("--max-workers", type=int, default=2)
    parser.add_argument("--base-url", default=DEFAULT_SHRINE_BASE)
    parser.add_argument(
        "--scope",
        choices=ALLOWED_SCOPES,
        default="research",
        help="research phases count toward the 240h cap; diagnostic samples do not",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        phase = materialize_phase(
            ROOT,
            start_hour=args.start_hour,
            count=args.hours,
            max_workers=args.max_workers,
            base_url=args.base_url,
            scope=args.scope,
        )
    except Exception as exc:  # pragma: no cover - CLI error reporting
        print(f"materialization failed: {exc}", file=sys.stderr)
        return 1
    print(
        f"phase complete scope={phase['scope']} hours={phase['hour_count']} "
        f"start={phase['start_hour']} end={phase['end_hour']} "
        f"bytes={phase['total_bytes']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

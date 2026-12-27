#!/usr/bin/env python3
"""Resumable, bounded-concurrency Shrine archive materialization.

Downloads a consecutive run of UTC archive hours into ``data/raw/shrine`` with
streaming SHA-256 verification, preserves existing verified archives, records
provenance in ``data/metadata/manifest.json``, and writes a per-phase manifest.
The maximum active historical window is controlled by the caller; the revised
project plan caps the initial research dataset at 240 consecutive hours.
"""

from __future__ import annotations

import argparse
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


def _consecutive_hours(start_hour: str, count: int) -> list[str]:
    if count <= 0:
        raise ValueError("count must be positive")
    start = parse_hour_label(start_hour)
    start_dt = datetime.fromtimestamp(start.start_epoch, tz=UTC)
    return [
        parse_hour_label((start_dt + timedelta(hours=offset)).strftime("%Y-%m-%d_%H")).label
        for offset in range(count)
    ]


def materialize_phase(
    root: Path,
    *,
    start_hour: str,
    count: int,
    max_workers: int = 2,
    base_url: str = DEFAULT_SHRINE_BASE,
    timeout: float = 300.0,
) -> dict[str, Any]:
    if count > MAX_INITIAL_HOURS:
        raise ValueError(
            f"initial research dataset is capped at {MAX_INITIAL_HOURS} consecutive hours"
        )
    hours = _consecutive_hours(start_hour, count)
    phase_manifest_path = (
        root
        / "data/metadata/phase_manifests"
        / f"manifest_{hours[0]}_{len(hours)}h.json"
    )
    main_manifest_path = root / "data/metadata/manifest.json"
    phase_manifest_path.parent.mkdir(parents=True, exist_ok=True)
    if not phase_manifest_path.exists() and main_manifest_path.exists():
        save_json_atomic(phase_manifest_path, load_manifest(main_manifest_path))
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
    phase = {
        "schema_version": "stage1_materialization_phase_v1_1",
        "phase_manifest_path": str(phase_manifest_path.relative_to(root)),
        "start_hour": hours[0],
        "end_hour": hours[-1],
        "hour_count": len(hours),
        "max_initial_hours": MAX_INITIAL_HOURS,
        "total_bytes": sum(item["size_bytes"] for item in records),
        "hours": records,
    }
    phase_path = (
        root
        / "data/metadata/materialization"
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
        )
    except Exception as exc:  # pragma: no cover - CLI error reporting
        print(f"materialization failed: {exc}", file=sys.stderr)
        return 1
    print(
        f"phase complete hours={phase['hour_count']} "
        f"start={phase['start_hour']} end={phase['end_hour']} "
        f"bytes={phase['total_bytes']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

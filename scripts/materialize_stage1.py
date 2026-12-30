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
from memecoin_research.data.validate import digest_archive

ROOT = Path(__file__).resolve().parents[1]
MAX_INITIAL_HOURS = 240
ALLOWED_SCOPES = ("research", "diagnostic")
PHASE_MANIFEST_SCHEMA_VERSION = "stage1_phase_manifest_v1"
MATERIALIZATION_METADATA_SCHEMA_VERSION = "stage1_materialization_phase_v1_2"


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


def _read_json_object(path: Path, *, kind: str) -> dict[str, Any]:
    """Read a JSON object strictly, failing closed on corrupt evidence."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid {kind} {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"invalid {kind} {path}: expected a JSON object")
    return payload


def _normalized_hour(value: Any, *, context: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"invalid hour in {context}: {value!r}")
    try:
        return parse_hour_label(value).label
    except ValueError as exc:
        raise ValueError(f"invalid hour in {context}: {value!r}") from exc


def _consecutive_set(start_hour: str, count: int) -> set[str]:
    return set(_consecutive_hours(start_hour, count))


def _verify_manifest_archive(
    root: Path,
    entry: dict[str, Any],
    *,
    manifest_path: Path,
) -> tuple[str, dict[str, Any]]:
    """Validate one verified Shrine archive record against the local file."""
    context = f"phase manifest {manifest_path}"
    hour = _normalized_hour(entry.get("hour"), context=context)
    rel_path = entry.get("path")
    if not isinstance(rel_path, str) or not rel_path:
        raise ValueError(f"verified archive {hour} in {context} has no path")
    sha256 = entry.get("sha256")
    if (
        not isinstance(sha256, str)
        or len(sha256) != 64
        or any(c not in "0123456789abcdef" for c in sha256.lower())
    ):
        raise ValueError(f"verified archive {hour} in {context} has invalid sha256")
    size_bytes = entry.get("size_bytes")
    if isinstance(size_bytes, bool) or not isinstance(size_bytes, int) or size_bytes < 0:
        raise ValueError(f"verified archive {hour} in {context} has invalid size_bytes")
    logical_path = Path(rel_path)
    if logical_path.is_absolute() or ".." in logical_path.parts:
        raise ValueError(
            f"verified archive {hour} in {context} has invalid archive path "
            f"(absolute/traversal not allowed): {rel_path!r}"
        )
    expected_rel_path = f"data/raw/shrine/{hour}.jsonl.zst"
    if rel_path != expected_rel_path:
        raise ValueError(
            f"verified archive {hour} in {context} has invalid archive path "
            f"{rel_path!r}; expected {expected_rel_path!r}"
        )
    archive_path = root / rel_path
    if not archive_path.is_file():
        raise ValueError(
            f"verified archive {hour} in {context} is missing local file {archive_path}"
        )
    digest = digest_archive(archive_path)
    if digest.sha256 != sha256.lower() or digest.size_bytes != size_bytes:
        raise ValueError(
            f"verified archive {hour} in {context} failed integrity verification: "
            f"expected {size_bytes} bytes/{sha256.lower()}, got "
            f"{digest.size_bytes} bytes/{digest.sha256}"
        )
    return hour, {
        "hour": hour,
        "path": rel_path,
        "sha256": digest.sha256,
        "size_bytes": digest.size_bytes,
    }


def _evaluate_manifest(
    root: Path,
    manifest_path: Path,
    *,
    scope: str,
) -> dict[str, Any]:
    payload = _read_json_object(manifest_path, kind="phase manifest")
    schema_version = payload.get("schema_version")
    if schema_version != PHASE_MANIFEST_SCHEMA_VERSION:
        raise ValueError(
            f"phase manifest {manifest_path} has missing or unsupported "
            f"schema_version {schema_version!r}; expected "
            f"{PHASE_MANIFEST_SCHEMA_VERSION!r}"
        )
    manifest_scope = payload.get("scope", scope)
    if manifest_scope not in ALLOWED_SCOPES:
        raise ValueError(
            f"invalid scope {manifest_scope!r} in phase manifest {manifest_path}"
        )
    if manifest_scope != scope:
        raise ValueError(
            f"phase manifest {manifest_path} scope {manifest_scope!r} does not "
            f"match {scope!r} directory"
        )
    archives = payload.get("archives")
    if not isinstance(archives, list):
        raise ValueError(f"invalid phase manifest {manifest_path}: archives must be a list")
    verified: dict[str, dict[str, Any]] = {}
    failed_archives: list[dict[str, Any]] = []
    for entry in archives:
        if not isinstance(entry, dict):
            raise ValueError(f"invalid archive entry in phase manifest {manifest_path}")
        if entry.get("provider") != "shrine_replay":
            continue
        hour = _normalized_hour(entry.get("hour"), context=str(manifest_path))
        status_value = entry.get("status")
        if not isinstance(status_value, str) or not status_value:
            raise ValueError(
                f"archive entry {hour} in phase manifest {manifest_path} has no status"
            )
        if status_value != "verified":
            failed_archives.append(
                {
                    "hour": hour,
                    "status": status_value,
                    "source": entry.get("source"),
                    "error": entry.get("error") or entry.get("notes"),
                    "path": entry.get("path"),
                    "manifest": manifest_path.name,
                }
            )
            continue
        verified_hour, record = _verify_manifest_archive(
            root, entry, manifest_path=manifest_path
        )
        previous = verified.get(verified_hour)
        if previous is not None and (
            previous["sha256"] != record["sha256"]
            or previous["size_bytes"] != record["size_bytes"]
            or previous["path"] != record["path"]
        ):
            raise ValueError(
                f"conflicting verified archive records for {verified_hour} "
                f"in phase manifest {manifest_path}"
            )
        verified[verified_hour] = record
    # Failed archive records recorded separately by the materializer.
    explicit_failures = payload.get("failed_archives", [])
    if not isinstance(explicit_failures, list):
        raise ValueError(
            f"invalid phase manifest {manifest_path}: failed_archives must be a list"
        )
    for failure in explicit_failures:
        if not isinstance(failure, dict):
            raise ValueError(f"invalid failed archive entry in {manifest_path}")
        hour = _normalized_hour(failure.get("hour"), context=str(manifest_path))
        if hour in verified:
            continue
        failed_archives.append(
            {
                "hour": hour,
                "status": failure.get("status", "failed"),
                "source": failure.get("source"),
                "error": failure.get("error"),
                "path": failure.get("path"),
                "manifest": manifest_path.name,
            }
        )
    requested_start = payload.get("requested_start_hour")
    requested_count = payload.get("requested_hour_count")
    requested_end = payload.get("requested_end_hour")
    if not isinstance(requested_start, str) or not requested_start:
        raise ValueError(
            f"phase manifest {manifest_path} is missing required "
            "requested_start_hour"
        )
    if (
        isinstance(requested_count, bool)
        or not isinstance(requested_count, int)
        or requested_count <= 0
    ):
        raise ValueError(
            f"phase manifest {manifest_path} is missing or invalid "
            "requested_hour_count"
        )
    normalized_requested_start = _normalized_hour(
        requested_start, context=str(manifest_path)
    )
    consecutive_requested = _consecutive_hours(
        normalized_requested_start, requested_count
    )
    requested_hours = set(consecutive_requested)
    if requested_end is not None:
        if not isinstance(requested_end, str):
            raise ValueError(
                f"invalid requested_end_hour in phase manifest {manifest_path}"
            )
        normalized_requested_end = _normalized_hour(
            requested_end, context=str(manifest_path)
        )
        if normalized_requested_end != consecutive_requested[-1]:
            raise ValueError(
                f"inconsistent requested_end_hour {normalized_requested_end!r} "
                f"in phase manifest {manifest_path}; expected "
                f"{consecutive_requested[-1]!r}"
            )
    outside = sorted(
        (set(verified) | {item["hour"] for item in failed_archives})
        - requested_hours
    )
    if outside:
        raise ValueError(
            f"phase manifest {manifest_path} records archive hours outside "
            f"declared requested window: {outside}"
        )
    return {
        "file": manifest_path.name,
        "path": manifest_path.relative_to(root).as_posix(),
        "schema_version": schema_version,
        "scope": scope,
        "verified_hours": sorted(verified),
        "verified_records": [verified[hour] for hour in sorted(verified)],
        "failed_archives": sorted(
            failed_archives, key=lambda item: (item["hour"], item["status"])
        ),
        "requested_hours": sorted(requested_hours),
        "referenced_by": [],
        "status": "incomplete",
    }


def _evaluate_metadata(
    root: Path,
    metadata_path: Path,
    *,
    scope: str,
) -> dict[str, Any]:
    payload = _read_json_object(metadata_path, kind="phase materialization metadata")
    schema_version = payload.get("schema_version")
    if schema_version != MATERIALIZATION_METADATA_SCHEMA_VERSION:
        raise ValueError(
            f"phase materialization metadata {metadata_path} has missing or "
            f"unsupported schema_version {schema_version!r}; expected "
            f"{MATERIALIZATION_METADATA_SCHEMA_VERSION!r}"
        )
    payload_scope = payload.get("scope", scope)
    if payload_scope not in ALLOWED_SCOPES:
        raise ValueError(
            f"invalid scope {payload_scope!r} in phase materialization metadata "
            f"{metadata_path}"
        )
    if payload_scope != scope:
        raise ValueError(
            f"phase materialization metadata {metadata_path} scope {payload_scope!r} "
            f"does not match {scope!r} directory"
        )
    manifest_rel = payload.get("phase_manifest_path")
    if not isinstance(manifest_rel, str) or not manifest_rel:
        raise ValueError(
            f"phase materialization metadata {metadata_path} has no phase_manifest_path"
        )
    manifest_logical_path = Path(manifest_rel)
    if manifest_logical_path.is_absolute() or ".." in manifest_logical_path.parts:
        raise ValueError(
            f"phase materialization metadata {metadata_path} has invalid "
            f"phase_manifest_path: {manifest_rel!r}"
        )
    manifest_path = root / manifest_rel
    if not manifest_path.is_file():
        raise ValueError(
            f"phase materialization metadata {metadata_path} references missing "
            f"phase manifest {manifest_path}"
        )
    hours = payload.get("hours")
    if not isinstance(hours, list):
        raise ValueError(
            f"invalid phase materialization metadata {metadata_path}: hours must be a list"
        )
    listed_hours: set[str] = set()
    failed_hours: list[dict[str, Any]] = []
    for item in hours:
        if not isinstance(item, dict):
            raise ValueError(
                f"invalid hour entry in phase materialization metadata {metadata_path}"
            )
        hour = _normalized_hour(item.get("hour"), context=str(metadata_path))
        status_value = item.get("status")
        if status_value is None:
            raise ValueError(
                f"hour {hour} in phase materialization metadata {metadata_path} "
                "has no status"
            )
        if status_value in {"downloaded", "already_present", "verified"}:
            listed_hours.add(hour)
        else:
            failed_hours.append(
                {
                    "hour": hour,
                    "status": status_value,
                    "error": item.get("error"),
                    "metadata": metadata_path.name,
                }
            )
    start_fields = [payload.get("start_hour"), payload.get("requested_start_hour")]
    count_fields = [payload.get("hour_count"), payload.get("requested_hour_count")]
    end_fields = [payload.get("end_hour"), payload.get("requested_end_hour")]
    starts = [value for value in start_fields if value is not None]
    counts = [value for value in count_fields if value is not None]
    ends = [value for value in end_fields if value is not None]
    if not starts:
        raise ValueError(
            f"phase materialization metadata {metadata_path} is missing required "
            "start_hour/requested_start_hour"
        )
    if not counts:
        raise ValueError(
            f"phase materialization metadata {metadata_path} is missing required "
            "hour_count/requested_hour_count"
        )
    if any(not isinstance(value, str) for value in starts) or any(
        isinstance(value, bool) or not isinstance(value, int) for value in counts
    ):
        raise ValueError(
            f"invalid phase window in materialization metadata {metadata_path}"
        )
    normalized_starts = {
        _normalized_hour(value, context=str(metadata_path)) for value in starts
    }
    if len(normalized_starts) != 1 or len(set(counts)) != 1:
        raise ValueError(
            f"inconsistent phase window fields in materialization metadata "
            f"{metadata_path}"
        )
    normalized_start = next(iter(normalized_starts))
    hour_count = counts[0]
    if hour_count <= 0:
        raise ValueError(
            f"invalid hour_count in materialization metadata {metadata_path}"
        )
    consecutive_expected = _consecutive_hours(normalized_start, hour_count)
    expected_hours = set(consecutive_expected)
    for end_value in ends:
        if not isinstance(end_value, str):
            raise ValueError(
                f"invalid end hour in materialization metadata {metadata_path}"
            )
        normalized_end = _normalized_hour(end_value, context=str(metadata_path))
        if normalized_end != consecutive_expected[-1]:
            raise ValueError(
                f"inconsistent end hour {normalized_end!r} in materialization "
                f"metadata {metadata_path}; expected {consecutive_expected[-1]!r}"
            )
    all_metadata_hours = listed_hours | {item["hour"] for item in failed_hours}
    outside = sorted(all_metadata_hours - expected_hours)
    if outside:
        raise ValueError(
            f"phase materialization metadata {metadata_path} contains hours "
            f"outside declared requested window: {outside}"
        )
    return {
        "file": metadata_path.name,
        "path": metadata_path.relative_to(root).as_posix(),
        "schema_version": schema_version,
        "scope": scope,
        "phase_manifest_path": manifest_path.relative_to(root).as_posix(),
        "phase_manifest_file": manifest_path.name,
        "listed_hours": sorted(listed_hours),
        "failed_hours": sorted(failed_hours, key=lambda item: item["hour"]),
        "expected_hours": sorted(expected_hours),
    }


def collect_materialization_evidence(
    root: Path, *, scope: str = "research"
) -> dict[str, Any]:
    """Reconstruct authoritative materialization evidence for a scope.

    Completed phase metadata is cross-checked against its phase manifest, and
    phase manifests are also scanned directly so successful archives from an
    interrupted phase remain accounted for. Corrupt or inconsistent evidence
    fails closed.
    """
    if scope not in ALLOWED_SCOPES:
        raise ValueError(f"unsupported materialization scope: {scope!r}")
    manifest_dir, materialization_dir = _metadata_dirs(root, scope)
    manifests: dict[str, dict[str, Any]] = {}
    if manifest_dir.exists():
        # Every JSON phase manifest is authoritative evidence; never skip an
        # unreadable or unexpectedly named manifest that could affect counts.
        for path in sorted(manifest_dir.glob("*.json")):
            manifest = _evaluate_manifest(root, path, scope=scope)
            manifests[manifest["file"]] = manifest
    metadatas: dict[str, dict[str, Any]] = {}
    if materialization_dir.exists():
        for path in sorted(materialization_dir.glob("phase_*.json")):
            metadata = _evaluate_metadata(root, path, scope=scope)
            manifest_file = metadata["phase_manifest_file"]
            if manifest_file not in manifests:
                raise ValueError(
                    f"phase materialization metadata {path} references phase "
                    f"manifest {manifest_file} outside the {scope!r} manifest directory"
                )
            if manifests[manifest_file]["path"] != metadata["phase_manifest_path"]:
                raise ValueError(
                    f"phase materialization metadata {path} references phase "
                    f"manifest path {metadata['phase_manifest_path']!r}, expected "
                    f"{manifests[manifest_file]['path']!r}"
                )
            metadatas[metadata["file"]] = metadata
            manifests[manifest_file]["referenced_by"].append(metadata["file"])

    # Validate cross-manifest integrity and record conflicts fail closed.
    verified_by_hour: dict[str, dict[str, Any]] = {}
    for manifest in manifests.values():
        for record in manifest["verified_records"]:
            hour = record["hour"]
            previous = verified_by_hour.get(hour)
            if previous is not None and (
                previous["sha256"] != record["sha256"]
                or previous["size_bytes"] != record["size_bytes"]
                or previous["path"] != record["path"]
            ):
                raise ValueError(
                    f"conflicting verified archive metadata for hour {hour} "
                    f"across phase manifests"
                )
            verified_by_hour[hour] = record

    # Cross-check completed phase metadata and determine run status.
    for metadata in metadatas.values():
        manifest = manifests[metadata["phase_manifest_file"]]
        manifest_verified = set(manifest["verified_hours"])
        metadata_hours = set(metadata["listed_hours"])
        metadata_all_hours = metadata_hours | {
            item["hour"] for item in metadata["failed_hours"]
        }
        if not metadata_hours.issubset(manifest_verified):
            missing = sorted(metadata_hours - manifest_verified)
            raise ValueError(
                f"phase materialization metadata {metadata['file']} lists hours "
                f"not verified in phase manifest {manifest['file']}: {missing}"
            )
        expected = set(metadata["expected_hours"])
        requested = set(manifest["requested_hours"])
        if expected != requested:
            raise ValueError(
                f"phase materialization metadata {metadata['file']} window does "
                f"not match phase manifest {manifest['file']} requested window"
            )
        if not metadata_all_hours.issubset(expected):
            outside = sorted(metadata_all_hours - expected)
            raise ValueError(
                f"phase materialization metadata {metadata['file']} contains hours "
                f"outside declared requested window: {outside}"
            )
        if not metadata_all_hours.issubset(requested):
            outside = sorted(metadata_all_hours - requested)
            raise ValueError(
                f"phase materialization metadata {metadata['file']} contains hours "
                f"outside phase manifest {manifest['file']} declared requested "
                f"window: {outside}"
            )
        combined_expected = expected or metadata_hours
        if combined_expected and not combined_expected.issubset(manifest_verified):
            # Completed metadata must not be written for an incomplete phase.
            if not metadata["failed_hours"]:
                missing = sorted(combined_expected - manifest_verified)
                raise ValueError(
                    f"completed phase metadata {metadata['file']} is missing "
                    f"verified archives in phase manifest {manifest['file']}: {missing}"
                )
        if manifest_verified and (
            not combined_expected or combined_expected.issubset(manifest_verified)
        ) and not metadata["failed_hours"] and not manifest["failed_archives"]:
            manifest["status"] = "completed"
        elif metadata["failed_hours"] or manifest["failed_archives"]:
            manifest["status"] = "incomplete" if manifest_verified else "failed"
        else:
            manifest["status"] = "incomplete"
    for manifest in manifests.values():
        if manifest["referenced_by"]:
            continue
        if manifest["failed_archives"]:
            manifest["status"] = "incomplete" if manifest["verified_hours"] else "failed"
        else:
            # Successful archives from an interrupted phase with final metadata
            # never written are incomplete, even if all requested archives landed.
            manifest["status"] = "incomplete"

    verified_hours_by_file: dict[str, list[str]] = {}
    referenced: set[str] = set()
    for metadata in metadatas.values():
        manifest_file = metadata["phase_manifest_file"]
        verified_hours_by_file[metadata["file"]] = list(
            manifests[manifest_file]["verified_hours"]
        )
        referenced.add(manifest_file)
    for manifest_file, manifest in sorted(manifests.items()):
        if manifest_file not in referenced:
            verified_hours_by_file[manifest_file] = list(manifest["verified_hours"])
    all_failed_archives = [
        failure
        for manifest in manifests.values()
        for failure in manifest["failed_archives"]
    ] + [
        failure
        for metadata in metadatas.values()
        for failure in metadata["failed_hours"]
    ]
    all_failed_archives.sort(
        key=lambda item: (
            item["hour"],
            item.get("manifest") or item.get("metadata") or "",
            item["status"],
        )
    )
    return {
        "schema_version": "stage1_materialization_accounting_v1_2",
        "scope": scope,
        "phase_manifests": [
            {
                "file": manifest["file"],
                "path": manifest["path"],
                "schema_version": manifest["schema_version"],
                "status": manifest["status"],
                "verified_hours": manifest["verified_hours"],
                "failed_archive_count": len(manifest["failed_archives"]),
                "referenced_by": manifest["referenced_by"],
                "requested_hours_count": len(manifest["requested_hours"]),
            }
            for manifest in sorted(manifests.values(), key=lambda item: item["file"])
        ],
        "materialization_metadata": [
            {
                "file": metadata["file"],
                "path": metadata["path"],
                "schema_version": metadata["schema_version"],
                "phase_manifest_path": metadata["phase_manifest_path"],
                "listed_hours_count": len(metadata["listed_hours"]),
                "failed_hour_count": len(metadata["failed_hours"]),
            }
            for metadata in sorted(metadatas.values(), key=lambda item: item["file"])
        ],
        "verified_hours": sorted(verified_by_hour),
        "verified_hours_by_file": dict(sorted(verified_hours_by_file.items())),
        "failed_archives": all_failed_archives,
        "completed_phases": sorted(
            manifest["file"]
            for manifest in manifests.values()
            if manifest["status"] == "completed"
        ),
        "incomplete_phases": sorted(
            manifest["file"]
            for manifest in manifests.values()
            if manifest["status"] == "incomplete"
        ),
        "failed_phases": sorted(
            manifest["file"]
            for manifest in manifests.values()
            if manifest["status"] == "failed"
        ),
    }


def load_materialized_phase_hours(
    root: Path, *, scope: str = "research"
) -> dict[str, set[str]]:
    """Return verified archive hours keyed by phase metadata/manifest file.

    Incomplete phase manifests with successfully downloaded archives are
    included directly even when final materialization metadata was never
    written.
    """
    evidence = collect_materialization_evidence(root, scope=scope)
    return {
        name: set(hours)
        for name, hours in evidence["verified_hours_by_file"].items()
    }


def build_materialization_accounting_report(
    root: Path,
    requested_hours: list[str],
    *,
    scope: str = "research",
) -> dict[str, Any]:
    """Build a deterministic recovery/accounting report for phase evidence."""
    evidence = collect_materialization_evidence(root, scope=scope)
    existing = set(evidence["verified_hours"])
    ordered = sorted(existing, key=lambda item: parse_hour_label(item).start_epoch)
    span_hours = (
        (parse_hour_label(ordered[-1]).start_epoch - parse_hour_label(ordered[0]).start_epoch)
        // 3600
        + 1
        if ordered
        else 0
    )
    report = dict(evidence)
    report["existing_research_hours_count"] = len(existing)
    report["research_window_start"] = ordered[0] if ordered else None
    report["research_window_end"] = ordered[-1] if ordered else None
    report["research_window_span_hours"] = span_hours
    report["research_window_contiguous"] = span_hours == len(existing)
    report["requested_hours"] = sorted(
        {parse_hour_label(hour).label for hour in requested_hours}
    )
    return report


def validate_cumulative_materialization(
    root: Path,
    requested_hours: list[str],
    *,
    scope: str = "research",
) -> dict[str, Any]:
    """Validate the cumulative contiguous research-window cap before download."""
    if scope not in ALLOWED_SCOPES:
        raise ValueError(f"unsupported materialization scope: {scope!r}")
    normalized_requested = sorted(
        {parse_hour_label(hour).label for hour in requested_hours}
    )
    requested_span = (
        (
            parse_hour_label(normalized_requested[-1]).start_epoch
            - parse_hour_label(normalized_requested[0]).start_epoch
        )
        // 3600
        + 1
        if normalized_requested
        else 0
    )
    if requested_span != len(normalized_requested):
        raise ValueError(
            "requested materialization hours must form one contiguous historical window"
        )
    existing_evidence = collect_materialization_evidence(root, scope="research")
    existing_hours = set(existing_evidence["verified_hours"])
    existing_ordered = sorted(
        existing_hours, key=lambda item: parse_hour_label(item).start_epoch
    )
    existing_span = (
        (
            parse_hour_label(existing_ordered[-1]).start_epoch
            - parse_hour_label(existing_ordered[0]).start_epoch
        )
        // 3600
        + 1
        if existing_ordered
        else 0
    )
    existing_contiguous = existing_span == len(existing_hours)
    requested_set = set(normalized_requested)
    if existing_hours and not existing_contiguous:
        # A failed/interrupted phase may have left verified archives on both
        # sides of missing hours. Allow recovery only when the requested
        # contiguous window fills every gap so the resulting cumulative
        # research window is contiguous; unrelated discontiguous extensions
        # remain fail-closed.
        candidate_hours = existing_hours | requested_set
        candidate_ordered = sorted(
            candidate_hours, key=lambda item: parse_hour_label(item).start_epoch
        )
        candidate_span = (
            (
                parse_hour_label(candidate_ordered[-1]).start_epoch
                - parse_hour_label(candidate_ordered[0]).start_epoch
            )
            // 3600
            + 1
        )
        if scope != "research" or candidate_span != len(candidate_hours):
            raise ValueError(
                "existing research materialization is not one contiguous historical "
                f"window: {len(existing_hours)} verified hours span {existing_span} hours"
            )
    overlapping = sorted(existing_hours & requested_set)
    new_hours = sorted(requested_set - existing_hours)
    evidence_summary = {
        "completed_phases": existing_evidence["completed_phases"],
        "incomplete_phases": existing_evidence["incomplete_phases"],
        "failed_phases": existing_evidence["failed_phases"],
        "failed_archives": existing_evidence["failed_archives"],
        "phase_manifest_count": len(existing_evidence["phase_manifests"]),
        "materialization_metadata_count": len(
            existing_evidence["materialization_metadata"]
        ),
    }
    if scope == "diagnostic":
        return {
            "scope": scope,
            "requested_hours": len(normalized_requested),
            "existing_research_hours": len(existing_hours),
            "overlapping_research_hours": overlapping,
            "new_research_hours": 0,
            "cumulative_research_hours": len(existing_hours),
            "research_window_contiguous": existing_contiguous,
            "within_hour_limit": len(existing_hours) <= MAX_INITIAL_HOURS,
            "max_initial_hours": MAX_INITIAL_HOURS,
            "within_cap": len(existing_hours) <= MAX_INITIAL_HOURS and existing_contiguous,
            "diagnostic_samples_not_counted": True,
            "materialization_evidence": evidence_summary,
        }
    combined = existing_hours | requested_set
    within_hour_limit = len(combined) <= MAX_INITIAL_HOURS
    if not within_hour_limit:
        raise ValueError(
            "cumulative research materialization would cover "
            f"{len(combined)} unique hours, exceeding the {MAX_INITIAL_HOURS}-hour "
            "maximum approved 10-day research window"
        )
    ordered = sorted(combined, key=lambda item: parse_hour_label(item).start_epoch)
    span_hours = (
        (
            parse_hour_label(ordered[-1]).start_epoch
            - parse_hour_label(ordered[0]).start_epoch
        )
        // 3600
        + 1
        if ordered
        else 0
    )
    contiguous = span_hours == len(combined)
    if not contiguous:
        raise ValueError(
            "research materialization must remain one contiguous historical "
            f"window with no gaps: {len(combined)} unique hours span {span_hours} hours"
        )
    within_cap = within_hour_limit and contiguous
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
        "research_window_contiguous": contiguous,
        "within_hour_limit": within_hour_limit,
        "max_initial_hours": MAX_INITIAL_HOURS,
        "within_cap": within_cap,
        "diagnostic_samples_not_counted": False,
        "materialization_evidence": evidence_summary,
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
        # self-contained for the requested hours. Request window metadata lets
        # recovery classify an interrupted phase even before final metadata.
        save_json_atomic(
            phase_manifest_path,
            {
                "schema_version": PHASE_MANIFEST_SCHEMA_VERSION,
                "version": 1,
                "scope": scope,
                "requested_start_hour": hours[0],
                "requested_end_hour": hours[-1],
                "requested_hour_count": len(hours),
                "archives": [],
            },
        )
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
    failures: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max(1, max_workers)) as executor:
        futures = {executor.submit(fetch_one, hour): hour for hour in hours}
        for future in as_completed(futures):
            hour = futures[future]
            try:
                _, details = future.result()
            except Exception as exc:
                failures.append(
                    {
                        "hour": hour,
                        "url": shrine_hour_url(hour, base_url),
                        "path": (raw_dir / f"{hour}.jsonl.zst")
                        .relative_to(root)
                        .as_posix(),
                        "status": "failed",
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
                continue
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
    if failures:
        verified_hours = {
            item.get("hour")
            for item in phase_manifest.get("archives", [])
            if item.get("provider") == "shrine_replay"
            and item.get("status") == "verified"
        }
        failures.sort(key=lambda item: item["hour"])
        phase_manifest["failed_archives"] = [
            item for item in failures if item["hour"] not in verified_hours
        ]
        phase_manifest["scope"] = scope
        save_json_atomic(phase_manifest_path, phase_manifest)
        failed_hours = ", ".join(item["hour"] for item in failures)
        raise RuntimeError(
            f"materialization failed for {len(failures)} hour(s): {failed_hours}"
        )
    if "materialization_validation" not in phase_manifest:
        phase_manifest["materialization_validation"] = validation
    phase_manifest["scope"] = scope
    phase_manifest["failed_archives"] = []
    save_json_atomic(phase_manifest_path, phase_manifest)
    phase = {
        "schema_version": MATERIALIZATION_METADATA_SCHEMA_VERSION,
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

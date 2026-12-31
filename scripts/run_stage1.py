#!/usr/bin/env python3
"""Reproducible Stage 1 data-foundation pipeline for local artifacts.

Commands stream verified Shrine archives into normalized records, build
deterministic migration/createPool/BUY diagnostics, reconcile selected sample
hours with PumpAPI without merging sources, generate validated 1m/5m/15m
candles, and write explicit coverage, duplicate/reorg, quarantine, and summary
reports. All outputs are deterministic for unchanged raw inputs.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import sys
import tempfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from memecoin_research.data.candles import (
    CANDLE_SCHEMA_VERSION,
    derive_candles,
    generate_phase_candles,
    hour_label_for_start,
    summarize_candles,
    write_candles,
)
from memecoin_research.data.coverage import (
    build_missing_data_report,
    summarize_availability,
    summarize_index,
    summarize_materialization,
)
from memecoin_research.data.fetch import load_manifest, parse_hour_label, save_json_atomic
from memecoin_research.data.io import ZstdJsonlWriter, iter_zstd_json
from memecoin_research.data.migrations import (
    analyze_migration_decisions,
    collect_candidates,
)
from memecoin_research.data.normalize import normalize_shrine_hour
from memecoin_research.data.reconcile import reconcile_hour
from memecoin_research.data.validate import (
    ArchiveIntegrityError,
    digest_archive,
    verify_archive,
)

ROOT = Path(__file__).resolve().parents[1]
NORMALIZATION_PIPELINE = "stage1_v1_1"
PIPELINE = os.environ.get("STAGE1_PIPELINE_VERSION", "stage1_v1_2")
PIPELINE_VERSION = PIPELINE
WSOL = "So11111111111111111111111111111111111111112"
ALLOWED_CANDLE_STATUSES = frozenset({"valid", "no_trade", "missing"})
BASELINE_REPORTS_REL = "data/reports"
# Normalization/migration/reconciliation/audit artifacts keep the Stage 1.1
# normalization contract version (unchanged, preserved separately).
CORRECTED_REPORTS_REL = "data/reports/stage1_v1_1"
CORRECTED_NORMALIZED_REL = "data/normalized/stage1_v1_1"
# Revised continuity/candle/coverage/summary artifacts are versioned separately
# so prior corrected artifacts are never overwritten.
REVISED_REPORTS_REL = f"data/reports/{PIPELINE_VERSION}"
CORRECTED_CANDLES_REL = f"data/candles/{PIPELINE_VERSION}"
VERSION_SUFFIX = PIPELINE_VERSION.removeprefix("stage1_")


def _raw_shrine(root: Path, hour: str) -> Path:
    return root / "data/raw/shrine" / f"{hour}.jsonl.zst"


def _raw_pumpapi(root: Path, hour: str) -> Path:
    return root / "data/raw/pumpapi" / f"{hour}.jsonl.zst"


def _normalized_path(root: Path, hour: str) -> Path:
    return root / CORRECTED_NORMALIZED_REL / f"{hour}.jsonl.zst"


def _report_path(root: Path, hour: str, kind: str) -> Path:
    base = (
        CORRECTED_REPORTS_REL
        if kind in ("normalize", "migrations", "reconciliation")
        else REVISED_REPORTS_REL
    )
    return root / base / f"{hour}.{kind}.json"


def _aggregate_report_path(root: Path, name: str) -> Path:
    base = (
        CORRECTED_REPORTS_REL
        if name in ("quarantine.json", "duplicates_reorg.json")
        else REVISED_REPORTS_REL
    )
    return root / base / name


def _candle_path(root: Path, hour: str, interval: str) -> Path:
    return root / CORRECTED_CANDLES_REL / f"{hour}.{interval}.jsonl.zst"


def _relative(root: Path, path: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def _file_identity(root: Path, path: Path) -> dict[str, Any]:
    digest = digest_archive(path)
    return {
        "path": str(path),
        "relative_path": _relative(root, path),
        "size_bytes": digest.size_bytes,
        "sha256": digest.sha256,
    }


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def discover_raw_shrine_hours(root: Path) -> list[str]:
    raw_dir = root / "data/raw/shrine"
    hours = [
        parse_hour_label(path.name.removesuffix(".jsonl.zst")).label
        for path in raw_dir.glob("*.jsonl.zst")
    ]
    return sorted(set(hours))


def discover_normalized_hours(root: Path) -> list[str]:
    normalized_dir = root / CORRECTED_NORMALIZED_REL
    if not normalized_dir.exists():
        return []
    hours = [
        parse_hour_label(path.name.removesuffix(".jsonl.zst")).label
        for path in normalized_dir.glob("*.jsonl.zst")
    ]
    return sorted(set(hours))


def resolve_hours(
    requested: list[str] | None, default_hours: list[str]
) -> list[str]:
    source = requested if requested else default_hours
    return sorted({parse_hour_label(hour).label for hour in source})


def _write_manifest_verification(root: Path) -> tuple[dict[str, Any], bool]:
    manifest_path = root / "data/metadata/manifest.json"
    manifest = load_manifest(manifest_path)
    archives: list[dict[str, Any]] = []
    all_verified = True
    for entry in sorted(
        manifest["archives"], key=lambda item: (item["provider"], item["hour"])
    ):
        path = root / entry["path"]
        record: dict[str, Any] = {
            "provider": entry["provider"],
            "hour": entry["hour"],
            "path": entry["path"],
            "expected_size_bytes": entry["size_bytes"],
            "expected_sha256": entry["sha256"],
        }
        try:
            digest = verify_archive(
                path,
                expected_sha256=entry["sha256"],
                expected_size_bytes=entry["size_bytes"],
            )
        except (ArchiveIntegrityError, FileNotFoundError) as exc:
            all_verified = False
            record.update({"status": "failed", "error": str(exc)})
        else:
            record.update(
                {
                    "status": "verified",
                    "actual_size_bytes": digest.size_bytes,
                    "actual_sha256": digest.sha256,
                }
            )
        archives.append(record)
    report = {
        "schema_version": f"stage1_manifest_verification_{VERSION_SUFFIX}",
        "pipeline": PIPELINE,
        "manifest": _file_identity(root, manifest_path),
        "all_verified": all_verified,
        "archives": archives,
    }
    save_json_atomic(_aggregate_report_path(root, "manifest_verification.json"), report)
    return report, all_verified


def _verify_summary_artifacts(
    root: Path, *, reports_dir: Path | None = None
) -> list[dict[str, Any]]:
    reports_dir = (
        root / CORRECTED_REPORTS_REL if reports_dir is None else Path(reports_dir)
    )
    summary_path = reports_dir / "stage1_summary.json"
    if not summary_path.exists():
        return []
    summary = _load_json(summary_path)
    results: list[dict[str, Any]] = []
    for relative_path, expected in sorted(summary.get("artifacts", {}).items()):
        path = root / relative_path
        record: dict[str, Any] = {"path": relative_path, **expected}
        try:
            digest = verify_archive(
                path,
                expected_sha256=expected["sha256"],
                expected_size_bytes=expected["size_bytes"],
            )
        except (ArchiveIntegrityError, FileNotFoundError, KeyError) as exc:
            record.update({"status": "failed", "error": str(exc)})
        else:
            record.update(
                {
                    "status": "verified",
                    "actual_size_bytes": digest.size_bytes,
                    "actual_sha256": digest.sha256,
                }
            )
        results.append(record)
    return results


def cmd_verify(root: Path) -> int:
    report, all_verified = _write_manifest_verification(root)
    print(
        f"manifest archives verified={len(report['archives'])} "
        f"all_verified={all_verified}"
    )
    if not all_verified:
        failed = [item for item in report["archives"] if item["status"] != "verified"]
        print(f"manifest verification failed: {failed}", file=sys.stderr)
        return 1
    verification_targets = [
        ("baseline", root / BASELINE_REPORTS_REL),
        ("corrected", root / CORRECTED_REPORTS_REL),
    ]
    revised_reports = root / REVISED_REPORTS_REL
    if revised_reports != root / CORRECTED_REPORTS_REL and (
        revised_reports / "stage1_summary.json"
    ).exists():
        verification_targets.append(("revised", revised_reports))
    for label, reports_dir in verification_targets:
        artifacts = _verify_summary_artifacts(root, reports_dir=reports_dir)
        if artifacts:
            failed_artifacts = [
                item for item in artifacts if item["status"] != "verified"
            ]
            print(
                f"{label} summary artifacts verified={len(artifacts)} "
                f"failed={len(failed_artifacts)}"
            )
            if failed_artifacts:
                print(
                    f"{label} artifact verification failed: {failed_artifacts}",
                    file=sys.stderr,
                )
                return 1
    return 0


def run_normalize_hour(root: Path, hour: str) -> dict[str, Any]:
    raw_path = _raw_shrine(root, hour)
    normalized_path = _normalized_path(root, hour)
    if not raw_path.exists():
        raise FileNotFoundError(f"missing Shrine raw archive: {raw_path}")
    report = normalize_shrine_hour(raw_path, hour, output_path=normalized_path)
    report["pipeline"] = NORMALIZATION_PIPELINE
    save_json_atomic(_report_path(root, hour, "normalize"), report)
    print(
        f"normalize {hour} lines={report['raw_archive']['lines']} "
        f"sha256={report['normalized_file']['sha256']}"
    )
    return report


def cmd_normalize(root: Path, hours: list[str]) -> int:
    for hour in hours:
        run_normalize_hour(root, hour)
    return 0


def run_migrations_hour(root: Path, hour: str) -> dict[str, Any]:
    normalized_path = _normalized_path(root, hour)
    if not normalized_path.exists():
        raise FileNotFoundError(f"missing normalized Shrine artifact: {normalized_path}")
    candidates = collect_candidates(normalized_path)
    report = analyze_migration_decisions(candidates)
    report["hour"] = hour
    report["pipeline"] = NORMALIZATION_PIPELINE
    save_json_atomic(_report_path(root, hour, "migrations"), report)
    print(
        f"migrations {hour} migrations={candidates['counts']['canonical_unique_migrations']} "
        f"complete_gate_accept={report['summary'].get('complete_gate_accept', 0)}"
    )
    return report


def cmd_migrations(root: Path, hours: list[str]) -> int:
    for hour in hours:
        run_migrations_hour(root, hour)
    return 0


def run_reconcile_hour(
    root: Path, hour: str, migration_report: dict[str, Any] | None = None
) -> dict[str, Any] | None:
    normalized_path = _normalized_path(root, hour)
    pumpapi_path = _raw_pumpapi(root, hour)
    if not normalized_path.exists():
        raise FileNotFoundError(f"missing normalized Shrine artifact: {normalized_path}")
    if not pumpapi_path.exists():
        print(
            f"reconcile {hour} skipped: missing comparison archive {pumpapi_path}",
            file=sys.stderr,
        )
        return None
    if migration_report is None:
        report_path = _report_path(root, hour, "migrations")
        if report_path.exists():
            migration_report = _load_json(report_path)
        else:
            candidates = collect_candidates(normalized_path)
            migration_report = analyze_migration_decisions(candidates)
            migration_report["hour"] = hour
    report = reconcile_hour(
        normalized_path,
        pumpapi_path,
        hour,
        shrine_migration_decisions=migration_report,
    )
    report["pipeline"] = NORMALIZATION_PIPELINE
    save_json_atomic(_report_path(root, hour, "reconciliation"), report)
    print(
        f"reconcile {hour} "
        f"decision_mismatches={report['migration_decision_parity']['decision_mismatches']}"
    )
    return report


def cmd_reconcile(root: Path, hours: list[str]) -> int:
    for hour in hours:
        run_reconcile_hour(root, hour)
    return 0


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


_VALIDATION_BOOLEAN_KEYS = (
    "all_statuses_allowed",
    "all_buckets_utc_aligned",
    "valid_ohlc_finite_and_consistent",
    "no_trade_zero_volume",
    "no_trade_carries_previous_valid_close",
    "missing_values_not_fabricated",
    "missing_resets_carry_and_ema_window",
)


def _validation_payload(
    *,
    missing_rows: int,
    no_trade_rows: int,
    missing_reason_counts: Counter[str],
    missing_buckets: set[int],
) -> dict[str, Any]:
    return {
        "all_statuses_allowed": True,
        "all_buckets_utc_aligned": True,
        "valid_ohlc_finite_and_consistent": True,
        "no_trade_zero_volume": True,
        "no_trade_carries_previous_valid_close": True,
        "missing_values_not_fabricated": True,
        "missing_resets_carry_and_ema_window": True,
        "missing_row_count": missing_rows,
        "no_trade_row_count": no_trade_rows,
        "missing_reason_counts": dict(sorted(missing_reason_counts.items())),
        "missing_bucket_start_epochs": sorted(missing_buckets),
        "missing_bucket_start_utc": [
            datetime.fromtimestamp(bucket, tz=UTC)
            .isoformat()
            .replace("+00:00", "Z")
            for bucket in sorted(missing_buckets)
        ],
    }


def _validate_candles(
    candles: list[dict[str, Any]],
    *,
    interval: str,
    interval_seconds: int,
) -> dict[str, Any]:
    missing_buckets: set[int] = set()
    missing_rows = 0
    no_trade_rows = 0
    missing_reason_counts: Counter[str] = Counter()
    ordered = sorted(
        candles,
        key=lambda candle: (
            str(candle.get("pool")),
            int(candle.get("bucket_start_epoch"))
            if isinstance(candle.get("bucket_start_epoch"), int)
            and not isinstance(candle.get("bucket_start_epoch"), bool)
            else 0,
        ),
    )
    previous_close: dict[str, float | None] = {}
    seen_pool: set[str] = set()
    for candle in ordered:
        if candle.get("interval") != interval:
            raise ValueError(f"unexpected candle interval: {candle.get('interval')!r}")
        if candle.get("interval_seconds") != interval_seconds:
            raise ValueError(
                f"unexpected interval_seconds for {interval}: "
                f"{candle.get('interval_seconds')!r}"
            )
        if candle.get("quote_mint") != WSOL:
            raise ValueError("candles must contain WSOL-quoted PumpSwap trades only")
        pool = str(candle.get("pool"))
        bucket = candle.get("bucket_start_epoch")
        if (
            not isinstance(bucket, int)
            or isinstance(bucket, bool)
            or bucket % interval_seconds != 0
        ):
            raise ValueError(f"unaligned candle bucket: {bucket!r}")
        expected_utc = (
            datetime.fromtimestamp(bucket, tz=UTC)
            .isoformat()
            .replace("+00:00", "Z")
        )
        if candle.get("bucket_start_utc") != expected_utc:
            raise ValueError(f"incorrect UTC label for candle bucket {bucket}")
        status = candle.get("status")
        if status not in ALLOWED_CANDLE_STATUSES:
            raise ValueError(f"unknown candle status: {status!r}")
        if status == "valid":
            for field in ("open", "high", "low", "close", "volume_sol"):
                value = candle.get(field)
                if not _is_number(value) or float(value) <= 0:
                    raise ValueError(f"invalid valid-candle {field}: {value!r}")
            if float(candle["high"]) < max(
                float(candle["open"]), float(candle["close"])
            ) or float(candle["low"]) > min(float(candle["open"]), float(candle["close"])):
                raise ValueError("candle OHLC bounds are inconsistent")
            buy_volume = float(candle["buy_volume_sol"])
            sell_volume = float(candle["sell_volume_sol"])
            if buy_volume < 0 or sell_volume < 0:
                raise ValueError("negative candle side volume")
            if abs(float(candle["volume_sol"]) - (buy_volume + sell_volume)) > 1e-9:
                raise ValueError("candle total volume does not equal side-volume sum")
            if not isinstance(candle.get("trade_count"), int) or candle["trade_count"] <= 0:
                raise ValueError("valid candle must contain at least one trade")
            previous_close[pool] = float(candle["close"])
        elif status == "no_trade":
            no_trade_rows += 1
            ohlc_values = [candle.get(field) for field in ("open", "high", "low", "close")]
            all_null = all(value is None for value in ohlc_values)
            all_numbers = all(_is_number(value) for value in ohlc_values)
            if not all_null and not all_numbers:
                raise ValueError(
                    "no_trade candle OHLC fields must be all null or all populated"
                )
            if all_numbers:
                if any(float(value) <= 0 for value in ohlc_values):
                    raise ValueError("no_trade candle OHLC must be positive when populated")
                if len({float(value) for value in ohlc_values}) != 1:
                    raise ValueError(
                        "no_trade candle must use previous valid close for OHLC"
                    )
                carry = float(ohlc_values[0])
                expected_previous = previous_close.get(pool)
                if expected_previous is not None and abs(carry - expected_previous) > max(
                    1e-12, abs(expected_previous) * 1e-12
                ):
                    raise ValueError(
                        "no_trade candle close does not match previous valid close"
                    )
                if expected_previous is None and pool in seen_pool:
                    raise ValueError(
                        "no_trade candle must not carry stale close across missing"
                    )
                previous_close[pool] = carry
            else:
                if previous_close.get(pool) is not None:
                    raise ValueError(
                        "no_trade candle must carry previous valid close when available"
                    )
            if float(candle.get("volume_sol")) != 0.0:
                raise ValueError("no_trade candle must have zero volume")
            if float(candle.get("buy_volume_sol")) != 0.0:
                raise ValueError("no_trade candle must have zero buy volume")
            if float(candle.get("sell_volume_sol")) != 0.0:
                raise ValueError("no_trade candle must have zero sell volume")
            if candle.get("trade_count") != 0:
                raise ValueError("no_trade candle must have zero trade_count")
        else:
            missing_rows += 1
            missing_buckets.add(bucket)
            previous_close[pool] = None
            missing_reason = candle.get("missing_reason")
            if missing_reason:
                missing_reason_counts[str(missing_reason)] += 1
            for reason in candle.get("missing_reasons") or []:
                missing_reason_counts[f"reason:{reason}"] += 1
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
                if candle.get(field) is not None:
                    raise ValueError(f"missing candle fabricated value in {field}")
        seen_pool.add(pool)
    return _validation_payload(
        missing_rows=missing_rows,
        no_trade_rows=no_trade_rows,
        missing_reason_counts=missing_reason_counts,
        missing_buckets=missing_buckets,
    )


def _candle_hour_report_payload(
    root: Path,
    hour_start: int,
    data_quality: dict[str, Any],
    intervals_report: dict[str, Any],
    *,
    covered_hour_starts: list[int],
    phase_start: int,
    phase_end: int,
    normalized_path: Path | None,
) -> dict[str, Any]:
    hour = hour_label_for_start(hour_start)
    window_start = hour_start
    window_end = hour_start + 3600
    input_normalized = (
        _file_identity(root, normalized_path)
        if normalized_path is not None and normalized_path.exists()
        else None
    )
    return {
        "schema_version": CANDLE_SCHEMA_VERSION,
        "pipeline": PIPELINE,
        "hour": hour,
        "hour_start_epoch": window_start,
        "hour_end_epoch": window_end,
        "covered_hour_starts": covered_hour_starts,
        "hour_covered": hour_start in set(covered_hour_starts),
        "phase": {
            "window_start_epoch": phase_start,
            "window_end_epoch": phase_end,
            "continuous_carry_across_hours": True,
            "hour_partitioned_output": True,
            "covered_hour_count": len(set(covered_hour_starts)),
            "pool_universe_scope": "phase",
        },
        "input_normalized": input_normalized,
        "policy": {
            "base_interval": "1m",
            "derived_intervals": ["5m", "15m"],
            "market_event_clock": "chain_timestamp",
            "statuses": ["valid", "no_trade", "missing"],
            "missing_data_policy": "do_not_fabricate",
            "no_trade_policy": (
                "previous_valid_close carry for OHLC, zero volume, EMA hold"
            ),
            "missing_policy": (
                "null OHLC/volume, invalidates carry/EMA window, propagates to 5m/15m"
            ),
            "derived_only_from_validated_1m": True,
            "phase_continuous_carry": True,
            "phase_pool_universe": (
                "valid migration/createPool records plus observed PumpSwap pools"
            ),
            "creation_boundary_policy": (
                "no candles before creation timestamp/eligible minute"
            ),
            "first_observed_policy": (
                "no synthetic coverage before a pool is first observed in the phase"
            ),
            "unlocalized_quarantine_policy": (
                "mark affected pool archive hour missing as "
                "unlocalized_quarantine_event; never use localTimestamp"
            ),
        },
        "data_quality": data_quality,
        "intervals": intervals_report,
    }


def _save_candle_hour_report(root: Path, report: dict[str, Any]) -> None:
    save_json_atomic(_report_path(root, report["hour"], "candles"), report)
    print(
        f"candles {report['hour']} "
        f"1m_valid={report['intervals']['1m']['summary']['by_status'].get('valid', 0)} "
        f"1m_missing={report['intervals']['1m']['validation']['missing_row_count']}"
    )


def _write_candle_hour_report(
    root: Path,
    hour_start: int,
    candles_1m: list[dict[str, Any]],
    data_quality: dict[str, Any],
    *,
    covered_hour_starts: list[int],
    phase_start: int,
    phase_end: int,
    normalized_path: Path | None,
) -> dict[str, Any]:
    hour = hour_label_for_start(hour_start)
    candles_5m = derive_candles(candles_1m, factor=5)
    candles_15m = derive_candles(candles_1m, factor=15)
    interval_rows = {
        "1m": (candles_1m, 60),
        "5m": (candles_5m, 300),
        "15m": (candles_15m, 900),
    }
    intervals_report: dict[str, Any] = {}
    for interval, (rows, interval_seconds) in interval_rows.items():
        validation = _validate_candles(
            rows, interval=interval, interval_seconds=interval_seconds
        )
        path = _candle_path(root, hour, interval)
        write_candles(path, rows)
        digest = digest_archive(path)
        intervals_report[interval] = {
            "path": str(path),
            "size_bytes": digest.size_bytes,
            "sha256": digest.sha256,
            "summary": summarize_candles(rows),
            "validation": validation,
            "derived_from": "1m" if interval != "1m" else None,
        }
    report = _candle_hour_report_payload(
        root,
        hour_start,
        data_quality,
        intervals_report,
        covered_hour_starts=covered_hour_starts,
        phase_start=phase_start,
        phase_end=phase_end,
        normalized_path=normalized_path,
    )
    _save_candle_hour_report(root, report)
    return report


class _CandleHourStreamWriter:
    """Stream one hour of candles and derived intervals to deterministic files."""

    def __init__(
        self,
        root: Path,
        hour_start: int,
        data_quality: dict[str, Any],
        *,
        covered_hour_starts: list[int],
        phase_start: int,
        phase_end: int,
        normalized_path: Path | None,
    ) -> None:
        self.root = root
        self.hour_start = hour_start
        self.data_quality = data_quality
        self.covered_hour_starts = covered_hour_starts
        self.phase_start = phase_start
        self.phase_end = phase_end
        self.normalized_path = normalized_path
        self._intervals = ("1m", "5m", "15m")
        self._seconds = {"1m": 60, "5m": 300, "15m": 900}
        self._temps: dict[str, Path] = {}
        self._writers: dict[str, ZstdJsonlWriter] = {}
        self._stats: dict[str, dict[str, Any]] = {}
        self._finished = False

    def start(self) -> None:
        hour = hour_label_for_start(self.hour_start)
        try:
            for interval in self._intervals:
                path = _candle_path(self.root, hour, interval)
                path.parent.mkdir(parents=True, exist_ok=True)
                temp = path.with_name(f".{path.name}.tmp")
                writer = ZstdJsonlWriter(temp)
                writer.__enter__()
                self._temps[interval] = temp
                self._writers[interval] = writer
                self._stats[interval] = {
                    "rows": 0,
                    "pools": 0,
                    "by_status": Counter(),
                    "missing_row_count": 0,
                    "no_trade_row_count": 0,
                    "missing_reason_counts": Counter(),
                    "missing_buckets": set(),
                    "flags": {key: True for key in _VALIDATION_BOOLEAN_KEYS},
                }
        except Exception:
            self.abort()
            raise

    def add_chunk(self, candles_1m: list[dict[str, Any]]) -> None:
        if self._finished:
            raise RuntimeError("cannot add chunks after hour finalization")
        rows_by_interval = {
            "1m": candles_1m,
            "5m": derive_candles(candles_1m, factor=5),
            "15m": derive_candles(candles_1m, factor=15),
        }
        for interval in self._intervals:
            rows = rows_by_interval[interval]
            validation = _validate_candles(
                rows,
                interval=interval,
                interval_seconds=self._seconds[interval],
            )
            stats = self._stats[interval]
            stats["rows"] += len(rows)
            stats["pools"] += len({str(candle.get("pool")) for candle in rows})
            stats["by_status"].update(str(candle.get("status")) for candle in rows)
            stats["missing_row_count"] += int(
                validation["missing_row_count"]
            )
            stats["no_trade_row_count"] += int(
                validation["no_trade_row_count"]
            )
            stats["missing_reason_counts"].update(
                validation["missing_reason_counts"]
            )
            stats["missing_buckets"].update(
                validation["missing_bucket_start_epochs"]
            )
            for key in _VALIDATION_BOOLEAN_KEYS:
                stats["flags"][key] = stats["flags"][key] and bool(
                    validation.get(key, False)
                )
            writer = self._writers[interval]
            for candle in rows:
                writer.write(candle)

    def finish(self) -> dict[str, Any]:
        if self._finished:
            raise RuntimeError("hour already finalized")
        hour = hour_label_for_start(self.hour_start)
        writers = self._writers
        self._writers = {}
        try:
            for interval in self._intervals:
                writers[interval].__exit__(None, None, None)
        except Exception:
            self.abort()
            raise
        intervals_report: dict[str, Any] = {}
        try:
            for interval in self._intervals:
                path = _candle_path(self.root, hour, interval)
                temp = self._temps.pop(interval)
                temp.replace(path)
                digest = digest_archive(path)
                stats = self._stats[interval]
                by_status = dict(sorted(stats["by_status"].items()))
                validation = _validation_payload(
                    missing_rows=stats["missing_row_count"],
                    no_trade_rows=stats["no_trade_row_count"],
                    missing_reason_counts=stats["missing_reason_counts"],
                    missing_buckets=stats["missing_buckets"],
                )
                for key in _VALIDATION_BOOLEAN_KEYS:
                    validation[key] = stats["flags"][key]
                summary = {
                    "rows": stats["rows"],
                    "pools": stats["pools"],
                    "by_status": by_status,
                    "by_interval_status": (
                        {interval: dict(by_status)} if stats["rows"] else {}
                    ),
                }
                intervals_report[interval] = {
                    "path": str(path),
                    "size_bytes": digest.size_bytes,
                    "sha256": digest.sha256,
                    "summary": summary,
                    "validation": validation,
                    "derived_from": "1m" if interval != "1m" else None,
                }
        except Exception:
            self.abort()
            raise
        report = _candle_hour_report_payload(
            self.root,
            self.hour_start,
            self.data_quality,
            intervals_report,
            covered_hour_starts=self.covered_hour_starts,
            phase_start=self.phase_start,
            phase_end=self.phase_end,
            normalized_path=self.normalized_path,
        )
        _save_candle_hour_report(self.root, report)
        self._finished = True
        return report

    def abort(self) -> None:
        writers = self._writers
        self._writers = {}
        for writer in writers.values():
            try:
                writer.__exit__(None, None, None)
            except Exception:
                pass
        for temp in list(self._temps.values()):
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
        self._temps = {}


def _contiguous_hour_groups(hours: list[str]) -> list[list[str]]:
    ordered = sorted(
        {parse_hour_label(hour).label for hour in hours},
        key=lambda item: parse_hour_label(item).start_epoch,
    )
    groups: list[list[str]] = []
    current: list[str] = []
    previous_start: int | None = None
    for hour in ordered:
        start = parse_hour_label(hour).start_epoch
        if previous_start is not None and start != previous_start + 3600:
            groups.append(current)
            current = []
        current.append(hour)
        previous_start = start
    if current:
        groups.append(current)
    return groups


def _default_candle_jobs() -> int:
    configured = os.environ.get("STAGE1_CANDLE_JOBS")
    if configured:
        try:
            return max(1, int(configured))
        except ValueError:
            pass
    return max(1, min(4, os.cpu_count() or 1))


def _phase_candle_report_path(
    root: Path, specs: list[Any]
) -> Path:
    start = specs[0].label
    end = specs[-1].label
    count = len(specs)
    return (
        root
        / REVISED_REPORTS_REL
        / f"phase_candles_{start}_{end}_{count}h.json"
    )


def _write_phase_candle_report(
    root: Path,
    specs: list[Any],
    *,
    phase: dict[str, Any],
    diagnostics: dict[str, Any],
    hour_reports: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Persist a deterministic phase-level manifest for continuous candles."""
    interval_totals: dict[str, Any] = {}
    hours: dict[str, Any] = {}
    intervals = ("1m", "5m", "15m")
    for spec in specs:
        report = hour_reports.get(spec.label)
        if report is None:
            raise RuntimeError(
                f"missing phase hour candle report for {spec.label}"
            )
        report_path = _report_path(root, spec.label, "candles")
        report_digest = digest_archive(report_path)
        hour_intervals: dict[str, Any] = {}
        for interval in intervals:
            data = report["intervals"][interval]
            path = Path(data["path"])
            hour_intervals[interval] = {
                "path": _relative(root, path),
                "size_bytes": data["size_bytes"],
                "sha256": data["sha256"],
                "summary": data["summary"],
                "validation": data["validation"],
            }
            totals = interval_totals.setdefault(
                interval,
                {
                    "rows": 0,
                    "by_status": Counter(),
                    "missing_row_count": 0,
                    "missing_reason_counts": Counter(),
                    "all_validations_passed": True,
                },
            )
            summary = data["summary"]
            totals["rows"] += int(summary.get("rows", 0))
            totals["by_status"].update(summary.get("by_status", {}))
            validation = data["validation"]
            totals["missing_row_count"] += int(
                validation.get("missing_row_count", 0)
            )
            totals["missing_reason_counts"].update(
                validation.get("missing_reason_counts", {})
            )
            for value in validation.values():
                if isinstance(value, bool) and not value:
                    totals["all_validations_passed"] = False
        hours[spec.label] = {
            "hour_start_epoch": spec.start_epoch,
            "hour_end_epoch": spec.start_epoch + 3600,
            "report_path": _relative(root, report_path),
            "report_size_bytes": report_digest.size_bytes,
            "report_sha256": report_digest.sha256,
            "intervals": hour_intervals,
        }
    aggregate = {
        interval: {
            "rows": data["rows"],
            "by_status": dict(sorted(data["by_status"].items())),
            "missing_row_count": data["missing_row_count"],
            "missing_reason_counts": dict(
                sorted(data["missing_reason_counts"].items())
            ),
            "all_validations_passed": data["all_validations_passed"],
        }
        for interval, data in interval_totals.items()
    }
    report = {
        "schema_version": f"stage1_candles_phase_{VERSION_SUFFIX}",
        "pipeline": PIPELINE,
        "phase": phase,
        "policy": {
            "market_event_clock": "chain_timestamp",
            "base_interval": "1m",
            "derived_intervals": ["5m", "15m"],
            "phase_continuous_carry": True,
            "phase_pool_universe": (
                "valid migration/createPool records plus observed PumpSwap pools"
            ),
            "first_observed_policy": (
                "first_observed_hour through phase end for observed pools"
            ),
            "unlocalized_quarantine_policy": (
                "explicit unlocalized_quarantine_event coverage; never localTimestamp"
            ),
            "cross_hour_canonical_dedup": True,
            "duplicate_swap_identity_fails_closed": True,
        },
        "validation": {
            "hour_count": len(specs),
            "all_hour_reports_present": all(
                spec.label in hour_reports for spec in specs
            ),
            "all_interval_validations_passed": all(
                data["all_validations_passed"]
                for data in aggregate.values()
            ),
            "continuous_carry_across_hours": True,
            "hour_partitioned_output": True,
        },
        "diagnostics": diagnostics,
        "aggregate": aggregate,
        "hours": hours,
    }
    path = _phase_candle_report_path(root, specs)
    save_json_atomic(path, report)
    return report


def run_candles_phase(
    root: Path,
    hours: list[str],
    *,
    max_workers: int | None = None,
    staging_dir: Path | None = None,
    stream_candles: bool = True,
    pool_chunk_size: int | None = None,
) -> dict[str, Any]:
    specs = sorted(
        {parse_hour_label(hour).label: parse_hour_label(hour) for hour in hours}.values(),
        key=lambda spec: spec.start_epoch,
    )
    if not specs:
        raise ValueError("at least one normalized hour is required for candle generation")
    normalized_paths: list[Path] = []
    path_by_hour: dict[int, Path] = {}
    for spec in specs:
        normalized_path = _normalized_path(root, spec.label)
        if not normalized_path.exists():
            raise FileNotFoundError(
                f"missing normalized Shrine artifact: {normalized_path}"
            )
        normalized_paths.append(normalized_path)
        path_by_hour[spec.start_epoch] = normalized_path
    covered_hour_starts = [spec.start_epoch for spec in specs]
    phase_start = specs[0].start_epoch
    phase_end = specs[-1].start_epoch + 3600
    workers = _default_candle_jobs() if max_workers is None else max(1, max_workers)

    owns_staging_dir = staging_dir is None
    staging_path: Path
    if owns_staging_dir:
        staging_root = root / ".stage1_tmp"
        staging_root.mkdir(parents=True, exist_ok=True)
        staging_path = Path(tempfile.mkdtemp(prefix="candles-", dir=staging_root))
    else:
        staging_path = Path(staging_dir)
        staging_path.mkdir(parents=True, exist_ok=True)

    hour_reports: dict[str, dict[str, Any]] = {}

    def on_hour(
        hour_start: int,
        hour_candles: list[dict[str, Any]],
        hour_data_quality: dict[str, Any],
    ) -> None:
        report = _write_candle_hour_report(
            root,
            hour_start,
            hour_candles,
            hour_data_quality,
            covered_hour_starts=covered_hour_starts,
            phase_start=phase_start,
            phase_end=phase_end,
            normalized_path=path_by_hour.get(hour_start),
        )
        hour_reports[report["hour"]] = report

    active_writers: dict[int, _CandleHourStreamWriter] = {}

    def on_hour_start(
        hour_start: int, hour_data_quality: dict[str, Any]
    ) -> None:
        writer = _CandleHourStreamWriter(
            root,
            hour_start,
            hour_data_quality,
            covered_hour_starts=covered_hour_starts,
            phase_start=phase_start,
            phase_end=phase_end,
            normalized_path=path_by_hour.get(hour_start),
        )
        writer.start()
        active_writers[hour_start] = writer

    def on_hour_chunk(
        hour_start: int, hour_candles: list[dict[str, Any]]
    ) -> None:
        active_writers[hour_start].add_chunk(hour_candles)

    def on_hour_end(hour_start: int) -> None:
        writer = active_writers.pop(hour_start)
        report = writer.finish()
        hour_reports[report["hour"]] = report

    try:
        if stream_candles:
            if pool_chunk_size is None:
                configured_chunk = os.environ.get("STAGE1_CANDLE_POOL_CHUNK")
                try:
                    chunk_size = (
                        int(configured_chunk) if configured_chunk else 2048
                    )
                except ValueError:
                    chunk_size = 2048
            else:
                chunk_size = pool_chunk_size
            if chunk_size <= 0:
                raise ValueError("pool_chunk_size must be positive")
            try:
                diagnostics = generate_phase_candles(
                    normalized_paths,
                    window_start_epoch=phase_start,
                    window_end_epoch=phase_end,
                    covered_hour_starts=covered_hour_starts,
                    staging_dir=staging_path,
                    max_workers=workers,
                    on_hour_start=on_hour_start,
                    on_hour_chunk=on_hour_chunk,
                    on_hour_end=on_hour_end,
                    pool_chunk_size=chunk_size,
                )
            except Exception:
                for writer in list(active_writers.values()):
                    writer.abort()
                active_writers.clear()
                raise
        else:
            diagnostics = generate_phase_candles(
                normalized_paths,
                window_start_epoch=phase_start,
                window_end_epoch=phase_end,
                covered_hour_starts=covered_hour_starts,
                staging_dir=staging_path,
                max_workers=workers,
                on_hour=on_hour,
            )
    finally:
        if owns_staging_dir:
            shutil.rmtree(staging_path, ignore_errors=True)
            try:
                (root / ".stage1_tmp").rmdir()
            except OSError:
                pass
    phase = {
        "window_start_epoch": phase_start,
        "window_end_epoch": phase_end,
        "hour_start": specs[0].label,
        "hour_end": specs[-1].label,
        "hour_count": len(specs),
        "covered_hour_starts": covered_hour_starts,
        "continuous_carry_across_hours": True,
        "max_workers": workers,
    }
    phase_report = _write_phase_candle_report(
        root,
        specs,
        phase=phase,
        diagnostics=diagnostics,
        hour_reports=hour_reports,
    )
    phase_report_path = _phase_candle_report_path(root, specs)
    return {
        "pipeline": PIPELINE,
        "phase": phase,
        "phase_report_path": str(phase_report_path),
        "phase_report": phase_report,
        "reports": hour_reports,
        "diagnostics": diagnostics,
    }


def run_candles_hour(root: Path, hour: str) -> dict[str, Any]:
    label = parse_hour_label(hour).label
    result = run_candles_phase(root, [label], max_workers=1)
    return result["reports"][label]


def cmd_candles(
    root: Path,
    hours: list[str],
    *,
    max_workers: int | None = None,
) -> int:
    ordered = sorted(
        {parse_hour_label(hour).label for hour in hours},
        key=lambda item: parse_hour_label(item).start_epoch,
    )
    if not ordered:
        return 0
    for group in _contiguous_hour_groups(ordered):
        run_candles_phase(root, group, max_workers=max_workers)
    return 0


def _scan_quarantine_examples(
    normalized_path: Path, *, max_examples_per_reason: int = 2
) -> dict[str, list[dict[str, Any]]]:
    examples: dict[str, list[dict[str, Any]]] = {}
    for _, row in iter_zstd_json(normalized_path):
        reasons = row.get("quarantine_reasons") or []
        if not reasons:
            continue
        for reason in reasons:
            bucket = examples.setdefault(str(reason), [])
            if len(bucket) >= max_examples_per_reason:
                continue
            bucket.append(
                {
                    "source_line": row.get("source_line"),
                    "disposition": row.get("disposition"),
                    "protocol": row.get("protocol"),
                    "action": row.get("action"),
                    "signature": row.get("signature"),
                    "canonical_id": row.get("canonical_id"),
                    "quarantine_reasons": reasons,
                }
            )
    return dict(sorted(examples.items()))


def build_quarantine_report(root: Path, hours: list[str]) -> dict[str, Any]:
    hour_reports: dict[str, Any] = {}
    dispositions: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    warnings: Counter[str] = Counter()
    for hour in hours:
        normalize_report = _load_json(_report_path(root, hour, "normalize"))
        normalized_path = _normalized_path(root, hour)
        identity = _file_identity(root, normalized_path)
        hour_dispositions = normalize_report["counts"]["by_disposition"]
        hour_reasons = normalize_report["counts"]["by_quarantine_reason"]
        hour_warnings = normalize_report["counts"]["by_warning"]
        dispositions.update(hour_dispositions)
        reasons.update(hour_reasons)
        warnings.update(hour_warnings)
        hour_reports[hour] = {
            "provider": "shrine",
            "normalized_path": str(normalized_path),
            "normalized_sha256": identity["sha256"],
            "source_archive_sha256": normalize_report["raw_archive"]["sha256"],
            "dispositions": hour_dispositions,
            "by_quarantine_reason": hour_reasons,
            "by_warning": hour_warnings,
            "examples_by_reason": _scan_quarantine_examples(normalized_path),
        }
    report = {
        "schema_version": "stage1_quarantine_report_v1_1",
        "pipeline": NORMALIZATION_PIPELINE,
        "policy": {
            "preserve_quarantined_rows": True,
            "row_level_audit_location": (
                "normalized JSONL.zst files retain disposition and "
                "quarantine_reasons per row"
            ),
            "suspicious_rows_excluded_from_candles": True,
        },
        "hours": hour_reports,
        "aggregate": {
            "dispositions": dict(sorted(dispositions.items())),
            "by_quarantine_reason": dict(sorted(reasons.items())),
            "by_warning": dict(sorted(warnings.items())),
        },
    }
    save_json_atomic(_aggregate_report_path(root, "quarantine.json"), report)
    print(f"quarantine {len(hours)} hours reasons={len(reasons)}")
    return report


def build_duplicates_reorg_report(root: Path, hours: list[str]) -> dict[str, Any]:
    hour_reports: dict[str, Any] = {}
    totals: Counter[str] = Counter()
    identity_keys = (
        "canonical_duplicate_groups",
        "canonical_duplicate_extra_rows",
        "canonical_duplicate_group_size_histogram",
        "near_duplicate_groups_span_under_100",
        "far_duplicate_groups_span_at_least_100",
        "far_duplicate_group_line_span",
        "canonical_duplicate_extra_by_protocol_action",
        "raw_exact_duplicate_rows",
        "raw_exact_duplicate_by_protocol_action",
        "same_identity_different_payload_rows",
        "same_identity_different_payload_conflict_groups",
        "same_identity_different_payload_by_protocol_action",
        "same_identity_examples",
        "same_identity_conflict_quarantined_rows",
        "same_signature_multiple_block_tx_signatures",
        "same_signature_multiple_tx_position_signatures",
        "same_signature_multiple_block_tx_details",
        "reorg_candidate_rows",
        "reorg_related_rows",
        "reorg_quarantined_rows",
        "reorg_retained_rows",
        "conflict_quarantined_rows",
    )
    numeric_keys = (
        "canonical_duplicate_groups",
        "canonical_duplicate_extra_rows",
        "raw_exact_duplicate_rows",
        "same_identity_different_payload_rows",
        "same_identity_different_payload_conflict_groups",
        "same_identity_conflict_quarantined_rows",
        "same_signature_multiple_block_tx_signatures",
        "same_signature_multiple_tx_position_signatures",
        "reorg_candidate_rows",
        "reorg_related_rows",
        "reorg_quarantined_rows",
        "reorg_retained_rows",
        "conflict_quarantined_rows",
    )
    for hour in hours:
        normalize_report = _load_json(_report_path(root, hour, "normalize"))
        identity = normalize_report["identity"]
        normalized_path = _normalized_path(root, hour)
        hour_data: dict[str, Any] = {
            "source_archive_sha256": normalize_report["raw_archive"]["sha256"],
            "normalized_sha256": _file_identity(root, normalized_path)["sha256"],
            **{key: identity.get(key) for key in identity_keys},
        }
        for key in numeric_keys:
            if isinstance(hour_data.get(key), int):
                totals[key] += hour_data[key]
        migration_path = _report_path(root, hour, "migrations")
        if migration_path.exists():
            migration_report = _load_json(migration_path)
            candidate_counts = migration_report.get("candidate_counts", {})
            hour_data["candidate_exclusions"] = {
                "canonical_duplicate_migrations_excluded": candidate_counts.get(
                    "canonical_duplicate_migrations_excluded", 0
                ),
                "canonical_duplicate_createPools_excluded": candidate_counts.get(
                    "canonical_duplicate_createPools_excluded", 0
                ),
                "canonical_duplicate_top_level_pumpswap_buys_excluded": (
                    candidate_counts.get(
                        "canonical_duplicate_top_level_pumpswap_buys_excluded", 0
                    )
                ),
                "quarantined_migrations_excluded": candidate_counts.get(
                    "quarantined_migrations_excluded", 0
                ),
                "invalid_migrations_excluded": candidate_counts.get(
                    "invalid_migrations_excluded", 0
                ),
                "quarantined_createPools_excluded": candidate_counts.get(
                    "quarantined_createPools_excluded", 0
                ),
                "invalid_createPools_excluded": candidate_counts.get(
                    "invalid_createPools_excluded", 0
                ),
                "quarantined_or_invalid_buys_excluded": candidate_counts.get(
                    "quarantined_or_invalid_buys_excluded", 0
                ),
            }
        hour_reports[hour] = hour_data
    report = {
        "schema_version": "stage1_duplicates_reorg_report_v1_1",
        "pipeline": NORMALIZATION_PIPELINE,
        "policy": {
            "canonical_identity": (
                "blake2b-128 digest of sorted event payload excluding only "
                "localTimestamp, pub, recv, pubUs, recvUs"
            ),
            "signature_alone_is_not_identity": True,
            "canonical_dedup_before_candidates": True,
            "conflict_policy": (
                "same signature at a later block retains the later block and "
                "quarantines superseded earlier-block rows as reorg-related; "
                "same signature/same pool/same block conflicting content and "
                "same instruction identity with different payload quarantine "
                "all conflicting rows; distinct valid instruction identities "
                "remain independent swaps"
            ),
        },
        "hours": hour_reports,
        "aggregate": dict(sorted(totals.items())),
    }
    save_json_atomic(_aggregate_report_path(root, "duplicates_reorg.json"), report)
    print(f"duplicates_reorg {len(hours)} hours groups={totals['canonical_duplicate_groups']}")
    return report


def cmd_audit(root: Path, hours: list[str]) -> int:
    build_quarantine_report(root, hours)
    build_duplicates_reorg_report(root, hours)
    return 0


def build_coverage_report(
    root: Path, candle_hours: list[str] | None = None
) -> dict[str, Any]:
    index_path = root / "data/metadata/coverage/index.json"
    availability_path = root / "data/metadata/coverage/availability.json"
    index = _load_json(index_path)
    availability = _load_json(availability_path)
    materialized_hours = discover_normalized_hours(root)
    materialization = summarize_materialization(
        index, availability, materialized_hours
    )
    missing = build_missing_data_report(index, availability)
    selected_hours = sorted(
        set(candle_hours if candle_hours is not None else materialized_hours)
    )
    candle_missing_intervals: dict[str, Any] = {}
    for hour in selected_hours:
        candle_report_path = _report_path(root, hour, "candles")
        if not candle_report_path.exists():
            continue
        candle_report = _load_json(candle_report_path)
        candle_missing_intervals[hour] = {
            interval: {
                "missing_row_count": data["validation"]["missing_row_count"],
                "missing_reason_counts": data["validation"].get(
                    "missing_reason_counts", {}
                ),
                "missing_bucket_start_utc": data["validation"][
                    "missing_bucket_start_utc"
                ],
            }
            for interval, data in candle_report["intervals"].items()
        }
        candle_missing_intervals[hour]["unlocalized_quarantine_event_count"] = (
            candle_report.get("data_quality", {}).get(
                "unlocalized_quarantine_event_count", 0
            )
        )
    report = {
        "schema_version": f"stage1_coverage_report_{VERSION_SUFFIX}",
        "pipeline": PIPELINE,
        "evidence": {
            "index": _file_identity(root, index_path),
            "availability": _file_identity(root, availability_path),
        },
        "index": summarize_index(index),
        "availability": summarize_availability(index, availability),
        "missing_data": missing,
        "materialization": materialization,
        "candle_missing_intervals": candle_missing_intervals,
        "limitations": [
            (
                "Direct-HEAD status 200 defines archive reachability for the "
                "saved coverage snapshot; indexed hours returning non-200 are "
                "classed as missing."
            ),
            (
                "Only verified materialized sample hours are locally "
                "available. Reachable but unmaterialized hours are reported "
                "as missing for full-history runs and are never fabricated."
            ),
            (
                "Coverage and missing-interval evidence cannot be generalized "
                "beyond the saved snapshot and materialized hours."
            ),
        ],
    }
    save_json_atomic(_aggregate_report_path(root, "coverage.json"), report)
    print(
        f"coverage indexed={materialization['index_count']} "
        f"reachable={materialization['reachable_hours_count']} "
        f"materialized={materialization['materialized_hours_count']} "
        f"not_materialized={materialization['reachable_hours_not_materialized_count']}"
    )
    return report


def cmd_coverage(root: Path, hours: list[str] | None = None) -> int:
    build_coverage_report(root, hours)
    return 0


def _candle_artifact_summary(
    root: Path, hour: str
) -> dict[str, Any] | None:
    report_path = _report_path(root, hour, "candles")
    if not report_path.exists():
        return None
    report = _load_json(report_path)
    intervals: dict[str, Any] = {}
    for interval, data in report["intervals"].items():
        path = Path(data["path"])
        intervals[interval] = {
            "path": data["path"],
            "size_bytes": _file_identity(root, path)["size_bytes"],
            "sha256": _file_identity(root, path)["sha256"],
            "summary": data["summary"],
            "missing_row_count": data["validation"]["missing_row_count"],
        }
    return {
        "report_path": str(report_path),
        "intervals": intervals,
    }


def _reconciliation_summary(root: Path, hour: str) -> dict[str, Any] | None:
    report_path = _report_path(root, hour, "reconciliation")
    if not report_path.exists():
        return None
    report = _load_json(report_path)
    trade_counts = report["pumpswap_trade_parity"]["counts"]
    migration_counts = report["migration_decision_parity"]["counts"]
    return {
        "report_path": str(report_path),
        "decision_mismatches": report["migration_decision_parity"][
            "decision_mismatches"
        ],
        "trade_counts": {
            "matched_rows": trade_counts.get("matched_rows", 0),
            "matched_rows_pa_non_wsol_excluded": trade_counts.get(
                "matched_rows_pa_non_wsol_excluded", 0
            ),
            "normalized_wsol_events_compared": trade_counts.get(
                "normalized_wsol_events_compared", 0
            ),
            "normalized_wsol_near": trade_counts.get("normalized_wsol_near", 0),
            "normalized_wsol_mismatch": trade_counts.get(
                "normalized_wsol_mismatch", 0
            ),
            "top_level_wsol_events_compared": trade_counts.get(
                "top_level_wsol_events_compared", 0
            ),
            "top_level_wsol_mismatch": trade_counts.get(
                "top_level_wsol_mismatch", 0
            ),
        },
        "migration_counts": {
            "matched_migrations": migration_counts.get("matched_migrations", 0),
            "decision_both_accept": migration_counts.get("decision_both_accept", 0),
            "decision_both_reject": migration_counts.get("decision_both_reject", 0),
            "decision_mismatches": report["migration_decision_parity"][
                "decision_mismatches"
            ],
        },
    }


def cmd_summary(root: Path, hours: list[str]) -> int:
    manifest_report, all_verified = _write_manifest_verification(root)
    if not all_verified:
        raise ArchiveIntegrityError("manifest verification failed; refusing summary")
    hour_summaries: dict[str, Any] = {}
    required_artifacts: list[Path] = []
    for hour in hours:
        normalize_report = _load_json(_report_path(root, hour, "normalize"))
        migration_report = _load_json(_report_path(root, hour, "migrations"))
        normalized_path = _normalized_path(root, hour)
        normalized_identity = _file_identity(root, normalized_path)
        expected_normalized = normalize_report["normalized_file"]
        if (
            normalized_identity["sha256"] != expected_normalized["sha256"]
            or normalized_identity["size_bytes"] != expected_normalized["size_bytes"]
        ):
            raise ArchiveIntegrityError(
                f"normalized artifact hash/size mismatch for {hour}"
            )
        required_artifacts.extend(
            [
                normalized_path,
                _report_path(root, hour, "normalize"),
                _report_path(root, hour, "migrations"),
            ]
        )
        candles_summary = _candle_artifact_summary(root, hour)
        if candles_summary is not None:
            candle_report_path = _report_path(root, hour, "candles")
            required_artifacts.append(candle_report_path)
            for interval in ("1m", "5m", "15m"):
                required_artifacts.append(_candle_path(root, hour, interval))
        reconciliation_summary = _reconciliation_summary(root, hour)
        reconciliation_path = _report_path(root, hour, "reconciliation")
        if reconciliation_summary is not None:
            required_artifacts.append(reconciliation_path)
        hour_summaries[hour] = {
            "raw_shrine_archive": {
                "path": str(_raw_shrine(root, hour)),
                "size_bytes": normalize_report["raw_archive"]["size_bytes"],
                "sha256": normalize_report["raw_archive"]["sha256"],
                "lines": normalize_report["raw_archive"]["lines"],
            },
            "normalized": {
                "path": normalized_identity["path"],
                "size_bytes": normalized_identity["size_bytes"],
                "sha256": normalized_identity["sha256"],
                "dispositions": normalize_report["counts"]["by_disposition"],
                "canonical_duplicate_groups": normalize_report["identity"][
                    "canonical_duplicate_groups"
                ],
                "canonical_duplicate_extra_rows": normalize_report["identity"][
                    "canonical_duplicate_extra_rows"
                ],
                "reorg_candidate_rows": normalize_report["identity"][
                    "reorg_candidate_rows"
                ],
                "reorg_related_rows": normalize_report["identity"].get(
                    "reorg_related_rows", 0
                ),
                "reorg_retained_rows": normalize_report["identity"].get(
                    "reorg_retained_rows", 0
                ),
                "reorg_quarantined_rows": normalize_report["identity"].get(
                    "reorg_quarantined_rows", 0
                ),
                "same_identity_different_payload_rows": normalize_report[
                    "identity"
                ].get("same_identity_different_payload_rows", 0),
                "pumpswap": {
                    "canonical_trade_rows": normalize_report["pumpswap"][
                        "canonical_trade_rows"
                    ],
                    "wsol_quote_rows": normalize_report["pumpswap"][
                        "wsol_quote_rows"
                    ],
                    "normalization_status": normalize_report["pumpswap"][
                        "normalization_status"
                    ],
                    "valid_breakdown_swaps": normalize_report["pumpswap"].get(
                        "valid_breakdown_swaps", 0
                    ),
                    "rows_with_multiple_swaps": normalize_report["pumpswap"].get(
                        "rows_with_multiple_swaps", 0
                    ),
                },
            },
            "migrations": {
                "candidate_counts": migration_report["candidate_counts"],
                "summary": migration_report["summary"],
                "rejection_reason_counts": migration_report[
                    "rejection_reason_counts"
                ],
            },
            "reconciliation": reconciliation_summary,
            "candles": candles_summary,
        }
    coverage_path = _aggregate_report_path(root, "coverage.json")
    quarantine_path = _aggregate_report_path(root, "quarantine.json")
    duplicates_path = _aggregate_report_path(root, "duplicates_reorg.json")
    manifest_path = _aggregate_report_path(root, "manifest_verification.json")
    for path in (coverage_path, quarantine_path, duplicates_path, manifest_path):
        if not path.exists():
            raise FileNotFoundError(f"required Stage 1 report missing: {path}")
        required_artifacts.append(path)
    revised_reports_dir = root / REVISED_REPORTS_REL
    phase_candle_reports = (
        sorted(revised_reports_dir.glob("phase_candles_*.json"))
        if revised_reports_dir.exists()
        else []
    )
    required_artifacts.extend(phase_candle_reports)
    coverage_report = _load_json(coverage_path)
    materialization = coverage_report["materialization"]
    reconciliation_hours = [
        hour
        for hour, data in hour_summaries.items()
        if data["reconciliation"] is not None
    ]
    reconciliation_mismatches = [
        data["reconciliation"]["decision_mismatches"]
        for data in hour_summaries.values()
        if data["reconciliation"] is not None
    ]
    artifact_paths = sorted(
        {path.resolve() for path in required_artifacts},
        key=lambda path: _relative(root, path),
    )
    artifacts = {
        _relative(root, path): {
            "size_bytes": _file_identity(root, path)["size_bytes"],
            "sha256": _file_identity(root, path)["sha256"],
        }
        for path in artifact_paths
    }
    full_history_materialized = (
        materialization["reachable_hours_not_materialized_count"] == 0
    )
    report = {
        "schema_version": f"stage1_summary_{VERSION_SUFFIX}",
        "pipeline": PIPELINE,
        "stage": "stage1_data_foundation",
        "status": (
            "max_10day_window_materialized"
            if full_history_materialized
            else "stage1_1_sample_verified_progressive_10day_validation_pending"
        ),
        "providers": {
            "primary": "shrine_replay",
            "comparison": "pumpapi_reconciliation_only",
            "merged": False,
        },
        "manifest_verification": {
            "report": str(manifest_path),
            "manifest_sha256": manifest_report["manifest"]["sha256"],
            "all_verified": manifest_report["all_verified"],
            "archives": manifest_report["archives"],
        },
        "hours": hour_summaries,
        "coverage": {
            "index_count": materialization["index_count"],
            "reachable_hours_count": materialization["reachable_hours_count"],
            "indexed_unreachable_hours_count": materialization[
                "indexed_unreachable_hours_count"
            ],
            "materialized_hours_count": materialization[
                "materialized_hours_count"
            ],
            "reachable_hours_materialized_count": materialization[
                "reachable_hours_materialized_count"
            ],
            "reachable_hours_not_materialized_count": materialization[
                "reachable_hours_not_materialized_count"
            ],
            "reachable_hours_not_materialized_ranges": materialization[
                "reachable_hours_not_materialized_ranges"
            ],
            "full_reachable_history_materialized": full_history_materialized,
            "report": str(coverage_path),
        },
        "stage1_checks": {
            "raw_archives_hash_and_size_verified": manifest_report[
                "all_verified"
            ],
            "normalized_artifacts_verified_against_reports": True,
            "candle_artifacts_present_and_hashed": all(
                data["candles"] is not None for data in hour_summaries.values()
            ),
            "duplicates_reorg_report_present": duplicates_path.exists(),
            "quarantine_report_present": quarantine_path.exists(),
            "coverage_missing_hours_report_present": coverage_path.exists(),
            "reconciliation_present_for_selected_hours": bool(
                reconciliation_hours
            ),
            "reconciliation_decision_mismatches_zero": all(
                count == 0 for count in reconciliation_mismatches
            ),
            "full_reachable_history_materialized": full_history_materialized,
            "corrected_contract_v1_1": True,
            "revised_phase_candles_v1_2": True,
            "baseline_v1_preserved_separately": True,
            "initial_history_cap_consecutive_hours": 240,
        },
        "limitations": [
            (
                "Pipeline acceptance evidence covers the verified materialized "
                "sample hours only."
            ),
            (
                "The saved Shrine coverage snapshot reports 558 directly "
                "reachable contiguous hours; active historical scope is capped "
                "at 10 consecutive days (240 hours, ~75 GB estimated). All 556 "
                "remaining reachable hours are not downloaded."
            ),
            (
                "Reachable hours outside the progressive 24/48/72-hour and "
                "daily expansion window remain explicit missing data and are "
                "never filled or synthesized."
            ),
            (
                "A maximum 10-day dataset has an approximately two-day final "
                "Test period; passing acceptance criteria does not establish "
                "long-term profitability across all market regimes."
            ),
            (
                "Actual and virtual reserve snapshots are preserved "
                "independently; virtual reserves are never substituted for "
                "actual execution reserves."
            ),
            (
                "Reserve comparisons preserve source snapshot conventions "
                "instead of forcing exact equality."
            ),
        ],
        "phase_candle_reports": [
            _relative(root, path) for path in phase_candle_reports
        ],
        "artifacts": artifacts,
    }
    save_json_atomic(_aggregate_report_path(root, "stage1_summary.json"), report)
    print(
        f"summary status={report['status']} hours={len(hours)} "
        f"artifacts={len(artifacts)}"
    )
    return 0


def cmd_all(
    root: Path, hours: list[str], *, candle_jobs: int | None = None
) -> int:
    manifest_report, all_verified = _write_manifest_verification(root)
    if not all_verified:
        failed = [
            item for item in manifest_report["archives"] if item["status"] != "verified"
        ]
        print(f"manifest verification failed: {failed}", file=sys.stderr)
        return 1
    cmd_normalize(root, hours)
    cmd_migrations(root, hours)
    cmd_reconcile(root, hours)
    cmd_candles(root, hours, max_workers=candle_jobs)
    cmd_audit(root, hours)
    cmd_coverage(root, hours)
    return cmd_summary(root, hours)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    verify_parser = subparsers.add_parser(
        "verify", help="Verify raw manifest archives and summary artifacts"
    )
    verify_parser.add_argument(
        "--root", default=str(ROOT), help=argparse.SUPPRESS
    )

    for name, help_text in (
        ("normalize", "Normalize Shrine raw archives for selected hours"),
        ("migrations", "Build migration/createPool/BUY candidate reports"),
        ("reconcile", "Reconcile Shrine with PumpAPI for selected hours"),
        ("candles", "Generate validated 1m and derived 5m/15m candles"),
        ("audit", "Build quarantine and duplicate/reorg reports"),
        ("coverage", "Build coverage and missing-data report"),
        ("summary", "Build deterministic Stage 1 summary"),
        ("all", "Run the complete Stage 1 pipeline"),
    ):
        subparser = subparsers.add_parser(name, help=help_text)
        subparser.add_argument(
            "--hours",
            nargs="+",
            metavar="HOUR",
            help="UTC archive hour label(s), e.g. 2026-12-05_12",
        )
        subparser.add_argument("--root", default=str(ROOT), help=argparse.SUPPRESS)
        if name in ("candles", "all"):
            subparser.add_argument(
                "--candle-jobs",
                type=int,
                default=None,
                help="bounded worker count for phase-level candle staging",
            )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = Path(getattr(args, "root", ROOT)).resolve()
    if args.command == "verify":
        return cmd_verify(root)
    if args.command == "all":
        hours = resolve_hours(args.hours, discover_raw_shrine_hours(root))
        if not hours:
            raise SystemExit("no Shrine raw archive hours discovered under data/raw/shrine")
        return cmd_all(root, hours, candle_jobs=args.candle_jobs)
    if args.command == "normalize":
        hours = resolve_hours(args.hours, discover_raw_shrine_hours(root))
        return cmd_normalize(root, hours)
    if args.command == "migrations":
        hours = resolve_hours(args.hours, discover_normalized_hours(root))
        return cmd_migrations(root, hours)
    if args.command == "reconcile":
        hours = resolve_hours(args.hours, discover_normalized_hours(root))
        return cmd_reconcile(root, hours)
    if args.command == "candles":
        hours = resolve_hours(args.hours, discover_normalized_hours(root))
        return cmd_candles(root, hours, max_workers=args.candle_jobs)
    if args.command == "audit":
        hours = resolve_hours(args.hours, discover_normalized_hours(root))
        return cmd_audit(root, hours)
    if args.command == "coverage":
        hours = (
            resolve_hours(args.hours, discover_normalized_hours(root))
            if args.hours
            else None
        )
        return cmd_coverage(root, hours)
    if args.command == "summary":
        hours = resolve_hours(args.hours, discover_normalized_hours(root))
        return cmd_summary(root, hours)
    raise AssertionError(f"unhandled command: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import hashlib
import importlib.util
from datetime import UTC, datetime
from pathlib import Path

import pytest
from helpers import (
    HOUR_LABEL,
    HOUR_START,
    address,
    normalize_events,
    signature,
    trade_event,
    write_raw_rows,
)

from memecoin_research.data.candles import DataStatus, derive_candles, generate_1m_candles

ROOT = Path(__file__).resolve().parents[1]


def _load_pipeline_module():
    path = ROOT / "scripts" / "run_stage1.py"
    spec = importlib.util.spec_from_file_location("run_stage1", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _report_path(root: Path, name: str) -> Path:
    # Revised candle/coverage/summary artifacts are versioned separately from
    # the preserved normalization/migration/quarantine reports.
    if name.endswith(".candles.json") or name == "coverage.json":
        return root / "data/reports/stage1_v1_2" / name
    return root / "data/reports/stage1_v1_1" / name


def _report_hashes(root: Path, names: list[str]) -> dict[str, str]:
    return {
        name: hashlib.sha256(_report_path(root, name).read_bytes()).hexdigest()
        for name in names
    }


def test_candle_validation_accepts_contract_statuses_and_rejects_fabrication(tmp_path):
    pipeline = _load_pipeline_module()
    pool = address("pipeline-candle-pool")
    mint = address("pipeline-candle-mint")
    buy = trade_event(
        sig=signature("pipeline-candle-buy"),
        pool=pool,
        mint=mint,
        timestamp=HOUR_START + 5,
        local_timestamp=(HOUR_START + 5) * 1000,
    )
    _, normalized_path, _ = normalize_events(
        tmp_path, [buy], name="pipeline_candles"
    )
    candles_1m = generate_1m_candles(
        [normalized_path],
        window_start_epoch=HOUR_START,
        window_end_epoch=HOUR_START + 3600,
        covered_hour_starts=[HOUR_START],
    )
    candles_5m = derive_candles(candles_1m, factor=5)

    result_1m = pipeline._validate_candles(
        candles_1m, interval="1m", interval_seconds=60
    )
    assert result_1m["missing_row_count"] == 0
    result_5m = pipeline._validate_candles(
        candles_5m, interval="5m", interval_seconds=300
    )
    assert result_5m["all_buckets_utc_aligned"] is True
    assert result_5m["missing_values_not_fabricated"] is True

    valid_row = next(row for row in candles_1m if row["status"] == DataStatus.VALID.value)
    missing_row = {
        **valid_row,
        "status": DataStatus.MISSING.value,
        "bucket_start_epoch": HOUR_START + 120,
        "bucket_start_utc": datetime.fromtimestamp(
            HOUR_START + 120, tz=UTC
        ).isoformat().replace("+00:00", "Z"),
        "open": None,
        "high": None,
        "low": None,
        "close": None,
        "volume_sol": None,
        "buy_volume_sol": None,
        "sell_volume_sol": None,
        "trade_count": None,
        "source_hours": [],
    }
    missing_result = pipeline._validate_candles(
        [missing_row], interval="1m", interval_seconds=60
    )
    assert missing_result["missing_row_count"] == 1
    assert missing_result["missing_bucket_start_utc"] == [
        datetime.fromtimestamp(HOUR_START + 120, tz=UTC)
        .isoformat()
        .replace("+00:00", "Z")
    ]

    with pytest.raises(ValueError, match="fabricated"):
        pipeline._validate_candles(
            [{**missing_row, "close": 1.0}], interval="1m", interval_seconds=60
        )
    no_trade_row = next(
        row for row in candles_1m if row["status"] == DataStatus.NO_TRADE.value
    )
    # no_trade carries the previous valid close; an inconsistent close is rejected.
    with pytest.raises(ValueError, match="no_trade candle must use previous valid close"):
        pipeline._validate_candles(
            [{**no_trade_row, "close": 1.0}], interval="1m", interval_seconds=60
        )
    with pytest.raises(ValueError, match="unaligned"):
        pipeline._validate_candles(
            [{**valid_row, "bucket_start_epoch": HOUR_START + 1}],
            interval="1m",
            interval_seconds=60,
        )
    with pytest.raises(ValueError, match="side-volume sum"):
        pipeline._validate_candles(
            [{**valid_row, "volume_sol": float(valid_row["volume_sol"]) + 1.0}],
            interval="1m",
            interval_seconds=60,
        )


def test_stage1_pipeline_artifacts_and_reports_are_deterministic(tmp_path):
    pipeline = _load_pipeline_module()
    hour = HOUR_LABEL
    pool = address("pipeline-pool")
    mint = address("pipeline-mint")
    raw_path = tmp_path / "data/raw/shrine" / f"{hour}.jsonl.zst"
    rows = [
        trade_event(
            sig=signature("pipeline-1"),
            action="buy",
            pool=pool,
            mint=mint,
            timestamp=HOUR_START + 10,
            local_timestamp=(HOUR_START + 10) * 1000,
        ),
        trade_event(
            sig=signature("pipeline-2"),
            action="sell",
            pool=pool,
            mint=mint,
            timestamp=HOUR_START + 70,
            local_timestamp=(HOUR_START + 70) * 1000,
        ),
        trade_event(
            sig=signature("pipeline-orca"),
            protocol="ORCA",
            pool=pool,
            mint=mint,
            timestamp=HOUR_START + 80,
            local_timestamp=(HOUR_START + 80) * 1000,
        ),
    ]
    write_raw_rows(raw_path, rows)

    pipeline.run_normalize_hour(tmp_path, hour)
    pipeline.run_migrations_hour(tmp_path, hour)
    pipeline.run_candles_hour(tmp_path, hour)
    pipeline.build_quarantine_report(tmp_path, [hour])
    pipeline.build_duplicates_reorg_report(tmp_path, [hour])

    coverage_dir = tmp_path / "data/metadata/coverage"
    coverage_dir.mkdir(parents=True, exist_ok=True)
    for name in ("index.json", "availability.json"):
        (coverage_dir / name).write_bytes(
            (ROOT / "data/metadata/coverage" / name).read_bytes()
        )
    pipeline.build_coverage_report(tmp_path, [hour])

    names = [
        f"{hour}.normalize.json",
        f"{hour}.migrations.json",
        f"{hour}.candles.json",
        "quarantine.json",
        "duplicates_reorg.json",
        "coverage.json",
    ]
    first_hashes = _report_hashes(tmp_path, names)
    candles_dir = tmp_path / "data/candles/stage1_v1_2"
    candle_hashes = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(candles_dir.glob("*.zst"))
    }

    pipeline.run_normalize_hour(tmp_path, hour)
    pipeline.run_migrations_hour(tmp_path, hour)
    pipeline.run_candles_hour(tmp_path, hour)
    pipeline.build_quarantine_report(tmp_path, [hour])
    pipeline.build_duplicates_reorg_report(tmp_path, [hour])
    pipeline.build_coverage_report(tmp_path, [hour])

    assert _report_hashes(tmp_path, names) == first_hashes
    assert {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(candles_dir.glob("*.zst"))
    } == candle_hashes

    quarantine = pipeline._load_json(
        tmp_path / "data/reports/stage1_v1_1/quarantine.json"
    )
    assert quarantine["aggregate"]["by_quarantine_reason"][
        "protocol_quarantined_from_pumpswap_lane"
    ] == 1
    assert quarantine["pipeline"] == "stage1_v1_1"
    coverage = pipeline._load_json(
        tmp_path / "data/reports/stage1_v1_2/coverage.json"
    )
    assert coverage["pipeline"] == "stage1_v1_2"
    assert coverage["materialization"]["materialized_hours"] == [hour]
    assert coverage["materialization"]["reachable_hours_not_materialized_count"] == 557


def test_saved_summary_matches_current_artifacts_and_contract_counts():
    pipeline = _load_pipeline_module()
    artifacts = pipeline._verify_summary_artifacts(ROOT)
    assert len(artifacts) == 20
    assert all(item["status"] == "verified" for item in artifacts)
    summary = pipeline._load_json(ROOT / "data/reports/stage1_v1_1/stage1_summary.json")
    assert summary["stage"] == "stage1_data_foundation"
    assert summary["status"] == "stage1_1_sample_verified_progressive_10day_validation_pending"
    assert summary["providers"]["merged"] is False
    assert summary["coverage"]["index_count"] == 2472
    assert summary["coverage"]["reachable_hours_count"] == 558
    assert summary["coverage"]["materialized_hours_count"] == 2
    assert summary["coverage"]["reachable_hours_not_materialized_count"] == 556
    assert summary["stage1_checks"]["raw_archives_hash_and_size_verified"] is True
    assert summary["stage1_checks"]["reconciliation_decision_mismatches_zero"] is True
    assert summary["hours"]["2026-12-05_12"]["candles"]["intervals"]["1m"][
        "summary"
    ]["by_status"] == {"missing": 4, "no_trade": 118756, "valid": 16300}
    assert summary["hours"]["2026-12-20_12"]["candles"]["intervals"]["1m"][
        "summary"
    ]["by_status"] == {"missing": 1, "no_trade": 118792, "valid": 16867}


def test_saved_stage1_reports_are_present_and_parseable():
    pipeline = _load_pipeline_module()
    reports = [
        "manifest_verification.json",
        "coverage.json",
        "quarantine.json",
        "duplicates_reorg.json",
        "stage1_summary.json",
    ]
    for hour in ("2026-12-05_12", "2026-12-20_12"):
        reports.extend(
            [
                f"{hour}.normalize.json",
                f"{hour}.migrations.json",
                f"{hour}.reconciliation.json",
                f"{hour}.candles.json",
            ]
        )
    for name in reports:
        payload = pipeline._load_json(ROOT / "data/reports/stage1_v1_1" / name)
        assert payload["schema_version"].startswith("stage1_")
        assert payload["pipeline"] == "stage1_v1_1"
    # Frozen Stage 1 v1 reports remain preserved at their original path.
    baseline = pipeline._load_json(ROOT / "data/reports/stage1_summary.json")
    assert baseline["pipeline"] == "stage1_v1"
    assert baseline["schema_version"] == "stage1_summary_v1"

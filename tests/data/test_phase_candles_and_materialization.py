"""Regression tests for continuous phase candles, unlocalized quarantine,
and cumulative materialization caps."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from helpers import (  # noqa: E402
    OTHER_QUOTE,
    WSOL,
    address,
    create_pool_event,
    migrate_event,
    normalize_events,
    signature,
    trade_event,
    write_raw_rows,
)

from memecoin_research.data.candles import (  # noqa: E402
    DataStatus,
    derive_candles,
    generate_1m_candles,
    generate_1m_candles_with_diagnostics,
    generate_phase_candles,
)
from memecoin_research.data.fetch import parse_hour_label  # noqa: E402
from memecoin_research.data.validate import digest_archive  # noqa: E402

H1 = "2026-12-05_12"
H2 = "2026-12-05_13"
H1_START = parse_hour_label(H1).start_epoch
H2_START = parse_hour_label(H2).start_epoch


def _load_script(name: str):
    path = ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _normalize_two_hours(tmp_path: Path, rows1, rows2, *, name="phase"):
    _, path1, _ = normalize_events(tmp_path, rows1, hour=H1, name=f"{name}_h1")
    _, path2, _ = normalize_events(tmp_path, rows2, hour=H2, name=f"{name}_h2")
    return path1, path2


def _creation_events(*, pool: str, mint: str, timestamp: int):
    sig = signature(f"create-{pool}-{timestamp}")
    create_pool = create_pool_event(
        sig=sig,
        block=100,
        tx_index=1,
        ix_index=1,
        inner_index=0,
        timestamp=timestamp,
        local_timestamp=timestamp * 1000,
        pool=pool,
        mint=mint,
    )
    migration = migrate_event(
        sig=sig,
        block=100,
        tx_index=1,
        ix_index=2,
        inner_index=0,
        timestamp=timestamp,
        local_timestamp=timestamp * 1000,
        mint=mint,
        to_pool=pool,
    )
    return [create_pool, migration]


def test_entire_no_trade_hour_generates_60_continuous_candles(tmp_path):
    pool = address("phase-no-trade-pool")
    mint = address("phase-no-trade-mint")
    rows1 = _creation_events(pool=pool, mint=mint, timestamp=H1_START)
    rows1.append(
        trade_event(
            sig=signature("phase-trade-1"),
            block=101,
            tx_index=1,
            pool=pool,
            mint=mint,
            timestamp=H1_START + 59 * 60 + 30,
            quote_raw=2_000_000_000,
        )
    )
    path1, path2 = _normalize_two_hours(tmp_path, rows1, [])
    candles = generate_1m_candles(
        [path1, path2],
        window_start_epoch=H1_START,
        window_end_epoch=H2_START + 3600,
        covered_hour_starts=[H1_START, H2_START],
    )
    pool_rows = [row for row in candles if row["pool"] == pool]
    assert len(pool_rows) == 120
    second_hour = [row for row in pool_rows if row["bucket_start_epoch"] >= H2_START]
    assert len(second_hour) == 60
    assert {row["status"] for row in second_hour} == {DataStatus.NO_TRADE.value}
    valid_rows = [row for row in pool_rows if row["status"] == DataStatus.VALID.value]
    assert valid_rows
    expected_close = valid_rows[-1]["close"]
    assert expected_close is not None
    for row in second_hour:
        assert row["open"] == pytest.approx(expected_close)
        assert row["close"] == pytest.approx(expected_close)
        assert row["volume_sol"] == 0.0
        assert row["trade_count"] == 0
    derived_5m = derive_candles(candles, factor=5)
    derived_15m = derive_candles(candles, factor=15)
    # No missing buckets: hour two remains complete no_trade in derived output.
    h2_5m = [row for row in derived_5m if row["bucket_start_epoch"] >= H2_START]
    assert len(h2_5m) == 12
    assert {row["status"] for row in h2_5m} == {DataStatus.NO_TRADE.value}
    assert h2_5m[0]["open"] == pytest.approx(expected_close)
    assert len([r for r in derived_15m if r["bucket_start_epoch"] >= H2_START]) == 4


def test_carry_forward_across_hour_boundary(tmp_path):
    pool = address("boundary-pool")
    mint = address("boundary-mint")
    rows1 = _creation_events(pool=pool, mint=mint, timestamp=H1_START)
    rows1.append(
        trade_event(
            sig=signature("boundary-trade"),
            block=102,
            tx_index=1,
            pool=pool,
            mint=mint,
            timestamp=H1_START + 45 * 60 + 30,
            quote_raw=3_000_000_000,
        )
    )
    path1, path2 = _normalize_two_hours(tmp_path, rows1, [])
    candles = generate_1m_candles(
        [path1, path2],
        window_start_epoch=H1_START,
        window_end_epoch=H2_START + 300,
        covered_hour_starts=[H1_START, H2_START],
    )
    by_bucket = {row["bucket_start_epoch"]: row for row in candles if row["pool"] == pool}
    previous = by_bucket[H1_START + 45 * 60]
    assert previous["status"] == DataStatus.VALID.value
    for minute in range(5):
        bucket = H2_START + minute * 60
        row = by_bucket[bucket]
        assert row["status"] == DataStatus.NO_TRADE.value
        assert row["open"] == pytest.approx(previous["close"])
        assert row["close"] == pytest.approx(previous["close"])
        assert row["volume_sol"] == 0.0


def test_missing_at_hour_boundary_resets_carry(tmp_path):
    pool = address("missing-boundary-pool")
    mint = address("missing-boundary-mint")
    rows1 = _creation_events(pool=pool, mint=mint, timestamp=H1_START)
    rows1.append(
        trade_event(
            sig=signature("missing-boundary-valid"),
            block=103,
            tx_index=1,
            pool=pool,
            mint=mint,
            timestamp=H1_START + 10 * 60,
            quote_raw=1_000_000_000,
        )
    )
    rows1.append(
        trade_event(
            sig=signature("missing-boundary-invalid"),
            block=104,
            tx_index=1,
            pool=pool,
            mint=mint,
            timestamp=H1_START + 59 * 60 + 10,
            quote_raw=0,
        )
    )
    path1, path2 = _normalize_two_hours(tmp_path, rows1, [])
    candles = generate_1m_candles(
        [path1, path2],
        window_start_epoch=H1_START,
        window_end_epoch=H2_START + 600,
        covered_hour_starts=[H1_START, H2_START],
    )
    by_bucket = {row["bucket_start_epoch"]: row for row in candles if row["pool"] == pool}
    assert by_bucket[H1_START + 59 * 60]["status"] == DataStatus.MISSING.value
    next_row = by_bucket[H2_START]
    assert next_row["status"] == DataStatus.NO_TRADE.value
    assert next_row["open"] is None
    assert next_row["close"] is None
    assert next_row["volume_sol"] == 0.0
    derived_5m = derive_candles(candles, factor=5)
    missing_derived = next(
        row for row in derived_5m if row["bucket_start_epoch"] == H1_START + 55 * 60
    )
    assert missing_derived["status"] == DataStatus.MISSING.value
    next_derived = next(
        row for row in derived_5m if row["bucket_start_epoch"] == H2_START
    )
    assert next_derived["status"] == DataStatus.NO_TRADE.value
    assert next_derived["open"] is None


def test_pool_with_no_trades_entire_phase_remains_present(tmp_path):
    pool = address("silent-pool")
    mint = address("silent-mint")
    rows1 = _creation_events(pool=pool, mint=mint, timestamp=H1_START)
    path1, path2 = _normalize_two_hours(tmp_path, rows1, [])
    candles = generate_1m_candles(
        [path1, path2],
        window_start_epoch=H1_START,
        window_end_epoch=H2_START + 3600,
        covered_hour_starts=[H1_START, H2_START],
    )
    pool_rows = [row for row in candles if row["pool"] == pool]
    assert len(pool_rows) == 120
    assert {row["status"] for row in pool_rows} == {DataStatus.NO_TRADE.value}
    assert all(row["volume_sol"] == 0.0 for row in pool_rows)
    assert all(row["open"] is None for row in pool_rows)


def test_no_candles_before_pool_creation_time(tmp_path):
    pool = address("creation-boundary-pool")
    mint = address("creation-boundary-mint")
    created_at = H1_START + 125  # minute 2:05 -> first complete eligible minute 3
    rows1 = _creation_events(pool=pool, mint=mint, timestamp=created_at)
    path1, _ = _normalize_two_hours(tmp_path, rows1, [])
    candles = generate_1m_candles(
        [path1],
        window_start_epoch=H1_START,
        window_end_epoch=H1_START + 3600,
        covered_hour_starts=[H1_START],
    )
    pool_rows = [row for row in candles if row["pool"] == pool]
    assert pool_rows
    assert min(row["bucket_start_epoch"] for row in pool_rows) == H1_START + 180
    assert all(row["bucket_start_epoch"] >= created_at for row in pool_rows)
    assert all(row["status"] == DataStatus.NO_TRADE.value for row in pool_rows)


def test_unlocalized_quarantined_event_marks_pool_hour_missing_without_local_timestamp_fallback(
    tmp_path,
):
    pipeline = _load_script("run_stage1")
    pool = address("unlocalized-pool")
    mint = address("unlocalized-mint")
    local_only_time = H2_START + 5 * 60  # observation timestamp must not be used
    event = trade_event(
        sig=signature("unlocalized-trade"),
        block=105,
        tx_index=1,
        pool=pool,
        mint=mint,
        timestamp=H1_START + 300,
        local_timestamp=local_only_time * 1000,
        extra={"timestamp": None},
    )
    _, normalized_path, rows = normalize_events(
        tmp_path, [event], hour=H1, name="unlocalized_norm"
    )
    row = rows[0]
    assert row["disposition"] == "quarantined"
    assert "missing_or_invalid_timestamp" in row["quarantine_reasons"]
    assert row["timestamp"] is None
    assert row["pool"] == pool
    assert row["mint"] == mint

    candles, diagnostics = generate_1m_candles_with_diagnostics(
        [normalized_path],
        window_start_epoch=H1_START,
        window_end_epoch=H2_START + 3600,
        covered_hour_starts=[H1_START, H2_START],
    )
    pool_rows = [c for c in candles if c["pool"] == pool]
    hour1 = [c for c in pool_rows if c["bucket_start_epoch"] < H2_START]
    hour2 = [c for c in pool_rows if c["bucket_start_epoch"] >= H2_START]
    assert len(hour1) == 60
    assert {c["status"] for c in hour1} == {DataStatus.MISSING.value}
    assert all(
        c["missing_reason"] == "unlocalized_quarantine_event" for c in hour1
    )
    assert all(
        "unlocalized_quarantine_event" in c["missing_reasons"] for c in hour1
    )
    assert diagnostics["unlocalized_quarantine_event_count"] == 1
    assert diagnostics["unlocalized_affected_pool_hours"][0]["pool"] == pool
    assert diagnostics["unlocalized_affected_pool_hours"][0]["hour"] == H1
    # The observation timestamp points at hour 2, but no valid trade was
    # invented there from localTimestamp.
    assert len(hour2) == 60
    assert {c["status"] for c in hour2} == {DataStatus.NO_TRADE.value}

    # End-to-end per-hour pipeline report and coverage visibility.
    root = tmp_path / "root"
    raw_path = root / "data/raw/shrine" / f"{H1}.jsonl.zst"
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    raw_path.write_bytes((tmp_path / "unlocalized_norm" / f"{H1}.raw.jsonl.zst").read_bytes())
    pipeline.run_normalize_hour(root, H1)
    report = pipeline.run_candles_hour(root, H1)
    assert report["data_quality"]["unlocalized_quarantine_event_count"] == 1
    assert report["data_quality"]["unlocalized_affected_pool_hours"][0]["pool"] == pool
    assert (
        report["intervals"]["1m"]["validation"]["missing_reason_counts"][
            "unlocalized_quarantine_event"
        ]
        == 60
    )
    coverage_dir = root / "data/metadata/coverage"
    coverage_dir.mkdir(parents=True, exist_ok=True)
    for name in ("index.json", "availability.json"):
        (coverage_dir / name).write_bytes(
            (ROOT / "data/metadata/coverage" / name).read_bytes()
        )
    coverage = pipeline.build_coverage_report(root, [H1])
    assert (
        coverage["candle_missing_intervals"][H1][
            "unlocalized_quarantine_event_count"
        ]
        == 1
    )


def _write_seed_archive(root: Path, hour: str) -> tuple[str, str, int]:
    rel = f"data/raw/shrine/{hour}.jsonl.zst"
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = f"archive:{hour}.jsonl.zst".encode()
    path.write_bytes(payload)
    digest = digest_archive(path)
    return rel, digest.sha256, digest.size_bytes


def _seed_phase_record(
    root: Path,
    *,
    scope: str,
    hours: list[str],
    name: str,
    include_metadata: bool = True,
):
    if scope == "research":
        manifest_rel = f"data/metadata/phase_manifests/{name}.json"
        phase_rel = f"data/metadata/materialization/phase_{name}.json"
    else:
        manifest_rel = f"data/metadata/diagnostic_manifests/{name}.json"
        phase_rel = f"data/metadata/diagnostic_materialization/phase_{name}.json"
    archive_entries = []
    for hour in hours:
        rel, sha256, size_bytes = _write_seed_archive(root, hour)
        archive_entries.append(
            {
                "provider": "shrine_replay",
                "hour": hour,
                "path": rel,
                "status": "verified",
                "source": "downloaded",
                "sha256": sha256,
                "size_bytes": size_bytes,
            }
        )
    manifest = {
        "schema_version": "stage1_phase_manifest_v1",
        "version": 1,
        "scope": scope,
        "requested_start_hour": hours[0],
        "requested_hour_count": len(hours),
        "archives": archive_entries,
    }
    phase = {
        "schema_version": "stage1_materialization_phase_v1_2",
        "scope": scope,
        "phase_manifest_path": manifest_rel,
        "start_hour": hours[0],
        "end_hour": hours[-1],
        "hour_count": len(hours),
        "hours": [
            {"hour": hour, "status": "downloaded", "path": entry["path"]}
            for hour, entry in zip(hours, archive_entries, strict=True)
        ],
    }
    mpath = root / manifest_rel
    ppath = root / phase_rel
    mpath.parent.mkdir(parents=True, exist_ok=True)
    ppath.parent.mkdir(parents=True, exist_ok=True)
    mpath.write_text(json.dumps(manifest))
    if include_metadata:
        ppath.write_text(json.dumps(phase))
    return mpath, ppath


def _consecutive(start: str, count: int) -> list[str]:
    start_epoch = parse_hour_label(start).start_epoch
    return [
        parse_hour_label(
            __import__("datetime").datetime.fromtimestamp(
                start_epoch + index * 3600, tz=__import__("datetime").UTC
            ).strftime("%Y-%m-%d_%H")
        ).label
        for index in range(count)
    ]


def test_cumulative_materialization_cap_and_diagnostic_scope(tmp_path, monkeypatch):
    module = _load_script("materialize_stage1")

    def fake_download(url, destination, *, timeout=120.0):
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        payload = f"archive:{destination.name}".encode()
        destination.write_bytes(payload)
        return {
            "status": "downloaded",
            "digest": digest_archive(destination),
            "headers": {},
        }

    monkeypatch.setattr(module, "download_archive", fake_download)
    frozen_manifest = tmp_path / "data/metadata/manifest.json"
    frozen_manifest.parent.mkdir(parents=True, exist_ok=True)
    frozen_payload = json.dumps(
        {
            "version": 1,
            "archives": [{"provider": "shrine_replay", "hour": "2026-12-20_12"}],
        }
    ).encode()
    frozen_manifest.write_bytes(frozen_payload)
    frozen_hash = hashlib.sha256(frozen_manifest.read_bytes()).hexdigest()

    # Below cap, then adjacent expansion keeps cumulative total below 240.
    first = module.materialize_phase(tmp_path, start_hour="2026-12-05_06", count=24)
    assert first["cumulative_validation"]["cumulative_research_hours"] == 24
    second = module.materialize_phase(tmp_path, start_hour="2026-12-06_06", count=24)
    assert second["cumulative_validation"]["cumulative_research_hours"] == 48
    assert second["cumulative_validation"]["new_research_hours"] == 24

    # Overlapping and repeated requests do not double count.
    repeated = module.materialize_phase(tmp_path, start_hour="2026-12-05_06", count=24)
    assert repeated["cumulative_validation"]["cumulative_research_hours"] == 48
    assert repeated["cumulative_validation"]["new_research_hours"] == 0
    assert len(repeated["cumulative_validation"]["overlapping_research_hours"]) == 24

    # Frozen source manifest remains byte-identical and is not copied into the
    # new Phase manifest.
    assert hashlib.sha256(frozen_manifest.read_bytes()).hexdigest() == frozen_hash
    phase_manifest = json.loads(
        (tmp_path / first["phase_manifest_path"]).read_text()
    )
    assert [item["hour"] for item in phase_manifest["archives"]] != []
    assert all(item["provider"] == "shrine_replay" for item in phase_manifest["archives"])
    assert "2026-12-20_12" not in {
        item["hour"] for item in phase_manifest["archives"]
    }
    assert phase_manifest["scope"] == "research"
    assert phase_manifest["materialization_validation"][
        "cumulative_research_hours"
    ] == 24
    assert phase_manifest["materialization_validation"]["within_cap"] is True

    # Diagnostic samples outside the approved research window do not count.
    diagnostic_hours = _consecutive("2026-12-20_12", 2)
    diagnostic = module.materialize_phase(
        tmp_path,
        start_hour=diagnostic_hours[0],
        count=2,
        scope="diagnostic",
    )
    assert diagnostic["scope"] == "diagnostic"
    assert diagnostic["cumulative_validation"]["cumulative_research_hours"] == 48
    assert diagnostic["cumulative_validation"]["diagnostic_samples_not_counted"] is True
    assert (tmp_path / diagnostic["phase_manifest_path"]).exists()
    assert "data/metadata/diagnostic_manifests" in diagnostic["phase_manifest_path"]

    # Reaching exactly 240 contiguous unique research hours is allowed
    # (existing 48 + seeded 168 + new 24).
    assert first["cumulative_validation"]["within_hour_limit"] is True
    assert first["cumulative_validation"]["research_window_contiguous"] is True
    assert first["cumulative_validation"]["within_cap"] is True
    seeded_168 = _consecutive("2026-12-07_06", 168)
    _seed_phase_record(tmp_path, scope="research", hours=seeded_168, name="seed_168h")
    exactly = module.materialize_phase(
        tmp_path, start_hour="2026-12-14_06", count=24
    )
    assert exactly["cumulative_validation"]["cumulative_research_hours"] == 240
    assert exactly["cumulative_validation"]["within_hour_limit"] is True
    assert exactly["cumulative_validation"]["research_window_contiguous"] is True
    assert exactly["cumulative_validation"]["within_cap"] is True

    # Any additional research hour would exceed the cap and must fail before
    # downloading or modifying state.
    with pytest.raises(ValueError, match="exceeding the 240-hour"):
        module.materialize_phase(tmp_path, start_hour="2026-12-15_06", count=1)


def _fake_download_factory(fail_hours: set[str] | None = None):
    fail_hours = fail_hours or set()

    def fake_download(url, destination, *, timeout=120.0):
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        hour = destination.name.removesuffix(".jsonl.zst")
        if hour in fail_hours:
            raise RuntimeError(f"simulated download failure for {hour}")
        payload = f"archive:{destination.name}".encode()
        destination.write_bytes(payload)
        return {
            "status": "downloaded",
            "digest": digest_archive(destination),
            "headers": {},
        }

    return fake_download


def test_discontiguous_research_window_is_rejected(tmp_path, monkeypatch):
    module = _load_script("materialize_stage1")
    monkeypatch.setattr(module, "download_archive", _fake_download_factory())
    module.materialize_phase(tmp_path, start_hour="2026-12-05_06", count=24)
    manifest_dir = tmp_path / "data/metadata/phase_manifests"
    before = sorted(path.name for path in manifest_dir.glob("*.json"))
    with pytest.raises(ValueError, match="contiguous historical window"):
        module.materialize_phase(tmp_path, start_hour="2026-12-10_06", count=24)
    # Rejected before creating a manifest or downloading raw files.
    assert sorted(path.name for path in manifest_dir.glob("*.json")) == before
    assert not (tmp_path / "data/raw/shrine/2026-12-10_06.jsonl.zst").exists()


def test_contiguous_extension_at_beginning_is_accepted(tmp_path, monkeypatch):
    module = _load_script("materialize_stage1")
    monkeypatch.setattr(module, "download_archive", _fake_download_factory())
    module.materialize_phase(tmp_path, start_hour="2026-12-05_06", count=24)
    earlier = module.materialize_phase(tmp_path, start_hour="2026-12-04_06", count=24)
    validation = earlier["cumulative_validation"]
    assert validation["cumulative_research_hours"] == 48
    assert validation["new_research_hours"] == 24
    assert validation["research_window_start"] == "2026-12-04_06"
    assert validation["research_window_end"] == "2026-12-06_05"
    assert validation["research_window_contiguous"] is True
    assert validation["within_cap"] is True


def test_contiguous_extension_at_end_is_accepted(tmp_path, monkeypatch):
    module = _load_script("materialize_stage1")
    monkeypatch.setattr(module, "download_archive", _fake_download_factory())
    module.materialize_phase(tmp_path, start_hour="2026-12-05_06", count=24)
    later = module.materialize_phase(tmp_path, start_hour="2026-12-06_06", count=24)
    validation = later["cumulative_validation"]
    assert validation["cumulative_research_hours"] == 48
    assert validation["new_research_hours"] == 24
    assert validation["research_window_start"] == "2026-12-05_06"
    assert validation["research_window_end"] == "2026-12-07_05"
    assert validation["research_window_contiguous"] is True


def test_overlapping_phase_request_counts_unique_hours_once(tmp_path, monkeypatch):
    module = _load_script("materialize_stage1")
    monkeypatch.setattr(module, "download_archive", _fake_download_factory())
    module.materialize_phase(tmp_path, start_hour="2026-12-05_06", count=24)
    overlap = module.materialize_phase(tmp_path, start_hour="2026-12-05_18", count=24)
    validation = overlap["cumulative_validation"]
    assert validation["cumulative_research_hours"] == 36
    assert validation["new_research_hours"] == 12
    assert len(validation["overlapping_research_hours"]) == 12
    assert validation["research_window_span_hours"] == 36
    assert validation["research_window_contiguous"] is True


def test_more_than_240_contiguous_hours_is_rejected(tmp_path, monkeypatch):
    module = _load_script("materialize_stage1")
    monkeypatch.setattr(module, "download_archive", _fake_download_factory())
    module.materialize_phase(tmp_path, start_hour="2026-12-05_06", count=24)
    # 217 adjacent hours would make 241 contiguous hours -> rejected.
    with pytest.raises(ValueError, match="exceeding the 240-hour"):
        module.materialize_phase(tmp_path, start_hour="2026-12-06_06", count=217)


def test_interrupted_materialization_keeps_successful_partial_downloads(tmp_path, monkeypatch):
    module = _load_script("materialize_stage1")
    fail_hours = set(_consecutive("2026-12-05_09", 3))
    monkeypatch.setattr(
        module, "download_archive", _fake_download_factory(fail_hours=fail_hours)
    )
    with pytest.raises(RuntimeError, match="materialization failed"):
        module.materialize_phase(tmp_path, start_hour="2026-12-05_06", count=6)
    manifest_path = tmp_path / "data/metadata/phase_manifests/manifest_2026-12-05_06_6h.json"
    phase_metadata = tmp_path / "data/metadata/materialization/phase_2026-12-05_06_6h.json"
    assert manifest_path.exists()
    assert not phase_metadata.exists()
    manifest = json.loads(manifest_path.read_text())
    verified = {
        item["hour"]
        for item in manifest["archives"]
        if item["status"] == "verified"
    }
    assert verified == set(_consecutive("2026-12-05_06", 3))
    assert {item["hour"] for item in manifest["failed_archives"]} == fail_hours
    hours_by_file = module.load_materialized_phase_hours(tmp_path)
    assert set().union(*hours_by_file.values()) == verified


def test_interrupted_materialization_recovery_report_and_extension(tmp_path, monkeypatch):
    module = _load_script("materialize_stage1")
    fail_hours = set(_consecutive("2026-12-05_09", 3))
    monkeypatch.setattr(
        module, "download_archive", _fake_download_factory(fail_hours=fail_hours)
    )
    with pytest.raises(RuntimeError, match="materialization failed"):
        module.materialize_phase(tmp_path, start_hour="2026-12-05_06", count=6)
    accounting = module.build_materialization_accounting_report(
        tmp_path, _consecutive("2026-12-05_06", 6)
    )
    assert accounting["verified_hours"] == _consecutive("2026-12-05_06", 3)
    assert accounting["incomplete_phases"] == ["manifest_2026-12-05_06_6h.json"]
    assert {item["hour"] for item in accounting["failed_archives"]} == fail_hours
    assert accounting["research_window_contiguous"] is True
    assert accounting["existing_research_hours_count"] == 3

    # A different, non-connecting range cannot bypass the partial phase.
    with pytest.raises(ValueError, match="contiguous historical window"):
        module.materialize_phase(tmp_path, start_hour="2026-12-10_06", count=6)
    # Recovery retry completes the original phase; successes are reused and
    # failed hours become verified without double counting.
    monkeypatch.setattr(module, "download_archive", _fake_download_factory())
    recovered = module.materialize_phase(tmp_path, start_hour="2026-12-05_06", count=6)
    assert recovered["cumulative_validation"]["cumulative_research_hours"] == 6
    assert recovered["cumulative_validation"]["new_research_hours"] == 3
    assert recovered["cumulative_validation"]["within_cap"] is True
    accounting_after = module.build_materialization_accounting_report(
        tmp_path, _consecutive("2026-12-05_06", 6)
    )
    assert accounting_after["completed_phases"] == ["manifest_2026-12-05_06_6h.json"]
    assert accounting_after["incomplete_phases"] == []
    assert accounting_after["failed_archives"] == []


def test_interrupted_phase_retry_can_fill_leading_and_interior_gaps(
    tmp_path, monkeypatch
):
    module = _load_script("materialize_stage1")
    monkeypatch.setattr(module, "download_archive", _fake_download_factory())
    module.materialize_phase(tmp_path, start_hour="2026-12-05_06", count=3)

    fail_hours = {"2026-12-05_09", "2026-12-05_11"}
    monkeypatch.setattr(
        module, "download_archive", _fake_download_factory(fail_hours=fail_hours)
    )
    with pytest.raises(RuntimeError, match="materialization failed"):
        module.materialize_phase(tmp_path, start_hour="2026-12-05_09", count=6)

    accounting = module.build_materialization_accounting_report(
        tmp_path, _consecutive("2026-12-05_09", 6)
    )
    assert accounting["existing_research_hours_count"] == 7
    assert accounting["research_window_contiguous"] is False
    assert accounting["incomplete_phases"] == ["manifest_2026-12-05_09_6h.json"]
    assert {item["hour"] for item in accounting["failed_archives"]} == fail_hours

    # Unrelated requests cannot bypass unresolved gaps.
    with pytest.raises(ValueError, match="contiguous historical window"):
        module.materialize_phase(tmp_path, start_hour="2026-12-06_06", count=3)

    # Retrying the same phase window is allowed because it fills every gap
    # and yields one contiguous cumulative research window.
    monkeypatch.setattr(module, "download_archive", _fake_download_factory())
    recovered = module.materialize_phase(tmp_path, start_hour="2026-12-05_09", count=6)
    validation = recovered["cumulative_validation"]
    assert validation["cumulative_research_hours"] == 9
    assert validation["new_research_hours"] == 2
    assert validation["research_window_contiguous"] is True
    assert validation["within_cap"] is True
    accounting_after = module.build_materialization_accounting_report(
        tmp_path, _consecutive("2026-12-05_06", 9)
    )
    assert accounting_after["completed_phases"] == [
        "manifest_2026-12-05_06_3h.json",
        "manifest_2026-12-05_09_6h.json",
    ]
    assert accounting_after["incomplete_phases"] == []
    assert accounting_after["failed_archives"] == []


def test_corrupt_or_incomplete_phase_manifest_fails_closed(tmp_path):
    module = _load_script("materialize_stage1")
    manifest_dir = tmp_path / "data/metadata/phase_manifests"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    (manifest_dir / "manifest_corrupt.json").write_text("{not json")
    with pytest.raises(ValueError, match="invalid phase manifest"):
        module.load_materialized_phase_hours(tmp_path)
    (manifest_dir / "manifest_corrupt.json").write_text(
        json.dumps(
            {
                "schema_version": "stage1_phase_manifest_v1",
                "version": 1,
                "archives": [{"provider": "shrine_replay"}],
            }
        )
    )
    with pytest.raises(ValueError, match="invalid hour|no status|invalid hour in"):
        module.load_materialized_phase_hours(tmp_path)
    rel, sha256, size_bytes = _write_seed_archive(tmp_path, "2026-12-05_06")
    (manifest_dir / "manifest_corrupt.json").write_text(
        json.dumps(
            {
                "schema_version": "stage1_phase_manifest_v1",
                "version": 1,
                "scope": "research",
                "archives": [
                    {
                        "provider": "shrine_replay",
                        "hour": "2026-12-05_06",
                        "path": rel,
                        "status": "verified",
                        "sha256": "0" * 64,
                        "size_bytes": size_bytes,
                    }
                ],
            }
        )
    )
    with pytest.raises(ValueError, match="failed integrity verification"):
        module.load_materialized_phase_hours(tmp_path)


def test_failed_and_partial_archive_records_are_not_counted(tmp_path):
    module = _load_script("materialize_stage1")
    manifest_dir = tmp_path / "data/metadata/phase_manifests"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    rel, sha256, size_bytes = _write_seed_archive(tmp_path, "2026-12-05_06")
    manifest = {
        "schema_version": "stage1_phase_manifest_v1",
        "version": 1,
        "scope": "research",
        "requested_start_hour": "2026-12-05_06",
        "requested_hour_count": 3,
        "archives": [
            {
                "provider": "shrine_replay",
                "hour": "2026-12-05_06",
                "path": rel,
                "status": "verified",
                "source": "downloaded",
                "sha256": sha256,
                "size_bytes": size_bytes,
            },
            {
                "provider": "shrine_replay",
                "hour": "2026-12-05_07",
                "path": "data/raw/shrine/2026-12-05_07.jsonl.zst",
                "status": "failed",
                "error": "simulated failure",
            },
            {
                "provider": "shrine_replay",
                "hour": "2026-12-05_08",
                "path": "data/raw/shrine/2026-12-05_08.jsonl.zst",
                "status": "partial",
            },
        ],
    }
    (manifest_dir / "manifest_partial.json").write_text(json.dumps(manifest))
    accounting = module.build_materialization_accounting_report(
        tmp_path, _consecutive("2026-12-05_06", 3)
    )
    assert accounting["verified_hours"] == ["2026-12-05_06"]
    assert accounting["incomplete_phases"] == ["manifest_partial.json"]
    assert {item["status"] for item in accounting["failed_archives"]} == {
        "failed",
        "partial",
    }
    assert {item["hour"] for item in accounting["failed_archives"]} == {
        "2026-12-05_07",
        "2026-12-05_08",
    }
    assert set(module.load_materialized_phase_hours(tmp_path)["manifest_partial.json"]) == {
        "2026-12-05_06"
    }


def test_overlapping_and_repeated_phase_manifests_count_unique_hours(tmp_path):
    module = _load_script("materialize_stage1")
    first_hours = _consecutive("2026-12-05_06", 4)
    overlap_hours = _consecutive("2026-12-05_08", 4)
    _seed_phase_record(tmp_path, scope="research", hours=first_hours, name="a_4h")
    _seed_phase_record(tmp_path, scope="research", hours=overlap_hours, name="b_4h")
    hours_by_file = module.load_materialized_phase_hours(tmp_path)
    assert len(hours_by_file) == 2
    accounting = module.build_materialization_accounting_report(
        tmp_path, _consecutive("2026-12-05_06", 6)
    )
    assert accounting["verified_hours"] == _consecutive("2026-12-05_06", 6)
    assert accounting["existing_research_hours_count"] == 6
    assert accounting["research_window_contiguous"] is True
    validation = module.validate_cumulative_materialization(
        tmp_path, _consecutive("2026-12-05_06", 6)
    )
    assert validation["cumulative_research_hours"] == 6
    assert validation["new_research_hours"] == 0
    assert validation["overlapping_research_hours"] == _consecutive("2026-12-05_06", 6)


def test_manifest_rejects_verified_archive_outside_requested_window(tmp_path):
    module = _load_script("materialize_stage1")
    rel, sha256, size_bytes = _write_seed_archive(tmp_path, "2026-12-05_07")
    manifest_dir = tmp_path / "data/metadata/phase_manifests"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": "stage1_phase_manifest_v1",
        "version": 1,
        "scope": "research",
        "requested_start_hour": "2026-12-05_06",
        "requested_end_hour": "2026-12-05_06",
        "requested_hour_count": 1,
        "archives": [
            {
                "provider": "shrine_replay",
                "hour": "2026-12-05_07",
                "path": rel,
                "status": "verified",
                "source": "downloaded",
                "sha256": sha256,
                "size_bytes": size_bytes,
            }
        ],
    }
    (manifest_dir / "manifest_outside.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="outside declared requested window"):
        module.load_materialized_phase_hours(tmp_path)


def test_metadata_rejects_hour_outside_declared_requested_window(tmp_path):
    module = _load_script("materialize_stage1")
    rel, sha256, size_bytes = _write_seed_archive(tmp_path, "2026-12-05_06")
    manifest_dir = tmp_path / "data/metadata/phase_manifests"
    materialization_dir = tmp_path / "data/metadata/materialization"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    materialization_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": "stage1_phase_manifest_v1",
        "version": 1,
        "scope": "research",
        "requested_start_hour": "2026-12-05_06",
        "requested_end_hour": "2026-12-05_06",
        "requested_hour_count": 1,
        "archives": [
            {
                "provider": "shrine_replay",
                "hour": "2026-12-05_06",
                "path": rel,
                "status": "verified",
                "source": "downloaded",
                "sha256": sha256,
                "size_bytes": size_bytes,
            }
        ],
    }
    (manifest_dir / "manifest_scope.json").write_text(json.dumps(manifest))
    metadata = {
        "schema_version": "stage1_materialization_phase_v1_2",
        "scope": "research",
        "phase_manifest_path": "data/metadata/phase_manifests/manifest_scope.json",
        "start_hour": "2026-12-05_06",
        "end_hour": "2026-12-05_06",
        "hour_count": 1,
        "hours": [
            {"hour": "2026-12-05_06", "status": "downloaded", "path": rel},
            {
                "hour": "2026-12-05_07",
                "status": "downloaded",
                "path": "data/raw/shrine/2026-12-05_07.jsonl.zst",
            },
        ],
    }
    (materialization_dir / "phase_scope.json").write_text(json.dumps(metadata))
    with pytest.raises(ValueError, match="outside declared requested window"):
        module.load_materialized_phase_hours(tmp_path)


def test_manifest_rejects_archive_path_traversal_but_allows_shrine_symlink(tmp_path):
    module = _load_script("materialize_stage1")
    root = tmp_path / "root"
    outside = tmp_path / "outside-test-archive"
    outside.write_bytes(b"outside archive bytes")
    digest = digest_archive(outside)
    manifest_dir = root / "data/metadata/phase_manifests"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    traversal_manifest = {
        "schema_version": "stage1_phase_manifest_v1",
        "version": 1,
        "scope": "research",
        "requested_start_hour": "2026-12-05_06",
        "requested_end_hour": "2026-12-05_06",
        "requested_hour_count": 1,
        "archives": [
            {
                "provider": "shrine_replay",
                "hour": "2026-12-05_06",
                "path": "../outside-test-archive",
                "status": "verified",
                "source": "downloaded",
                "sha256": digest.sha256,
                "size_bytes": digest.size_bytes,
            }
        ],
    }
    (manifest_dir / "manifest_traversal.json").write_text(
        json.dumps(traversal_manifest)
    )
    with pytest.raises(ValueError, match="invalid archive path"):
        module.load_materialized_phase_hours(root)

    # Legitimate configured symlink to external HDD storage remains supported.
    symlink_root = tmp_path / "symlink_root"
    external_hdd = tmp_path / "external_hdd"
    external_hdd.mkdir()
    external_archive = external_hdd / "2026-12-05_06.jsonl.zst"
    external_archive.write_bytes(b"external hdd archive bytes")
    external_digest = digest_archive(external_archive)
    (symlink_root / "data/raw").mkdir(parents=True)
    shrine_link = symlink_root / "data/raw/shrine"
    shrine_link.symlink_to(external_hdd, target_is_directory=True)
    symlink_manifest_dir = symlink_root / "data/metadata/phase_manifests"
    symlink_manifest_dir.mkdir(parents=True, exist_ok=True)
    valid_manifest = {
        "schema_version": "stage1_phase_manifest_v1",
        "version": 1,
        "scope": "research",
        "requested_start_hour": "2026-12-05_06",
        "requested_end_hour": "2026-12-05_06",
        "requested_hour_count": 1,
        "archives": [
            {
                "provider": "shrine_replay",
                "hour": "2026-12-05_06",
                "path": "data/raw/shrine/2026-12-05_06.jsonl.zst",
                "status": "verified",
                "source": "downloaded",
                "sha256": external_digest.sha256,
                "size_bytes": external_digest.size_bytes,
            }
        ],
    }
    (symlink_manifest_dir / "manifest_symlink.json").write_text(
        json.dumps(valid_manifest)
    )
    hours = module.load_materialized_phase_hours(symlink_root)
    assert hours == {"manifest_symlink.json": {"2026-12-05_06"}}
    assert shrine_link.is_symlink()


def test_manifest_and_metadata_reject_inconsistent_requested_end_hour(tmp_path):
    module = _load_script("materialize_stage1")
    first_rel, first_sha, first_size = _write_seed_archive(tmp_path, "2026-12-05_06")
    second_rel, second_sha, second_size = _write_seed_archive(tmp_path, "2026-12-05_07")
    manifest_dir = tmp_path / "data/metadata/phase_manifests"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": "stage1_phase_manifest_v1",
        "version": 1,
        "scope": "research",
        "requested_start_hour": "2026-12-05_06",
        "requested_end_hour": "2026-12-05_08",
        "requested_hour_count": 2,
        "archives": [
            {
                "provider": "shrine_replay",
                "hour": "2026-12-05_06",
                "path": first_rel,
                "status": "verified",
                "source": "downloaded",
                "sha256": first_sha,
                "size_bytes": first_size,
            },
            {
                "provider": "shrine_replay",
                "hour": "2026-12-05_07",
                "path": second_rel,
                "status": "verified",
                "source": "downloaded",
                "sha256": second_sha,
                "size_bytes": second_size,
            },
        ],
    }
    (manifest_dir / "manifest_bad_end.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="inconsistent requested_end_hour"):
        module.load_materialized_phase_hours(tmp_path)

    # Metadata with an inconsistent requested/end hour is rejected as well.
    metadata_root = tmp_path / "metadata_root"
    meta_rel, meta_sha, meta_size = _write_seed_archive(
        metadata_root, "2026-12-05_06"
    )
    meta_manifest_dir = metadata_root / "data/metadata/phase_manifests"
    meta_materialization_dir = metadata_root / "data/metadata/materialization"
    meta_manifest_dir.mkdir(parents=True, exist_ok=True)
    meta_materialization_dir.mkdir(parents=True, exist_ok=True)
    valid_manifest = {
        "schema_version": "stage1_phase_manifest_v1",
        "version": 1,
        "scope": "research",
        "requested_start_hour": "2026-12-05_06",
        "requested_end_hour": "2026-12-05_06",
        "requested_hour_count": 1,
        "archives": [
            {
                "provider": "shrine_replay",
                "hour": "2026-12-05_06",
                "path": meta_rel,
                "status": "verified",
                "source": "downloaded",
                "sha256": meta_sha,
                "size_bytes": meta_size,
            }
        ],
    }
    (meta_manifest_dir / "manifest_meta.json").write_text(json.dumps(valid_manifest))
    metadata = {
        "schema_version": "stage1_materialization_phase_v1_2",
        "scope": "research",
        "phase_manifest_path": "data/metadata/phase_manifests/manifest_meta.json",
        "start_hour": "2026-12-05_06",
        "requested_end_hour": "2026-12-05_07",
        "hour_count": 1,
        "hours": [{"hour": "2026-12-05_06", "status": "downloaded", "path": meta_rel}],
    }
    (meta_materialization_dir / "phase_meta.json").write_text(json.dumps(metadata))
    with pytest.raises(ValueError, match="inconsistent end hour"):
        module.load_materialized_phase_hours(metadata_root)


def test_manifest_rejects_missing_requested_start_hour(tmp_path):
    module = _load_script("materialize_stage1")
    rel, sha256, size_bytes = _write_seed_archive(tmp_path, "2026-12-05_06")
    manifest_dir = tmp_path / "data/metadata/phase_manifests"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": "stage1_phase_manifest_v1",
        "version": 1,
        "scope": "research",
        "requested_end_hour": "2026-12-05_06",
        "requested_hour_count": 1,
        "archives": [
            {
                "provider": "shrine_replay",
                "hour": "2026-12-05_06",
                "path": rel,
                "status": "verified",
                "source": "downloaded",
                "sha256": sha256,
                "size_bytes": size_bytes,
            }
        ],
    }
    (manifest_dir / "manifest_missing_start.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="missing required requested_start_hour"):
        module.load_materialized_phase_hours(tmp_path)
    with pytest.raises(ValueError, match="missing required requested_start_hour"):
        module.build_materialization_accounting_report(
            tmp_path, _consecutive("2026-12-05_06", 1)
        )


def test_manifest_rejects_missing_requested_hour_count(tmp_path):
    module = _load_script("materialize_stage1")
    rel, sha256, size_bytes = _write_seed_archive(tmp_path, "2026-12-05_06")
    manifest_dir = tmp_path / "data/metadata/phase_manifests"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": "stage1_phase_manifest_v1",
        "version": 1,
        "scope": "research",
        "requested_start_hour": "2026-12-05_06",
        "archives": [
            {
                "provider": "shrine_replay",
                "hour": "2026-12-05_06",
                "path": rel,
                "status": "verified",
                "source": "downloaded",
                "sha256": sha256,
                "size_bytes": size_bytes,
            }
        ],
    }
    (manifest_dir / "manifest_missing_count.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="missing or invalid requested_hour_count"):
        module.load_materialized_phase_hours(tmp_path)


def test_manifest_missing_all_request_window_fields_is_rejected(tmp_path):
    module = _load_script("materialize_stage1")
    rel, sha256, size_bytes = _write_seed_archive(tmp_path, "2026-12-05_06")
    manifest_dir = tmp_path / "data/metadata/phase_manifests"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": "stage1_phase_manifest_v1",
        "version": 1,
        "scope": "research",
        "archives": [
            {
                "provider": "shrine_replay",
                "hour": "2026-12-05_06",
                "path": rel,
                "status": "verified",
                "source": "downloaded",
                "sha256": sha256,
                "size_bytes": size_bytes,
            }
        ],
    }
    (manifest_dir / "manifest_no_window.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="missing required requested_start_hour"):
        module.load_materialized_phase_hours(tmp_path)


def test_metadata_rejects_missing_required_request_window(tmp_path):
    module = _load_script("materialize_stage1")
    rel, sha256, size_bytes = _write_seed_archive(tmp_path, "2026-12-05_06")
    manifest_dir = tmp_path / "data/metadata/phase_manifests"
    materialization_dir = tmp_path / "data/metadata/materialization"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    materialization_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": "stage1_phase_manifest_v1",
        "version": 1,
        "scope": "research",
        "requested_start_hour": "2026-12-05_06",
        "requested_end_hour": "2026-12-05_06",
        "requested_hour_count": 1,
        "archives": [
            {
                "provider": "shrine_replay",
                "hour": "2026-12-05_06",
                "path": rel,
                "status": "verified",
                "source": "downloaded",
                "sha256": sha256,
                "size_bytes": size_bytes,
            }
        ],
    }
    (manifest_dir / "manifest_meta_window.json").write_text(json.dumps(manifest))
    metadata = {
        "schema_version": "stage1_materialization_phase_v1_2",
        "scope": "research",
        "phase_manifest_path": "data/metadata/phase_manifests/manifest_meta_window.json",
        "hours": [{"hour": "2026-12-05_06", "status": "downloaded", "path": rel}],
    }
    metadata_path = materialization_dir / "phase_meta_window.json"
    metadata_path.write_text(json.dumps(metadata))
    with pytest.raises(ValueError, match="missing required start_hour"):
        module.load_materialized_phase_hours(tmp_path)
    # A start hour without a count is also insufficient.
    metadata["start_hour"] = "2026-12-05_06"
    metadata_path.write_text(json.dumps(metadata))
    with pytest.raises(ValueError, match="missing required hour_count"):
        module.load_materialized_phase_hours(tmp_path)


def test_manifest_and_metadata_require_explicit_schema_versions(tmp_path):
    module = _load_script("materialize_stage1")
    rel, sha256, size_bytes = _write_seed_archive(tmp_path, "2026-12-05_06")
    manifest_dir = tmp_path / "data/metadata/phase_manifests"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "version": 1,
        "scope": "research",
        "requested_start_hour": "2026-12-05_06",
        "requested_hour_count": 1,
        "archives": [
            {
                "provider": "shrine_replay",
                "hour": "2026-12-05_06",
                "path": rel,
                "status": "verified",
                "source": "downloaded",
                "sha256": sha256,
                "size_bytes": size_bytes,
            }
        ],
    }
    (manifest_dir / "manifest_legacy.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="schema_version"):
        module.load_materialized_phase_hours(tmp_path)
    manifest["schema_version"] = "stage1_phase_manifest_v1"
    (manifest_dir / "manifest_legacy.json").write_text(json.dumps(manifest))
    materialization_dir = tmp_path / "data/metadata/materialization"
    materialization_dir.mkdir(parents=True, exist_ok=True)
    metadata = {
        "scope": "research",
        "phase_manifest_path": "data/metadata/phase_manifests/manifest_legacy.json",
        "start_hour": "2026-12-05_06",
        "hour_count": 1,
        "hours": [{"hour": "2026-12-05_06", "status": "downloaded", "path": rel}],
    }
    (materialization_dir / "phase_legacy.json").write_text(json.dumps(metadata))
    with pytest.raises(ValueError, match="schema_version"):
        module.load_materialized_phase_hours(tmp_path)


def test_cross_hour_canonical_duplicate_is_deduplicated_before_candles(tmp_path):
    pool = address("dedup-hour-pool")
    mint = address("dedup-hour-mint")
    event = trade_event(
        sig=signature("dedup-hour-trade"),
        block=106,
        tx_index=1,
        pool=pool,
        mint=mint,
        timestamp=H1_START + 300,
        local_timestamp=(H1_START + 300) * 1000,
        extra={"timestamp": None},
    )
    # The same unlocalized quarantined event is repeated in both archive hours.
    path1, path2 = _normalize_two_hours(tmp_path, [event], [event])
    candles, diagnostics = generate_1m_candles_with_diagnostics(
        [path1, path2],
        window_start_epoch=H1_START,
        window_end_epoch=H2_START + 3600,
        covered_hour_starts=[H1_START, H2_START],
    )
    pool_rows = [row for row in candles if row["pool"] == pool]
    hour1 = [row for row in pool_rows if row["bucket_start_epoch"] < H2_START]
    hour2 = [row for row in pool_rows if row["bucket_start_epoch"] >= H2_START]
    assert {row["status"] for row in hour1} == {DataStatus.MISSING.value}
    assert {row["missing_reason"] for row in hour1} == {
        "unlocalized_quarantine_event"
    }
    assert {row["status"] for row in hour2} == {DataStatus.NO_TRADE.value}
    assert diagnostics["unlocalized_quarantine_event_count"] == 1
    assert [
        row["hour"] for row in diagnostics["unlocalized_affected_pool_hours"]
    ] == [H1]


def test_duplicate_swap_identity_across_hours_fails_closed(tmp_path):
    pool = address("cross-hour-duplicate-pool")
    mint = address("cross-hour-duplicate-mint")
    shared_sig = signature("cross-hour-duplicate")
    hour1_event = trade_event(
        sig=shared_sig,
        block=200,
        tx_index=1,
        ix_index=1,
        inner_index=0,
        timestamp=H1_START + 300,
        local_timestamp=(H1_START + 300) * 1000,
        pool=pool,
        mint=mint,
        quote_raw=1_000_000_000,
    )
    hour2_event = trade_event(
        sig=shared_sig,
        block=201,
        tx_index=1,
        ix_index=1,
        inner_index=0,
        timestamp=H2_START + 300,
        local_timestamp=(H2_START + 300) * 1000,
        pool=pool,
        mint=mint,
        quote_raw=2_000_000_000,
    )
    path1, path2 = _normalize_two_hours(
        tmp_path, [hour1_event], [hour2_event], name="cross_dup"
    )
    candles = generate_1m_candles(
        [path1, path2],
        window_start_epoch=H1_START,
        window_end_epoch=H2_START + 3600,
        covered_hour_starts=[H1_START, H2_START],
    )
    pool_rows = [row for row in candles if row["pool"] == pool]
    missing = [row for row in pool_rows if row["status"] == DataStatus.MISSING.value]
    assert [row["bucket_start_epoch"] for row in missing] == [
        H1_START + 300,
        H2_START + 300,
    ]
    for row in missing:
        assert row["missing_reason"] == "quarantined_or_invalid_trade_event"
        assert "duplicate_swap_identity" in row["missing_reasons"]


def test_run_candles_phase_writes_versioned_hour_reports_with_continuous_carry(
    tmp_path,
):
    pipeline = _load_script("run_stage1")
    root = tmp_path / "phase_root"
    pool = address("phase-cli-pool")
    mint = address("phase-cli-mint")
    other_pool = address("phase-cli-other-pool")
    other_mint = address("phase-cli-other-mint")
    rows1 = _creation_events(pool=pool, mint=mint, timestamp=H1_START)
    rows1.append(
        trade_event(
            sig=signature("phase-cli-trade-1"),
            block=101,
            tx_index=1,
            pool=pool,
            mint=mint,
            timestamp=H1_START + 45 * 60,
            quote_raw=4_000_000_000,
        )
    )
    rows2 = [
        trade_event(
            sig=signature("phase-cli-trade-2"),
            block=102,
            tx_index=1,
            pool=other_pool,
            mint=other_mint,
            timestamp=H2_START + 60,
            quote_raw=1_000_000_000,
        )
    ]
    write_raw_rows(root / "data/raw/shrine" / f"{H1}.jsonl.zst", rows1)
    write_raw_rows(root / "data/raw/shrine" / f"{H2}.jsonl.zst", rows2)
    pipeline.run_normalize_hour(root, H1)
    pipeline.run_normalize_hour(root, H2)
    result = pipeline.run_candles_phase(root, [H1, H2], max_workers=1)
    assert set(result["reports"]) == {H1, H2}
    assert result["phase"]["continuous_carry_across_hours"] is True
    assert (
        root / "data/reports/stage1_v1_2" / f"{H1}.candles.json"
    ).exists()
    assert (
        root / "data/candles/stage1_v1_2" / f"{H2}.1m.jsonl.zst"
    ).exists()
    report2 = result["reports"][H2]
    assert report2["data_quality"]["pools_with_first_observed_hour"] >= 2
    from memecoin_research.data.io import iter_zstd_json

    hour1_rows = [
        row
        for _, row in iter_zstd_json(
            root / "data/candles/stage1_v1_2" / f"{H1}.1m.jsonl.zst"
        )
        if row["pool"] == pool
    ]
    hour2_rows = [
        row
        for _, row in iter_zstd_json(
            root / "data/candles/stage1_v1_2" / f"{H2}.1m.jsonl.zst"
        )
        if row["pool"] == pool
    ]
    assert len(hour1_rows) == 60
    assert len(hour2_rows) == 60
    valid_row = next(
        row for row in hour1_rows if row["status"] == DataStatus.VALID.value
    )
    assert valid_row["bucket_start_epoch"] == H1_START + 45 * 60
    valid_close = valid_row["close"]
    assert hour1_rows[-1]["status"] == DataStatus.NO_TRADE.value
    assert hour1_rows[-1]["close"] == pytest.approx(valid_close)
    assert {row["status"] for row in hour2_rows} == {DataStatus.NO_TRADE.value}
    assert all(row["open"] == pytest.approx(valid_close) for row in hour2_rows)
    assert all(row["close"] == pytest.approx(valid_close) for row in hour2_rows)
    assert report2["intervals"]["5m"]["validation"]["no_trade_carries_previous_valid_close"]
    assert report2["intervals"]["15m"]["validation"]["all_statuses_allowed"]
    phase_report_path = Path(result["phase_report_path"])
    assert phase_report_path.exists()
    assert phase_report_path.name == f"phase_candles_{H1}_{H2}_2h.json"
    phase_report = json.loads(phase_report_path.read_text())
    assert phase_report["schema_version"] == "stage1_candles_phase_v1_2"
    assert phase_report["validation"]["hour_count"] == 2
    assert phase_report["validation"]["all_hour_reports_present"] is True
    assert phase_report["validation"]["all_interval_validations_passed"] is True
    assert phase_report["phase"]["continuous_carry_across_hours"] is True
    assert set(phase_report["hours"]) == {H1, H2}
    assert phase_report["aggregate"]["1m"]["rows"] > 0


def test_streaming_candle_writer_matches_full_hour_candle_outputs(tmp_path):
    pipeline = _load_script("run_stage1")
    root = tmp_path / "phase_stream_equivalence"
    pool = address("phase-stream-pool")
    mint = address("phase-stream-mint")
    other_pool = address("phase-stream-other-pool")
    other_mint = address("phase-stream-other-mint")
    rows1 = _creation_events(pool=pool, mint=mint, timestamp=H1_START)
    rows1.append(
        trade_event(
            sig=signature("phase-stream-trade-1"),
            block=101,
            tx_index=1,
            pool=pool,
            mint=mint,
            timestamp=H1_START + 45 * 60,
            quote_raw=4_000_000_000,
        )
    )
    rows1.append(
        trade_event(
            sig=signature("phase-stream-invalid"),
            block=101,
            tx_index=2,
            pool=pool,
            mint=mint,
            timestamp=H1_START + 59 * 60 + 27,
            quote_raw=0,
        )
    )
    rows2 = [
        trade_event(
            sig=signature("phase-stream-trade-2"),
            block=102,
            tx_index=1,
            pool=other_pool,
            mint=other_mint,
            timestamp=H2_START + 60,
            quote_raw=1_000_000_000,
        )
    ]
    write_raw_rows(root / "data/raw/shrine" / f"{H1}.jsonl.zst", rows1)
    write_raw_rows(root / "data/raw/shrine" / f"{H2}.jsonl.zst", rows2)
    pipeline.run_normalize_hour(root, H1)
    pipeline.run_normalize_hour(root, H2)

    pipeline.run_candles_phase(
        root, [H1, H2], max_workers=1, stream_candles=False
    )
    tracked = []
    for hour in (H1, H2):
        reports_dir = root / "data/reports/stage1_v1_2"
        tracked.extend(
            [
                root / "data/candles/stage1_v1_2" / f"{hour}.1m.jsonl.zst",
                root / "data/candles/stage1_v1_2" / f"{hour}.5m.jsonl.zst",
                root / "data/candles/stage1_v1_2" / f"{hour}.15m.jsonl.zst",
                reports_dir / f"{hour}.candles.json",
            ]
        )
    tracked.append(
        root / "data/reports/stage1_v1_2" / f"phase_candles_{H1}_{H2}_2h.json"
    )
    baseline = {path: path.read_bytes() for path in tracked}

    pipeline.run_candles_phase(
        root,
        [H1, H2],
        max_workers=1,
        stream_candles=True,
        pool_chunk_size=1,
    )
    for path in tracked:
        assert path.read_bytes() == baseline[path], path.name


def test_resume_phase_candles_from_reused_staging_matches_full_phase(tmp_path):
    pool = address("phase-resume-pool")
    mint = address("phase-resume-mint")
    later_pool = address("phase-resume-later-pool")
    later_mint = address("phase-resume-later-mint")
    rows1 = _creation_events(pool=pool, mint=mint, timestamp=H1_START)
    rows1.append(
        trade_event(
            sig=signature("phase-resume-trade-1"),
            block=101,
            tx_index=1,
            pool=pool,
            mint=mint,
            timestamp=H1_START + 45 * 60,
            quote_raw=4_000_000_000,
        )
    )
    rows2 = [
        trade_event(
            sig=signature("phase-resume-trade-2"),
            block=102,
            tx_index=1,
            pool=later_pool,
            mint=later_mint,
            timestamp=H2_START + 5 * 60,
            quote_raw=1_000_000_000,
        )
    ]
    path1, path2 = _normalize_two_hours(tmp_path, rows1, rows2, name="phase_resume")

    def collect(chunks: dict[int, list[dict]]) -> dict:
        return {
            "on_hour_start": lambda _hour, _quality: None,
            "on_hour_chunk": lambda hour, rows: chunks.setdefault(hour, []).extend(rows),
            "on_hour_end": lambda _hour: None,
        }

    full_chunks: dict[int, list[dict]] = {}
    generate_phase_candles(
        [path1, path2],
        window_start_epoch=H1_START,
        window_end_epoch=H2_START + 3600,
        covered_hour_starts=[H1_START, H2_START],
        max_workers=1,
        pool_chunk_size=1,
        **collect(full_chunks),
    )
    carry = {}
    for row in full_chunks[H1_START]:
        carry[row["pool"]] = row["close"]

    from memecoin_research.data.candles import _stage_hour_worker

    stage_root = tmp_path / "reused_stage"
    run_dir = stage_root / "run-existing"
    run_dir.mkdir(parents=True)
    for path, hour_start in ((path1, H1_START), (path2, H2_START)):
        _stage_hour_worker(
            (
                str(path),
                str(run_dir / f"meta_{hour_start}.pkl"),
                str(run_dir / f"swaps_{hour_start}.pkl"),
                None,
                H1_START,
                H2_START + 3600,
            )
        )

    resumed_chunks: dict[int, list[dict]] = {}
    generate_phase_candles(
        [path1, path2],
        window_start_epoch=H1_START,
        window_end_epoch=H2_START + 3600,
        covered_hour_starts=[H1_START, H2_START],
        staging_dir=stage_root,
        reuse_staging_run_dir=run_dir,
        resume_from_hour_start=H2_START,
        initial_carry_state=carry,
        max_workers=1,
        pool_chunk_size=1,
        **collect(resumed_chunks),
    )
    assert set(resumed_chunks) == {H2_START}
    assert resumed_chunks[H2_START] == full_chunks[H2_START]


def test_unlocalized_quarantined_non_trade_pumpswap_event_adds_coverage(tmp_path):
    pool = address("unlocalized-other-action-pool")
    mint = address("unlocalized-other-action-mint")
    local_only_time = (H2_START + 5 * 60) * 1000
    first = trade_event(
        sig=signature("unlocalized-other-action"),
        action="collectFee",
        block=150,
        tx_index=1,
        ix_index=1,
        inner_index=0,
        pool=pool,
        mint=mint,
        quote_raw=1_000_000_000,
        local_timestamp=local_only_time,
        extra={"timestamp": None},
    )
    second = trade_event(
        sig=signature("unlocalized-other-action"),
        action="collectFee",
        block=150,
        tx_index=1,
        ix_index=1,
        inner_index=0,
        pool=pool,
        mint=mint,
        quote_raw=2_000_000_000,
        local_timestamp=local_only_time,
        extra={"timestamp": None},
    )
    _, path1, rows = normalize_events(
        tmp_path, [first, second], hour=H1, name="unlocalized_other_action"
    )
    assert {row["disposition"] for row in rows} == {"quarantined"}
    assert all("same_identity_different_payload" in row["quarantine_reasons"] for row in rows)
    assert all(row["timestamp"] is None for row in rows)
    candles, diagnostics = generate_1m_candles_with_diagnostics(
        [path1],
        window_start_epoch=H1_START,
        window_end_epoch=H2_START,
        covered_hour_starts=[H1_START],
    )
    pool_rows = [row for row in candles if row["pool"] == pool]
    assert len(pool_rows) == 60
    assert {row["status"] for row in pool_rows} == {DataStatus.MISSING.value}
    assert {row["missing_reason"] for row in pool_rows} == {
        "unlocalized_quarantine_event"
    }
    assert diagnostics["unlocalized_quarantine_event_count"] == 2
    assert diagnostics["unlocalized_affected_pool_hours"][0]["pool"] == pool


def test_non_wsol_and_invalid_quote_events_do_not_create_ghost_wsol_pools(
    tmp_path,
):
    wsol_pool = address("ghost-test-wsol-pool")
    wsol_mint = address("ghost-test-wsol-mint")
    non_wsol_pool = address("ghost-test-non-wsol-pool")
    non_wsol_mint = address("ghost-test-non-wsol-mint")
    quarantined_non_wsol_pool = address("ghost-test-q-non-wsol-pool")
    quarantined_non_wsol_mint = address("ghost-test-q-non-wsol-mint")
    unknown_quote_pool = address("ghost-test-unknown-quote-pool")
    unknown_quote_mint = address("ghost-test-unknown-quote-mint")
    pending_pool = address("ghost-test-pending-pool")
    pending_mint = address("ghost-test-pending-mint")

    rows = [
        trade_event(
            sig=signature("ghost-wsol"),
            pool=wsol_pool,
            mint=wsol_mint,
            timestamp=H1_START + 300,
        ),
        trade_event(
            sig=signature("ghost-non-wsol"),
            pool=non_wsol_pool,
            mint=non_wsol_mint,
            timestamp=H1_START + 360,
            quote_mint=OTHER_QUOTE,
        ),
        trade_event(
            sig=signature("ghost-q-non-wsol"),
            pool=quarantined_non_wsol_pool,
            mint=quarantined_non_wsol_mint,
            timestamp=H1_START + 420,
            quote_mint=OTHER_QUOTE,
            quote_raw=0,
        ),
        trade_event(
            sig=signature("ghost-unknown-quote"),
            pool=unknown_quote_pool,
            mint=unknown_quote_mint,
            timestamp=H1_START + 480,
            quote_mint="",
        ),
        # The invalid-quote event appears before the first valid event for its
        # pool; it must still invalidate the minute once the pool is known.
        trade_event(
            sig=signature("ghost-pending-invalid"),
            pool=pending_pool,
            mint=pending_mint,
            timestamp=H1_START + 120,
            quote_mint="",
        ),
        trade_event(
            sig=signature("ghost-pending-valid"),
            pool=pending_pool,
            mint=pending_mint,
            timestamp=H1_START + 600,
        ),
    ]
    _, path1, normalized = normalize_events(
        tmp_path, rows, hour=H1, name="ghost_pools"
    )
    by_sig = {row["signature"]: row for row in normalized}
    assert by_sig[signature("ghost-non-wsol")]["disposition"] == "scope_excluded"
    assert by_sig[signature("ghost-q-non-wsol")]["disposition"] == "scope_excluded"
    assert by_sig[signature("ghost-unknown-quote")]["disposition"] == "quarantined"
    assert by_sig[signature("ghost-pending-invalid")]["disposition"] == "quarantined"

    candles, diagnostics = generate_1m_candles_with_diagnostics(
        [path1],
        window_start_epoch=H1_START,
        window_end_epoch=H2_START,
        covered_hour_starts=[H1_START],
    )
    pools = {row["pool"] for row in candles}
    assert pools == {wsol_pool, pending_pool}
    assert diagnostics["pool_universe_size"] == 2
    for ghost_pool in (
        non_wsol_pool,
        quarantined_non_wsol_pool,
        unknown_quote_pool,
    ):
        assert ghost_pool not in pools
    pending_rows = [
        row for row in candles if row["pool"] == pending_pool
    ]
    by_bucket = {row["bucket_start_epoch"]: row for row in pending_rows}
    invalid_row = by_bucket[H1_START + 120]
    assert invalid_row["status"] == DataStatus.MISSING.value
    assert "invalid_or_missing_quote_trade_event" in invalid_row["missing_reasons"]
    valid_row = by_bucket[H1_START + 600]
    assert valid_row["status"] == DataStatus.VALID.value
    assert by_bucket[H1_START + 600]["quote_mint"] == WSOL


def test_unlocalized_unknown_quote_event_resolves_when_pool_known_later(tmp_path):
    pool = address("unlocalized-later-pool")
    mint = address("unlocalized-later-mint")
    rows = [
        trade_event(
            sig=signature("unlocalized-later-invalid"),
            pool=pool,
            mint=mint,
            timestamp=H1_START + 120,
            quote_mint="",
            extra={"timestamp": None},
        ),
        trade_event(
            sig=signature("unlocalized-later-valid"),
            pool=pool,
            mint=mint,
            timestamp=H1_START + 300,
        ),
    ]
    _, path1, normalized = normalize_events(
        tmp_path, rows, hour=H1, name="unlocalized_later"
    )
    assert all(row["disposition"] == "quarantined" for row in normalized[:1])
    candles, diagnostics = generate_1m_candles_with_diagnostics(
        [path1],
        window_start_epoch=H1_START,
        window_end_epoch=H2_START,
        covered_hour_starts=[H1_START],
    )
    pool_rows = [row for row in candles if row["pool"] == pool]
    assert len(pool_rows) == 60
    assert {row["status"] for row in pool_rows} == {DataStatus.MISSING.value}
    assert {row["missing_reason"] for row in pool_rows} == {
        "unlocalized_quarantine_event"
    }
    assert diagnostics["unlocalized_quarantine_event_count"] == 1


def test_phase_derived_intervals_and_cross_hour_missing_boundary(tmp_path):
    carry_pool = address("phase-derived-carry-pool")
    carry_mint = address("phase-derived-carry-mint")
    broke_pool = address("phase-derived-broke-pool")
    broke_mint = address("phase-derived-broke-mint")
    rows1 = _creation_events(pool=carry_pool, mint=carry_mint, timestamp=H1_START)
    rows1.append(
        trade_event(
            sig=signature("phase-derived-carry-trade"),
            block=101,
            tx_index=1,
            pool=carry_pool,
            mint=carry_mint,
            timestamp=H1_START + 45 * 60 + 5,
            quote_raw=4_000_000_000,
        )
    )
    rows1.append(
        trade_event(
            sig=signature("phase-derived-broke-valid"),
            block=101,
            tx_index=2,
            pool=broke_pool,
            mint=broke_mint,
            timestamp=H1_START + 10 * 60,
            quote_raw=2_000_000_000,
        )
    )
    rows1.append(
        trade_event(
            sig=signature("phase-derived-broke-invalid"),
            block=101,
            tx_index=3,
            pool=broke_pool,
            mint=broke_mint,
            timestamp=H1_START + 59 * 60 + 27,
            quote_raw=0,
        )
    )
    path1, path2 = _normalize_two_hours(tmp_path, rows1, [], name="phase_derived")
    hour_rows: dict[int, list[dict]] = {}

    def on_hour(hour_start, candles, data_quality):
        hour_rows[hour_start] = candles

    diagnostics = generate_phase_candles(
        [path1, path2],
        window_start_epoch=H1_START,
        window_end_epoch=H2_START + 3600,
        covered_hour_starts=[H1_START, H2_START],
        max_workers=1,
        on_hour=on_hour,
    )
    assert diagnostics["pool_universe_size"] >= 2
    h1 = hour_rows[H1_START]
    h2 = hour_rows[H2_START]
    carry_h1_valid = next(
        row
        for row in h1
        if row["pool"] == carry_pool and row["status"] == DataStatus.VALID.value
    )
    carry_close = carry_h1_valid["close"]
    h1_5m = derive_candles(h1, factor=5)
    h2_5m = derive_candles(h2, factor=5)
    h2_15m = derive_candles(h2, factor=15)
    for derived in (h2_5m, h2_15m):
        carry_rows = [row for row in derived if row["pool"] == carry_pool]
        assert carry_rows
        assert {row["status"] for row in carry_rows} == {DataStatus.NO_TRADE.value}
        assert all(row["open"] == pytest.approx(carry_close) for row in carry_rows)
        assert all(row["close"] == pytest.approx(carry_close) for row in carry_rows)

    broke_h1_5m = {
        row["bucket_start_epoch"]: row
        for row in h1_5m
        if row["pool"] == broke_pool
    }
    assert broke_h1_5m[H1_START + 55 * 60]["status"] == DataStatus.MISSING.value
    h1_15m = derive_candles(h1, factor=15)
    broke_h1_15m = {
        row["bucket_start_epoch"]: row
        for row in h1_15m
        if row["pool"] == broke_pool
    }
    assert broke_h1_15m[H1_START + 45 * 60]["status"] == DataStatus.MISSING.value
    broke_h2_5m = next(
        row
        for row in h2_5m
        if row["pool"] == broke_pool
        and row["bucket_start_epoch"] == H2_START
    )
    broke_h2_15m = next(
        row
        for row in h2_15m
        if row["pool"] == broke_pool
        and row["bucket_start_epoch"] == H2_START
    )
    assert broke_h2_5m["status"] == DataStatus.NO_TRADE.value
    assert broke_h2_5m["open"] is None
    assert broke_h2_5m["close"] is None
    assert broke_h2_15m["status"] == DataStatus.NO_TRADE.value
    assert broke_h2_15m["open"] is None
    assert broke_h2_15m["close"] is None


def test_phase_unlocalized_unknown_quote_resolves_across_hours(tmp_path):
    pool = address("cross-hour-unlocalized-pool")
    mint = address("cross-hour-unlocalized-mint")
    rows1 = [
        trade_event(
            sig=signature("cross-hour-unlocalized-invalid"),
            pool=pool,
            mint=mint,
            timestamp=H1_START + 120,
            quote_mint="",
            extra={"timestamp": None},
        )
    ]
    rows2 = [
        trade_event(
            sig=signature("cross-hour-unlocalized-valid"),
            block=102,
            tx_index=1,
            pool=pool,
            mint=mint,
            timestamp=H2_START + 300,
        )
    ]
    path1, path2 = _normalize_two_hours(
        tmp_path, rows1, rows2, name="phase_unlocalized_later"
    )
    hour_rows: dict[int, list[dict]] = {}

    def on_hour(hour_start, candles, data_quality):
        hour_rows[hour_start] = candles

    diagnostics = generate_phase_candles(
        [path1, path2],
        window_start_epoch=H1_START,
        window_end_epoch=H2_START + 3600,
        covered_hour_starts=[H1_START, H2_START],
        max_workers=1,
        on_hour=on_hour,
    )
    h1_pool = [row for row in hour_rows[H1_START] if row["pool"] == pool]
    assert len(h1_pool) == 60
    assert {row["status"] for row in h1_pool} == {DataStatus.MISSING.value}
    assert {row["missing_reason"] for row in h1_pool} == {
        "unlocalized_quarantine_event"
    }
    h2_pool = [row for row in hour_rows[H2_START] if row["pool"] == pool]
    valid = [row for row in h2_pool if row["status"] == DataStatus.VALID.value]
    assert len(valid) == 1
    assert valid[0]["bucket_start_epoch"] == H2_START + 300
    assert diagnostics["unlocalized_quarantine_event_count"] == 1


def test_compare_phase_candle_versions_reports_row_and_pool_deltas(tmp_path):
    module = _load_script("compare_phase_candle_versions")
    for version, rows, pools, sha in (
        ("stage1_v1_1", 60, 1, "a" * 64),
        ("stage1_v1_2", 120, 2, "b" * 64),
    ):
        report_dir = tmp_path / "data/reports" / version
        report_dir.mkdir(parents=True, exist_ok=True)
        report = {
            "schema_version": "stage1_candles_v1_1"
            if version == "stage1_v1_1"
            else "stage1_candles_v1_2",
            "intervals": {
                interval: {
                    "sha256": sha,
                    "summary": {
                        "rows": rows,
                        "pools": pools,
                        "by_status": {"no_trade": rows},
                    },
                }
                for interval in ("1m", "5m", "15m")
            },
            "data_quality": {},
        }
        (report_dir / f"{H1}.candles.json").write_text(json.dumps(report))
    comparison = module.compare_versions(
        tmp_path,
        hours=[H1],
        old_version="stage1_v1_1",
        new_version="stage1_v1_2",
    )
    assert comparison["changed_artifacts"] == 3
    assert comparison["aggregate"]["1m"]["old"]["rows"] == 60
    assert comparison["aggregate"]["1m"]["new"]["rows"] == 120
    assert comparison["aggregate"]["1m"]["row_delta"] == 60
    assert comparison["by_hour"][H1]["intervals"]["5m"]["pool_delta"] == 1

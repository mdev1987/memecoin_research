from __future__ import annotations

from helpers import (
    HOUR_LABEL,
    HOUR_START,
    address,
    create_pool_event,
    migrate_event,
    signature,
    trade_event,
    write_raw_rows,
)

from memecoin_research.data.migrations import (
    analyze_migration_decisions,
    collect_candidates,
)
from memecoin_research.data.normalize import normalize_shrine_hour


def test_repeated_normalization_and_reports_are_deterministic(tmp_path):
    pool = address("deterministic-pool")
    mint = address("deterministic-mint")
    base_ts = HOUR_START + 50
    sig_m = signature("deterministic-migration")
    create_pool = create_pool_event(
        sig=sig_m,
        block=700,
        tx_index=1,
        ix_index=1,
        inner_index=0,
        timestamp=base_ts,
        local_timestamp=base_ts * 1000,
        pool=pool,
        mint=mint,
    )
    migration = migrate_event(
        sig=sig_m,
        block=700,
        tx_index=1,
        ix_index=2,
        inner_index=0,
        timestamp=base_ts,
        local_timestamp=base_ts * 1000,
        mint=mint,
        to_pool=pool,
    )
    buy = trade_event(
        sig=signature("deterministic-buy"),
        action="buy",
        block=701,
        tx_index=1,
        timestamp=base_ts,
        local_timestamp=base_ts * 1000 + 100,
        pool=pool,
        mint=mint,
    )
    duplicate = dict(buy)
    duplicate["localTimestamp"] = buy["localTimestamp"] + 1
    quarantined = trade_event(
        sig=signature("deterministic-other-venue"),
        protocol="ORCA",
        pool=pool,
        mint=mint,
        timestamp=base_ts + 1,
        local_timestamp=(base_ts + 1) * 1000,
    )
    rows = [create_pool, migration, buy, duplicate, quarantined]
    raw_path = tmp_path / "raw.jsonl.zst"
    write_raw_rows(raw_path, rows)

    out_a = tmp_path / "a" / f"{HOUR_LABEL}.jsonl.zst"
    out_b = tmp_path / "b" / f"{HOUR_LABEL}.jsonl.zst"
    report_a = normalize_shrine_hour(raw_path, HOUR_LABEL, output_path=out_a)
    report_b = normalize_shrine_hour(raw_path, HOUR_LABEL, output_path=out_b)

    assert out_a.read_bytes() == out_b.read_bytes()
    assert report_a["normalized_file"]["sha256"] == report_b["normalized_file"]["sha256"]
    report_a_copy = {
        key: value for key, value in report_a.items() if key != "normalized_file"
    }
    report_b_copy = {
        key: value for key, value in report_b.items() if key != "normalized_file"
    }
    assert report_a_copy == report_b_copy
    assert (
        report_a["normalized_file"]["size_bytes"]
        == report_b["normalized_file"]["size_bytes"]
    )

    candidates_a = collect_candidates(out_a)
    candidates_b = collect_candidates(out_b)
    assert candidates_a == candidates_b
    decisions_a = analyze_migration_decisions(candidates_a)
    decisions_b = analyze_migration_decisions(candidates_b)
    assert decisions_a == decisions_b
    assert decisions_a["decisions"][0]["complete_gate"] is True

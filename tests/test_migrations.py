from __future__ import annotations

from helpers import (
    HOUR_LABEL,
    HOUR_START,
    OTHER_QUOTE,
    WSOL,
    address,
    breakdown_entry,
    create_pool_event,
    migrate_event,
    normalize_events,
    signature,
    trade_event,
)

from memecoin_research.data.migrations import (
    analyze_migration_decisions,
    collect_candidates,
)


def _analyze(tmp_path, rows, *, name, hour=HOUR_LABEL):
    _, normalized_path, _ = normalize_events(tmp_path, rows, hour=hour, name=name)
    candidates = collect_candidates(normalized_path)
    report = analyze_migration_decisions(candidates)
    return candidates, report, report["decisions"][0] if report["decisions"] else None


def _base_migration_events(*, sig, block=300, tx_index=7, pool, mint, timestamp):
    migration = migrate_event(
        sig=sig,
        block=block,
        tx_index=tx_index,
        ix_index=2,
        inner_index=0,
        timestamp=timestamp,
        local_timestamp=timestamp * 1000,
        mint=mint,
        to_pool=pool,
    )
    create_pool = create_pool_event(
        sig=sig,
        block=block,
        tx_index=tx_index,
        ix_index=1,
        inner_index=0,
        timestamp=timestamp,
        local_timestamp=timestamp * 1000,
        pool=pool,
        mint=mint,
        quote_reserve_raw=50_000_000_000,
    )
    return [create_pool, migration]


def test_duplicate_excluded_and_stream_order_selects_first_eligible_buy(tmp_path):
    pool = address("mig-pool")
    mint = address("mig-mint")
    base_ts = HOUR_START + 100
    sig_mig = signature("mig")
    events = _base_migration_events(
        sig=sig_mig, timestamp=base_ts, pool=pool, mint=mint
    )

    buy_stream_first = trade_event(
        sig=signature("buy-a"),
        action="buy",
        block=301,
        tx_index=1,
        timestamp=base_ts + 1,
        local_timestamp=base_ts * 1000 + 100,
        pool=pool,
        mint=mint,
        quote_raw=1_000_000_000,
    )
    buy_duplicate = dict(buy_stream_first)
    buy_duplicate["localTimestamp"] = buy_stream_first["localTimestamp"] + 1
    buy_earlier_timestamp_later_line = trade_event(
        sig=signature("buy-b"),
        action="buy",
        block=301,
        tx_index=2,
        timestamp=base_ts,
        local_timestamp=base_ts * 1000 + 50,
        pool=pool,
        mint=mint,
        quote_raw=1_000_000_000,
    )
    events.extend(
        [
            buy_stream_first,
            buy_duplicate,
            buy_earlier_timestamp_later_line,
        ]
    )

    candidates, report, decision = _analyze(tmp_path, events, name="stream_order")

    assert candidates["counts"]["canonical_unique_migrations"] == 1
    assert candidates["counts"]["canonical_unique_createPools"] == 1
    assert candidates["counts"]["canonical_unique_buy_candidates"] == 2
    assert candidates["counts"]["canonical_duplicate_migrations_excluded"] == 0
    assert candidates["counts"]["canonical_duplicate_createPools_excluded"] == 0
    assert (
        candidates["counts"]["canonical_duplicate_top_level_pumpswap_buys_excluded"]
        == 1
    )
    assert report["summary"]["createPool_match_exact_one"] == 1
    assert decision["createPool_match_status"] == "exact_one"
    assert decision["post_buy_count"] == 2
    assert decision["ambiguous_same_tx_buy_count"] == 0
    # Both stream line order and timestamp diagnostics start from line 3.
    assert decision["first_observed_buy"]["signature"] == signature("buy-a")
    assert decision["first_observed_buy"]["line"] == 3
    # Stream line order selects `buy-a` at line 3 even though `buy-b` at line 5
    # has an earlier chain timestamp and observation timestamp.
    assert decision["first_min_notional_buy"]["signature"] == signature("buy-a")
    assert decision["first_min_notional_buy"]["line"] == 3
    assert decision["first_min_notional_buy"]["chain_delta_ms"] == 1000
    assert decision["first_min_notional_buy"]["observation_delta_ms"] == 100
    assert decision["first_min_notional_buy"]["deadline_delta_ms"] == 100
    assert decision["first_min_notional_buy"]["complete_gate"] is True
    assert decision["first_qual_line_vs_chain_time_disagreement"] is True
    assert decision["first_qual_line_vs_observation_time_disagreement"] is True
    assert decision["complete_gate"] is True
    assert decision["eligible_with_buy_reserve_ge30"] is True
    assert decision["decision_rejection_reasons"] == []
    assert report["summary"]["complete_gate_accept"] == 1
    assert report["summary"]["first_qual_line_vs_chain_time_disagreement"] == 1
    assert report["summary"]["first_qual_line_vs_observation_time_disagreement"] == 1


def test_same_transaction_buy_requires_instruction_order_and_classifies_ambiguity(tmp_path):
    pool = address("same-tx-pool")
    mint = address("same-tx-mint")
    base_ts = HOUR_START + 200
    same_sig = signature("same-tx")

    def events_for_case(migration_ix, buy_ix):
        migration = migrate_event(
            sig=same_sig,
            block=400,
            tx_index=9,
            ix_index=migration_ix,
            inner_index=0 if migration_ix is not None else None,
            timestamp=base_ts,
            local_timestamp=base_ts * 1000,
            mint=mint,
            to_pool=pool,
        )
        create_pool = create_pool_event(
            sig=same_sig,
            block=400,
            tx_index=9,
            ix_index=1,
            inner_index=0,
            timestamp=base_ts,
            local_timestamp=base_ts * 1000,
            pool=pool,
            mint=mint,
        )
        buy = trade_event(
            sig=same_sig,
            action="buy",
            block=400,
            tx_index=9,
            ix_index=buy_ix,
            inner_index=0 if buy_ix is not None else None,
            timestamp=base_ts,
            local_timestamp=base_ts * 1000 + 50,
            pool=pool,
            mint=mint,
            breakdown=[
                breakdown_entry(
                    action="buy",
                    ix_index=buy_ix,
                    inner_index=0 if buy_ix is not None else None,
                )
            ],
        )
        return [create_pool, migration, buy]

    candidates, _, ambiguous = _analyze(
        tmp_path,
        events_for_case(2, None),
        name="same_tx_no_instruction_order",
    )
    assert ambiguous["post_buy_count"] == 0
    assert ambiguous["ambiguous_same_tx_buy_count"] == 0
    assert ambiguous["first_observed_buy"] is None
    assert ambiguous["first_min_notional_buy"] is None
    assert ambiguous["decision_rejection_reasons"] == ["no_valid_wsol_buy"]
    # Missing instruction identity quarantines the BUY row before candidates.
    assert candidates["counts"]["quarantined_or_invalid_buys_excluded"] == 1

    _, _, post_instruction = _analyze(
        tmp_path, events_for_case(2, 3), name="same_tx_post_instruction"
    )
    assert post_instruction["post_buy_count"] == 1
    assert post_instruction["ambiguous_same_tx_buy_count"] == 0
    assert post_instruction["first_min_notional_buy"] is not None
    assert post_instruction["complete_gate"] is True

    _, _, pre_instruction = _analyze(
        tmp_path, events_for_case(2, 1), name="same_tx_pre_instruction"
    )
    assert pre_instruction["post_buy_count"] == 0
    assert pre_instruction["pre_buy_count"] == 1
    assert pre_instruction["ambiguous_same_tx_buy_count"] == 0
    assert pre_instruction["first_min_notional_buy"] is None
    assert pre_instruction["decision_rejection_reasons"] == ["no_valid_wsol_buy"]

    overlap_events = events_for_case(2, 1)
    overlap_buy = overlap_events[2]
    overlap_buy["ixIndex"] = 1
    overlap_buy["innerIndex"] = 0
    overlap_buy["breakdown"] = [
        breakdown_entry(action="buy", ix_index=1, inner_index=0),
        breakdown_entry(action="buy", ix_index=3, inner_index=0),
    ]
    _, _, overlapping = _analyze(
        tmp_path, overlap_events, name="same_tx_overlap"
    )
    assert overlapping["ambiguous_same_tx_buy_count"] == 1
    assert overlapping["post_buy_count"] == 0
    assert overlapping["complete_gate"] is False


def test_createpool_join_and_opening_reserve_fail_closed_scenarios(tmp_path):
    pool = address("join-pool")
    mint = address("join-mint")
    other_mint = address("join-other-mint")
    base_ts = HOUR_START + 300
    buy = trade_event(
        sig=signature("join-buy"),
        action="buy",
        block=505,
        tx_index=1,
        timestamp=base_ts,
        local_timestamp=base_ts * 1000 + 100,
        pool=pool,
        mint=mint,
        quote_raw=1_000_000_000,
    )

    def migration(with_decoy=False):
        extra = (
            {
                "quoteMint": OTHER_QUOTE,
                "quoteInPool": 999.0,
                "quoteInPoolRaw": "999000000000",
            }
            if with_decoy
            else None
        )
        return migrate_event(
            sig=signature("join-sig"),
            block=500,
            tx_index=5,
            ix_index=2,
            inner_index=0,
            timestamp=base_ts,
            local_timestamp=base_ts * 1000,
            mint=mint,
            to_pool=pool,
            extra=extra,
        )

    def cp(**overrides):
        kwargs = {
            "sig": signature("join-sig"),
            "block": 500,
            "tx_index": 5,
            "ix_index": 1,
            "inner_index": 0,
            "timestamp": base_ts,
            "local_timestamp": base_ts * 1000,
            "pool": pool,
            "mint": mint,
            "quote_reserve_raw": 50_000_000_000,
        }
        kwargs.update(overrides)
        return create_pool_event(**kwargs)

    _, _, missing = _analyze(
        tmp_path, [migration(), buy], name="join_missing"
    )
    assert missing["createPool_match_status"] == "missing"
    assert missing["createPool_line"] is None
    assert missing["decision_rejection_reasons"] == ["createPool_missing"]
    assert missing["gate_ok"] is False
    assert missing["complete_gate"] is False

    _, report_ambiguous, ambiguous = _analyze(
        tmp_path,
        [cp(ix_index=1), cp(ix_index=3), migration(), buy],
        name="join_ambiguous",
    )
    assert ambiguous["createPool_match_status"] == "ambiguous_multiple"
    assert ambiguous["createPool_line"] is None
    assert ambiguous["decision_rejection_reasons"] == [
        "createPool_ambiguous_multiple"
    ]
    assert ambiguous["complete_gate"] is False
    assert report_ambiguous["summary"]["no_reliable_createPool_enrichment"] == 1

    _, _, mint_mismatch = _analyze(
        tmp_path,
        [cp(mint=other_mint), migration(), buy],
        name="join_mint_mismatch",
    )
    assert mint_mismatch["createPool_match_status"] == "mint_mismatch"
    assert mint_mismatch["decision_rejection_reasons"] == ["createPool_mint_mismatch"]
    assert mint_mismatch["complete_gate"] is False

    candidates_no_reserve, report_no_reserve, no_reserve = _analyze(
        tmp_path,
        [cp(quote_reserve_raw=0), migration(), buy],
        name="join_zero_reserve",
    )
    # Invalid opening reserves fail closed before candidate acceptance; no
    # opening reserve is ever inferred from later transactions.
    assert candidates_no_reserve["counts"]["invalid_createPools_excluded"] == 1
    assert no_reserve["createPool_match_status"] == "missing"
    assert no_reserve["createPool_line"] is None
    assert no_reserve["gate_opening_reserve_valid"] is False
    assert no_reserve["gate_ok"] is False
    assert no_reserve["complete_gate"] is False
    assert no_reserve["decision_rejection_reasons"] == ["createPool_missing"]
    assert (
        report_no_reserve["summary"]["invalid_createPool_rows_excluded"] == 1
    )

    _, report_non_wsol, non_wsol = _analyze(
        tmp_path,
        [cp(quote_mint=OTHER_QUOTE), migration(), buy],
        name="join_non_wsol",
    )
    assert non_wsol["createPool_match_status"] == "exact_one"
    assert non_wsol["quoteMint"] == OTHER_QUOTE
    assert non_wsol["gate_wsol"] is False
    assert non_wsol["gate_ok"] is False
    assert non_wsol["complete_gate"] is False
    assert "migration_gate_failed" in non_wsol["decision_rejection_reasons"]
    assert report_non_wsol["summary"]["gate_non_wsol"] == 1

    _, _, valid = _analyze(
        tmp_path,
        [cp(), migration(with_decoy=True), buy],
        name="join_valid",
    )
    assert valid["createPool_match_status"] == "exact_one"
    assert valid["createPool_line"] == 1
    # Migration enrichment reserves come from the unambiguous createPool join,
    # not from decoy fields on the migration row itself.
    assert valid["quoteMint"] == WSOL
    assert valid["opening_quoteInPoolRaw"] == 50_000_000_000
    assert valid["opening_quoteInPool_sol"] == 50.0
    assert valid["gate_wsol"] is True
    assert valid["gate_opening_reserve_valid"] is True
    assert valid["gate_opening_reserve_ge30"] is True
    assert valid["gate_ok"] is True
    assert valid["complete_gate"] is True


def test_duplicate_migration_and_createpool_rows_are_excluded_before_candidates(
    tmp_path,
):
    pool = address("dup-join-pool")
    mint = address("dup-join-mint")
    base_ts = HOUR_START + 350
    create_pool = create_pool_event(
        sig=signature("dup-join-sig"),
        block=550,
        tx_index=2,
        ix_index=1,
        inner_index=0,
        timestamp=base_ts,
        local_timestamp=base_ts * 1000,
        pool=pool,
        mint=mint,
    )
    duplicate_create_pool = dict(create_pool)
    duplicate_create_pool["localTimestamp"] = create_pool["localTimestamp"] + 10
    migration = migrate_event(
        sig=signature("dup-join-sig"),
        block=550,
        tx_index=2,
        ix_index=2,
        inner_index=0,
        timestamp=base_ts,
        local_timestamp=base_ts * 1000 + 5,
        mint=mint,
        to_pool=pool,
    )
    duplicate_migration = dict(migration)
    duplicate_migration["localTimestamp"] = migration["localTimestamp"] + 10
    buy = trade_event(
        sig=signature("dup-join-buy"),
        action="buy",
        block=551,
        tx_index=1,
        timestamp=base_ts,
        local_timestamp=base_ts * 1000 + 20,
        pool=pool,
        mint=mint,
    )
    candidates, report, decision = _analyze(
        tmp_path,
        [
            create_pool,
            duplicate_create_pool,
            migration,
            duplicate_migration,
            buy,
        ],
        name="duplicate_join_rows",
    )
    assert candidates["counts"]["canonical_unique_migrations"] == 1
    assert candidates["counts"]["canonical_unique_createPools"] == 1
    assert candidates["counts"]["canonical_unique_buy_candidates"] == 1
    assert candidates["counts"]["canonical_duplicate_migrations_excluded"] == 1
    assert candidates["counts"]["canonical_duplicate_createPools_excluded"] == 1
    assert decision["createPool_match_status"] == "exact_one"
    assert decision["complete_gate"] is True
    assert report["summary"]["duplicate_migration_rows_excluded"] == 1
    assert report["summary"]["duplicate_createPool_rows_excluded"] == 1


def test_migration_without_post_migration_wsol_buy_is_rejected(tmp_path):
    pool = address("no-buy-pool")
    mint = address("no-buy-mint")
    base_ts = HOUR_START + 400
    events = _base_migration_events(
        sig=signature("no-buy-sig"),
        timestamp=base_ts,
        pool=pool,
        mint=mint,
    )
    pre_buy = trade_event(
        sig=signature("pre-buy"),
        action="buy",
        block=100,
        tx_index=1,
        timestamp=base_ts - 10,
        local_timestamp=(base_ts - 10) * 1000,
        pool=pool,
        mint=mint,
    )
    # Put the pre-migration line before the migration events.
    events = [pre_buy, *events]
    _, _, decision = _analyze(tmp_path, events, name="no_post_buy")
    assert decision["createPool_match_status"] == "exact_one"
    assert decision["pre_buy_count"] == 1
    assert decision["post_buy_count"] == 0
    assert decision["decision_rejection_reasons"] == ["no_valid_wsol_buy"]
    assert decision["complete_gate"] is False

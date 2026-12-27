from __future__ import annotations

from helpers import (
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

from memecoin_research.data.migrations import collect_candidates


def _by_line(rows):
    return {row["source_line"]: row for row in rows}


def test_canonical_duplicate_ignores_transport_fields_and_excludes_candidates(tmp_path):
    original = trade_event(sig=signature("dup"), top_quote_raw=2_000_000_000)
    duplicate = dict(original)
    duplicate["localTimestamp"] = original["localTimestamp"] + 5_000
    duplicate["pub"] = 123
    duplicate["recv"] = 124
    report, normalized_path, rows = normalize_events(tmp_path, [original, duplicate])

    first, second = rows
    assert first["disposition"] == "accepted_research_trade"
    assert first["canonical_duplicate"] is False
    assert second["canonical_duplicate"] is True
    assert second["duplicate_of_line"] == 1
    assert second["disposition"] == "canonical_duplicate"
    assert "canonical_duplicate" in second["quarantine_reasons"]
    assert report["identity"]["canonical_duplicate_groups"] == 1
    assert report["identity"]["canonical_duplicate_extra_rows"] == 1
    assert report["counts"]["by_disposition"]["canonical_duplicate"] == 1

    trade = first["trade"]
    normalization = first["normalization"]
    # Raw and normalized values remain side by side and are not conflated.
    assert trade["top_level_quote_amount_raw"] == 2_000_000_000
    assert trade["top_level_quote_amount_sol"] == 2.0
    assert normalization["trader_quote_raw_signed_net"] == 1_000_000_000
    assert trade["normalized_notional_sol"] == 1.0
    assert normalization["entries"][0]["trader_quote_amount_raw"] == 1_000_000_000

    candidates = collect_candidates(normalized_path)
    assert candidates["counts"]["canonical_unique_buy_candidates"] == 1
    assert candidates["counts"]["canonical_duplicate_top_level_pumpswap_buys_excluded"] == 1


def test_signature_alone_is_not_canonical_identity_but_multiblock_conflict_is_quarantined(tmp_path):
    shared_sig = signature("same-tx")
    first = trade_event(
        sig=shared_sig,
        block=200,
        tx_index=5,
        ix_index=1,
        inner_index=0,
        timestamp=HOUR_START + 20,
        quote_raw=1_000_000_000,
    )
    second = trade_event(
        sig=shared_sig,
        block=200,
        tx_index=5,
        ix_index=1,
        inner_index=1,
        timestamp=HOUR_START + 20,
        quote_raw=2_000_000_000,
    )
    report, _, rows = normalize_events(tmp_path, [first, second], name="same_position")
    assert [row["canonical_duplicate"] for row in rows] == [False, False]
    assert len({row["canonical_id"] for row in rows}) == 2
    assert [row["disposition"] for row in rows] == [
        "accepted_research_trade",
        "accepted_research_trade",
    ]
    assert report["identity"]["same_signature_multiple_block_tx_signatures"] == 0

    other_block = trade_event(
        sig=shared_sig,
        block=201,
        tx_index=5,
        ix_index=1,
        inner_index=0,
        timestamp=HOUR_START + 21,
        quote_raw=3_000_000_000,
    )
    conflict_report, _, conflict_rows = normalize_events(
        tmp_path, [first, other_block], name="reorg_conflict"
    )
    assert [row["reorg_candidate"] for row in conflict_rows] == [True, True]
    assert [row["reorg_related"] for row in conflict_rows] == [True, True]
    assert [row["disposition"] for row in conflict_rows] == [
        "quarantined",
        "accepted_research_trade",
    ]
    assert conflict_rows[0]["reorg_resolution"] == "superseded_earlier_block"
    assert conflict_rows[1]["reorg_resolution"] == "retained_later_block"
    assert "same_signature_multiple_blocks" in conflict_rows[0]["quarantine_reasons"]
    assert conflict_rows[1]["quarantine_reasons"] == []
    assert conflict_report["identity"]["same_signature_multiple_block_tx_signatures"] == 1
    assert conflict_report["identity"]["reorg_related_rows"] == 2
    assert conflict_report["identity"]["reorg_quarantined_rows"] == 1
    assert conflict_report["identity"]["reorg_retained_rows"] == 1


def test_pumpswap_notional_classification_preserves_raw_and_normalized_fields(tmp_path):
    valid_buy = trade_event(
        sig=signature("buy"),
        action="buy",
        pool=address("pool-1"),
        mint=address("mint-1"),
        top_quote_raw=2_000_000_000,
    )
    valid_sell = trade_event(
        sig=signature("sell"),
        action="sell",
        pool=address("pool-2"),
        mint=address("mint-2"),
        quote_raw=1_500_000_000,
        top_quote_raw=3_000_000_000,
        timestamp=HOUR_START + 11,
    )
    action_mismatch = trade_event(
        sig=signature("mismatch"),
        action="sell",
        pool=address("pool-3"),
        mint=address("mint-3"),
        breakdown=[breakdown_entry(action="buy", ix_index=1, inner_index=0)],
        timestamp=HOUR_START + 12,
    )
    non_wsol = trade_event(
        sig=signature("non-wsol"),
        quote_mint=OTHER_QUOTE,
        pool=address("pool-4"),
        mint=address("mint-4"),
        timestamp=HOUR_START + 13,
    )
    zero_net = trade_event(
        sig=signature("zero-net"),
        pool=address("pool-5"),
        mint=address("mint-5"),
        breakdown=[
            breakdown_entry(action="buy", ix_index=1, inner_index=0),
            breakdown_entry(action="sell", ix_index=1, inner_index=1),
        ],
        timestamp=HOUR_START + 14,
    )
    invalid_amount = trade_event(
        sig=signature("invalid"),
        pool=address("pool-6"),
        mint=address("mint-6"),
        breakdown=[
            breakdown_entry(action="buy", ix_index=1, inner_index=0, quote_raw=0)
        ],
        timestamp=HOUR_START + 15,
    )
    report, _, rows = normalize_events(
        tmp_path,
        [valid_buy, valid_sell, action_mismatch, non_wsol, zero_net, invalid_amount],
    )
    by_sig = {row["signature"]: row for row in rows}

    buy = by_sig[valid_buy["signature"]]
    assert buy["disposition"] == "accepted_research_trade"
    assert buy["trade"]["side"] == "buy"
    assert buy["trade"]["normalized_notional_sol"] == 1.0
    assert buy["trade"]["top_level_quote_amount_sol"] == 2.0
    assert buy["trade"]["trader_quote_raw_abs"] == 1_000_000_000
    assert buy["trade"]["normalization_reasons"] == []
    assert buy["trade"]["pre_trade_quote_reserve_sol"] == 50.0
    assert buy["trade"]["reserve_convention"] == "pre_trade"

    sell = by_sig[valid_sell["signature"]]
    assert sell["disposition"] == "accepted_research_trade"
    assert sell["trade"]["side"] == "sell"
    assert sell["trade"]["normalized_notional_sol"] == 1.5
    assert sell["normalization"]["trader_quote_raw_signed_net"] == -1_500_000_000

    mismatch = by_sig[action_mismatch["signature"]]
    assert mismatch["disposition"] == "accepted_research_trade"
    assert mismatch["trade"]["side"] == "buy"
    assert "top_level_action_differs_from_normalized" in mismatch["warnings"]

    non_wsol_row = by_sig[non_wsol["signature"]]
    assert non_wsol_row["disposition"] == "scope_excluded"
    assert non_wsol_row["quarantine_reasons"] == ["unsupported_non_wsol_quote"]
    assert non_wsol_row["trade"]["top_level_quote_amount_sol"] is None
    assert non_wsol_row["trade"]["normalized_notional_sol"] is None

    zero_net_row = by_sig[zero_net["signature"]]
    assert zero_net_row["disposition"] == "accepted_research_trade"
    assert "zero_net_trader_quote" in zero_net_row["warnings"]
    assert zero_net_row["trade"]["side"] is None
    assert zero_net_row["trade"]["normalized_notional_sol"] is None
    assert zero_net_row["normalization"]["event_net_status"] == "zero_net_trader_quote"
    assert len(zero_net_row["swaps"]) == 2
    assert [swap["action"] for swap in zero_net_row["swaps"]] == ["buy", "sell"]

    invalid_row = by_sig[invalid_amount["signature"]]
    assert invalid_row["disposition"] == "quarantined"
    assert "invalid_breakdown_amount" in invalid_row["quarantine_reasons"]
    assert invalid_row["trade"]["normalized_notional_sol"] is None

    pumpswap = report["pumpswap"]
    assert pumpswap["normalization_status"]["ok"] == 4
    assert pumpswap["normalization_status"]["unsupported_non_wsol_quote"] == 1
    assert pumpswap["normalization_status"]["invalid_breakdown_amount"] == 1
    assert pumpswap["rows_with_zero_net"] == 1
    assert report["counts"]["by_warning"]["top_level_action_differs_from_normalized"] == 1
    assert report["counts"]["by_warning"]["zero_net_trader_quote"] == 1


def test_protocol_lanes_quarantine_and_raydium_action_classification(tmp_path):
    pool = address("lane-pool")
    mint = address("lane-mint")
    rows = [
        trade_event(
            sig=signature("orca"),
            protocol="ORCA",
            pool=pool,
            mint=mint,
            timestamp=HOUR_START + 20,
        ),
        trade_event(
            sig=signature("meteora"),
            protocol="METEORA",
            pool=pool,
            mint=mint,
            timestamp=HOUR_START + 21,
        ),
        trade_event(
            sig=signature("meteora-dbc"),
            protocol="METEORA_DBC",
            pool=pool,
            mint=mint,
            timestamp=HOUR_START + 22,
        ),
        trade_event(
            sig=signature("raydium-trade"),
            protocol="RAYDIUM",
            pool=pool,
            mint=mint,
            timestamp=HOUR_START + 23,
        ),
        {
            "protocol": "RAYDIUM",
            "action": "add",
            "signature": signature("raydium-add"),
            "block": 100,
            "txIndex": 3,
            "timestamp": HOUR_START + 24,
            "localTimestamp": (HOUR_START + 24) * 1000,
            "pool": pool,
            "mint": mint,
        },
        trade_event(
            sig=signature("pumpfun"),
            protocol="PUMPFUN",
            pool=pool,
            mint=mint,
            timestamp=HOUR_START + 25,
        ),
        create_pool_event(
            sig=signature("ref-create"),
            pool=pool,
            mint=mint,
            timestamp=HOUR_START + 26,
        ),
        migrate_event(
            sig=signature("ref-migrate"),
            mint=mint,
            to_pool=pool,
            timestamp=HOUR_START + 27,
        ),
    ]
    report, _, normalized = normalize_events(tmp_path, rows)
    by_sig = {row["signature"]: row for row in normalized}

    for key in ("orca", "meteora", "meteora-dbc"):
        row = by_sig[signature(key)]
        assert row["disposition"] == "quarantined"
        assert row["quarantine_reasons"] == ["protocol_quarantined_from_pumpswap_lane"]

    raydium_trade = by_sig[signature("raydium-trade")]
    assert raydium_trade["disposition"] == "scope_excluded"
    assert raydium_trade["quarantine_reasons"] == ["raydium_live_only_trade"]

    raydium_add = by_sig[signature("raydium-add")]
    assert raydium_add["disposition"] == "scope_excluded"
    assert raydium_add["quarantine_reasons"] == ["raydium_auxiliary_action"]

    pumpfun = by_sig[signature("pumpfun")]
    assert pumpfun["disposition"] == "scope_excluded"
    assert pumpfun["quarantine_reasons"] == ["outside_pumpswap_research_lane"]

    assert by_sig[signature("ref-create")]["disposition"] == "reference_action"
    assert by_sig[signature("ref-migrate")]["disposition"] == "reference_action"
    assert report["reference_actions"]["createPool"] == 1
    assert report["reference_actions"]["migrate_to_pumpswap"] == 1
    # RAYDIUM rows remain visible in the normalized audit output.
    assert len([row for row in normalized if row["protocol"] == "RAYDIUM"]) == 2


def test_outside_hour_timestamp_is_quarantined_and_missing_timestamp_rejected(tmp_path):
    outside = trade_event(
        sig=signature("outside"),
        timestamp=HOUR_START - 1,
    )
    missing_ts = trade_event(
        sig=signature("no-ts"),
        timestamp=HOUR_START + 20,
        extra={"timestamp": None},
    )
    report, _, rows = normalize_events(tmp_path, [outside, missing_ts])
    by_sig = {row["signature"]: row for row in rows}

    outside_row = by_sig[signature("outside")]
    assert outside_row["disposition"] == "quarantined"
    assert "chain_timestamp_outside_archive_hour" in outside_row["quarantine_reasons"]

    missing_row = by_sig[signature("no-ts")]
    assert missing_row["disposition"] == "quarantined"
    assert "missing_or_invalid_timestamp" in missing_row["quarantine_reasons"]
    assert report["timestamps"]["chain_timestamp_containment"]["before"] == 1


def test_malformed_rows_are_preserved_and_empty_signatures_count_each_row_once(tmp_path):
    event = trade_event(sig="", action="buy")
    duplicate = dict(event)
    duplicate["localTimestamp"] = event["localTimestamp"] + 100
    rows = [b"not-json", b"[1, 2, 3]", event, duplicate]
    report, _, normalized = normalize_events(tmp_path, rows)

    malformed = [row for row in normalized if row["disposition"] == "malformed"]
    assert len(malformed) == 2
    assert {tuple(row["quarantine_reasons"]) for row in malformed} == {
        ("malformed_json",),
        ("json_not_object",),
    }
    assert report["raw_archive"]["malformed_json_lines"] == 2
    assert report["raw_archive"]["lines"] == 4
    assert report["identity"]["signature"]["missing_or_empty"] == 2
    # Every normalized row is written, including malformed and duplicate rows.
    assert len(normalized) == 4
    assert report["counts"]["by_disposition"]["canonical_duplicate"] == 1
    assert WSOL == event["quoteMint"]

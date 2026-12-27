from __future__ import annotations

from helpers import (
    HOUR_LABEL,
    HOUR_START,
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

from memecoin_research.data.reconcile import reconcile_hour


def test_reconcile_reports_snapshot_differences_without_merging_sources(tmp_path):
    pool = address("recon-pool")
    mint = address("recon-mint")
    ns_pool = address("recon-nonwsol-pool")
    base_ts = HOUR_START + 500
    sig_m = signature("recon-migration")
    sig_b = signature("recon-buy")
    sig_ns = signature("recon-non-wsol")

    create_pool = create_pool_event(
        sig=sig_m,
        block=600,
        tx_index=1,
        ix_index=1,
        inner_index=0,
        timestamp=base_ts,
        local_timestamp=base_ts * 1000,
        pool=pool,
        mint=mint,
        quote_reserve_raw=50_000_000_000,
    )
    migration = migrate_event(
        sig=sig_m,
        block=600,
        tx_index=1,
        ix_index=2,
        inner_index=0,
        timestamp=base_ts,
        local_timestamp=base_ts * 1000,
        mint=mint,
        to_pool=pool,
    )
    buy = trade_event(
        sig=sig_b,
        action="buy",
        block=601,
        tx_index=2,
        timestamp=base_ts,
        local_timestamp=base_ts * 1000 + 50,
        pool=pool,
        mint=mint,
        quote_raw=1_000_000_000,
        top_quote_raw=3_000_000_000,
        quote_reserve_raw=50_000_000_000,
    )
    non_wsol = trade_event(
        sig=sig_ns,
        action="buy",
        block=602,
        tx_index=3,
        timestamp=base_ts,
        local_timestamp=base_ts * 1000 + 60,
        pool=ns_pool,
        mint=mint,
        quote_mint=OTHER_QUOTE,
    )
    _, normalized_path, normalized_rows = normalize_events(
        tmp_path,
        [create_pool, migration, buy, non_wsol],
        name="reconcile",
    )
    assert len(normalized_rows) == 4

    pumpapi_rows = [
        {
            "signature": sig_m,
            "action": "migrate",
            "pool": "pump-amm",
            "poolId": pool,
            "mint": mint,
            "quoteMint": WSOL,
            "block": 600,
            "txIndex": 1,
            "timestamp": base_ts * 1000,
            "localTimestamp": base_ts * 1000 + 1,
            "quoteInPool": 50.0,
            "tokensInPool": 50_000_000.0,
            "quoteAmount": 0.0,
            "tokenAmount": 0.0,
            "decimals": 6,
            "quoteDecimals": 9,
            "breakdown": [],
        },
        {
            "signature": sig_b,
            "action": "buy",
            "pool": "pump-amm",
            "poolId": pool,
            "mint": mint,
            "quoteMint": WSOL,
            "quoteAmount": 1.0,
            "tokenAmount": 1_000_000.0,
            # PumpAPI quoteInPool behaves as a post-trade/end-of-tx snapshot.
            "quoteInPool": 51.0,
            "tokensInPool": 49_000_000.0,
            "priceSol": 1e-6,
            "price": 1e-6,
            "block": 601,
            "txIndex": 2,
            "timestamp": base_ts * 1000 + 50,
            "localTimestamp": base_ts * 1000 + 60,
            "decimals": 6,
            "quoteDecimals": 9,
            "breakdown": [{"action": "buy", "quoteAmount": 1.0}],
        },
        {
            "signature": sig_ns,
            "action": "buy",
            "pool": "pump-amm",
            "poolId": ns_pool,
            "mint": mint,
            "quoteMint": OTHER_QUOTE,
            "quoteAmount": 2.0,
            "tokenAmount": 2_000_000.0,
            "quoteInPool": 10.0,
            "tokensInPool": 10_000_000.0,
            "priceSol": 1e-6,
            "price": 1e-6,
            "block": 602,
            "txIndex": 3,
            "timestamp": base_ts * 1000 + 60,
            "localTimestamp": base_ts * 1000 + 70,
            "decimals": 6,
            "quoteDecimals": 6,
            "breakdown": [{"action": "buy"}],
        },
    ]
    pumpapi_path = tmp_path / "pumpapi" / f"{HOUR_LABEL}.jsonl.zst"
    write_raw_rows(pumpapi_path, pumpapi_rows)

    report = reconcile_hour(normalized_path, pumpapi_path, HOUR_LABEL)

    assert report["providers"] == {
        "primary": "shrine",
        "comparison": "pumpapi",
        "merged": False,
        "note": (
            "Separate source rows and snapshots; no records merged and no "
            "missing reserves synthesized."
        ),
    }
    parity = report["pumpswap_trade_parity"]
    assert parity["match_status"] == {"matched_exact_sig_venue_pool": 2}
    assert parity["counts"]["matched_rows"] == 2
    assert parity["counts"]["matched_rows_pa_non_wsol_excluded"] == 1
    assert parity["counts"]["normalized_wsol_events_compared"] == 1
    assert parity["counts"]["normalized_wsol_near"] == 1
    assert parity["counts"].get("normalized_wsol_mismatch", 0) == 0
    # Top-level Shrine quote amount differs from PumpAPI (3.0 vs 1.0 SOL) and
    # is reported separately instead of being forced to match normalized parity.
    assert parity["counts"]["top_level_wsol_events_compared"] == 1
    assert parity["counts"]["top_level_wsol_mismatch"] == 1
    assert (
        parity["top_level_mismatch_examples"][0]["shrine_top_level_quote_sol"]
        == 3.0
    )
    assert parity["top_level_mismatch_examples"][0]["pa_notional_sol"] == 1.0
    assert "pre-trade" in parity["reserve_snapshot_convention"]

    layers = report["reconciliation_layers"]
    assert set(layers) == {
        "migration_decision_agreement",
        "field_level_differences",
        "numerical_discrepancies",
        "reserve_and_liquidity_discrepancies",
        "missing_or_unavailable_source_fields",
    }
    assert layers["migration_decision_agreement"]["decision_mismatches"] == 0
    assert layers["field_level_differences"]["normalized_action_mismatch_pa"] == 0
    assert (
        layers["reserve_and_liquidity_discrepancies"][
            "first_buy_reserve_matches_pa_post_trade_plus_notional"
        ]
        == 1
    )
    assert "shrine_only_trade_signatures" in layers["missing_or_unavailable_source_fields"]

    migration_parity = report["migration_decision_parity"]
    assert migration_parity["decision_mismatches"] == 0
    counts = migration_parity["counts"]
    assert counts["matched_migrations"] == 1
    assert counts["gate_both_ok"] == 1
    assert counts["decision_both_accept"] == 1
    assert counts["same_first_min_notional_buy_signature"] == 1
    assert counts["opening_reserve_near"] == 1
    assert counts["notional_exact_or_near"] == 1
    # Shrine pre-trade reserve 50 SOL; PumpAPI end-of-tx reserve 51 SOL equals
    # Shrine reserve plus the 1 SOL buy notional.
    assert counts["first_buy_reserve_mismatch"] == 1
    assert counts["first_buy_reserve_matches_pa_post_trade_plus_notional"] == 1
    assert counts.get("first_buy_reserve_unexplained_mismatch", 0) == 0
    kinds = {item["kind"] for item in migration_parity["reserve_examples"]}
    assert "opening_reserve" in kinds or "first_buy_reserve" in kinds
    assert migration_parity["reserve_examples"]
    qa = reconcile_hour(normalized_path, pumpapi_path, HOUR_LABEL)
    assert qa == report
    assert any(
        "post-trade" in text for text in migration_parity["snapshot_limitations"]
    )

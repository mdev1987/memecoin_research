"""Dedicated Stage 1.1 data-contract regression tests.

Covers reserve preservation, per-breakdown swaps, price separation, reorg and
identity-conflict handling, candle status semantics, canonical ordering, and
fail-closed migration/createPool candidates.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from helpers import (  # noqa: E402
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

from memecoin_research.data.candles import (  # noqa: E402
    DataStatus,
    derive_candles,
    generate_1m_candles,
)
from memecoin_research.data.migrations import (  # noqa: E402
    analyze_migration_decisions,
    collect_candidates,
)


def _analyze(tmp_path: Path, rows: list[dict], *, name: str):
    _, normalized_path, normalized = normalize_events(tmp_path, rows, name=name)
    candidates = collect_candidates(normalized_path)
    report = analyze_migration_decisions(candidates)
    return normalized, candidates, report


def _candles(tmp_path: Path, rows: list[dict], *, name: str, minutes: int = 10):
    _, normalized_path, normalized = normalize_events(tmp_path, rows, name=name)
    candles = generate_1m_candles(
        [normalized_path],
        window_start_epoch=HOUR_START,
        window_end_epoch=HOUR_START + minutes * 60,
        covered_hour_starts=[HOUR_START],
    )
    return normalized, normalized_path, candles


def test_reserves_are_preserved_independently_without_substitution(tmp_path):
    pool = address("reserve-pool")
    mint = address("reserve-mint")
    ts = HOUR_START + 5

    actual_event = trade_event(
        sig=signature("reserve-actual"),
        pool=pool,
        mint=mint,
        timestamp=ts,
        quote_reserve_raw=50_000_000_000,
        token_reserve_raw=50_000_000_000_000,
    )
    actual_event["virtualQuoteReserves"] = 10.0
    actual_event["virtualQuoteReservesRaw"] = "10000000000"
    actual_event["virtualTokenReserves"] = -1.0
    actual_event["virtualTokenReservesRaw"] = "-1000000"
    entry = actual_event["breakdown"][0]
    entry["virtualQuoteReserves"] = 10.0
    entry["virtualQuoteReservesRaw"] = "10000000000"
    entry["virtualTokenReserves"] = -1.0
    entry["virtualTokenReservesRaw"] = "-1000000"
    entry["tokenFees"] = {
        "lp": 0.1,
        "lpRaw": "100000",
        "protocol": 0.02,
        "protocolRaw": "20000",
    }

    only_virtual = trade_event(
        sig=signature("reserve-only-virtual"),
        pool=pool,
        mint=mint,
        timestamp=ts + 1,
    )
    for key in ("quoteInPool", "quoteInPoolRaw", "tokensInPool", "tokensInPoolRaw"):
        only_virtual.pop(key, None)
        only_virtual["breakdown"][0].pop(key, None)
    only_virtual["virtualQuoteReserves"] = 5.0
    only_virtual["virtualQuoteReservesRaw"] = "5000000000"
    only_virtual["virtualTokenReserves"] = 1000.0
    only_virtual["virtualTokenReservesRaw"] = "1000000000"
    only_virtual["breakdown"][0].update(
        {
            "virtualQuoteReserves": 5.0,
            "virtualQuoteReservesRaw": "5000000000",
            "virtualTokenReserves": 1000.0,
            "virtualTokenReservesRaw": "1000000000",
        }
    )

    _, _, rows = normalize_events(
        tmp_path, [actual_event, only_virtual], name="reserves"
    )
    by_sig = {row["signature"]: row for row in rows}

    good = by_sig[actual_event["signature"]]
    assert good["disposition"] == "accepted_research_trade"
    norm = good["normalization"]
    assert norm["actual_reserves"]["status"] == "ok"
    assert norm["actual_reserves"]["quote"]["raw"] == 50_000_000_000
    assert norm["actual_reserves"]["quote"]["ui"] == 50.0
    assert norm["actual_reserves"]["token"]["valid"] is True
    # Virtual reserves are retained independently, including suspicious values.
    assert norm["virtual_reserves"]["quote"]["status"] == "ok"
    assert norm["virtual_reserves"]["token"]["status"] == "negative"
    assert norm["virtual_reserves"]["token"]["raw"] == -1_000_000
    assert norm["virtual_reserves"]["token"]["ui"] == -1.0
    assert norm["virtual_reserves"]["token"]["valid"] is False
    swap = good["swaps"][0]
    assert swap["actual_reserves"]["quote"]["raw"] == 50_000_000_000
    assert swap["virtual_reserves"]["token"]["raw"] == -1_000_000
    assert swap["fees"]["source_field"] == "tokenFees"
    assert swap["fees"]["fees"] is None
    assert swap["fees"]["tokenFees"]["lpRaw"] == "100000"

    virtual_only_row = by_sig[only_virtual["signature"]]
    assert virtual_only_row["disposition"] == "quarantined"
    assert "missing_or_nonpositive_reserve" in virtual_only_row["quarantine_reasons"]
    virtual_norm = virtual_only_row["normalization"]
    assert virtual_norm["actual_reserves"]["status"] == "missing"
    assert virtual_norm["actual_reserves"]["quote"]["raw"] is None
    assert virtual_norm["actual_reserves"]["quote"]["ui"] is None
    assert virtual_norm["virtual_reserves"]["quote"]["raw"] == 5_000_000_000
    assert virtual_norm["virtual_reserves"]["quote"]["valid"] is True
    assert virtual_only_row["swaps"] == []


def test_multi_breakdown_swaps_have_independent_identities_amounts_fees_and_prices(tmp_path):
    pool = address("multi-pool")
    mint = address("multi-mint")
    sig = signature("multi-swap-tx")

    def entry(action, ix, inner, quote, token, user_quote, user_token, reserve):
        item = breakdown_entry(
            action=action,
            ix_index=ix,
            inner_index=inner,
            quote_raw=quote,
            token_raw=token,
            user_quote_raw=user_quote,
            user_token_raw=user_token,
            quote_reserve_raw=reserve,
            token_reserve_raw=50_000_000_000_000,
        )
        item["fees"] = {"lpRaw": str(reserve), "lp": reserve / 1e9}
        return item

    event = trade_event(
        sig=sig,
        action="buy",
        block=123,
        tx_index=4,
        pool=pool,
        mint=mint,
        timestamp=HOUR_START + 30,
        quote_raw=9_000_000_000,
        breakdown=[
            entry(
                "sell",
                2,
                1,
                2_000_000_000,
                1_000_000_000_000,
                1_500_000_000,
                500_000_000_000,
                40_000_000_000,
            ),
            entry(
                "buy",
                1,
                0,
                1_000_000_000,
                1_000_000_000_000,
                800_000_000,
                900_000_000_000,
                50_000_000_000,
            ),
        ],
    )
    _, _, rows = normalize_events(tmp_path, [event], name="multi_swaps")
    row = rows[0]
    assert row["disposition"] == "accepted_research_trade"
    assert len(row["swaps"]) == 2
    assert len(row["normalization"]["entries"]) == 2
    by_index = {swap["breakdown_index"]: swap for swap in row["swaps"]}
    assert set(by_index) == {0, 1}

    second = by_index[0]
    assert second["swap_identity"] == {
        "signature": sig,
        "ixIndex": 2,
        "innerIndex": 1,
        "breakdown_index": 0,
    }
    assert second["swap_id"] == f"{sig}:2:1:0"
    assert second["order_key"] == [123, 4, 2, 1, 0]
    assert second["pool_quote_amount_raw"] == 2_000_000_000
    assert second["pool_token_amount_raw"] == 1_000_000_000_000
    assert second["user_quote_amount_raw"] == 1_500_000_000
    assert second["user_token_amount_raw"] == 500_000_000_000
    assert second["trader_quote_amount_raw"] == 1_500_000_000
    assert second["trader_token_amount_raw"] == 500_000_000_000
    # Pool price uses pool amounts; trader execution price uses trader amounts.
    assert second["pool_price_sol"] == pytest.approx(2.0 / 1_000_000.0)
    assert second["trader_execution_price_sol"] == pytest.approx(
        1.5 / 500_000.0
    )
    assert second["pool_price_sol"] != pytest.approx(second["trader_execution_price_sol"])
    assert second["fees_source_field"] == "fees"
    assert second["fees"]["fees"]["lpRaw"] == "40000000000"
    assert second["actual_reserves"]["quote"]["raw"] == 40_000_000_000

    first = by_index[1]
    assert first["swap_id"] == f"{sig}:1:0:1"
    assert first["order_key"] == [123, 4, 1, 0, 1]
    assert first["pool_price_sol"] == pytest.approx(1.0 / 1_000_000.0)
    assert first["trader_execution_price_sol"] == pytest.approx(
        0.8 / 900_000.0
    )
    # Event-level signed net remains a diagnostic only.
    assert row["normalization"]["trader_quote_raw_signed_net"] == -500_000_000
    assert row["normalization"]["normalized_action"] == "sell"


def test_trader_price_fallback_and_ambiguous_price_quarantine(tmp_path):
    pool = address("price-pool")
    mint = address("price-mint")
    fallback = trade_event(
        sig=signature("price-fallback"),
        pool=pool,
        mint=mint,
        timestamp=HOUR_START + 10,
    )
    entry = fallback["breakdown"][0]
    for key in (
        "userQuoteAmount",
        "userQuoteAmountRaw",
        "userTokenAmount",
        "userTokenAmountRaw",
    ):
        entry.pop(key, None)

    invalid_user = trade_event(
        sig=signature("price-invalid-user"),
        pool=pool,
        mint=mint,
        timestamp=HOUR_START + 11,
    )
    invalid_user["breakdown"][0]["userTokenAmountRaw"] = "-5"

    ambiguous = trade_event(
        sig=signature("price-ambiguous"),
        pool=pool,
        mint=mint,
        timestamp=HOUR_START + 12,
    )
    ambiguous["tokenAmount"] = 123.0
    ambiguous["tokensInPool"] = 456.0
    ambiguous["breakdown"][0]["tokenAmount"] = 123.0
    ambiguous["breakdown"][0]["tokensInPool"] = 456.0
    ambiguous["breakdown"][0].pop("userTokenAmount")
    ambiguous["breakdown"][0].pop("userTokenAmountRaw")

    _, _, rows = normalize_events(
        tmp_path,
        [fallback, invalid_user, ambiguous],
        name="prices",
    )
    by_sig = {row["signature"]: row for row in rows}

    fallback_swap = by_sig[fallback["signature"]]["swaps"][0]
    assert fallback_swap["trader_execution_price_sol"] == pytest.approx(
        fallback_swap["pool_price_sol"]
    )

    invalid_row = by_sig[invalid_user["signature"]]
    assert invalid_row["disposition"] == "quarantined"
    assert "ambiguous_price_reconstruction" in invalid_row["quarantine_reasons"]
    assert "invalid_breakdown_user_token_amount" in invalid_row["quarantine_reasons"]
    assert invalid_row["swaps"] == []
    assert invalid_row["normalization"]["entries"][0]["trader_execution_price_sol"] is None

    ambiguous_row = by_sig[ambiguous["signature"]]
    assert ambiguous_row["disposition"] == "quarantined"
    assert "ambiguous_price_reconstruction" in ambiguous_row["quarantine_reasons"]
    assert "token_decimals_unresolved" in ambiguous_row["quarantine_reasons"]
    assert ambiguous_row["normalization"]["price_status"] != "ok"
    assert ambiguous_row["swaps"] == []


def test_reorg_retains_later_block_marks_related_and_quarantines_earlier(tmp_path):
    pool = address("reorg-pool")
    mint = address("reorg-mint")
    shared_sig = signature("reorg-sig")
    earlier = trade_event(
        sig=shared_sig,
        block=200,
        tx_index=1,
        ix_index=1,
        inner_index=0,
        pool=pool,
        mint=mint,
        timestamp=HOUR_START + 10,
        quote_raw=1_000_000_000,
    )
    later = trade_event(
        sig=shared_sig,
        block=201,
        tx_index=1,
        ix_index=1,
        inner_index=0,
        pool=pool,
        mint=mint,
        timestamp=HOUR_START + 11,
        quote_raw=2_000_000_000,
    )
    _, normalized_path, rows = normalize_events(
        tmp_path, [earlier, later], name="reorg_blocks"
    )
    first, second = rows
    assert first["disposition"] == "quarantined"
    assert first["reorg_candidate"] is True
    assert first["reorg_related"] is True
    assert first["reorg_resolution"] == "superseded_earlier_block"
    assert first["quarantine_reasons"] == ["same_signature_multiple_blocks"]
    assert second["disposition"] == "accepted_research_trade"
    assert second["reorg_candidate"] is True
    assert second["reorg_related"] is True
    assert second["reorg_resolution"] == "retained_later_block"
    assert second["quarantine_reasons"] == []

    candidates = collect_candidates(normalized_path)
    assert candidates["counts"]["canonical_unique_buy_candidates"] == 1
    assert candidates["counts"]["quarantined_or_invalid_buys_excluded"] == 1


def test_same_identity_conflict_quarantines_and_distinct_identities_survive(tmp_path):
    pool = address("conflict-pool")
    mint = address("conflict-mint")
    conflict_sig = signature("conflict-sig")
    first = trade_event(
        sig=conflict_sig,
        block=300,
        tx_index=2,
        ix_index=1,
        inner_index=0,
        pool=pool,
        mint=mint,
        timestamp=HOUR_START + 20,
        quote_raw=1_000_000_000,
    )
    conflicting = trade_event(
        sig=conflict_sig,
        block=300,
        tx_index=2,
        ix_index=1,
        inner_index=0,
        pool=pool,
        mint=mint,
        timestamp=HOUR_START + 20,
        quote_raw=3_000_000_000,
    )
    distinct_sig = signature("distinct-sig")
    distinct_a = trade_event(
        sig=distinct_sig,
        block=301,
        tx_index=3,
        ix_index=1,
        inner_index=0,
        pool=pool,
        mint=mint,
        timestamp=HOUR_START + 40,
        quote_raw=1_000_000_000,
    )
    distinct_b = trade_event(
        sig=distinct_sig,
        block=301,
        tx_index=3,
        ix_index=1,
        inner_index=1,
        pool=pool,
        mint=mint,
        timestamp=HOUR_START + 40,
        quote_raw=2_000_000_000,
    )
    report, normalized_path, rows = normalize_events(
        tmp_path,
        [first, conflicting, distinct_a, distinct_b],
        name="identity_conflicts",
    )
    by_line = {row["source_line"]: row for row in rows}
    for line in (1, 2):
        row = by_line[line]
        assert row["disposition"] == "quarantined"
        assert row["same_identity_conflict"] is True
        assert row["quarantine_reasons"] == ["same_identity_different_payload"]
    assert report["identity"]["same_identity_different_payload_rows"] == 2
    assert report["identity"]["same_identity_different_payload_conflict_groups"] == 1
    assert report["identity"]["same_identity_conflict_quarantined_rows"] == 2
    for line in (3, 4):
        row = by_line[line]
        assert row["disposition"] == "accepted_research_trade"
        assert row["same_identity_conflict"] is False
        assert row["quarantine_reasons"] == []
        assert len(row["swaps"]) == 1
        assert row["swaps"][0]["valid"] is True

    candidates = collect_candidates(normalized_path)
    assert candidates["counts"]["canonical_unique_buy_candidates"] == 2
    assert candidates["counts"]["quarantined_or_invalid_buys_excluded"] == 2


def test_canonical_candle_ordering_and_multi_breakdown_swaps(tmp_path):
    pool = address("order-pool")
    mint = address("order-mint")

    # Deliberately place archive lines and localTimestamp values out of chain
    # order. Canonical order is block -> txIndex -> ixIndex -> innerIndex ->
    # breakdown_index.
    late_line = trade_event(
        sig=signature("order-late-line"),
        block=500,
        tx_index=1,
        ix_index=2,
        inner_index=1,
        pool=pool,
        mint=mint,
        timestamp=HOUR_START + 5,
        local_timestamp=HOUR_START * 1000 + 1,
        quote_raw=4_000_000_000,
        breakdown=[
            breakdown_entry(
                action="buy",
                ix_index=2,
                inner_index=1,
                quote_raw=4_000_000_000,
            )
        ],
    )
    early_line = trade_event(
        sig=signature("order-early-line"),
        block=200,
        tx_index=9,
        ix_index=9,
        inner_index=9,
        pool=pool,
        mint=mint,
        timestamp=HOUR_START + 5,
        local_timestamp=(HOUR_START + 5) * 1000 + 900,
        quote_raw=1_000_000_000,
        breakdown=[
            breakdown_entry(
                action="buy",
                ix_index=9,
                inner_index=9,
                quote_raw=1_000_000_000,
            )
        ],
    )
    multi = trade_event(
        sig=signature("order-multi"),
        block=300,
        tx_index=1,
        pool=pool,
        mint=mint,
        timestamp=HOUR_START + 5,
        local_timestamp=(HOUR_START + 5) * 1000 + 500,
        quote_raw=7_000_000_000,
        breakdown=[
            breakdown_entry(
                action="sell",
                ix_index=2,
                inner_index=1,
                quote_raw=3_000_000_000,
            ),
            breakdown_entry(
                action="buy",
                ix_index=2,
                inner_index=0,
                quote_raw=2_000_000_000,
            ),
        ],
    )
    _, _, candles = _candles(
        tmp_path,
        [late_line, early_line, multi],
        name="ordering",
        minutes=1,
    )
    candle = candles[0]
    assert candle["status"] == DataStatus.VALID.value
    assert candle["trade_count"] == 4
    # Ordered swaps: early (1e-6), multi buy ix2/inner0 (2e-6),
    # multi sell ix2/inner1 (3e-6), late ix2/inner1 block500 (4e-6).
    assert candle["open"] == pytest.approx(1e-6)
    assert candle["close"] == pytest.approx(4e-6)
    assert candle["high"] == pytest.approx(4e-6)
    assert candle["low"] == pytest.approx(1e-6)
    assert candle["buy_volume_sol"] == pytest.approx(7.0)
    assert candle["sell_volume_sol"] == pytest.approx(3.0)
    assert candle["volume_sol"] == pytest.approx(10.0)


def test_quarantined_trade_marks_minute_missing_and_propagates(tmp_path):
    pool = address("missing-pool")
    mint = address("missing-mint")
    valid0 = trade_event(
        sig=signature("missing-valid-0"),
        block=100,
        tx_index=1,
        pool=pool,
        mint=mint,
        timestamp=HOUR_START + 5,
        quote_raw=1_000_000_000,
    )
    invalid_event = trade_event(
        sig=signature("missing-invalid"),
        block=101,
        tx_index=1,
        pool=pool,
        mint=mint,
        timestamp=HOUR_START + 125,
        quote_raw=0,
    )
    valid5 = trade_event(
        sig=signature("missing-valid-5"),
        block=102,
        tx_index=1,
        pool=pool,
        mint=mint,
        timestamp=HOUR_START + 305,
        quote_raw=2_000_000_000,
    )
    _, _, candles = _candles(
        tmp_path,
        [valid0, invalid_event, valid5],
        name="missing_propagation",
        minutes=10,
    )
    by_minute = {row["bucket_start_epoch"]: row for row in candles}
    assert by_minute[HOUR_START]["status"] == DataStatus.VALID.value
    assert by_minute[HOUR_START + 60]["status"] == DataStatus.NO_TRADE.value
    assert by_minute[HOUR_START + 60]["open"] == pytest.approx(1e-6)
    assert by_minute[HOUR_START + 60]["volume_sol"] == 0.0

    missing = by_minute[HOUR_START + 120]
    assert missing["status"] == DataStatus.MISSING.value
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
        assert missing[field] is None
    assert "invalid_breakdown_amount" in missing["missing_reasons"]

    assert by_minute[HOUR_START + 300]["status"] == DataStatus.VALID.value
    derived_5m = derive_candles(candles, factor=5)
    first_5m, second_5m = derived_5m
    assert first_5m["status"] == DataStatus.MISSING.value
    assert first_5m["missing_minute_count"] == 1
    assert first_5m["open"] is None and first_5m["volume_sol"] is None
    assert second_5m["status"] == DataStatus.VALID.value
    derived_15m = derive_candles(candles, factor=15)
    assert len(derived_15m) == 1
    assert derived_15m[0]["status"] == DataStatus.MISSING.value


def test_no_trade_carry_and_missing_carry_reset_never_merge_states(tmp_path):
    pool = address("state-pool")
    mint = address("state-mint")
    valid = trade_event(
        sig=signature("state-valid"),
        block=100,
        tx_index=1,
        pool=pool,
        mint=mint,
        timestamp=HOUR_START + 5,
        quote_raw=1_000_000_000,
    )
    invalid = trade_event(
        sig=signature("state-invalid"),
        block=101,
        tx_index=1,
        pool=pool,
        mint=mint,
        timestamp=HOUR_START + 125,
        quote_raw=0,
    )
    _, _, candles = _candles(
        tmp_path, [valid, invalid], name="state_contract", minutes=10
    )
    by_minute = {row["bucket_start_epoch"]: row for row in candles}
    carry = by_minute[HOUR_START + 60]
    assert carry["status"] == DataStatus.NO_TRADE.value
    assert carry["open"] == carry["high"] == carry["low"] == carry["close"] == 1e-6
    assert carry["volume_sol"] == 0.0
    assert carry["trade_count"] == 0
    # Missing invalidates the carry/EMA window: later no_trade must not reuse
    # the pre-missing close and states are never merged.
    missing = by_minute[HOUR_START + 120]
    assert missing["status"] == DataStatus.MISSING.value
    after_missing = by_minute[HOUR_START + 180]
    assert after_missing["status"] == DataStatus.NO_TRADE.value
    assert after_missing["open"] is None
    assert after_missing["close"] is None
    assert after_missing["volume_sol"] == 0.0
    derived_5m = derive_candles(candles, factor=5)
    assert derived_5m[0]["status"] == DataStatus.MISSING.value
    assert derived_5m[1]["status"] == DataStatus.NO_TRADE.value
    assert derived_5m[1]["open"] is None
    assert derived_5m[1]["volume_sol"] == 0.0


def test_migration_candidates_fail_closed_and_never_infer_opening_reserves(tmp_path):
    pool = address("migration-contract-pool")
    mint = address("migration-contract-mint")
    ts = HOUR_START + 60

    migration = migrate_event(
        sig=signature("migration-contract-sig"),
        block=600,
        tx_index=1,
        ix_index=2,
        inner_index=0,
        timestamp=ts,
        local_timestamp=ts * 1000,
        mint=mint,
        to_pool=pool,
    )
    buy = trade_event(
        sig=signature("migration-contract-buy"),
        action="buy",
        block=601,
        tx_index=1,
        pool=pool,
        mint=mint,
        timestamp=ts + 1,
        local_timestamp=(ts + 1) * 1000 + 50,
    )

    def create_pool(**overrides):
        kwargs = {
            "sig": signature("migration-contract-sig"),
            "block": 600,
            "tx_index": 1,
            "ix_index": 1,
            "inner_index": 0,
            "timestamp": ts,
            "local_timestamp": ts * 1000,
            "pool": pool,
            "mint": mint,
        }
        kwargs.update(overrides)
        return create_pool_event(**kwargs)

    # Missing createPool: opening reserves must not be inferred from later BUY.
    _, candidates, report = _analyze(
        tmp_path, [migration, buy], name="mig_missing_cp"
    )
    decision = report["decisions"][0]
    assert candidates["counts"]["canonical_unique_createPools"] == 0
    assert decision["createPool_match_status"] == "missing"
    assert decision["opening_quoteInPoolRaw"] is None
    assert decision["opening_quoteInPool_sol"] is None
    assert decision["complete_gate"] is False

    # Two distinct valid instruction identities are ambiguous and fail closed.
    _, candidates_ambiguous, report_ambiguous = _analyze(
        tmp_path,
        [create_pool(ix_index=1), create_pool(ix_index=3), migration, buy],
        name="mig_ambiguous_cp",
    )
    ambiguous = report_ambiguous["decisions"][0]
    assert candidates_ambiguous["counts"]["canonical_unique_createPools"] == 2
    assert ambiguous["createPool_match_status"] == "ambiguous_multiple"
    assert ambiguous["complete_gate"] is False

    # Invalid opening reserve excludes the createPool candidate.
    _, candidates_invalid, report_invalid = _analyze(
        tmp_path,
        [create_pool(quote_reserve_raw=0), migration, buy],
        name="mig_invalid_reserve",
    )
    assert candidates_invalid["counts"]["invalid_createPools_excluded"] == 1
    invalid = report_invalid["decisions"][0]
    assert invalid["createPool_match_status"] == "missing"
    assert invalid["complete_gate"] is False

    # same_identity_different_payload createPool conflict quarantines all rows.
    _, candidates_conflict, report_conflict = _analyze(
        tmp_path,
        [
            create_pool(),
            create_pool(extra={"creator": address("other-creator")}),
            migration,
            buy,
        ],
        name="mig_conflict_cp",
    )
    assert candidates_conflict["counts"]["quarantined_createPools_excluded"] == 2
    assert candidates_conflict["counts"]["canonical_unique_createPools"] == 0
    conflict = report_conflict["decisions"][0]
    assert conflict["createPool_match_status"] == "missing"
    assert conflict["complete_gate"] is False

    # Invalid/non-WSOL BUY rows cannot enter candidates; valid BUY can.
    bad_buy = dict(buy)
    bad_buy["sig"] = signature("migration-contract-bad-buy")
    bad_buy["breakdown"] = [
        breakdown_entry(
            action="buy",
            ix_index=1,
            inner_index=0,
            quote_raw=0,
        )
    ]
    _, candidates_bad_buy, report_bad_buy = _analyze(
        tmp_path,
        [create_pool(), migration, bad_buy],
        name="mig_bad_buy",
    )
    assert candidates_bad_buy["counts"]["canonical_unique_buy_candidates"] == 0
    assert candidates_bad_buy["counts"]["quarantined_or_invalid_buys_excluded"] == 1
    assert report_bad_buy["decisions"][0]["complete_gate"] is False


def test_config_marks_ema50_provisional_and_candle_policies():
    strategies = yaml.safe_load((ROOT / "config/strategies.yaml").read_text())
    trend = strategies["trend_pullback"]
    assert trend["ema_periods"]["fast"] == 9
    assert trend["ema_periods"]["mid"] == 21
    assert trend["ema_periods"]["slow"] == 50
    assert trend["baseline_ema_timeframe"] == "5m"
    assert trend["baseline_ema_periods"] == [9, 21]
    assert trend["ema_period_usage"]["slow_50"] == "provisional_unused"
    assert trend["ema_50_status"] == "provisional_unused_not_part_of_baseline"

    data = yaml.safe_load((ROOT / "config/data.yaml").read_text())
    assert data["candles"]["invalid_trade_policy"] == (
        "quarantine_affected_minute_as_missing"
    )
    assert data["candles"]["no_trade_policy"] == (
        "carry_previous_valid_close_zero_volume_ema_hold"
    )
    assert "ema" in data["candles"]["missing_values_policy"]
    assert WSOL == "So11111111111111111111111111111111111111112"
    assert OTHER_QUOTE != WSOL


def test_progressive_materialization_is_bounded_and_consecutive():
    script_path = ROOT / "scripts" / "materialize_stage1.py"
    spec = importlib.util.spec_from_file_location("materialize_stage1", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    hours = module._consecutive_hours("2026-12-05_22", 4)
    assert hours == [
        "2026-12-05_22",
        "2026-12-05_23",
        "2026-12-06_00",
        "2026-12-06_01",
    ]
    with pytest.raises(ValueError, match="capped at 240"):
        module.materialize_phase(
            ROOT, start_hour="2026-12-05_00", count=241
        )

    project_plan = (ROOT / "docs" / "PROJECT_PLAN.md").read_text()
    assert "10 consecutive days" in project_plan
    assert "240 hours" in project_plan
    assert "Revision date: **2026-12-27**" in project_plan
    assert "10-day sample-size feasibility gate" in project_plan
    archived = ROOT / "docs" / "archive" / "PROJECT_PLAN_v1_approved.md"
    assert archived.exists()
    assert "60 days" in archived.read_text()

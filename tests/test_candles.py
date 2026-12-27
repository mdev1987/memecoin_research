from __future__ import annotations

from datetime import UTC, datetime

import pytest
from helpers import (
    HOUR_LABEL,
    HOUR_START,
    OTHER_QUOTE,
    address,
    breakdown_entry,
    normalize_events,
    signature,
    trade_event,
)

from memecoin_research.data.candles import (
    DataStatus,
    derive_candles,
    generate_1m_candles,
    summarize_candles,
    write_candles,
)
from memecoin_research.data.io import iter_zstd_json


def test_generate_1m_candles_valid_no_trade_missing_and_chain_boundaries(tmp_path):
    pool = address("candle-pool")
    mint = address("candle-mint")
    buy = trade_event(
        sig=signature("candle-buy"),
        action="buy",
        block=200,
        tx_index=1,
        timestamp=HOUR_START,
        local_timestamp=HOUR_START * 1000 + 10,
        pool=pool,
        mint=mint,
        quote_raw=1_000_000_000,
    )
    buy_duplicate = dict(buy)
    buy_duplicate["localTimestamp"] = buy["localTimestamp"] + 50
    sell = trade_event(
        sig=signature("candle-sell"),
        action="sell",
        block=200,
        tx_index=2,
        timestamp=HOUR_START + 59,
        local_timestamp=(HOUR_START + 59) * 1000 + 10,
        pool=pool,
        mint=mint,
        quote_raw=500_000_000,
    )
    # Chain timestamp is in minute 1, while localTimestamp points at minute 0.
    boundary_buy = trade_event(
        sig=signature("candle-boundary"),
        action="buy",
        block=200,
        tx_index=3,
        timestamp=HOUR_START + 60,
        local_timestamp=HOUR_START * 1000 + 500,
        pool=pool,
        mint=mint,
        quote_raw=2_000_000_000,
    )
    non_wsol = trade_event(
        sig=signature("candle-non-wsol"),
        action="buy",
        block=200,
        tx_index=4,
        timestamp=HOUR_START + 120,
        local_timestamp=(HOUR_START + 120) * 1000,
        pool=pool,
        mint=mint,
        quote_mint=OTHER_QUOTE,
    )
    zero_net = trade_event(
        sig=signature("candle-zero-net"),
        action="buy",
        block=200,
        tx_index=5,
        timestamp=HOUR_START + 180,
        local_timestamp=(HOUR_START + 180) * 1000,
        pool=pool,
        mint=mint,
        breakdown=[
            breakdown_entry(action="buy", ix_index=1, inner_index=0),
            breakdown_entry(action="sell", ix_index=1, inner_index=1),
        ],
    )
    _, normalized_path, _ = normalize_events(
        tmp_path,
        [buy, buy_duplicate, sell, boundary_buy, non_wsol, zero_net],
        name="candles",
    )

    candles = generate_1m_candles(
        [normalized_path],
        window_start_epoch=HOUR_START,
        window_end_epoch=HOUR_START + 3600,
        covered_hour_starts=[HOUR_START],
    )
    assert len(candles) == 60
    by_bucket = {candle["bucket_start_epoch"]: candle for candle in candles}

    minute0 = by_bucket[HOUR_START]
    assert minute0["status"] == DataStatus.VALID.value
    assert minute0["open"] == pytest.approx(1e-6)
    assert minute0["high"] == pytest.approx(1e-6)
    assert minute0["low"] == pytest.approx(5e-7)
    assert minute0["close"] == pytest.approx(5e-7)
    assert minute0["buy_volume_sol"] == pytest.approx(1.0)
    assert minute0["sell_volume_sol"] == pytest.approx(0.5)
    assert minute0["volume_sol"] == pytest.approx(1.5)
    # Canonical duplicate is excluded; only the two distinct trades remain.
    assert minute0["trade_count"] == 2

    minute1 = by_bucket[HOUR_START + 60]
    assert minute1["status"] == DataStatus.VALID.value
    assert minute1["open"] == pytest.approx(2e-6)
    assert minute1["volume_sol"] == pytest.approx(2.0)
    assert minute1["trade_count"] == 1

    # Valid non-WSOL events stay outside the WSOL candle lane. The zero-net
    # event still contains two individually valid breakdown swaps and therefore
    # produces a valid candle with both sides represented.
    assert by_bucket[HOUR_START + 120]["status"] == DataStatus.NO_TRADE.value
    assert by_bucket[HOUR_START + 120]["volume_sol"] == 0.0
    assert by_bucket[HOUR_START + 120]["trade_count"] == 0
    # no_trade carries the previous valid close into OHLC with zero volume.
    assert by_bucket[HOUR_START + 120]["open"] == pytest.approx(2e-6)
    assert by_bucket[HOUR_START + 120]["close"] == pytest.approx(2e-6)
    zero_net_candle = by_bucket[HOUR_START + 180]
    assert zero_net_candle["status"] == DataStatus.VALID.value
    assert zero_net_candle["buy_volume_sol"] == pytest.approx(1.0)
    assert zero_net_candle["sell_volume_sol"] == pytest.approx(1.0)
    assert zero_net_candle["volume_sol"] == pytest.approx(2.0)
    assert zero_net_candle["trade_count"] == 2
    assert all(
        candle["bucket_start_epoch"] % 60 == 0 for candle in candles
    )
    assert all(
        candle["bucket_start_utc"]
        == datetime.fromtimestamp(candle["bucket_start_epoch"], tz=UTC)
        .isoformat()
        .replace("+00:00", "Z")
        for candle in candles
    )
    assert summarize_candles(candles)["by_status"] == {
        "no_trade": 57,
        "valid": 3,
    }

    derived_5m = derive_candles(candles, factor=5)
    derived_15m = derive_candles(candles, factor=15)
    assert len(derived_5m) == 12
    assert len(derived_15m) == 4
    assert all(bucket["bucket_start_epoch"] % 300 == 0 for bucket in derived_5m)
    assert all(bucket["bucket_start_epoch"] % 900 == 0 for bucket in derived_15m)
    assert {bucket["status"] for bucket in derived_5m} <= {
        DataStatus.VALID.value,
        DataStatus.NO_TRADE.value,
    }
    assert {bucket["status"] for bucket in derived_15m} <= {
        DataStatus.VALID.value,
        DataStatus.NO_TRADE.value,
    }

    # The second hour is not covered: every interval is explicitly missing and
    # no OHLC/volume values are fabricated.
    two_hours = generate_1m_candles(
        [normalized_path],
        window_start_epoch=HOUR_START,
        window_end_epoch=HOUR_START + 7200,
        covered_hour_starts=[HOUR_START],
    )
    assert len(two_hours) == 120
    missing_rows = [row for row in two_hours if row["status"] == DataStatus.MISSING.value]
    assert len(missing_rows) == 60
    assert all(row["bucket_start_epoch"] >= HOUR_START + 3600 for row in missing_rows)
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
        assert all(row[field] is None for row in missing_rows)
    assert summarize_candles(two_hours)["by_status"] == {
        "missing": 60,
        "no_trade": 57,
        "valid": 3,
    }

    # Generating twice and writing twice produces identical rows and bytes.
    assert (
        generate_1m_candles(
            [normalized_path],
            window_start_epoch=HOUR_START,
            window_end_epoch=HOUR_START + 3600,
            covered_hour_starts=[HOUR_START],
        )
        == candles
    )
    path_a = tmp_path / "candles-a.jsonl.zst"
    path_b = tmp_path / "candles-b.jsonl.zst"
    write_candles(path_a, candles)
    write_candles(path_b, candles)
    assert path_a.read_bytes() == path_b.read_bytes()
    assert [row for _, row in iter_zstd_json(path_a)] == candles


def _minute_candle(
    bucket: int,
    status: str,
    *,
    open_price: float | None = None,
    high: float | None = None,
    low: float | None = None,
    close: float | None = None,
    volume: float | None = None,
    buy_volume: float | None = None,
    sell_volume: float | None = None,
    trade_count: int | None = None,
    source_hour: str = HOUR_LABEL,
) -> dict:
    return {
        "schema_version": "stage1_candles_v1",
        "provider": "shrine",
        "interval": "1m",
        "interval_seconds": 60,
        "bucket_start_epoch": bucket,
        "bucket_start_utc": datetime.fromtimestamp(bucket, tz=UTC)
        .isoformat()
        .replace("+00:00", "Z"),
        "pool": address("derived-pool"),
        "mint": address("derived-mint"),
        "quote_mint": "So11111111111111111111111111111111111111112",
        "status": status,
        "open": open_price,
        "high": high,
        "low": low,
        "close": close,
        "volume_sol": volume,
        "buy_volume_sol": buy_volume,
        "sell_volume_sol": sell_volume,
        "trade_count": trade_count,
        "source_hours": [] if status != DataStatus.VALID.value else [source_hour],
    }


def test_derive_candles_from_validated_1m_and_missing_propagation():
    base = HOUR_START
    valid0 = _minute_candle(
        base,
        DataStatus.VALID.value,
        open_price=1.0,
        high=2.0,
        low=0.5,
        close=1.5,
        volume=10.0,
        buy_volume=6.0,
        sell_volume=4.0,
        trade_count=2,
    )
    valid2 = _minute_candle(
        base + 120,
        DataStatus.VALID.value,
        open_price=1.5,
        high=3.0,
        low=1.0,
        close=2.5,
        volume=5.0,
        buy_volume=2.0,
        sell_volume=3.0,
        trade_count=1,
    )
    no_trade = lambda bucket: _minute_candle(  # noqa: E731
        bucket,
        DataStatus.NO_TRADE.value,
        volume=0.0,
        buy_volume=0.0,
        sell_volume=0.0,
        trade_count=0,
    )
    minute_rows = [
        valid0,
        no_trade(base + 60),
        valid2,
        no_trade(base + 180),
        no_trade(base + 240),
        _minute_candle(base + 300, DataStatus.MISSING.value),
        *[no_trade(base + minute * 60) for minute in range(6, 15)],
    ]

    five_minute = derive_candles(minute_rows, factor=5)
    assert [row["status"] for row in five_minute] == ["valid", "missing", "no_trade"]

    first = five_minute[0]
    assert first["open"] == pytest.approx(1.0)
    assert first["high"] == pytest.approx(3.0)
    assert first["low"] == pytest.approx(0.5)
    assert first["close"] == pytest.approx(2.5)
    assert first["volume_sol"] == pytest.approx(15.0)
    assert first["buy_volume_sol"] == pytest.approx(8.0)
    assert first["sell_volume_sol"] == pytest.approx(7.0)
    assert first["trade_count"] == 3
    assert first["valid_minute_count"] == 2
    assert first["no_trade_minute_count"] == 3
    assert first["missing_minute_count"] == 0
    assert first["bucket_start_epoch"] % 300 == 0
    assert first["derived_from"] == "1m"

    missing = five_minute[1]
    assert missing["missing_minute_count"] == 1
    assert missing["valid_minute_count"] == 0
    assert missing["no_trade_minute_count"] == 4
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

    empty = five_minute[2]
    assert empty["status"] == "no_trade"
    assert empty["volume_sol"] == 0.0
    assert empty["trade_count"] == 0
    assert empty["no_trade_minute_count"] == 5
    assert empty["missing_minute_count"] == 0

    fifteen_minute = derive_candles(minute_rows, factor=15)
    assert len(fifteen_minute) == 1
    assert fifteen_minute[0]["status"] == "missing"
    assert fifteen_minute[0]["missing_minute_count"] == 1
    assert fifteen_minute[0]["valid_minute_count"] == 2
    assert fifteen_minute[0]["no_trade_minute_count"] == 12
    assert fifteen_minute[0]["open"] is None
    assert fifteen_minute[0]["volume_sol"] is None

    with pytest.raises(ValueError, match="greater than 1"):
        derive_candles(minute_rows, factor=1)
    with pytest.raises(ValueError, match="1m candle inputs"):
        derive_candles([{**valid0, "interval_seconds": 300}], factor=5)
    with pytest.raises(ValueError, match="unknown 1m candle status"):
        derive_candles([{**valid0, "status": "bogus"}], factor=5)
    with pytest.raises(ValueError, match="not minute-aligned"):
        derive_candles([{**valid0, "bucket_start_epoch": base + 1}], factor=5)
    with pytest.raises(ValueError, match="duplicate 1m candle"):
        derive_candles([valid0, valid0], factor=5)


def test_candles_reject_duplicate_pool_metadata_conflicts(tmp_path):
    pool = address("metadata-pool")
    first = trade_event(
        sig=signature("meta-1"),
        pool=pool,
        mint=address("meta-mint-1"),
        timestamp=HOUR_START + 1,
        local_timestamp=(HOUR_START + 1) * 1000,
    )
    second = trade_event(
        sig=signature("meta-2"),
        pool=pool,
        mint=address("meta-mint-2"),
        timestamp=HOUR_START + 2,
        local_timestamp=(HOUR_START + 2) * 1000,
    )
    _, normalized_path, _ = normalize_events(
        tmp_path, [first, second], name="metadata_conflict"
    )
    with pytest.raises(ValueError, match="conflicting pool metadata"):
        generate_1m_candles(
            [normalized_path],
            window_start_epoch=HOUR_START,
            window_end_epoch=HOUR_START + 3600,
            covered_hour_starts=[HOUR_START],
        )

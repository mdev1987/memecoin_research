"""Synthetic Shrine/PumpAPI event factories for Stage 1 invariant tests."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import orjson
import zstandard

from memecoin_research.data.fetch import parse_hour_label
from memecoin_research.data.io import iter_zstd_json
from memecoin_research.data.normalize import normalize_shrine_hour

WSOL = "So11111111111111111111111111111111111111112"
OTHER_QUOTE = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
HOUR_LABEL = "2026-12-05_12"
HOUR_START = parse_hour_label(HOUR_LABEL).start_epoch

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _b58encode(raw: bytes) -> str:
    number = int.from_bytes(raw, "big")
    encoded = ""
    while number:
        number, remainder = divmod(number, 58)
        encoded = _B58[remainder] + encoded
    padding = len(raw) - len(raw.lstrip(b"\x00"))
    return "1" * padding + encoded


def address(seed: str) -> str:
    return _b58encode(hashlib.sha256(f"address:{seed}".encode()).digest())


def signature(seed: str) -> str:
    return _b58encode(hashlib.sha256(f"signature:{seed}".encode()).digest() * 2)


def breakdown_entry(
    *,
    action: str = "buy",
    ix_index: int | None = 1,
    inner_index: int | None = 0,
    trader: str | None = None,
    quote_raw: int = 1_000_000_000,
    token_raw: int = 1_000_000_000_000,
    user_quote_raw: int | None = None,
    user_token_raw: int | None = None,
    quote_reserve_raw: int = 50_000_000_000,
    token_reserve_raw: int = 50_000_000_000_000,
    token_decimals: int = 6,
) -> dict[str, Any]:
    if user_quote_raw is None:
        user_quote_raw = quote_raw
    if user_token_raw is None:
        user_token_raw = token_raw
    entry: dict[str, Any] = {
        "action": action,
        "trader": trader or address("trader"),
        "quoteAmount": quote_raw / 1e9,
        "quoteAmountRaw": str(quote_raw),
        "tokenAmount": token_raw / (10**token_decimals),
        "tokenAmountRaw": str(token_raw),
        "userQuoteAmount": user_quote_raw / 1e9,
        "userQuoteAmountRaw": str(user_quote_raw),
        "userTokenAmount": user_token_raw / (10**token_decimals),
        "userTokenAmountRaw": str(user_token_raw),
        "quoteInPool": quote_reserve_raw / 1e9,
        "quoteInPoolRaw": str(quote_reserve_raw),
        "tokensInPool": token_reserve_raw / (10**token_decimals),
        "tokensInPoolRaw": str(token_reserve_raw),
    }
    if ix_index is not None:
        entry["ixIndex"] = ix_index
    if inner_index is not None:
        entry["innerIndex"] = inner_index
    return entry


def trade_event(
    *,
    action: str = "buy",
    protocol: str = "PUMPSWAP",
    sig: str | None = None,
    block: int = 100,
    tx_index: int = 1,
    ix_index: int | None = 1,
    inner_index: int | None = 0,
    timestamp: int | None = None,
    local_timestamp: int | None = None,
    hour_label: str = HOUR_LABEL,
    pool: str | None = None,
    mint: str | None = None,
    quote_mint: str = WSOL,
    tx_signer: str | None = None,
    quote_raw: int = 1_000_000_000,
    token_raw: int = 1_000_000_000_000,
    user_quote_raw: int | None = None,
    user_token_raw: int | None = None,
    top_quote_raw: int | None = None,
    top_token_raw: int | None = None,
    quote_reserve_raw: int = 50_000_000_000,
    token_reserve_raw: int = 50_000_000_000_000,
    breakdown: list[dict[str, Any]] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    hour_start = parse_hour_label(hour_label).start_epoch
    chain_ts = hour_start + 10 if timestamp is None else timestamp
    local_ts = chain_ts * 1000 + 100 if local_timestamp is None else local_timestamp
    top_quote = quote_raw if top_quote_raw is None else top_quote_raw
    top_token = token_raw if top_token_raw is None else top_token_raw
    event: dict[str, Any] = {
        "protocol": protocol,
        "action": action,
        "signature": signature("default") if sig is None else sig,
        "block": block,
        "txIndex": tx_index,
        "timestamp": chain_ts,
        "localTimestamp": local_ts,
        "txSigner": tx_signer or address("signer"),
        "pool": pool or address("pool"),
        "mint": mint or address("mint"),
        "quoteMint": quote_mint,
        "quoteAmount": top_quote / 1e9,
        "quoteAmountRaw": str(top_quote),
        "tokenAmount": top_token / 1e6,
        "tokenAmountRaw": str(top_token),
        "quoteInPool": quote_reserve_raw / 1e9,
        "quoteInPoolRaw": str(quote_reserve_raw),
        "tokensInPool": token_reserve_raw / 1e6,
        "tokensInPoolRaw": str(token_reserve_raw),
        "breakdown": [
            breakdown_entry(
                action=action,
                ix_index=ix_index,
                inner_index=inner_index,
                quote_raw=quote_raw,
                token_raw=token_raw,
                user_quote_raw=user_quote_raw,
                user_token_raw=user_token_raw,
                quote_reserve_raw=quote_reserve_raw,
                token_reserve_raw=token_reserve_raw,
            )
        ]
        if breakdown is None
        else breakdown,
    }
    if ix_index is not None:
        event["ixIndex"] = ix_index
    if inner_index is not None:
        event["innerIndex"] = inner_index
    if extra:
        event.update(extra)
    return event


def create_pool_event(
    *,
    sig: str,
    block: int = 100,
    tx_index: int = 1,
    ix_index: int | None = 1,
    inner_index: int | None = 0,
    timestamp: int | None = None,
    local_timestamp: int | None = None,
    hour_label: str = HOUR_LABEL,
    pool: str | None = None,
    mint: str | None = None,
    quote_mint: str = WSOL,
    quote_reserve_raw: int = 50_000_000_000,
    token_reserve_raw: int = 50_000_000_000_000,
    protocol: str = "PUMPSWAP",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    hour_start = parse_hour_label(hour_label).start_epoch
    chain_ts = hour_start + 10 if timestamp is None else timestamp
    local_ts = chain_ts * 1000 + 100 if local_timestamp is None else local_timestamp
    event: dict[str, Any] = {
        "protocol": protocol,
        "action": "createPool",
        "signature": sig,
        "block": block,
        "txIndex": tx_index,
        "timestamp": chain_ts,
        "localTimestamp": local_ts,
        "pool": pool or address("pool"),
        "mint": mint or address("mint"),
        "quoteMint": quote_mint,
        "quoteInPool": quote_reserve_raw / 1e9,
        "quoteInPoolRaw": str(quote_reserve_raw),
        "tokensInPool": token_reserve_raw / 1e6,
        "tokensInPoolRaw": str(token_reserve_raw),
        "creator": address("creator"),
    }
    if ix_index is not None:
        event["ixIndex"] = ix_index
    if inner_index is not None:
        event["innerIndex"] = inner_index
    if extra:
        event.update(extra)
    return event


def migrate_event(
    *,
    sig: str,
    block: int = 100,
    tx_index: int = 1,
    ix_index: int | None = 1,
    inner_index: int | None = 0,
    timestamp: int | None = None,
    local_timestamp: int | None = None,
    hour_label: str = HOUR_LABEL,
    mint: str | None = None,
    from_pool: str | None = None,
    to_pool: str | None = None,
    to_protocol: str = "PUMPSWAP",
    protocol: str = "PUMPFUN",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    hour_start = parse_hour_label(hour_label).start_epoch
    chain_ts = hour_start + 10 if timestamp is None else timestamp
    local_ts = chain_ts * 1000 + 100 if local_timestamp is None else local_timestamp
    event: dict[str, Any] = {
        "protocol": protocol,
        "action": "migrate",
        "signature": sig,
        "block": block,
        "txIndex": tx_index,
        "timestamp": chain_ts,
        "localTimestamp": local_ts,
        "mint": mint or address("mint"),
        "fromPool": from_pool or address("from_pool"),
        "toPool": to_pool or address("pool"),
        "toProtocol": to_protocol,
    }
    if ix_index is not None:
        event["ixIndex"] = ix_index
    if inner_index is not None:
        event["innerIndex"] = inner_index
    if extra:
        event.update(extra)
    return event


def write_raw_rows(path: Path, rows: list[dict[str, Any] | bytes | str]) -> None:
    lines: list[bytes] = []
    for row in rows:
        if isinstance(row, bytes):
            lines.append(row)
        elif isinstance(row, str):
            lines.append(row.encode())
        else:
            lines.append(orjson.dumps(row))
    payload = b"\n".join(lines) + (b"\n" if lines else b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(zstandard.ZstdCompressor().compress(payload))


def read_jsonl_zst(path: Path) -> list[dict[str, Any]]:
    return [row for _, row in iter_zstd_json(path)]


def normalize_events(
    tmp_path: Path,
    rows: list[dict[str, Any] | bytes | str],
    *,
    hour: str = HOUR_LABEL,
    name: str = "shrine",
) -> tuple[dict[str, Any], Path, list[dict[str, Any]]]:
    case_dir = tmp_path / name
    raw_path = case_dir / f"{hour}.raw.jsonl.zst"
    write_raw_rows(raw_path, rows)
    output_path = case_dir / "normalized" / f"{hour}.jsonl.zst"
    report = normalize_shrine_hour(raw_path, hour, output_path=output_path)
    return report, output_path, read_jsonl_zst(output_path)

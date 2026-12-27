"""Shrine event normalization, duplicate/reorg classification, and quarantine."""

from __future__ import annotations

import array
import hashlib
import math
import os
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import orjson

from .fetch import parse_hour_label
from .io import ZstdJsonlWriter, iter_zstd_json, iter_zstd_lines
from .validate import decode_base58, digest_archive

SCHEMA_VERSION = "stage1_v1"
WSOL = "So11111111111111111111111111111111111111112"
VOLATILE_FIELDS = frozenset({"localTimestamp", "pub", "recv", "pubUs", "recvUs"})
TOP_ADDRESS_FIELDS = (
    "txSigner",
    "pool",
    "mint",
    "quoteMint",
    "creator",
    "owner",
    "recipient",
    "fromPool",
    "toPool",
)
NOTIONAL_THRESHOLDS = (0.01, 0.5, 10.0)
REFERENCE_FIELDS = (
    "pool",
    "mint",
    "quoteMint",
    "creator",
    "fromPool",
    "toPool",
    "toProtocol",
    "launchpad",
    "quoteInPool",
    "quoteInPoolRaw",
    "tokensInPool",
    "tokensInPoolRaw",
    "quoteAmount",
    "quoteAmountRaw",
    "tokenAmount",
    "tokenAmountRaw",
    "owner",
    "recipient",
    "fee",
    "bucket",
    "amount",
    "amountRaw",
    "mayhemMode",
)


def parse_raw_int(value: Any) -> int | None:
    """Parse an integer raw amount from an int or decimal string; reject bool/float."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return None
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text[0] == "-":
            return -int(text[1:]) if text[1:].isdigit() else None
        return int(text) if text.isdigit() else None
    return None


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def canonical_digest(event: dict[str, Any]) -> bytes:
    """Canonical payload digest excluding only transport/observation fields."""
    payload = orjson.dumps(
        {key: value for key, value in event.items() if key not in VOLATILE_FIELDS},
        option=orjson.OPT_SORT_KEYS,
    )
    return hashlib.blake2b(payload, digest_size=16).digest()


def _infer_decimals_pair(raw: Any, ui: Any) -> int | None:
    raw_int = parse_raw_int(raw)
    if raw_int is None or raw_int <= 0 or not is_number(ui) or float(ui) <= 0:
        return None
    ratio = raw_int / float(ui)
    decimals = round(math.log10(ratio))
    if not 0 <= decimals <= 18:
        return None
    expected = float(ui) * (10**decimals)
    if abs(raw_int - expected) <= max(2.0, abs(raw_int) * 1e-5):
        return decimals
    return None


def infer_token_decimals(event: dict[str, Any]) -> int | None:
    """Infer base-token decimals from raw/UI amount pairs and require consistency."""
    candidates = [
        _infer_decimals_pair(event.get("tokenAmountRaw"), event.get("tokenAmount")),
        _infer_decimals_pair(event.get("tokensInPoolRaw"), event.get("tokensInPool")),
    ]
    resolved = [value for value in candidates if value is not None]
    if not resolved or len(set(resolved)) != 1:
        return None
    return resolved[0]


def _float_matches_raw(ui: Any, raw: int | None, decimals: int | None) -> bool:
    if raw is None or decimals is None or not is_number(ui):
        return False
    expected = raw / (10**decimals)
    return abs(float(ui) - expected) <= max(1e-9, abs(expected) * 1e-5)


def normalize_pumpswap_trade(event: dict[str, Any]) -> dict[str, Any]:
    """Normalize a PumpSwap trade at the breakdown level, preserving raw fields.

    Trader-side quote/token fields are selected from the program's two reported
    amounts, and action/notional are derived from signed net trader-side quote.
    """
    quote_mint = event.get("quoteMint")
    breakdown = event.get("breakdown")
    reasons: list[str] = []
    entries: list[dict[str, Any]] = []
    all_breakdown_reserves_positive = True
    reserve_scale_checked = 0
    reserve_scale_mismatches = 0

    if not isinstance(breakdown, list) or not breakdown:
        reasons.append("missing_breakdown")
        breakdown_list: list[Any] = []
    else:
        breakdown_list = breakdown

    for index, entry in enumerate(breakdown_list):
        if not isinstance(entry, dict):
            reasons.append("invalid_breakdown_entry")
            all_breakdown_reserves_positive = False
            continue
        entry_action = entry.get("action")
        if entry_action not in ("buy", "sell"):
            reasons.append("invalid_breakdown_action")
            all_breakdown_reserves_positive = False
            continue
        quote_raw = parse_raw_int(entry.get("quoteAmountRaw"))
        token_raw = parse_raw_int(entry.get("tokenAmountRaw"))
        user_quote_raw = parse_raw_int(entry.get("userQuoteAmountRaw"))
        user_token_raw = parse_raw_int(entry.get("userTokenAmountRaw"))
        if (
            quote_raw is None
            or token_raw is None
            or quote_raw <= 0
            or token_raw <= 0
        ):
            reasons.append("invalid_breakdown_amount")
            all_breakdown_reserves_positive = False
            continue

        if entry_action == "buy":
            trader_quote_raw = (
                user_quote_raw
                if user_quote_raw is not None and user_quote_raw > quote_raw
                else quote_raw
            )
            trader_token_raw = user_token_raw if user_token_raw is not None else token_raw
        else:
            trader_quote_raw = user_quote_raw if user_quote_raw is not None else quote_raw
            trader_token_raw = (
                user_token_raw
                if user_token_raw is not None and user_token_raw > token_raw
                else token_raw
            )

        bd_quote_reserve = parse_raw_int(entry.get("quoteInPoolRaw"))
        bd_token_reserve = parse_raw_int(entry.get("tokensInPoolRaw"))
        if (
            bd_quote_reserve is None
            or bd_quote_reserve <= 0
            or bd_token_reserve is None
            or bd_token_reserve <= 0
        ):
            all_breakdown_reserves_positive = False

        entries.append(
            {
                "index": index,
                "action": entry_action,
                "ixIndex": entry.get("ixIndex") if isinstance(entry.get("ixIndex"), int) else None,
                "innerIndex": (
                    entry.get("innerIndex") if isinstance(entry.get("innerIndex"), int) else None
                ),
                "trader": entry.get("trader"),
                "pool_quote_amount": entry.get("quoteAmount"),
                "pool_token_amount": entry.get("tokenAmount"),
                "user_quote_amount": entry.get("userQuoteAmount"),
                "user_token_amount": entry.get("userTokenAmount"),
                "pool_quote_amount_raw": quote_raw,
                "pool_token_amount_raw": token_raw,
                "user_quote_amount_raw": user_quote_raw,
                "user_token_amount_raw": user_token_raw,
                "trader_quote_amount_raw": trader_quote_raw,
                "trader_token_amount_raw": trader_token_raw,
                "quote_in_pool": entry.get("quoteInPool"),
                "tokens_in_pool": entry.get("tokensInPool"),
                "quote_in_pool_raw": bd_quote_reserve,
                "tokens_in_pool_raw": bd_token_reserve,
            }
        )

    top_quote_raw = parse_raw_int(event.get("quoteAmountRaw"))
    top_token_raw = parse_raw_int(event.get("tokenAmountRaw"))
    top_quote_reserve = parse_raw_int(event.get("quoteInPoolRaw"))
    top_token_reserve = parse_raw_int(event.get("tokensInPoolRaw"))
    event_reserves_positive = (
        top_quote_reserve is not None
        and top_quote_reserve > 0
        and top_token_reserve is not None
        and top_token_reserve > 0
    )
    if not event_reserves_positive:
        reasons.append("missing_or_nonpositive_reserve")
    if breakdown_list and entries and not all_breakdown_reserves_positive:
        reasons.append("missing_or_nonpositive_reserve")
    if breakdown_list and (
        not entries or len(entries) != len(breakdown_list)
    ):
        all_breakdown_reserves_positive = False
    if quote_mint != WSOL:
        reasons.append("unsupported_non_wsol_quote")

    virtual_fields = int("virtualQuoteReserves" in event) + int("virtualTokenReserves" in event)
    virtual_kind = (
        "quote"
        if "virtualQuoteReserves" in event and "virtualTokenReserves" not in event
        else "token"
        if "virtualTokenReserves" in event and "virtualQuoteReserves" not in event
        else "both"
        if virtual_fields == 2
        else None
    )

    norm: dict[str, Any] = {
        "quote_mint": quote_mint,
        "breakdown_len": len(breakdown_list),
        "entries": entries,
        "top_quote_amount_raw": top_quote_raw,
        "top_token_amount_raw": top_token_raw,
        "top_quote_in_pool_raw": top_quote_reserve,
        "top_tokens_in_pool_raw": top_token_reserve,
        "event_reserves_positive": event_reserves_positive,
        "all_breakdown_reserves_positive": all_breakdown_reserves_positive
        if breakdown_list
        else None,
        "reserves_equal_first_breakdown": None,
        "reserve_scale_checks": 0,
        "reserve_scale_mismatches": 0,
        "virtual_event_kind": virtual_kind,
        "pool_side_quote_raw_signed_net": None,
        "pool_side_token_raw_signed_net": None,
        "trader_quote_raw_signed_net": None,
        "trader_token_raw_signed_net": None,
        "trader_quote_raw_abs": None,
        "trader_token_raw_abs": None,
        "normalized_action": None,
        "wsol_notional": None,
        "token_decimals": None,
        "normalized_trade_token_amount": None,
        "normalized_price_sol": None,
        "price_status": "not_computed",
        "reserve_convention": "pre_trade",
        "status": "ok",
        "reasons": reasons,
    }

    if entries and breakdown_list:
        first = entries[0]
        if top_quote_reserve is not None and top_token_reserve is not None:
            norm["reserves_equal_first_breakdown"] = (
                top_quote_reserve == first["quote_in_pool_raw"]
                and top_token_reserve == first["tokens_in_pool_raw"]
            )

    if not reasons:
        pool_quote_signed = 0
        pool_token_signed = 0
        trader_quote_signed = 0
        trader_token_signed = 0
        for entry in entries:
            sign = 1 if entry["action"] == "buy" else -1
            pool_quote_signed += sign * entry["pool_quote_amount_raw"]
            pool_token_signed += sign * entry["pool_token_amount_raw"]
            trader_quote_signed += sign * entry["trader_quote_amount_raw"]
            trader_token_signed += sign * entry["trader_token_amount_raw"]
        norm["pool_side_quote_raw_signed_net"] = pool_quote_signed
        norm["pool_side_token_raw_signed_net"] = pool_token_signed
        norm["trader_quote_raw_signed_net"] = trader_quote_signed
        norm["trader_token_raw_signed_net"] = trader_token_signed
        norm["trader_quote_raw_abs"] = abs(trader_quote_signed)
        norm["trader_token_raw_abs"] = abs(trader_token_signed)
        if trader_quote_signed > 0:
            norm["normalized_action"] = "buy"
        elif trader_quote_signed < 0:
            norm["normalized_action"] = "sell"
            norm["wsol_notional"] = abs(trader_quote_signed) / 1e9
        else:
            reasons.append("zero_net_trader_quote")
        if norm["normalized_action"] == "buy":
            norm["wsol_notional"] = abs(trader_quote_signed) / 1e9

        decimals = infer_token_decimals(event)
        norm["token_decimals"] = decimals
        if decimals is None:
            reasons.append("token_decimals_unresolved")
            norm["price_status"] = "token_decimals_unresolved"
        elif trader_token_signed != 0 and norm["wsol_notional"] is not None:
            token_amount = abs(trader_token_signed) / (10**decimals)
            norm["normalized_trade_token_amount"] = token_amount
            if token_amount > 0:
                norm["normalized_price_sol"] = norm["wsol_notional"] / token_amount
                norm["price_status"] = "ok"
            else:
                norm["price_status"] = "zero_net_token"
        else:
            norm["price_status"] = "zero_net_token" if trader_token_signed == 0 else "invalid"

        if decimals is not None:
            if is_number(event.get("quoteInPool")):
                reserve_scale_checked += 1
                if not _float_matches_raw(event.get("quoteInPool"), top_quote_reserve, 9):
                    reserve_scale_mismatches += 1
            if is_number(event.get("tokensInPool")):
                reserve_scale_checked += 1
                if not _float_matches_raw(event.get("tokensInPool"), top_token_reserve, decimals):
                    reserve_scale_mismatches += 1
            for entry in entries:
                if is_number(entry.get("quote_in_pool")):
                    reserve_scale_checked += 1
                    if not _float_matches_raw(
                        entry.get("quote_in_pool"), entry["quote_in_pool_raw"], 9
                    ):
                        reserve_scale_mismatches += 1
                if is_number(entry.get("tokens_in_pool")):
                    reserve_scale_checked += 1
                    if not _float_matches_raw(
                        entry.get("tokens_in_pool"), entry["tokens_in_pool_raw"], decimals
                    ):
                        reserve_scale_mismatches += 1
        norm["reserve_scale_checks"] = reserve_scale_checked
        norm["reserve_scale_mismatches"] = reserve_scale_mismatches
        if reserve_scale_mismatches:
            reasons.append("reserve_scale_mismatch")

    if reasons:
        norm["status"] = reasons[0]
    return norm


def _notional_band(value: float | None) -> str:
    if value is None:
        return "unavailable"
    if value < 0.01:
        return "below_min_notional"
    if value < 0.5:
        return "in_min_notional_below_first_print"
    if value < 10.0:
        return "in_first_print_bounds"
    return "above_first_print_cap"


def pumpswap_trade_summary(
    event: dict[str, Any], normalization: dict[str, Any]
) -> dict[str, Any]:
    """Compact canonical trade view with raw and normalized values side by side."""
    quote_reserve_raw = parse_raw_int(event.get("quoteInPoolRaw"))
    token_reserve_raw = parse_raw_int(event.get("tokensInPoolRaw"))
    top_quote_amount_raw = parse_raw_int(event.get("quoteAmountRaw"))
    return {
        "pool": event.get("pool"),
        "mint": event.get("mint"),
        "quote_mint": event.get("quoteMint"),
        "side": normalization.get("normalized_action"),
        "normalization_status": normalization.get("status"),
        "normalization_reasons": sorted(set(normalization.get("reasons", []))),
        "top_level_action_raw": event.get("action"),
        "top_level_quote_amount_raw": top_quote_amount_raw,
        "top_level_quote_amount_sol": (
            top_quote_amount_raw / 1e9
            if top_quote_amount_raw is not None and event.get("quoteMint") == WSOL
            else None
        ),
        "trader_quote_raw_signed_net": normalization.get("trader_quote_raw_signed_net"),
        "trader_quote_raw_abs": normalization.get("trader_quote_raw_abs"),
        "trader_token_raw_signed_net": normalization.get("trader_token_raw_signed_net"),
        "trader_token_raw_abs": normalization.get("trader_token_raw_abs"),
        "normalized_notional_sol": normalization.get("wsol_notional"),
        "normalized_token_amount": normalization.get("normalized_trade_token_amount"),
        "normalized_price_sol": normalization.get("normalized_price_sol"),
        "price_status": normalization.get("price_status"),
        "token_decimals": normalization.get("token_decimals"),
        "pre_trade_quote_reserve_raw": quote_reserve_raw,
        "pre_trade_quote_reserve_sol": (
            quote_reserve_raw / 1e9 if quote_reserve_raw is not None else None
        ),
        "pre_trade_token_reserve_raw": token_reserve_raw,
        "event_reserves_positive": normalization.get("event_reserves_positive"),
        "all_breakdown_reserves_positive": normalization.get(
            "all_breakdown_reserves_positive"
        ),
        "reserve_convention": "pre_trade",
        "breakdown_len": normalization.get("breakdown_len"),
    }


def _reference_fields(event: dict[str, Any]) -> dict[str, Any]:
    return {key: event[key] for key in REFERENCE_FIELDS if key in event}


def _quantiles(values: array.array, *, scale: float = 1.0) -> dict[str, Any] | None:
    if not values:
        return None
    ordered = sorted(values)
    n = len(ordered)

    def q(fraction: float) -> float:
        return ordered[round((n - 1) * fraction)] / scale

    return {
        "n": n,
        "min": ordered[0] / scale,
        "p50": q(0.5),
        "p95": q(0.95),
        "p99": q(0.99),
        "max": ordered[-1] / scale,
        "mean": sum(ordered) / n / scale,
    }


def _float_quantiles(values: array.array) -> dict[str, Any] | None:
    if not values:
        return None
    ordered = sorted(values)
    n = len(ordered)

    def q(fraction: float) -> float:
        return ordered[round((n - 1) * fraction)]

    return {
        "n": n,
        "min": ordered[0],
        "p50": q(0.5),
        "p95": q(0.95),
        "p99": q(0.99),
        "max": ordered[-1],
        "mean": sum(ordered) / n,
    }


def _base_row(
    *,
    hour_label: str,
    source_line: int,
    archive_sha256: str,
    canonical_id: bytes,
    event: dict[str, Any] | None,
) -> dict[str, Any]:
    event = event or {}
    return {
        "schema_version": SCHEMA_VERSION,
        "provider": "shrine",
        "source_hour": hour_label,
        "source_line": source_line,
        "source_archive_sha256": archive_sha256,
        "raw_payload_ref": {
            "archive_sha256": archive_sha256,
            "hour": hour_label,
            "line": source_line,
        },
        "canonical_id": canonical_id.hex(),
        "canonical_duplicate": False,
        "duplicate_of_line": None,
        "raw_duplicate": False,
        "reorg_candidate": False,
        "disposition": None,
        "quarantine_reasons": [],
        "warnings": [],
        "protocol": event.get("protocol"),
        "action": event.get("action"),
        "block": event.get("block") if isinstance(event.get("block"), int) else None,
        "txIndex": event.get("txIndex") if isinstance(event.get("txIndex"), int) else None,
        "ixIndex": event.get("ixIndex") if isinstance(event.get("ixIndex"), int) else None,
        "innerIndex": (
            event.get("innerIndex") if isinstance(event.get("innerIndex"), int) else None
        ),
        "signature": event.get("signature"),
        "timestamp": event.get("timestamp")
        if isinstance(event.get("timestamp"), (int, float))
        else None,
        "localTimestamp": event.get("localTimestamp")
        if isinstance(event.get("localTimestamp"), (int, float))
        else None,
        "mint": event.get("mint"),
        "quoteMint": event.get("quoteMint"),
        "pool": event.get("pool"),
        "txSigner": event.get("txSigner"),
    }


def normalize_shrine_hour(
    raw_path: Path,
    hour: str,
    *,
    output_path: Path,
    archive_sha256: str | None = None,
) -> dict[str, Any]:
    """Stream one Shrine hour into normalized JSONL.zst plus quality report.

    Raw archives are never modified. Canonical duplicates are detected before
    any candidate/migration list is built, and reorg-like same-signature
    different-position events are quarantined conservatively.
    """
    raw_path = Path(raw_path)
    output_path = Path(output_path)
    spec = parse_hour_label(hour)
    hour_label = spec.label
    hour_start = spec.start_epoch
    hour_end = hour_start + 3600
    archive = digest_archive(raw_path)
    if archive_sha256 is not None and archive_sha256.lower() != archive.sha256:
        raise ValueError(f"provided archive hash does not match {raw_path}")
    archive_sha256 = archive.sha256

    counts_protocol: Counter[str] = Counter()
    counts_action: Counter[str] = Counter()
    counts_protocol_action: Counter[str] = Counter()
    disposition_counts: Counter[str] = Counter()
    reason_counts: Counter[str] = Counter()
    warning_counts: Counter[str] = Counter()

    lines = 0
    nonempty_lines = 0
    blank_lines = 0
    malformed_lines = 0
    decompressed_bytes = 0

    canonical_seen: dict[bytes, int] = {}
    duplicate_groups: dict[bytes, list[Any]] = {}
    raw_seen: set[bytes] = set()
    raw_duplicate_total = 0
    raw_duplicate_by_pa: Counter[str] = Counter()
    canonical_duplicate_by_pa: Counter[str] = Counter()
    canonical_duplicate_extra = 0

    signature_positions: dict[str, set[tuple[int, int]]] = defaultdict(set)
    signature_conflicts: dict[str, set[tuple[int | None, int | None]]] = {}
    identity_payload_seen: dict[bytes, bytes] = {}
    same_identity_diff_payload = 0
    same_identity_diff_payload_by_pa: Counter[str] = Counter()
    same_identity_examples: list[dict[str, Any]] = []

    address_stats: dict[str, Counter[str]] = defaultdict(Counter)
    signature_stats: Counter[str] = Counter()
    decode_cache: dict[str, int | None] = {}

    timestamp_presence: Counter[str] = Counter()
    timestamp_non_numeric: Counter[str] = Counter()
    timestamp_min: dict[str, float] = {}
    timestamp_max: dict[str, float] = {}
    local_outside_hour = 0
    chain_containment: Counter[str] = Counter()
    local_minus_chain = array.array("q")
    local_minus_pub = array.array("q")
    pub_minus_recv = array.array("q")
    local_minus_recv = array.array("q")
    pub_us_mod = array.array("q")
    recv_us_mod = array.array("q")
    pub_us_minus = array.array("q")
    recv_us_minus = array.array("q")
    negative_local_chain = 0
    negative_local_chain_examples: list[dict[str, Any]] = []

    ordering: Counter[str] = Counter()
    previous_local: int | None = None
    previous_key: tuple[int, int] | None = None
    max_block_back = 0
    max_local_back = 0
    ordering_examples: list[dict[str, Any]] = []

    trade_raw_bad_by_pa: Counter[str] = Counter()
    breakdown_len_hist: Counter[int] = Counter()
    pumpswap = Counter()
    ps_norm_status: Counter[str] = Counter()
    ps_quote_mint_non_wsol: Counter[str] = Counter()
    ps_wsol_count = 0
    ps_total_count = 0
    ps_action_mismatch = 0
    ps_virtual_event_kind: Counter[str] = Counter()
    norm_diff_abs: array.array = array.array("d")
    norm_diff_pct: array.array = array.array("d")
    norm_threshold_crossings: Counter[str] = Counter()
    ps_missing_breakdown = 0
    ps_invalid_breakdown = 0
    ps_reserve_scale_checks = 0
    ps_reserve_scale_mismatches = 0
    reference_action_counts: Counter[str] = Counter()

    temp_path = output_path.with_name(f".{output_path.name}.provisional.tmp")
    output_path.parent.mkdir(parents=True, exist_ok=True)

    def decoded_len(value: Any) -> int | None:
        if not isinstance(value, str) or not value:
            return None
        if value in decode_cache:
            return decode_cache[value]
        try:
            length: int | None = len(decode_base58(value))
        except ValueError:
            length = None
        decode_cache[value] = length
        return length

    def valid_len(value: Any, expected: int) -> bool:
        return decoded_len(value) == expected

    try:
        with ZstdJsonlWriter(temp_path) as writer:
            for line_no, raw_line in enumerate(iter_zstd_lines(raw_path), 1):
                lines += 1
                decompressed_bytes += len(raw_line)
                raw = raw_line.strip()
                if not raw:
                    blank_lines += 1
                    continue
                nonempty_lines += 1
                try:
                    event = orjson.loads(raw)
                except orjson.JSONDecodeError:
                    malformed_lines += 1
                    writer.write(
                        {
                            "schema_version": SCHEMA_VERSION,
                            "provider": "shrine",
                            "source_hour": hour_label,
                            "source_line": line_no,
                            "source_archive_sha256": archive_sha256,
                            "malformed_json": True,
                            "disposition": "malformed",
                            "quarantine_reasons": ["malformed_json"],
                        }
                    )
                    continue
                if not isinstance(event, dict):
                    malformed_lines += 1
                    writer.write(
                        {
                            "schema_version": SCHEMA_VERSION,
                            "provider": "shrine",
                            "source_hour": hour_label,
                            "source_line": line_no,
                            "source_archive_sha256": archive_sha256,
                            "malformed_json": True,
                            "disposition": "malformed",
                            "quarantine_reasons": ["json_not_object"],
                        }
                    )
                    continue

                action = event.get("action")
                protocol = event.get("protocol")
                pa_key = f"{protocol}:{action}"
                counts_action[str(action)] += 1
                counts_protocol[str(protocol)] += 1
                counts_protocol_action[pa_key] += 1

                block = event.get("block") if isinstance(event.get("block"), int) else None
                tx_index = event.get("txIndex") if isinstance(event.get("txIndex"), int) else None
                signature = event.get("signature")
                local_ts = (
                    event.get("localTimestamp")
                    if isinstance(event.get("localTimestamp"), int)
                    else None
                )

                canonical_id = canonical_digest(event)
                first_line = canonical_seen.get(canonical_id)
                is_duplicate = first_line is not None
                raw_hash = hashlib.blake2b(raw, digest_size=16).digest()
                is_raw_duplicate = raw_hash in raw_seen
                raw_seen.add(raw_hash)
                line_breakdown = event.get("breakdown")
                if isinstance(line_breakdown, list):
                    breakdown_len_hist[len(line_breakdown)] += 1

                if is_duplicate:
                    canonical_duplicate_extra += 1
                    canonical_duplicate_by_pa[pa_key] += 1
                    if is_raw_duplicate:
                        raw_duplicate_total += 1
                        raw_duplicate_by_pa[pa_key] += 1
                    group = duplicate_groups.get(canonical_id)
                    if group is None:
                        duplicate_groups[canonical_id] = [
                            first_line,
                            line_no,
                            2,
                            protocol,
                            action,
                        ]
                    else:
                        group[1] = line_no
                        group[2] += 1
                else:
                    canonical_seen[canonical_id] = line_no

                if (
                    isinstance(signature, str)
                    and signature
                    and block is not None
                    and tx_index is not None
                ):
                    identity = orjson.dumps(
                        [
                            protocol,
                            action,
                            signature,
                            block,
                            tx_index,
                            event.get("pool"),
                            event.get("mint"),
                        ],
                        option=orjson.OPT_SORT_KEYS,
                    )
                    identity_key = hashlib.blake2b(identity, digest_size=16).digest()
                    previous_payload = identity_payload_seen.get(identity_key)
                    if previous_payload is None:
                        identity_payload_seen[identity_key] = canonical_id
                    elif previous_payload != canonical_id:
                        same_identity_diff_payload += 1
                        same_identity_diff_payload_by_pa[pa_key] += 1
                        if len(same_identity_examples) < 5:
                            same_identity_examples.append(
                                {
                                    "line": line_no,
                                    "protocol": protocol,
                                    "action": action,
                                    "signature": signature,
                                    "block": block,
                                    "txIndex": tx_index,
                                }
                            )

                for field_name in TOP_ADDRESS_FIELDS:
                    if field_name not in event:
                        continue
                    value = event[field_name]
                    stats = address_stats[field_name]
                    if value is None or value == "":
                        stats["missing_or_empty"] += 1
                    else:
                        stats["present"] += 1
                        if valid_len(value, 32):
                            stats["valid_32_bytes"] += 1
                        else:
                            stats["invalid"] += 1
                if signature is None or signature == "":
                    signature_stats["missing_or_empty"] += 1
                else:
                    signature_stats["present"] += 1
                    if valid_len(signature, 64):
                        signature_stats["valid_64_bytes"] += 1
                    else:
                        signature_stats["invalid"] += 1

                for field_name in (
                    "timestamp",
                    "localTimestamp",
                    "pub",
                    "recv",
                    "pubUs",
                    "recvUs",
                ):
                    if field_name not in event:
                        continue
                    value = event[field_name]
                    timestamp_presence[field_name] += 1
                    if not is_number(value):
                        timestamp_non_numeric[field_name] += 1
                    else:
                        numeric = float(value)
                        if field_name not in timestamp_min or numeric < timestamp_min[field_name]:
                            timestamp_min[field_name] = numeric
                        if field_name not in timestamp_max or numeric > timestamp_max[field_name]:
                            timestamp_max[field_name] = numeric

                chain_ts = (
                    int(event["timestamp"])
                    if isinstance(event.get("timestamp"), (int, float))
                    and not isinstance(event.get("timestamp"), bool)
                    else None
                )
                pub_ts = event.get("pub") if isinstance(event.get("pub"), int) else None
                recv_ts = event.get("recv") if isinstance(event.get("recv"), int) else None
                pub_us = event.get("pubUs") if isinstance(event.get("pubUs"), int) else None
                recv_us = event.get("recvUs") if isinstance(event.get("recvUs"), int) else None
                if local_ts is not None and not (hour_start * 1000 <= local_ts < hour_end * 1000):
                    local_outside_hour += 1
                if chain_ts is not None:
                    if chain_ts < hour_start:
                        chain_containment["before"] += 1
                    elif chain_ts >= hour_end:
                        chain_containment["after"] += 1
                    else:
                        chain_containment["within"] += 1
                if chain_ts is not None and local_ts is not None:
                    delta = local_ts - chain_ts * 1000
                    local_minus_chain.append(delta)
                    if delta < 0:
                        negative_local_chain += 1
                        if len(negative_local_chain_examples) < 3:
                            negative_local_chain_examples.append(
                                {
                                    "line": line_no,
                                    "timestamp": chain_ts,
                                    "localTimestamp": local_ts,
                                    "delta_ms": delta,
                                }
                            )
                if local_ts is not None and pub_ts is not None:
                    local_minus_pub.append(local_ts - pub_ts)
                if pub_ts is not None and recv_ts is not None:
                    pub_minus_recv.append(pub_ts - recv_ts)
                if local_ts is not None and recv_ts is not None:
                    local_minus_recv.append(local_ts - recv_ts)
                if pub_us is not None and pub_ts is not None:
                    pub_us_mod.append(pub_us % 1000)
                    pub_us_minus.append(pub_us - pub_ts * 1000)
                if recv_us is not None and recv_ts is not None:
                    recv_us_mod.append(recv_us % 1000)
                    recv_us_minus.append(recv_us - recv_ts * 1000)

                if (
                    previous_local is not None
                    and local_ts is not None
                    and local_ts < previous_local
                ):
                    ordering["local_ms_adjacent_decrease"] += 1
                    max_local_back = max(max_local_back, previous_local - local_ts)
                if local_ts is not None:
                    previous_local = local_ts
                if block is not None and tx_index is not None:
                    current_key = (block, tx_index)
                    if previous_key is not None:
                        previous_block, previous_tx = previous_key
                        if block < previous_block:
                            ordering["block_adjacent_decrease"] += 1
                            max_block_back = max(max_block_back, previous_block - block)
                            if len(ordering_examples) < 5:
                                ordering_examples.append(
                                    {
                                        "line": line_no,
                                        "previous": list(previous_key),
                                        "current": list(current_key),
                                        "kind": "block",
                                    }
                                )
                        elif block == previous_block:
                            if tx_index < previous_tx:
                                ordering["same_block_tx_adjacent_decrease"] += 1
                            elif tx_index == previous_tx:
                                ordering["same_block_tx_repeat"] += 1
                            else:
                                ordering["same_block_tx_increase"] += 1
                        else:
                            ordering["block_adjacent_increase"] += 1
                    previous_key = current_key

                if (
                    isinstance(signature, str)
                    and signature
                    and block is not None
                    and tx_index is not None
                ):
                    signature_positions[signature].add((block, tx_index))

                if is_duplicate:
                    row = _base_row(
                        hour_label=hour_label,
                        source_line=line_no,
                        archive_sha256=archive_sha256,
                        canonical_id=canonical_id,
                        event=event,
                    )
                    row["canonical_duplicate"] = True
                    row["duplicate_of_line"] = first_line
                    row["raw_duplicate"] = is_raw_duplicate
                    row["disposition"] = "canonical_duplicate"
                    row["quarantine_reasons"] = ["canonical_duplicate"]
                    writer.write(row)
                    continue

                row = _base_row(
                    hour_label=hour_label,
                    source_line=line_no,
                    archive_sha256=archive_sha256,
                    canonical_id=canonical_id,
                    event=event,
                )
                reasons: list[str] = []
                warnings: list[str] = []
                reference: dict[str, Any] = _reference_fields(event)
                normalization: dict[str, Any] | None = None
                trade_summary: dict[str, Any] | None = None
                disposition = "scope_excluded"

                if action in ("buy", "sell"):
                    quote_raw_bad = (
                        parse_raw_int(event.get("quoteAmountRaw")) is None
                        or parse_raw_int(event.get("quoteAmountRaw")) <= 0
                        or parse_raw_int(event.get("tokenAmountRaw")) is None
                        or parse_raw_int(event.get("tokenAmountRaw")) <= 0
                    )
                    if quote_raw_bad:
                        trade_raw_bad_by_pa[pa_key] += 1

                if protocol == "PUMPSWAP" and action in ("buy", "sell"):
                    ps_total_count += 1
                    if signature is None or signature == "":
                        reasons.append("missing_signature")
                    elif not valid_len(signature, 64):
                        reasons.append("invalid_signature")
                    for field_name in ("pool", "mint", "quoteMint", "txSigner"):
                        value = event.get(field_name)
                        if value is None or value == "":
                            reasons.append(f"missing_{field_name}")
                        elif not valid_len(value, 32):
                            reasons.append(f"invalid_address_{field_name}")
                    if chain_ts is None:
                        reasons.append("missing_or_invalid_timestamp")
                    elif not (hour_start <= chain_ts < hour_end):
                        reasons.append("chain_timestamp_outside_archive_hour")
                    if event.get("quoteMint") == WSOL:
                        ps_wsol_count += 1
                    else:
                        ps_quote_mint_non_wsol[str(event.get("quoteMint"))] += 1

                    normalization = normalize_pumpswap_trade(event)
                    trade_summary = pumpswap_trade_summary(event, normalization)
                    ps_norm_status[normalization["status"]] += 1
                    norm_reasons = sorted(set(normalization["reasons"]))
                    normalization["reasons"] = norm_reasons
                    reasons.extend(reason for reason in norm_reasons if reason not in reasons)
                    if normalization["normalized_action"] is not None and action != normalization[
                        "normalized_action"
                    ]:
                        ps_action_mismatch += 1
                        warnings.append("top_level_action_differs_from_normalized")
                    if normalization["price_status"] != "ok":
                        warnings.append(f"price_{normalization['price_status']}")

                    if normalization["event_reserves_positive"]:
                        pumpswap["event_reserves_positive"] += 1
                    if normalization["all_breakdown_reserves_positive"] is True:
                        pumpswap["all_breakdown_reserves_positive"] += 1
                    if normalization["reserves_equal_first_breakdown"] is True:
                        pumpswap["event_reserves_equal_first_breakdown"] += 1
                    elif normalization["reserves_equal_first_breakdown"] is False:
                        pumpswap["event_reserves_differ_first_breakdown"] += 1
                    if normalization["virtual_event_kind"]:
                        ps_virtual_event_kind[str(normalization["virtual_event_kind"])] += 1
                    ps_reserve_scale_checks += normalization["reserve_scale_checks"]
                    ps_reserve_scale_mismatches += normalization["reserve_scale_mismatches"]
                    if normalization["breakdown_len"] == 0:
                        ps_missing_breakdown += 1
                    if (
                        "invalid_breakdown_amount" in norm_reasons
                        or "invalid_breakdown_entry" in norm_reasons
                    ):
                        ps_invalid_breakdown += 1

                    if (
                        normalization["wsol_notional"] is not None
                        and normalization["top_quote_amount_raw"]
                    ):
                        top_sol = normalization["top_quote_amount_raw"] / 1e9
                        normalized = normalization["wsol_notional"]
                        diff = abs(top_sol - normalized)
                        norm_diff_abs.append(diff)
                        if top_sol > 0:
                            norm_diff_pct.append(diff / top_sol)
                        for threshold in NOTIONAL_THRESHOLDS:
                            if (top_sol < threshold) != (normalized < threshold):
                                norm_threshold_crossings[f"{threshold:g}"] += 1

                    if not reasons:
                        disposition = "accepted_research_trade"
                    elif set(reasons) == {"unsupported_non_wsol_quote"}:
                        disposition = "scope_excluded"
                    else:
                        disposition = "quarantined"
                elif action == "migrate" and event.get("toProtocol") == "PUMPSWAP":
                    disposition = "reference_action"
                    reference = _reference_fields(event)
                    reference_action_counts["migrate_to_pumpswap"] += 1
                elif protocol == "PUMPSWAP":
                    disposition = "reference_action"
                    reference = _reference_fields(event)
                    reference_action_counts[str(action)] += 1
                elif protocol in ("ORCA", "METEORA", "METEORA_DBC"):
                    disposition = "quarantined"
                    reasons.append("protocol_quarantined_from_pumpswap_lane")
                elif protocol == "RAYDIUM":
                    disposition = "scope_excluded"
                    reasons.append(
                        "raydium_live_only_trade"
                        if action in ("buy", "sell")
                        else "raydium_auxiliary_action"
                    )
                else:
                    disposition = "scope_excluded"
                    reasons.append("outside_pumpswap_research_lane")

                row["disposition"] = disposition
                row["quarantine_reasons"] = sorted(set(reasons))
                row["warnings"] = sorted(set(warnings))
                if reference is not None:
                    row["reference"] = reference
                if normalization is not None:
                    row["normalization"] = normalization
                if trade_summary is not None:
                    row["trade"] = trade_summary
                disposition_counts[disposition] += 1
                for reason in row["quarantine_reasons"]:
                    reason_counts[reason] += 1
                for warning in row["warnings"]:
                    warning_counts[warning] += 1
                writer.write(row)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise

    signature_conflicts = {
        sig: positions
        for sig, positions in signature_positions.items()
        if len(positions) > 1
    }
    conflict_reasons: dict[str, str] = {}
    for sig, positions in signature_conflicts.items():
        blocks = {position[0] for position in positions}
        conflict_reasons[sig] = (
            "same_signature_multiple_blocks"
            if len(blocks) > 1
            else "same_signature_multiple_tx_positions"
        )
    conflict_signatures = set(signature_conflicts)
    reorg_candidate_rows = 0
    reorg_quarantined_rows = 0
    final_dispositions: Counter[str] = Counter()
    final_reason_counts: Counter[str] = Counter()
    final_path = output_path.with_name(f".{output_path.name}.final.tmp")
    final_path.unlink(missing_ok=True)
    try:
        with ZstdJsonlWriter(final_path) as writer:
            for _, row in iter_zstd_json(temp_path):
                if (
                    row.get("signature") in conflict_signatures
                    and not row.get("canonical_duplicate")
                    and row.get("disposition") not in ("malformed",)
                ):
                    row["reorg_candidate"] = True
                    reorg_candidate_rows += 1
                    row["disposition"] = "quarantined"
                    reorg_quarantined_rows += 1
                    reasons = set(row.get("quarantine_reasons", []))
                    reasons.add(conflict_reasons[str(row["signature"])])
                    row["quarantine_reasons"] = sorted(reasons)
                final_dispositions[str(row.get("disposition"))] += 1
                for reason in row.get("quarantine_reasons", []):
                    final_reason_counts[reason] += 1
                writer.write(row)
        os.replace(final_path, output_path)
    except Exception:
        final_path.unlink(missing_ok=True)
        raise
    finally:
        temp_path.unlink(missing_ok=True)
    normalized_digest = digest_archive(output_path)

    # Correct disposition counts after reorg patches (recorded from final file).
    groups = list(duplicate_groups.values())
    near_groups = sum(1 for group in groups if group[1] - group[0] < 100)
    far_groups = len(groups) - near_groups
    far_span_lines = [
        (group[0], group[1]) for group in groups if group[1] - group[0] >= 100
    ]
    duplicate_group_hist = Counter(group[2] for group in groups)
    reorg_details = [
        {
            "signature": sig,
            "reason": conflict_reasons[sig],
            "positions": [list(position) for position in sorted(positions)],
        }
        for sig, positions in sorted(signature_conflicts.items())
    ]
    address_summary = {
        field_name: dict(sorted(stats.items()))
        for field_name, stats in sorted(address_stats.items())
    }
    timestamps_summary = {
        field_name: {
            "present": timestamp_presence[field_name],
            "non_numeric": timestamp_non_numeric[field_name],
            "min": timestamp_min.get(field_name),
            "max": timestamp_max.get(field_name),
        }
        for field_name in ("timestamp", "localTimestamp", "pub", "recv", "pubUs", "recvUs")
    }

    return {
        "schema_version": SCHEMA_VERSION,
        "hour": hour_label,
        "hour_start_epoch": hour_start,
        "hour_end_epoch": hour_end,
        "raw_archive": {
            "path": str(raw_path),
            "size_bytes": archive.size_bytes,
            "sha256": archive_sha256,
            "lines": lines,
            "nonempty_lines": nonempty_lines,
            "blank_lines": blank_lines,
            "malformed_json_lines": malformed_lines,
            "decompressed_bytes": decompressed_bytes,
        },
        "normalized_file": {
            "path": str(output_path),
            "size_bytes": normalized_digest.size_bytes,
            "sha256": normalized_digest.sha256,
        },
        "counts": {
            "by_protocol": dict(sorted(counts_protocol.items())),
            "by_action": dict(sorted(counts_action.items())),
            "by_protocol_action": dict(sorted(counts_protocol_action.items())),
            "by_disposition": dict(sorted(final_dispositions.items())),
            "by_quarantine_reason": dict(sorted(final_reason_counts.items())),
            "by_warning": dict(sorted(warning_counts.items())),
        },
        "timestamps": {
            "by_field": timestamps_summary,
            "local_timestamp_outside_hour": local_outside_hour,
            "chain_timestamp_containment": dict(sorted(chain_containment.items())),
            "local_minus_chain_ms": _quantiles(local_minus_chain),
            "local_minus_pub_ms": _quantiles(local_minus_pub),
            "pub_minus_recv_ms": _quantiles(pub_minus_recv),
            "local_minus_recv_ms": _quantiles(local_minus_recv),
            "negative_local_minus_chain": negative_local_chain,
            "negative_local_minus_chain_examples": negative_local_chain_examples,
            "pub_us_mod_1000": _quantiles(pub_us_mod, scale=1.0),
            "recv_us_mod_1000": _quantiles(recv_us_mod, scale=1.0),
            "pub_us_minus_pub_floor_ms": _quantiles(pub_us_minus, scale=1000.0),
            "recv_us_minus_recv_floor_ms": _quantiles(recv_us_minus, scale=1000.0),
        },
        "ordering": {
            "counts": dict(sorted(ordering.items())),
            "max_block_back_on_adjacent": max_block_back,
            "max_local_ms_back_on_adjacent": max_local_back,
            "examples": ordering_examples,
        },
        "identity": {
            "addresses": address_summary,
            "signature": dict(sorted(signature_stats.items())),
            "canonical_duplicate_groups": len(groups),
            "canonical_duplicate_extra_rows": canonical_duplicate_extra,
            "canonical_duplicate_group_size_histogram": {
                str(size): count for size, count in sorted(duplicate_group_hist.items())
            },
            "near_duplicate_groups_span_under_100": near_groups,
            "far_duplicate_groups_span_at_least_100": far_groups,
            "far_duplicate_group_line_span": {
                "min_first_line": min((span[0] for span in far_span_lines), default=None),
                "max_last_line": max((span[1] for span in far_span_lines), default=None),
            },
            "canonical_duplicate_extra_by_protocol_action": dict(
                sorted(canonical_duplicate_by_pa.items())
            ),
            "raw_exact_duplicate_rows": raw_duplicate_total,
            "raw_exact_duplicate_by_protocol_action": dict(sorted(raw_duplicate_by_pa.items())),
            "same_identity_different_payload_rows": same_identity_diff_payload,
            "same_identity_different_payload_by_protocol_action": dict(
                sorted(same_identity_diff_payload_by_pa.items())
            ),
            "same_identity_examples": same_identity_examples,
            "same_signature_multiple_block_tx_signatures": len(signature_conflicts),
            "same_signature_multiple_block_tx_details": reorg_details,
            "reorg_candidate_rows": reorg_candidate_rows,
            "reorg_quarantined_rows": reorg_quarantined_rows,
        },
        "amounts_and_breakdowns": {
            "trade_raw_missing_or_nonpositive_by_protocol_action": dict(
                sorted(trade_raw_bad_by_pa.items())
            ),
            "breakdown_length_histogram": {
                str(length): count for length, count in sorted(breakdown_len_hist.items())
            },
        },
        "pumpswap": {
            "canonical_trade_rows": ps_total_count,
            "wsol_quote_rows": ps_wsol_count,
            "non_wsol_quote_rows": ps_total_count - ps_wsol_count,
            "distinct_non_wsol_quote_mints": len(ps_quote_mint_non_wsol),
            "missing_breakdown_rows": ps_missing_breakdown,
            "invalid_breakdown_rows": ps_invalid_breakdown,
            "normalization_status": dict(sorted(ps_norm_status.items())),
            "normalized_action_mismatches_vs_top_level": ps_action_mismatch,
            "event_reserves_positive_rows": pumpswap["event_reserves_positive"],
            "all_breakdown_reserves_positive_rows": pumpswap[
                "all_breakdown_reserves_positive"
            ],
            "event_reserves_equal_first_breakdown_rows": pumpswap[
                "event_reserves_equal_first_breakdown"
            ],
            "event_reserves_differ_first_breakdown_rows": pumpswap[
                "event_reserves_differ_first_breakdown"
            ],
            "virtual_event_kind_rows": dict(sorted(ps_virtual_event_kind.items())),
            "reserve_scale_checks": ps_reserve_scale_checks,
            "reserve_scale_mismatches": ps_reserve_scale_mismatches,
            "top_level_vs_normalized_notional": {
                "abs_diff_sol": _float_quantiles(norm_diff_abs),
                "pct_diff": _float_quantiles(norm_diff_pct),
                "threshold_crossings": dict(sorted(norm_threshold_crossings.items())),
                "thresholds_sol": list(NOTIONAL_THRESHOLDS),
                "band_rule": (
                    "below_min_notional < 0.01; in_min_notional_below_first_print < 0.5; "
                    "in_first_print_bounds < 10; above_first_print_cap >= 10"
                ),
            },
        },
        "reference_actions": dict(sorted(reference_action_counts.items())),
    }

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

SCHEMA_VERSION = "stage1_v1_1"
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
    "price",
    "virtualQuoteReserves",
    "virtualQuoteReservesRaw",
    "virtualTokenReserves",
    "virtualTokenReservesRaw",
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
    """Infer base-token decimals consistently from all raw/UI pairs available.

    Event-level and breakdown token amounts/reserves (including virtual rows)
    must agree when present; conflicting or non-positive pairs cannot resolve
    a scale and therefore fail closed.
    """
    pairs: list[tuple[Any, Any]] = [
        (event.get("tokenAmountRaw"), event.get("tokenAmount")),
        (event.get("tokensInPoolRaw"), event.get("tokensInPool")),
        (event.get("virtualTokenReservesRaw"), event.get("virtualTokenReserves")),
    ]
    breakdown = event.get("breakdown")
    if isinstance(breakdown, list):
        for entry in breakdown:
            if not isinstance(entry, dict):
                continue
            pairs.extend(
                [
                    (entry.get("tokenAmountRaw"), entry.get("tokenAmount")),
                    (entry.get("tokensInPoolRaw"), entry.get("tokensInPool")),
                    (entry.get("userTokenAmountRaw"), entry.get("userTokenAmount")),
                    (
                        entry.get("virtualTokenReservesRaw"),
                        entry.get("virtualTokenReserves"),
                    ),
                ]
            )
    resolved: list[int] = []
    for raw, ui in pairs:
        raw_int = parse_raw_int(raw)
        if raw_int is None or raw_int <= 0:
            continue
        if not is_number(ui) or float(ui) <= 0:
            continue
        value = _infer_decimals_pair(raw, ui)
        if value is not None:
            resolved.append(value)
    if not resolved or len(set(resolved)) != 1:
        return None
    return resolved[0]


def reserve_record(
    container: dict[str, Any] | None,
    *,
    ui_key: str,
    raw_key: str,
    decimals: int | None,
) -> dict[str, Any]:
    """Preserve one reserve field independently with nullable support.

    Negative, zero, malformed and scale-mismatched values are retained exactly
    as observed and marked invalid/suspicious; they are never dropped or
    substituted from another reserve field.
    """
    container = container or {}
    present_ui = ui_key in container
    present_raw = raw_key in container
    ui_original = container.get(ui_key)
    raw_original = container.get(raw_key)
    raw_int = parse_raw_int(raw_original) if present_raw else None
    ui_number = float(ui_original) if is_number(ui_original) else None
    reasons: list[str] = []
    if not present_ui and not present_raw:
        status = "missing"
    elif not present_raw:
        status = "missing_raw"
        reasons.append("missing_raw")
    elif raw_int is None:
        status = "invalid_raw"
        reasons.append("invalid_raw")
    elif raw_int < 0:
        status = "negative"
        reasons.append("negative")
    elif raw_int == 0:
        status = "zero"
        reasons.append("zero")
    elif not present_ui or ui_number is None:
        status = "missing_or_invalid_ui"
        reasons.append("missing_or_invalid_ui")
    elif ui_number < 0:
        status = "negative_ui"
        reasons.append("negative_ui")
    elif decimals is None:
        status = "unresolved_scale"
        reasons.append("unresolved_scale")
    else:
        expected = raw_int / (10**decimals)
        if abs(ui_number - expected) > max(1e-9, abs(expected) * 1e-5):
            status = "scale_mismatch"
            reasons.append("scale_mismatch")
        else:
            status = "ok"
    suspicious = status in {
        "negative",
        "negative_ui",
        "zero",
        "scale_mismatch",
        "invalid_raw",
        "missing_or_invalid_ui",
        "unresolved_scale",
    }
    return {
        "ui": ui_original,
        "raw_original": raw_original,
        "raw": raw_int,
        "status": status,
        "valid": status == "ok",
        "suspicious": suspicious,
        "present_ui": present_ui,
        "present_raw": present_raw,
        "reasons": reasons,
    }


def _reserve_pair(
    container: dict[str, Any] | None,
    *,
    quote_ui_key: str,
    quote_raw_key: str,
    token_ui_key: str,
    token_raw_key: str,
    decimals: int | None,
) -> dict[str, Any]:
    quote = reserve_record(
        container, ui_key=quote_ui_key, raw_key=quote_raw_key, decimals=9
    )
    token = reserve_record(
        container, ui_key=token_ui_key, raw_key=token_raw_key, decimals=decimals
    )
    if quote["valid"] and token["valid"]:
        pair_status = "ok"
    elif quote["status"] == "missing" and token["status"] == "missing":
        pair_status = "missing"
    else:
        pair_status = "invalid"
    return {
        "quote": quote,
        "token": token,
        "status": pair_status,
        "valid": bool(quote["valid"] and token["valid"]),
    }


def _float_matches_raw(ui: Any, raw: int | None, decimals: int | None) -> bool:
    if raw is None or decimals is None or not is_number(ui):
        return False
    expected = raw / (10**decimals)
    return abs(float(ui) - expected) <= max(1e-9, abs(expected) * 1e-5)


def normalize_pumpswap_trade(event: dict[str, Any]) -> dict[str, Any]:
    """Normalize a PumpSwap event at the individual-breakdown swap level.

    Each breakdown is independently identifiable (signature, ixIndex,
    innerIndex, breakdown_index) and preserves raw pool/trader amounts, fees,
    actual reserves and nullable virtual reserves. Pool-side fee-free price is
    kept separate from trader-side execution price. Event-level signed net is
    retained only as a diagnostic/reconciliation summary and never replaces
    individual swaps.
    """
    quote_mint = event.get("quoteMint")
    signature = event.get("signature")
    breakdown = event.get("breakdown")
    reasons: list[str] = []
    entries: list[dict[str, Any]] = []
    swaps: list[dict[str, Any]] = []
    decimals = infer_token_decimals(event)
    event_actual = _reserve_pair(
        event,
        quote_ui_key="quoteInPool",
        quote_raw_key="quoteInPoolRaw",
        token_ui_key="tokensInPool",
        token_raw_key="tokensInPoolRaw",
        decimals=decimals,
    )
    event_virtual = _reserve_pair(
        event,
        quote_ui_key="virtualQuoteReserves",
        quote_raw_key="virtualQuoteReservesRaw",
        token_ui_key="virtualTokenReserves",
        token_raw_key="virtualTokenReservesRaw",
        decimals=decimals,
    )
    if quote_mint != WSOL:
        reasons.append("unsupported_non_wsol_quote")
    if decimals is None:
        reasons.append("token_decimals_unresolved")

    if not isinstance(breakdown, list) or not breakdown:
        reasons.append("missing_breakdown")
        breakdown_list: list[Any] = []
    else:
        breakdown_list = breakdown

    raw_block = event.get("block")
    block_value = (
        raw_block
        if isinstance(raw_block, int) and not isinstance(raw_block, bool)
        else None
    )
    tx_index_value = (
        event.get("txIndex")
        if isinstance(event.get("txIndex"), int) and not isinstance(event.get("txIndex"), bool)
        else None
    )

    for index, entry in enumerate(breakdown_list):
        entry_reasons: list[str] = []
        if not isinstance(entry, dict):
            reasons.append("invalid_breakdown_entry")
            entries.append(
                {
                    "index": index,
                    "breakdown_index": index,
                    "status": "invalid_breakdown_entry",
                    "valid": False,
                    "reasons": ["invalid_breakdown_entry"],
                }
            )
            continue
        entry_action = entry.get("action")
        if entry_action not in ("buy", "sell"):
            entry_reasons.append("invalid_breakdown_action")
        quote_raw = parse_raw_int(entry.get("quoteAmountRaw"))
        token_raw = parse_raw_int(entry.get("tokenAmountRaw"))
        if (
            quote_raw is None
            or token_raw is None
            or quote_raw <= 0
            or token_raw <= 0
        ):
            entry_reasons.append("invalid_breakdown_amount")

        user_quote_present = (
            entry.get("userQuoteAmountRaw") is not None
            or entry.get("userQuoteAmount") is not None
        )
        user_token_present = (
            entry.get("userTokenAmountRaw") is not None
            or entry.get("userTokenAmount") is not None
        )
        user_quote_raw = (
            parse_raw_int(entry.get("userQuoteAmountRaw"))
            if user_quote_present
            else None
        )
        user_token_raw = (
            parse_raw_int(entry.get("userTokenAmountRaw"))
            if user_token_present
            else None
        )
        if user_quote_present and (user_quote_raw is None or user_quote_raw <= 0):
            entry_reasons.append("invalid_breakdown_user_quote_amount")
        if user_token_present and (user_token_raw is None or user_token_raw <= 0):
            entry_reasons.append("invalid_breakdown_user_token_amount")
        trader_quote_raw = (
            user_quote_raw
            if user_quote_present and user_quote_raw is not None and user_quote_raw > 0
            else quote_raw
        )
        trader_token_raw = (
            user_token_raw
            if user_token_present and user_token_raw is not None and user_token_raw > 0
            else token_raw
        )

        ix_index = (
            entry.get("ixIndex")
            if isinstance(entry.get("ixIndex"), int) and not isinstance(entry.get("ixIndex"), bool)
            else None
        )
        inner_index = (
            entry.get("innerIndex")
            if isinstance(entry.get("innerIndex"), int)
            and not isinstance(entry.get("innerIndex"), bool)
            else None
        )
        if ix_index is None or inner_index is None:
            entry_reasons.append("missing_breakdown_instruction_identity")
        if block_value is None:
            entry_reasons.append("missing_block")
        if tx_index_value is None:
            entry_reasons.append("missing_txIndex")
        if not isinstance(signature, str) or not signature:
            entry_reasons.append("missing_swap_signature")
        pool_value = event.get("pool")
        mint_value = event.get("mint")
        if not isinstance(pool_value, str) or not pool_value:
            entry_reasons.append("missing_swap_pool")
        if not isinstance(mint_value, str) or not mint_value:
            entry_reasons.append("missing_swap_mint")

        actual_reserves = _reserve_pair(
            entry,
            quote_ui_key="quoteInPool",
            quote_raw_key="quoteInPoolRaw",
            token_ui_key="tokensInPool",
            token_raw_key="tokensInPoolRaw",
            decimals=decimals,
        )
        virtual_reserves = _reserve_pair(
            entry,
            quote_ui_key="virtualQuoteReserves",
            quote_raw_key="virtualQuoteReservesRaw",
            token_ui_key="virtualTokenReserves",
            token_raw_key="virtualTokenReservesRaw",
            decimals=decimals,
        )
        if not actual_reserves["valid"]:
            entry_reasons.append("missing_or_nonpositive_reserve")

        pool_price: float | None = None
        trader_price: float | None = None
        price_reasons: list[str] = []
        price_status = "not_computed"
        if decimals is None:
            price_reasons.append("ambiguous_price_reconstruction")
            price_status = "token_decimals_unresolved"
        elif (
            quote_raw is None
            or token_raw is None
            or quote_raw <= 0
            or token_raw <= 0
        ):
            price_reasons.append("ambiguous_price_reconstruction")
            price_status = "invalid_pool_amounts"
        else:
            pool_price = (quote_raw / 1e9) / (token_raw / (10**decimals))
            if not math.isfinite(pool_price) or pool_price <= 0:
                pool_price = None
                price_reasons.append("ambiguous_price_reconstruction")
                price_status = "invalid_pool_price"
            invalid_trader_side = bool(
                (user_quote_present and (user_quote_raw is None or user_quote_raw <= 0))
                or (user_token_present and (user_token_raw is None or user_token_raw <= 0))
            )
            if (
                invalid_trader_side
                or trader_quote_raw is None
                or trader_token_raw is None
                or trader_quote_raw <= 0
                or trader_token_raw <= 0
            ):
                price_reasons.append("ambiguous_price_reconstruction")
                price_status = "invalid_trader_amounts"
            else:
                trader_price = (trader_quote_raw / 1e9) / (
                    trader_token_raw / (10**decimals)
                )
                if not math.isfinite(trader_price) or trader_price <= 0:
                    trader_price = None
                    price_reasons.append("ambiguous_price_reconstruction")
                    price_status = "invalid_trader_price"
                elif pool_price is not None and price_status == "not_computed":
                    price_status = "ok"
        entry_reasons.extend(price_reasons)

        fees_value = None
        fees_source_field = None
        if "fees" in entry:
            fees_value = entry.get("fees")
            fees_source_field = "fees"
        elif "tokenFees" in entry:
            fees_value = entry.get("tokenFees")
            fees_source_field = "tokenFees"
        fees_preserved = {
            "fees": entry.get("fees") if "fees" in entry else None,
            "tokenFees": entry.get("tokenFees") if "tokenFees" in entry else None,
            "source_field": fees_source_field,
        }

        swap_identity = {
            "signature": signature,
            "ixIndex": ix_index,
            "innerIndex": inner_index,
            "breakdown_index": index,
        }
        swap_id = (
            f"{signature}:{ix_index}:{inner_index}:{index}"
            if isinstance(signature, str)
            and signature
            and ix_index is not None
            and inner_index is not None
            else None
        )
        reported_price = entry.get("price")
        reported_price_matches_pool = None
        if is_number(reported_price) and pool_price is not None:
            reported_price_matches_pool = abs(float(reported_price) - pool_price) <= max(
                1e-12, abs(pool_price) * 1e-4
            )
        entry_status = sorted(set(entry_reasons))[0] if entry_reasons else "ok"
        entry_valid = bool(
            not entry_reasons
            and quote_mint == WSOL
            and price_status == "ok"
            and swap_id is not None
        )
        order_key = (
            [block_value, tx_index_value, ix_index, inner_index, index]
            if block_value is not None
            and tx_index_value is not None
            and ix_index is not None
            and inner_index is not None
            else None
        )
        record: dict[str, Any] = {
            "index": index,
            "breakdown_index": index,
            "action": entry_action,
            "signature": signature,
            "pool": event.get("pool"),
            "mint": event.get("mint"),
            "quote_mint": quote_mint,
            "timestamp": event.get("timestamp"),
            "ixIndex": ix_index,
            "innerIndex": inner_index,
            "trader": entry.get("trader"),
            "swap_identity": swap_identity,
            "swap_id": swap_id,
            "order_key": order_key,
            "status": entry_status,
            "valid": entry_valid,
            "reasons": sorted(set(entry_reasons)),
            "pool_quote_amount": entry.get("quoteAmount"),
            "pool_token_amount": entry.get("tokenAmount"),
            "pool_quote_amount_raw": quote_raw,
            "pool_token_amount_raw": token_raw,
            "pool_quote_amount_raw_original": entry.get("quoteAmountRaw"),
            "pool_token_amount_raw_original": entry.get("tokenAmountRaw"),
            "user_quote_amount": entry.get("userQuoteAmount"),
            "user_token_amount": entry.get("userTokenAmount"),
            "user_quote_amount_raw": user_quote_raw,
            "user_token_amount_raw": user_token_raw,
            "user_quote_amount_raw_original": entry.get("userQuoteAmountRaw"),
            "user_token_amount_raw_original": entry.get("userTokenAmountRaw"),
            "user_quote_amount_present": user_quote_present,
            "user_token_amount_present": user_token_present,
            "trader_quote_amount": (
                entry.get("userQuoteAmount")
                if user_quote_present
                else entry.get("quoteAmount")
            ),
            "trader_token_amount": (
                entry.get("userTokenAmount")
                if user_token_present
                else entry.get("tokenAmount")
            ),
            "trader_quote_amount_raw": trader_quote_raw,
            "trader_token_amount_raw": trader_token_raw,
            "event_net_quote_amount_raw": None,
            "event_net_token_amount_raw": None,
            "fees": fees_preserved,
            "fees_source_field": fees_source_field,
            "fees_value": fees_value,
            "actual_reserves": actual_reserves,
            "virtual_reserves": virtual_reserves,
            "quote_in_pool": entry.get("quoteInPool"),
            "tokens_in_pool": entry.get("tokensInPool"),
            "quote_in_pool_raw": actual_reserves["quote"]["raw"],
            "tokens_in_pool_raw": actual_reserves["token"]["raw"],
            "virtual_quote_reserves": virtual_reserves["quote"]["ui"],
            "virtual_quote_reserves_raw": virtual_reserves["quote"]["raw"],
            "virtual_token_reserves": virtual_reserves["token"]["ui"],
            "virtual_token_reserves_raw": virtual_reserves["token"]["raw"],
            "virtual_quote_reserves_status": virtual_reserves["quote"]["status"],
            "virtual_token_reserves_status": virtual_reserves["token"]["status"],
            "reported_price": reported_price,
            "reported_price_matches_pool_price": reported_price_matches_pool,
            "pool_price_sol": pool_price,
            "trader_execution_price_sol": trader_price,
            "price_status": price_status,
            "price_reasons": sorted(set(price_reasons)),
        }
        # Event-level signed net keeps the established reconciliation
        # selection contract (distinct from the explicit per-swap trader
        # execution amounts and prices above).
        if entry_action == "buy":
            event_quote_raw = (
                user_quote_raw
                if user_quote_raw is not None and user_quote_raw > quote_raw
                else quote_raw
            )
            event_token_raw = (
                user_token_raw if user_token_raw is not None else token_raw
            )
        elif entry_action == "sell":
            event_quote_raw = (
                user_quote_raw if user_quote_raw is not None else quote_raw
            )
            event_token_raw = (
                user_token_raw
                if user_token_raw is not None and user_token_raw > token_raw
                else token_raw
            )
        else:
            event_quote_raw = None
            event_token_raw = None
        record["event_net_quote_amount_raw"] = event_quote_raw
        record["event_net_token_amount_raw"] = event_token_raw
        entries.append(record)
        if record["valid"]:
            swaps.append(record)
        for reason in entry_reasons:
            if reason not in reasons:
                reasons.append(reason)
    top_quote_reserve = event_actual["quote"]["raw"]
    top_token_reserve = event_actual["token"]["raw"]
    event_reserves_positive = (
        top_quote_reserve is not None
        and top_quote_reserve > 0
        and top_token_reserve is not None
        and top_token_reserve > 0
    )
    if not event_reserves_positive and "missing_or_nonpositive_reserve" not in reasons:
        reasons.append("missing_or_nonpositive_reserve")
    if (
        breakdown_list
        and entries
        and not all(
            item.get("actual_reserves", {}).get("valid")
            for item in entries
            if "actual_reserves" in item
        )
    ):
        if "missing_or_nonpositive_reserve" not in reasons:
            reasons.append("missing_or_nonpositive_reserve")
    resolves_equal_first = None
    if entries and breakdown_list:
        first_actual = entries[0].get("actual_reserves")
        if first_actual and top_quote_reserve is not None and top_token_reserve is not None:
            resolves_equal_first = (
                top_quote_reserve == first_actual["quote"]["raw"]
                and top_token_reserve == first_actual["token"]["raw"]
            )

    virtual_kind = (
        "quote"
        if event_virtual["quote"]["present_ui"] or event_virtual["quote"]["present_raw"]
        else None
    )
    virtual_token_present = (
        event_virtual["token"]["present_ui"] or event_virtual["token"]["present_raw"]
    )
    if virtual_kind and virtual_token_present:
        virtual_kind = "both"
    elif not virtual_kind and virtual_token_present:
        virtual_kind = "token"

    norm: dict[str, Any] = {
        "quote_mint": quote_mint,
        "breakdown_len": len(breakdown_list),
        "entries": entries,
        "swaps": swaps,
        "swap_count": len(swaps),
        "entry_count": len(entries),
        "top_quote_amount_raw": parse_raw_int(event.get("quoteAmountRaw")),
        "top_token_amount_raw": parse_raw_int(event.get("tokenAmountRaw")),
        "top_quote_in_pool_raw": top_quote_reserve,
        "top_tokens_in_pool_raw": top_token_reserve,
        "actual_reserves": event_actual,
        "virtual_reserves": event_virtual,
        "actual_quote_reserves": event_actual["quote"],
        "actual_token_reserves": event_actual["token"],
        "virtual_quote_reserves": event_virtual["quote"],
        "virtual_token_reserves": event_virtual["token"],
        "virtual_quote_reserves_raw": event_virtual["quote"]["raw"],
        "virtual_quote_reserves_ui": event_virtual["quote"]["ui"],
        "virtual_quote_reserves_status": event_virtual["quote"]["status"],
        "virtual_token_reserves_raw": event_virtual["token"]["raw"],
        "virtual_token_reserves_ui": event_virtual["token"]["ui"],
        "virtual_token_reserves_status": event_virtual["token"]["status"],
        "virtualQuoteReserves": event.get("virtualQuoteReserves"),
        "virtualQuoteReservesRaw": event.get("virtualQuoteReservesRaw"),
        "virtualTokenReserves": event.get("virtualTokenReserves"),
        "virtualTokenReservesRaw": event.get("virtualTokenReservesRaw"),
        "event_reserves_positive": event_reserves_positive,
        "all_breakdown_reserves_positive": (
            all(
                item.get("actual_reserves", {}).get("valid")
                for item in entries
                if "actual_reserves" in item
            )
            if entries
            else None
        ),
        "reserves_equal_first_breakdown": resolves_equal_first,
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
        "token_decimals": decimals,
        "normalized_trade_token_amount": None,
        "normalized_price_sol": None,
        "pool_price_sol": None,
        "trader_execution_price_sol": None,
        "price_status": "not_computed",
        "reserve_convention": "pre_trade",
        "event_net_status": "not_computed",
        "event_net_reasons": [],
        "status": "ok",
        "reasons": reasons,
    }

    if entries and all("pool_quote_amount_raw" in item for item in entries):
        pool_quote_signed = 0
        pool_token_signed = 0
        trader_quote_signed = 0
        trader_token_signed = 0
        for entry in entries:
            if "pool_quote_amount_raw" not in entry:
                continue
            sign = (
                1
                if entry.get("action") == "buy"
                else -1
                if entry.get("action") == "sell"
                else 0
            )
            if not sign:
                continue
            pool_quote_signed += sign * (entry.get("pool_quote_amount_raw") or 0)
            pool_token_signed += sign * (entry.get("pool_token_amount_raw") or 0)
            trader_quote_signed += sign * (
                entry.get("event_net_quote_amount_raw") or 0
            )
            trader_token_signed += sign * (
                entry.get("event_net_token_amount_raw") or 0
            )
        norm["pool_side_quote_raw_signed_net"] = pool_quote_signed
        norm["pool_side_token_raw_signed_net"] = pool_token_signed
        norm["trader_quote_raw_signed_net"] = trader_quote_signed
        norm["trader_token_raw_signed_net"] = trader_token_signed
        norm["trader_quote_raw_abs"] = abs(trader_quote_signed)
        norm["trader_token_raw_abs"] = abs(trader_token_signed)
        if trader_quote_signed > 0:
            norm["normalized_action"] = "buy"
            if quote_mint == WSOL:
                norm["wsol_notional"] = abs(trader_quote_signed) / 1e9
            norm["event_net_status"] = "ok"
        elif trader_quote_signed < 0:
            norm["normalized_action"] = "sell"
            if quote_mint == WSOL:
                norm["wsol_notional"] = abs(trader_quote_signed) / 1e9
            norm["event_net_status"] = "ok"
        else:
            norm["event_net_status"] = "zero_net_trader_quote"
            norm["event_net_reasons"] = ["zero_net_trader_quote"]
        if quote_mint == WSOL and decimals is not None and norm["wsol_notional"] is not None:
            if trader_token_signed != 0:
                token_amount = abs(trader_token_signed) / (10**decimals)
                norm["normalized_trade_token_amount"] = token_amount
                if token_amount > 0:
                    norm["normalized_price_sol"] = norm["wsol_notional"] / token_amount
            elif trader_quote_signed != 0:
                norm["event_net_status"] = "zero_net_token"

    if len(swaps) == 1:
        norm["pool_price_sol"] = swaps[0]["pool_price_sol"]
        norm["trader_execution_price_sol"] = swaps[0]["trader_execution_price_sol"]
    valid_prices = [item for item in entries if item.get("pool_price_sol") is not None]
    invalid_prices = [item for item in entries if item.get("price_status") != "ok"]
    if not entries:
        norm["price_status"] = "not_computed"
    elif invalid_prices:
        norm["price_status"] = invalid_prices[0].get("price_status", "invalid")
    elif valid_prices:
        norm["price_status"] = "ok"

    # Reserve scale counters retained as diagnostics; improved reserve records
    # carry their own per-field status without substituting values.
    scale_checks = 0
    scale_mismatches = 0
    reserve_pairs = [event_actual, event_virtual]
    reserve_pairs.extend(
        entry.get("actual_reserves")
        for entry in entries
        if entry.get("actual_reserves")
    )
    reserve_pairs.extend(
        entry.get("virtual_reserves")
        for entry in entries
        if entry.get("virtual_reserves")
    )
    for pair in reserve_pairs:
        if not pair:
            continue
        for side in ("quote", "token"):
            rec = pair.get(side) or {}
            if rec.get("present_raw"):
                scale_checks += 1
                if rec.get("status") not in ("ok", "missing"):
                    scale_mismatches += 1
    norm["reserve_scale_checks"] = scale_checks
    norm["reserve_scale_mismatches"] = scale_mismatches

    if quote_mint != WSOL:
        # Non-WSOL trades remain scope-excluded regardless of reserve/price
        # anomalies; their reserve/price diagnostics stay in entry records.
        reasons = ["unsupported_non_wsol_quote"]
        norm["price_status"] = "not_computed"
        norm["event_net_status"] = "not_computed"
        norm["event_net_reasons"] = []
    status_reason = reasons[0] if reasons else "ok"
    reasons = sorted(set(reasons))
    norm["reasons"] = reasons
    norm["status"] = status_reason
    if norm["event_net_status"] == "zero_net_token":
        norm["event_net_reasons"] = sorted(
            set(norm.get("event_net_reasons", [])) | {"zero_net_token"}
        )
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
    """Compact canonical event view with raw and normalized values side by side."""
    quote_reserve = normalization.get("actual_quote_reserves") or {}
    token_reserve = normalization.get("actual_token_reserves") or {}
    quote_reserve_raw = quote_reserve.get("raw")
    token_reserve_raw = token_reserve.get("raw")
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
        "pool_price_sol": normalization.get("pool_price_sol"),
        "trader_execution_price_sol": normalization.get("trader_execution_price_sol"),
        "price_status": normalization.get("price_status"),
        "token_decimals": normalization.get("token_decimals"),
        "pre_trade_quote_reserve_raw": quote_reserve_raw,
        "pre_trade_quote_reserve_sol": (
            quote_reserve_raw / 1e9
            if isinstance(quote_reserve_raw, int)
            else None
        ),
        "pre_trade_token_reserve_raw": token_reserve_raw,
        "actual_reserves": normalization.get("actual_reserves"),
        "virtual_reserves": normalization.get("virtual_reserves"),
        "event_reserves_positive": normalization.get("event_reserves_positive"),
        "all_breakdown_reserves_positive": normalization.get(
            "all_breakdown_reserves_positive"
        ),
        "reserve_convention": "pre_trade",
        "breakdown_len": normalization.get("breakdown_len"),
        "swap_count": normalization.get("swap_count", 0),
        "event_net_status": normalization.get("event_net_status"),
        "event_net_reasons": normalization.get("event_net_reasons", []),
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
        "reorg_related": False,
        "reorg_resolution": None,
        "same_identity_conflict": False,
        "disposition": None,
        "quarantine_reasons": [],
        "warnings": [],
        "protocol": event.get("protocol"),
        "action": event.get("action"),
        "block": event.get("block")
        if isinstance(event.get("block"), int) and not isinstance(event.get("block"), bool)
        else None,
        "txIndex": event.get("txIndex")
        if isinstance(event.get("txIndex"), int)
        and not isinstance(event.get("txIndex"), bool)
        else None,
        "ixIndex": event.get("ixIndex")
        if isinstance(event.get("ixIndex"), int)
        and not isinstance(event.get("ixIndex"), bool)
        else None,
        "innerIndex": (
            event.get("innerIndex")
            if isinstance(event.get("innerIndex"), int)
            and not isinstance(event.get("innerIndex"), bool)
            else None
        ),
        "signature": event.get("signature"),
        "timestamp": (
            event.get("timestamp")
            if isinstance(event.get("timestamp"), int)
            and not isinstance(event.get("timestamp"), bool)
            else int(event.get("timestamp"))
            if isinstance(event.get("timestamp"), float)
            and math.isfinite(event.get("timestamp"))
            and float(event.get("timestamp")).is_integer()
            else None
        ),
        "localTimestamp": event.get("localTimestamp")
        if isinstance(event.get("localTimestamp"), (int, float))
        else None,
        "mint": event.get("mint"),
        "quoteMint": event.get("quoteMint"),
        "pool": event.get("pool"),
        "txSigner": event.get("txSigner"),
    }


def _event_identity_payloads(event: dict[str, Any]) -> list[bytes]:
    """Build conflict-detection identities that keep distinct instructions apart.

    For PumpSwap trades every breakdown is an independently identified swap
    ``(signature, ixIndex, innerIndex, breakdown_index)`` within its pool/mint.
    Identical instruction identities with different payload content are
    conflicts; distinct instruction identities are legitimate swaps.
    """
    signature = event.get("signature")
    block = event.get("block")
    tx_index = event.get("txIndex")
    if not (
        isinstance(signature, str)
        and signature
        and isinstance(block, int)
        and not isinstance(block, bool)
        and isinstance(tx_index, int)
        and not isinstance(tx_index, bool)
    ):
        return []
    protocol = event.get("protocol")
    action = event.get("action")
    pool = event.get("pool")
    mint = event.get("mint")
    if protocol == "PUMPSWAP" and action in ("buy", "sell"):
        breakdown = event.get("breakdown")
        payloads: list[bytes] = []
        if isinstance(breakdown, list):
            for index, entry in enumerate(breakdown):
                if isinstance(entry, dict):
                    ix = (
                        entry.get("ixIndex")
                        if isinstance(entry.get("ixIndex"), int)
                        and not isinstance(entry.get("ixIndex"), bool)
                        else None
                    )
                    inner = (
                        entry.get("innerIndex")
                        if isinstance(entry.get("innerIndex"), int)
                        and not isinstance(entry.get("innerIndex"), bool)
                        else None
                    )
                else:
                    ix = None
                    inner = None
                key: list[Any] = [
                    protocol,
                    signature,
                    block,
                    tx_index,
                    pool,
                    ix,
                    inner,
                    index,
                ]
                payloads.append(orjson.dumps(key, option=orjson.OPT_SORT_KEYS))
        if not payloads:
            key = [protocol, signature, block, tx_index, pool, mint, action]
            payloads.append(orjson.dumps(key, option=orjson.OPT_SORT_KEYS))
        return payloads
    ix = (
        event.get("ixIndex")
        if isinstance(event.get("ixIndex"), int)
        and not isinstance(event.get("ixIndex"), bool)
        else None
    )
    inner = (
        event.get("innerIndex")
        if isinstance(event.get("innerIndex"), int)
        and not isinstance(event.get("innerIndex"), bool)
        else None
    )
    key = [protocol, signature, block, tx_index, ix, inner, pool, mint]
    return [orjson.dumps(key, option=orjson.OPT_SORT_KEYS)]


def _event_identity_hashes(event: dict[str, Any]) -> list[bytes]:
    return [
        hashlib.blake2b(payload, digest_size=16).digest()
        for payload in _event_identity_payloads(event)
    ]


def _event_identity_hash(event: dict[str, Any]) -> bytes | None:
    """Backward-compatible first identity hash (rows may have several)."""
    hashes = _event_identity_hashes(event)
    return hashes[0] if hashes else None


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
    signature_blocks: dict[str, set[int]] = defaultdict(set)
    identity_first_canonical: dict[bytes, bytes] = {}
    identity_conflict_hashes_set: set[bytes] = set()
    same_identity_diff_payload_rows = 0
    same_identity_diff_payload_by_pa: Counter[str] = Counter()
    same_identity_examples: list[dict[str, Any]] = []
    reorg_related_rows = 0
    reorg_retained_rows = 0
    conflict_quarantined_rows = 0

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
    ps_valid_swaps = 0
    ps_rows_with_multiple_swaps = 0
    ps_rows_with_zero_net = 0
    ps_virtual_status_counts: Counter[str] = Counter()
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

                block = (
                    event.get("block")
                    if isinstance(event.get("block"), int)
                    and not isinstance(event.get("block"), bool)
                    else None
                )
                tx_index = (
                    event.get("txIndex")
                    if isinstance(event.get("txIndex"), int)
                    and not isinstance(event.get("txIndex"), bool)
                    else None
                )
                signature = event.get("signature")
                local_ts = (
                    event.get("localTimestamp")
                    if isinstance(event.get("localTimestamp"), int)
                    and not isinstance(event.get("localTimestamp"), bool)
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

                identity_hashes = _event_identity_hashes(event)
                if identity_hashes and not is_duplicate:
                    for identity_hash in identity_hashes:
                        previous_canonical = identity_first_canonical.get(identity_hash)
                        if previous_canonical is None:
                            identity_first_canonical[identity_hash] = canonical_id
                        elif previous_canonical != canonical_id:
                            identity_conflict_hashes_set.add(identity_hash)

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

                raw_timestamp = event.get("timestamp")
                if isinstance(raw_timestamp, int) and not isinstance(
                    raw_timestamp, bool
                ):
                    chain_ts: int | None = raw_timestamp
                elif (
                    isinstance(raw_timestamp, float)
                    and math.isfinite(raw_timestamp)
                    and raw_timestamp.is_integer()
                ):
                    chain_ts = int(raw_timestamp)
                else:
                    chain_ts = None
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
                    and not is_duplicate
                ):
                    signature_positions[signature].add((block, tx_index))
                    signature_blocks[signature].add(block)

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
                if identity_hashes:
                    row["_identity_hashes"] = sorted(
                        {identity_hash.hex() for identity_hash in identity_hashes}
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
                    ps_valid_swaps += int(normalization.get("swap_count") or 0)
                    if int(normalization.get("swap_count") or 0) > 1:
                        ps_rows_with_multiple_swaps += 1
                    if (
                        normalization.get("event_net_status")
                        in ("zero_net_trader_quote", "zero_net_token")
                        and normalization.get("status") == "ok"
                    ):
                        ps_rows_with_zero_net += 1
                    event_virtual = normalization.get("virtual_reserves") or {}
                    for side_name in ("quote", "token"):
                        side_record = event_virtual.get(side_name) or {}
                        if side_record.get("status"):
                            ps_virtual_status_counts[str(side_record["status"])] += 1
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
                if normalization is not None:
                    row["swaps"] = normalization.get("swaps", [])
                    if (
                        normalization.get("event_net_status")
                        in ("zero_net_trader_quote", "zero_net_token")
                        and normalization.get("status") == "ok"
                    ):
                        row["warnings"] = sorted(
                            set(row["warnings"])
                            | {
                                str(
                                    normalization.get("event_net_status")
                                )
                            }
                        )
                disposition_counts[disposition] += 1
                for reason in row["quarantine_reasons"]:
                    reason_counts[reason] += 1
                for warning in row["warnings"]:
                    warning_counts[warning] += 1
                writer.write(row)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise

    signature_positions: dict[str, set[tuple[int, int]]] = defaultdict(set)
    signature_blocks: dict[str, set[int]] = defaultdict(set)
    # Re-scan the provisional stream to construct signature/block maps only
    # from canonical-unique, non-malformed rows.
    for _, row in iter_zstd_json(temp_path):
        if row.get("disposition") == "malformed" or row.get("canonical_duplicate"):
            continue
        sig = row.get("signature")
        block_value = row.get("block")
        tx_value = row.get("txIndex")
        if (
            isinstance(sig, str)
            and sig
            and isinstance(block_value, int)
            and not isinstance(block_value, bool)
            and isinstance(tx_value, int)
            and not isinstance(tx_value, bool)
        ):
            signature_positions[sig].add((block_value, tx_value))
            signature_blocks[sig].add(block_value)

    multi_block_signatures = {
        sig: blocks
        for sig, blocks in signature_blocks.items()
        if len(blocks) > 1
    }
    block_positions: dict[tuple[str, int], set[int]] = defaultdict(set)
    for sig, positions in signature_positions.items():
        for block_value, tx_value in positions:
            block_positions[(sig, block_value)].add(tx_value)
    multi_tx_keys = {
        key for key, tx_indexes in block_positions.items() if len(tx_indexes) > 1
    }
    multi_tx_signatures = {sig for sig, _ in multi_tx_keys}
    identity_conflict_hashes = {
        identity_hash.hex() for identity_hash in identity_conflict_hashes_set
    }
    conflict_reasons: dict[str, str] = {
        sig: "same_signature_multiple_blocks" for sig in multi_block_signatures
    }
    for sig in multi_tx_signatures:
        conflict_reasons.setdefault(sig, "same_signature_multiple_tx_positions")

    # Free large first-pass lookup structures before streaming the final pass.
    del canonical_seen
    del raw_seen
    del identity_first_canonical
    del identity_conflict_hashes_set

    reorg_candidate_rows = 0
    reorg_quarantined_rows = 0
    reorg_retained_rows = 0
    reorg_related_rows = 0
    conflict_quarantined_rows = 0
    same_identity_diff_payload_rows = 0
    same_identity_diff_payload_by_pa = Counter()
    same_identity_examples: list[dict[str, Any]] = []

    final_dispositions: Counter[str] = Counter()
    final_reason_counts: Counter[str] = Counter()
    final_warning_counts: Counter[str] = Counter()
    final_path = output_path.with_name(f".{output_path.name}.final.tmp")
    final_path.unlink(missing_ok=True)
    try:
        with ZstdJsonlWriter(final_path) as writer:
            for _, row in iter_zstd_json(temp_path):
                identity_hashes = row.pop("_identity_hashes", []) or []
                if row.get("disposition") == "malformed" or row.get("canonical_duplicate"):
                    final_dispositions[str(row.get("disposition"))] += 1
                    for reason in row.get("quarantine_reasons", []):
                        final_reason_counts[reason] += 1
                    for warning in row.get("warnings", []):
                        final_warning_counts[warning] += 1
                    writer.write(row)
                    continue

                sig = row.get("signature")
                block_value = row.get("block")
                reasons = set(row.get("quarantine_reasons", []))

                # Same signature observed at multiple blocks: retain the later
                # block and mark it reorg-related; supersede earlier-block rows.
                if isinstance(sig, str) and sig in multi_block_signatures:
                    later_block = max(multi_block_signatures[sig])
                    row["reorg_candidate"] = True
                    row["reorg_related"] = True
                    reorg_candidate_rows += 1
                    reorg_related_rows += 1
                    if block_value != later_block:
                        row["reorg_resolution"] = "superseded_earlier_block"
                        reasons.add("same_signature_multiple_blocks")
                        row["disposition"] = "quarantined"
                        reorg_quarantined_rows += 1
                    else:
                        row["reorg_resolution"] = "retained_later_block"
                        reorg_retained_rows += 1

                # Same signature at the same block but conflicting tx positions
                # fails closed because transaction identity is ambiguous.
                if (
                    isinstance(sig, str)
                    and isinstance(block_value, int)
                    and (sig, block_value) in multi_tx_keys
                ):
                    row["reorg_candidate"] = True
                    if not row["reorg_related"]:
                        reorg_candidate_rows += 1
                        reorg_related_rows += 1
                    row["reorg_related"] = True
                    row["reorg_resolution"] = "ambiguous_tx_position"
                    if "same_signature_multiple_tx_positions" not in reasons:
                        reasons.add("same_signature_multiple_tx_positions")
                    row["disposition"] = "quarantined"
                    conflict_quarantined_rows += 1

                # Same instruction identity with different canonical payload
                # content is quarantined consistently on every affected row.
                if any(h in identity_conflict_hashes for h in identity_hashes):
                    row["same_identity_conflict"] = True
                    reasons.add("same_identity_different_payload")
                    row["disposition"] = "quarantined"
                    conflict_quarantined_rows += 1
                    same_identity_diff_payload_rows += 1
                    pa_key = f"{row.get('protocol')}:{row.get('action')}"
                    same_identity_diff_payload_by_pa[pa_key] += 1
                    if len(same_identity_examples) < 5:
                        same_identity_examples.append(
                            {
                                "line": row.get("source_line"),
                                "protocol": row.get("protocol"),
                                "action": row.get("action"),
                                "signature": row.get("signature"),
                                "block": row.get("block"),
                                "txIndex": row.get("txIndex"),
                                "pool": row.get("pool"),
                                "mint": row.get("mint"),
                                "canonical_id": row.get("canonical_id"),
                            }
                        )

                row["quarantine_reasons"] = sorted(reasons)
                final_dispositions[str(row.get("disposition"))] += 1
                for reason in row["quarantine_reasons"]:
                    final_reason_counts[reason] += 1
                for warning in row.get("warnings", []):
                    final_warning_counts[warning] += 1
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
            "positions": [list(position) for position in sorted(signature_positions[sig])],
            "blocks": sorted(signature_blocks[sig]),
            "retained_block": (
                max(signature_blocks[sig]) if sig in multi_block_signatures else None
            ),
        }
        for sig in sorted(conflict_reasons)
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
            "by_warning": dict(sorted(final_warning_counts.items())),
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
            "same_identity_different_payload_rows": same_identity_diff_payload_rows,
            "same_identity_different_payload_conflict_groups": len(
                identity_conflict_hashes
            ),
            "same_identity_different_payload_by_protocol_action": dict(
                sorted(same_identity_diff_payload_by_pa.items())
            ),
            "same_identity_examples": same_identity_examples,
            "same_signature_multiple_block_tx_signatures": len(multi_block_signatures),
            "same_signature_multiple_tx_position_signatures": len(
                multi_tx_signatures
            ),
            "same_signature_multiple_block_tx_details": reorg_details,
            "reorg_candidate_rows": reorg_candidate_rows,
            "reorg_related_rows": reorg_related_rows,
            "reorg_quarantined_rows": reorg_quarantined_rows,
            "reorg_retained_rows": reorg_retained_rows,
            "same_identity_conflict_quarantined_rows": same_identity_diff_payload_rows,
            "conflict_quarantined_rows": conflict_quarantined_rows,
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
            "valid_breakdown_swaps": ps_valid_swaps,
            "rows_with_multiple_swaps": ps_rows_with_multiple_swaps,
            "rows_with_zero_net": ps_rows_with_zero_net,
            "event_virtual_reserve_statuses": dict(
                sorted(ps_virtual_status_counts.items())
            ),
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

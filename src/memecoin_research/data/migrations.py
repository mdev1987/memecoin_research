"""Migration enrichment and deterministic first-BUY candidate construction.

Candidate collections are built only from canonical-unique normalized Shrine
rows. Archive stream line order selects the first eligible post-migration BUY;
timestamps are evaluated independently for latency/deadline diagnostics.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .io import iter_zstd_json
from .normalize import infer_token_decimals, is_number, parse_raw_int
from .validate import decode_base58

WSOL = "So11111111111111111111111111111111111111112"


@dataclass(frozen=True, slots=True)
class SelectionRules:
    """Explicit Stage 1 audit thresholds, not strategy parameters."""

    min_liquidity_sol: float = 30.0
    min_notional_sol: float = 0.01
    min_first_print_sol: float = 0.5
    max_first_print_sol: float = 10.0
    entry_deadline_ms: int = 150
    # Shrine chain timestamps have second resolution. The corrected Stage 1
    # parity audit therefore evaluates the sub-second deadline against the
    # server observation delta as an explicit diagnostic proxy. It is never
    # used as an execution timestamp or for candle boundaries.
    deadline_clock: str = "observation_proxy"


def _int_or_none(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _raw_int_or_none(value: Any) -> int | None:
    return parse_raw_int(value)


def _number_or_none(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _valid_base58_len(value: Any, expected_bytes: int) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        return len(decode_base58(value)) == expected_bytes
    except ValueError:
        return False


def _valid_signature(value: Any) -> bool:
    return _valid_base58_len(value, 64)


def _valid_address(value: Any) -> bool:
    return _valid_base58_len(value, 32)


def _valid_instruction_position(value: Any) -> bool:
    return value is None or (
        isinstance(value, int) and not isinstance(value, bool) and value >= 0
    )


def _reference_identity_valid(row: dict[str, Any]) -> bool:
    block = _int_or_none(row.get("block"))
    tx_index = _int_or_none(row.get("txIndex"))
    return bool(
        _valid_signature(row.get("signature"))
        and block is not None
        and block >= 0
        and tx_index is not None
        and tx_index >= 0
        and _valid_instruction_position(row.get("ixIndex"))
        and _valid_instruction_position(row.get("innerIndex"))
    )


def _valid_wsol_reserve_ui(raw: int | None, ui: Any) -> bool:
    if raw is None or raw <= 0 or not is_number(ui) or float(ui) <= 0:
        return False
    expected = raw / 1e9
    return abs(float(ui) - expected) <= max(1e-9, abs(expected) * 1e-5)


def _create_pool_reserve_validation(reference: dict[str, Any]) -> dict[str, Any]:
    quote_raw = _raw_int_or_none(reference.get("quoteInPoolRaw"))
    token_raw = _raw_int_or_none(reference.get("tokensInPoolRaw"))
    quote_ui = reference.get("quoteInPool")
    token_ui = reference.get("tokensInPool")
    quote_valid = _valid_wsol_reserve_ui(quote_raw, quote_ui)
    token_decimals = infer_token_decimals(reference)
    token_reasons: list[str] = []
    if (
        token_raw is None
        or token_raw <= 0
        or not is_number(token_ui)
        or float(token_ui) <= 0
    ):
        token_reasons.append("invalid_or_missing_opening_token_reserve")
        token_valid = False
    elif token_decimals is None:
        token_reasons.append("opening_token_reserve_scale_unresolved")
        token_valid = False
    else:
        expected_token_ui = token_raw / (10**token_decimals)
        if abs(float(token_ui) - expected_token_ui) > max(
            1e-9, abs(expected_token_ui) * 1e-5
        ):
            token_reasons.append("opening_token_reserve_scale_mismatch")
            token_valid = False
        else:
            token_valid = True
    reasons: list[str] = []
    if quote_raw is None or quote_raw <= 0 or not is_number(quote_ui) or float(quote_ui) <= 0:
        reasons.append("invalid_or_missing_opening_quote_reserve")
    elif not quote_valid:
        reasons.append("opening_quote_reserve_scale_mismatch")
    reasons.extend(token_reasons)
    return {
        "valid": bool(quote_valid and token_valid),
        "quote_valid": quote_valid,
        "token_valid": token_valid,
        "token_decimals": token_decimals,
        "reasons": reasons,
    }


def _buy_breakdown_positions(row: dict[str, Any]) -> dict[str, Any]:
    normalization = row.get("normalization") or {}
    entries = normalization.get("entries") or []
    pairs = [
        (entry.get("ixIndex"), entry.get("innerIndex"))
        for entry in entries
        if isinstance(entry.get("ixIndex"), int)
        and isinstance(entry.get("innerIndex"), int)
    ]
    if not pairs or len(pairs) != len(entries):
        return {
            "all_entries_have_instruction_indexes": False,
            "first": None,
            "min": None,
            "max": None,
        }
    return {
        "all_entries_have_instruction_indexes": True,
        "first": list(pairs[0]),
        "min": list(min(pairs)),
        "max": list(max(pairs)),
    }


def _buy_candidate(row: dict[str, Any]) -> dict[str, Any]:
    trade = row.get("trade") or {}
    normalization = row.get("normalization") or {}
    quote_mint = trade.get("quote_mint", row.get("quoteMint"))
    return {
        "line": row.get("source_line"),
        "source_hour": row.get("source_hour"),
        "canonical_id": row.get("canonical_id"),
        "signature": row.get("signature"),
        "block": _int_or_none(row.get("block")),
        "txIndex": _int_or_none(row.get("txIndex")),
        "timestamp": _int_or_none(row.get("timestamp")),
        "localTimestamp": _int_or_none(row.get("localTimestamp")),
        "pool": trade.get("pool", row.get("pool")),
        "mint": trade.get("mint", row.get("mint")),
        "quoteMint": quote_mint,
        "ixIndex": _int_or_none(row.get("ixIndex")),
        "innerIndex": _int_or_none(row.get("innerIndex")),
        "top_level_action": row.get("action"),
        "normalized_action": trade.get("side", normalization.get("normalized_action")),
        "normalization_status": trade.get(
            "normalization_status", normalization.get("status")
        ),
        "normalized_notional_sol": trade.get(
            "normalized_notional_sol", normalization.get("wsol_notional")
        ),
        "normalized_price_sol": trade.get(
            "normalized_price_sol", normalization.get("normalized_price_sol")
        ),
        "pre_trade_quote_reserve_raw": trade.get(
            "pre_trade_quote_reserve_raw", normalization.get("top_quote_in_pool_raw")
        ),
        "pre_trade_quote_reserve_sol": trade.get("pre_trade_quote_reserve_sol"),
        "top_level_quote_amount_raw": trade.get("top_level_quote_amount_raw"),
        "top_level_quote_amount_sol": trade.get("top_level_quote_amount_sol"),
        "disposition": row.get("disposition"),
        "quarantine_reasons": row.get("quarantine_reasons", []),
        "breakdown_positions": _buy_breakdown_positions(row),
    }


def _migration_record(row: dict[str, Any]) -> dict[str, Any]:
    reference = row.get("reference") or {}
    return {
        "line": row.get("source_line"),
        "source_hour": row.get("source_hour"),
        "canonical_id": row.get("canonical_id"),
        "signature": row.get("signature"),
        "block": _int_or_none(row.get("block")),
        "txIndex": _int_or_none(row.get("txIndex")),
        "ixIndex": _int_or_none(row.get("ixIndex")),
        "innerIndex": _int_or_none(row.get("innerIndex")),
        "timestamp": _int_or_none(row.get("timestamp")),
        "localTimestamp": _int_or_none(row.get("localTimestamp")),
        "protocol": row.get("protocol"),
        "action": row.get("action"),
        "mint": reference.get("mint", row.get("mint")),
        "fromPool": reference.get("fromPool"),
        "toPool": reference.get("toPool"),
        "toProtocol": reference.get("toProtocol"),
        "quoteMint": reference.get("quoteMint"),
        "quoteInPool": reference.get("quoteInPool"),
        "quoteInPoolRaw": _raw_int_or_none(reference.get("quoteInPoolRaw")),
        "quoteAmount": reference.get("quoteAmount"),
        "tokenAmount": reference.get("tokenAmount"),
        "launchpad": reference.get("launchpad"),
    }


def _create_pool_record(row: dict[str, Any]) -> dict[str, Any]:
    reference = row.get("reference") or {}
    reserve_validation = _create_pool_reserve_validation(reference)
    return {
        "reserve_validation": reserve_validation,
        "line": row.get("source_line"),
        "source_hour": row.get("source_hour"),
        "canonical_id": row.get("canonical_id"),
        "signature": row.get("signature"),
        "block": _int_or_none(row.get("block")),
        "txIndex": _int_or_none(row.get("txIndex")),
        "ixIndex": _int_or_none(row.get("ixIndex")),
        "innerIndex": _int_or_none(row.get("innerIndex")),
        "timestamp": _int_or_none(row.get("timestamp")),
        "localTimestamp": _int_or_none(row.get("localTimestamp")),
        "protocol": row.get("protocol"),
        "pool": reference.get("pool", row.get("pool")),
        "mint": reference.get("mint", row.get("mint")),
        "quoteMint": reference.get("quoteMint", row.get("quoteMint")),
        "quoteInPool": reference.get("quoteInPool"),
        "quoteInPoolRaw": _raw_int_or_none(reference.get("quoteInPoolRaw")),
        "tokensInPool": reference.get("tokensInPool"),
        "tokensInPoolRaw": _raw_int_or_none(reference.get("tokensInPoolRaw")),
        "creator": reference.get("creator", row.get("creator")),
    }


def collect_candidates(
    normalized_path: Path,
) -> dict[str, Any]:
    """Collect canonical-unique migration, createPool, and BUY candidates.

    Canonical duplicates are excluded before any candidate list is built.
    A BUY candidate is included if its top-level action is buy or its economic
    normalized side is buy; eligibility later requires a validated WSOL buy.
    """
    migrations: list[dict[str, Any]] = []
    create_pools: list[dict[str, Any]] = []
    buys_by_pool: dict[str, list[dict[str, Any]]] = defaultdict(list)
    excluded_top_level_buys = 0
    excluded_create_pools = 0
    excluded_migrations = 0
    quarantined_migrations_excluded = 0
    invalid_migrations_excluded = 0
    quarantined_create_pools_excluded = 0
    invalid_create_pools_excluded = 0
    quarantined_or_invalid_buys_excluded = 0
    canonical_rows_seen = 0
    all_migration_pairs: Counter[str] = Counter()

    for _, row in iter_zstd_json(Path(normalized_path)):
        if row.get("disposition") == "malformed":
            continue
        action = row.get("action")
        protocol = row.get("protocol")
        if row.get("canonical_duplicate"):
            if action == "migrate" and protocol == "PUMPFUN":
                excluded_migrations += 1
            elif action == "createPool":
                excluded_create_pools += 1
            elif protocol == "PUMPSWAP" and action == "buy":
                excluded_top_level_buys += 1
            continue
        if row.get("disposition") == "quarantined":
            if action == "migrate" and protocol == "PUMPFUN":
                quarantined_migrations_excluded += 1
            elif action == "createPool" and protocol == "PUMPSWAP":
                quarantined_create_pools_excluded += 1
            elif protocol == "PUMPSWAP" and action in ("buy", "sell"):
                quarantined_or_invalid_buys_excluded += 1
            continue
        canonical_rows_seen += 1
        if action == "migrate" and protocol == "PUMPFUN":
            reference = row.get("reference") or {}
            pair = f"{protocol}->{reference.get('toProtocol')}"
            all_migration_pairs[pair] += 1
            if reference.get("toProtocol") == "PUMPSWAP":
                valid_identity = bool(
                    row.get("disposition") == "reference_action"
                    and _reference_identity_valid(row)
                    and _valid_address(reference.get("mint", row.get("mint")))
                    and _valid_address(reference.get("toPool"))
                )
                if valid_identity:
                    migrations.append(_migration_record(row))
                else:
                    invalid_migrations_excluded += 1
        elif action == "createPool" and protocol == "PUMPSWAP":
            reference = row.get("reference") or {}
            valid_identity = bool(
                row.get("disposition") == "reference_action"
                and _reference_identity_valid(row)
                and _valid_address(reference.get("pool", row.get("pool")))
                and _valid_address(reference.get("mint", row.get("mint")))
                and _valid_address(reference.get("quoteMint", row.get("quoteMint")))
            )
            reserve_validation = _create_pool_reserve_validation(reference)
            if valid_identity and reserve_validation["valid"]:
                create_pools.append(_create_pool_record(row))
            else:
                invalid_create_pools_excluded += 1
        if protocol != "PUMPSWAP" or action not in ("buy", "sell"):
            continue
        trade = row.get("trade") or {}
        normalization = row.get("normalization") or {}
        normalized_side = trade.get("side", normalization.get("normalized_action"))
        if action == "buy" or normalized_side == "buy":
            candidate = _buy_candidate(row)
            reserve_raw = _raw_int_or_none(candidate.get("pre_trade_quote_reserve_raw"))
            breakdown_positions = candidate.get("breakdown_positions") or {}
            block_value = _int_or_none(candidate.get("block"))
            tx_value = _int_or_none(candidate.get("txIndex"))
            if not (
                row.get("disposition") == "accepted_research_trade"
                and candidate.get("quoteMint") == WSOL
                and _valid_address(candidate.get("quoteMint"))
                and _valid_address(candidate.get("pool"))
                and _valid_address(candidate.get("mint"))
                and _valid_signature(candidate.get("signature"))
                and block_value is not None
                and block_value >= 0
                and tx_value is not None
                and tx_value >= 0
                and _valid_instruction_position(candidate.get("ixIndex"))
                and _valid_instruction_position(candidate.get("innerIndex"))
                and breakdown_positions.get("all_entries_have_instruction_indexes") is True
                and reserve_raw is not None
                and reserve_raw > 0
                and normalization.get("status") == "ok"
                and all(
                    isinstance(swap, dict) and swap.get("valid")
                    for swap in (row.get("swaps") or [])
                )
                and len(row.get("swaps") or []) > 0
            ):
                quarantined_or_invalid_buys_excluded += 1
                continue
            if candidate["pool"]:
                buys_by_pool[str(candidate["pool"])].append(candidate)

    return {
        "migrations": migrations,
        "create_pools": create_pools,
        "buys_by_pool": dict(buys_by_pool),
        "counts": {
            "canonical_unique_rows": canonical_rows_seen,
            "canonical_unique_migrations": len(migrations),
            "canonical_unique_createPools": len(create_pools),
            "canonical_unique_buy_candidates": sum(
                len(items) for items in buys_by_pool.values()
            ),
            "canonical_duplicate_migrations_excluded": excluded_migrations,
            "canonical_duplicate_createPools_excluded": excluded_create_pools,
            "canonical_duplicate_top_level_pumpswap_buys_excluded": excluded_top_level_buys,
            "quarantined_migrations_excluded": quarantined_migrations_excluded,
            "invalid_migrations_excluded": invalid_migrations_excluded,
            "quarantined_createPools_excluded": quarantined_create_pools_excluded,
            "invalid_createPools_excluded": invalid_create_pools_excluded,
            "quarantined_or_invalid_buys_excluded": quarantined_or_invalid_buys_excluded,
            "all_migration_pairs": dict(sorted(all_migration_pairs.items())),
        },
    }


def _buy_relation(
    migration: dict[str, Any], buy: dict[str, Any]
) -> str:
    """Classify a BUY's relationship to a migration without guessing order."""
    m_sig = migration.get("signature")
    b_sig = buy.get("signature")
    m_pos = (migration.get("block"), migration.get("txIndex"))
    b_pos = (buy.get("block"), buy.get("txIndex"))
    if b_sig == m_sig and b_pos != m_pos:
        return "ambiguous_same_signature_different_block_tx"
    if b_sig == m_sig and b_pos == m_pos:
        m_ix = migration.get("ixIndex")
        m_inner = migration.get("innerIndex")
        positions = buy.get("breakdown_positions") or {}
        if (
            isinstance(m_ix, int)
            and isinstance(m_inner, int)
            and positions.get("all_entries_have_instruction_indexes")
            and positions.get("min") is not None
            and positions.get("max") is not None
        ):
            m_tuple = (m_ix, m_inner)
            b_min = tuple(positions["min"])
            b_max = tuple(positions["max"])
            if b_min > m_tuple:
                return "post_same_tx_instruction"
            if b_max <= m_tuple:
                return "pre_same_tx_instruction"
            return "ambiguous_same_tx_instruction"
        return "ambiguous_same_tx_no_instruction_order"
    b_line = buy.get("line")
    m_line = migration.get("line")
    if isinstance(b_line, int) and isinstance(m_line, int):
        if b_line > m_line:
            return "post_stream_line"
        if b_line < m_line:
            return "pre_stream_line"
    return "ambiguous_same_line"


def _buy_brief(buy: dict[str, Any]) -> dict[str, Any]:
    return {
        "line": buy.get("line"),
        "source_hour": buy.get("source_hour"),
        "canonical_id": buy.get("canonical_id"),
        "signature": buy.get("signature"),
        "block": buy.get("block"),
        "txIndex": buy.get("txIndex"),
        "timestamp": buy.get("timestamp"),
        "localTimestamp": buy.get("localTimestamp"),
        "quoteMint": buy.get("quoteMint"),
        "top_level_action": buy.get("top_level_action"),
        "normalized_action": buy.get("normalized_action"),
        "normalization_status": buy.get("normalization_status"),
        "top_level_quote_amount_raw": buy.get("top_level_quote_amount_raw"),
        "top_level_quote_amount_sol": buy.get("top_level_quote_amount_sol"),
        "normalized_notional_sol": buy.get("normalized_notional_sol"),
        "normalized_price_sol": buy.get("normalized_price_sol"),
        "pre_trade_quote_reserve_raw": buy.get("pre_trade_quote_reserve_raw"),
        "pre_trade_quote_reserve_sol": buy.get("pre_trade_quote_reserve_sol"),
        "breakdown_positions": buy.get("breakdown_positions"),
    }


def _first_by_line(items: list[dict[str, Any]]) -> dict[str, Any] | None:
    candidates = [item for item in items if isinstance(item.get("line"), int)]
    return min(candidates, key=lambda item: item["line"]) if candidates else None


def _first_by_chain_time(items: list[dict[str, Any]]) -> dict[str, Any] | None:
    candidates = [item for item in items if isinstance(item.get("timestamp"), int)]
    return (
        min(candidates, key=lambda item: (item["timestamp"], item.get("line", 0)))
        if candidates
        else None
    )


def _first_by_observation_time(items: list[dict[str, Any]]) -> dict[str, Any] | None:
    candidates = [
        item for item in items if isinstance(item.get("localTimestamp"), int)
    ]
    return (
        min(
            candidates,
            key=lambda item: (item["localTimestamp"], item.get("line", 0)),
        )
        if candidates
        else None
    )


def evaluate_migration(
    migration: dict[str, Any],
    create_pools: list[dict[str, Any]],
    buys_by_pool: dict[str, list[dict[str, Any]]],
    *,
    rules: SelectionRules = SelectionRules(),
) -> dict[str, Any]:
    """Evaluate one migration using exact createPool enrichment and stream order."""
    pool = migration.get("toPool")
    mint = migration.get("mint")
    pool_matches = [
        cp
        for cp in create_pools
        if cp.get("signature") == migration.get("signature")
        and cp.get("block") == migration.get("block")
        and cp.get("txIndex") == migration.get("txIndex")
        and cp.get("pool") == pool
    ]
    valid_matches = [cp for cp in pool_matches if cp.get("mint") == mint]
    if len(valid_matches) == 1:
        match_status = "exact_one"
    elif len(valid_matches) > 1:
        match_status = "ambiguous_multiple"
    elif pool_matches:
        match_status = "mint_mismatch"
    else:
        match_status = "missing"

    decision: dict[str, Any] = {
        "line": migration.get("line"),
        "source_hour": migration.get("source_hour"),
        "canonical_id": migration.get("canonical_id"),
        "signature": migration.get("signature"),
        "block": migration.get("block"),
        "txIndex": migration.get("txIndex"),
        "mint": mint,
        "toPool": pool,
        "toProtocol": migration.get("toProtocol"),
        "createPool_match_status": match_status,
        "createPool_line": valid_matches[0].get("line")
        if len(valid_matches) == 1
        else None,
        "quoteMint": None,
        "opening_quoteInPoolRaw": None,
        "opening_quoteInPool_sol": None,
        "gate_wsol": False,
        "gate_opening_reserve_valid": False,
        "gate_opening_reserve_ge30": False,
        "gate_ok": False,
        "post_buy_count": 0,
        "pre_buy_count": 0,
        "ambiguous_same_tx_buy_count": 0,
        "ambiguous_reorg_buy_count": 0,
        "ordering_disagreement_count": 0,
        "first_observed_buy": None,
        "first_valid_wsol_buy": None,
        "first_min_notional_buy": None,
        "first_qual_line_vs_chain_time_disagreement": False,
        "first_qual_line_vs_observation_time_disagreement": False,
        "decision_rejection_reasons": [],
        "complete_gate": False,
        "eligible_with_buy_reserve_ge30": False,
        "latency_clock": rules.deadline_clock,
    }
    if len(valid_matches) != 1:
        decision["decision_rejection_reasons"] = [f"createPool_{match_status}"]
        return decision

    cp = valid_matches[0]
    reserve_validation = cp.get("reserve_validation") or {}
    if not reserve_validation.get("valid"):
        decision["decision_rejection_reasons"] = ["createPool_invalid_reserve"]
        return decision
    cp_quote_mint = cp.get("quoteMint")
    opening_raw = _raw_int_or_none(cp.get("quoteInPoolRaw"))
    reserve_valid = opening_raw is not None and opening_raw > 0
    opening_sol = opening_raw / 1e9 if opening_raw is not None else None
    wsol = cp_quote_mint == WSOL
    liquidity_ok = bool(
        reserve_valid and opening_sol is not None and opening_sol >= rules.min_liquidity_sol
    )
    gate = bool(wsol and liquidity_ok)
    decision.update(
        {
            "quoteMint": cp_quote_mint,
            "opening_quoteInPoolRaw": opening_raw,
            "opening_quoteInPool_sol": opening_sol,
            "gate_wsol": wsol,
            "gate_opening_reserve_valid": reserve_valid,
            "gate_opening_reserve_ge30": liquidity_ok,
            "gate_ok": gate,
        }
    )

    same_pool_buys = [
        buy
        for buy in buys_by_pool.get(str(pool), [])
        if buy.get("mint") == mint
    ]
    relations = [(buy, _buy_relation(migration, buy)) for buy in same_pool_buys]
    post_buys = [
        buy
        for buy, relation in relations
        if relation in ("post_stream_line", "post_same_tx_instruction")
    ]
    pre_buys = [
        buy
        for buy, relation in relations
        if relation in ("pre_stream_line", "pre_same_tx_instruction")
    ]
    ambiguous_same_tx = [
        buy
        for buy, relation in relations
        if relation.startswith("ambiguous_same_tx")
    ]
    ambiguous_reorg = [
        buy
        for buy, relation in relations
        if relation == "ambiguous_same_signature_different_block_tx"
    ]
    decision["post_buy_count"] = len(post_buys)
    decision["pre_buy_count"] = len(pre_buys)
    decision["ambiguous_same_tx_buy_count"] = len(ambiguous_same_tx)
    decision["ambiguous_reorg_buy_count"] = len(ambiguous_reorg)

    m_block = migration.get("block")
    m_tx = migration.get("txIndex")
    if isinstance(m_block, int) and isinstance(m_tx, int):
        decision["ordering_disagreement_count"] = sum(
            1
            for buy in post_buys
            if isinstance(buy.get("block"), int)
            and isinstance(buy.get("txIndex"), int)
            and (buy["block"], buy["txIndex"]) < (m_block, m_tx)
        )

    first_observed = _first_by_line(post_buys)
    if first_observed is not None:
        decision["first_observed_buy"] = _buy_brief(first_observed)

    valid_wsol: list[dict[str, Any]] = []
    for buy in post_buys:
        if buy.get("quoteMint") != WSOL:
            continue
        if buy.get("normalization_status") != "ok":
            continue
        if buy.get("normalized_action") != "buy":
            continue
        notional = _number_or_none(buy.get("normalized_notional_sol"))
        if notional is None or notional <= 0:
            continue
        reserve_raw = _raw_int_or_none(buy.get("pre_trade_quote_reserve_raw"))
        if reserve_raw is None or reserve_raw <= 0:
            continue
        if buy.get("disposition") != "accepted_research_trade":
            continue
        valid_wsol.append(buy)
    first_valid_wsol = _first_by_line(valid_wsol)
    if first_valid_wsol is not None:
        decision["first_valid_wsol_buy"] = _buy_brief(first_valid_wsol)

    min_notional = [
        buy
        for buy in valid_wsol
        if (_number_or_none(buy.get("normalized_notional_sol")) or 0.0)
        >= rules.min_notional_sol
    ]
    first_qual = _first_by_line(min_notional)
    if first_qual is None:
        decision["decision_rejection_reasons"] = [
            "no_min_notional_qualified_buy" if valid_wsol else "no_valid_wsol_buy"
        ]
        return decision

    first_chain = _first_by_chain_time(min_notional)
    first_obs = _first_by_observation_time(min_notional)
    if first_chain is not None and first_chain.get("line") != first_qual.get("line"):
        decision["first_qual_line_vs_chain_time_disagreement"] = True
    if first_obs is not None and first_obs.get("line") != first_qual.get("line"):
        decision["first_qual_line_vs_observation_time_disagreement"] = True

    buy_brief = _buy_brief(first_qual)
    size_sol = float(first_qual["normalized_notional_sol"])
    reserve_raw = _raw_int_or_none(first_qual.get("pre_trade_quote_reserve_raw"))
    reserve_sol = reserve_raw / 1e9 if reserve_raw is not None else None
    reserve_ge30 = bool(
        reserve_sol is not None and reserve_sol >= rules.min_liquidity_sol
    )
    chain_delta = (
        (first_qual["timestamp"] - migration["timestamp"]) * 1000
        if isinstance(first_qual.get("timestamp"), int)
        and isinstance(migration.get("timestamp"), int)
        else None
    )
    observation_delta = (
        first_qual["localTimestamp"] - migration["localTimestamp"]
        if isinstance(first_qual.get("localTimestamp"), int)
        and isinstance(migration.get("localTimestamp"), int)
        else None
    )
    if rules.deadline_clock == "chain":
        deadline_delta = chain_delta
    elif rules.deadline_clock == "observation_proxy":
        deadline_delta = observation_delta
    else:
        raise ValueError(f"unsupported deadline_clock: {rules.deadline_clock!r}")
    buy_brief.update(
        {
            "chain_delta_ms": chain_delta,
            "observation_delta_ms": observation_delta,
            "deadline_clock": rules.deadline_clock,
            "deadline_delta_ms": deadline_delta,
            "decision_size_sol": size_sol,
            "pre_trade_reserve_ge30": reserve_ge30,
        }
    )
    reasons: list[str] = []
    if not gate:
        reasons.append("migration_gate_failed")
    if deadline_delta is None:
        reasons.append("missing_latency_timestamp")
    elif deadline_delta < 0:
        reasons.append("negative_latency")
    elif deadline_delta > rules.entry_deadline_ms:
        reasons.append("deadline_exceeded")
    if size_sol < rules.min_first_print_sol:
        reasons.append("first_print_too_small")
    elif size_sol >= rules.max_first_print_sol:
        reasons.append("first_print_too_large")
    if reserve_raw is None or reserve_raw <= 0:
        reasons.append("buy_reserve_missing_or_nonpositive")
    within_deadline = (
        deadline_delta is not None
        and 0 <= deadline_delta <= rules.entry_deadline_ms
    )
    size_ok = rules.min_first_print_sol <= size_sol < rules.max_first_print_sol
    complete_gate = bool(
        gate and within_deadline and size_ok and reserve_raw is not None and reserve_raw > 0
    )
    buy_brief["complete_gate"] = complete_gate
    decision["first_min_notional_buy"] = buy_brief
    decision["decision_rejection_reasons"] = reasons
    decision["complete_gate"] = complete_gate
    decision["eligible_with_buy_reserve_ge30"] = bool(complete_gate and reserve_ge30)
    return decision


def analyze_migration_decisions(
    candidates: dict[str, Any],
    *,
    rules: SelectionRules = SelectionRules(),
) -> dict[str, Any]:
    """Evaluate all PUMPFUN->PUMPSWAP migration candidates deterministically."""
    decisions = [
        evaluate_migration(
            migration,
            candidates["create_pools"],
            candidates["buys_by_pool"],
            rules=rules,
        )
        for migration in candidates["migrations"]
    ]
    summary: Counter[str] = Counter()
    rejection_reasons: Counter[str] = Counter()
    for decision in decisions:
        summary["migrations_total"] += 1
        summary[f"createPool_match_{decision['createPool_match_status']}"] += 1
        if decision["createPool_match_status"] != "exact_one":
            summary["no_reliable_createPool_enrichment"] += 1
        if decision["quoteMint"] is not None:
            summary["gate_wsol" if decision["gate_wsol"] else "gate_non_wsol"] += 1
        if decision["gate_opening_reserve_valid"]:
            if decision["gate_opening_reserve_ge30"]:
                summary["gate_opening_reserve_ge30"] += 1
            else:
                summary["gate_opening_reserve_lt_30sol"] += 1
        elif decision["createPool_match_status"] == "exact_one":
            summary["gate_opening_reserve_missing_or_nonpositive"] += 1
        if decision["gate_ok"]:
            summary["gate_eligible_migrations"] += 1
        if decision["post_buy_count"]:
            summary["post_stream_buy_present_migrations"] += 1
        else:
            summary["post_stream_buy_none_migrations"] += 1
        if decision["ambiguous_same_tx_buy_count"]:
            summary["same_tx_buy_ambiguous_migrations"] += 1
            summary["same_tx_buy_ambiguous_rows"] += decision[
                "ambiguous_same_tx_buy_count"
            ]
        if decision["ambiguous_reorg_buy_count"]:
            summary["reorg_ambiguous_buy_migrations"] += 1
        if decision["ordering_disagreement_count"]:
            summary["stream_after_but_chain_before_disagreements"] += 1
        if decision["first_observed_buy"] is not None:
            summary["first_observed_buy_present"] += 1
        if decision["first_valid_wsol_buy"] is not None:
            summary["first_valid_wsol_buy_present"] += 1
        else:
            summary["first_valid_wsol_buy_none"] += 1
        if decision["first_min_notional_buy"] is not None:
            buy = decision["first_min_notional_buy"]
            summary["first_min_notional_buy_present"] += 1
            if decision["first_observed_buy"] and (
                decision["first_observed_buy"]["line"] != buy["line"]
            ):
                summary["first_qual_differs_from_first_observed"] += 1
            if decision["first_valid_wsol_buy"] and (
                decision["first_valid_wsol_buy"]["line"] != buy["line"]
            ):
                summary["first_qual_differs_from_first_valid_wsol"] += 1
            if decision["first_qual_line_vs_chain_time_disagreement"]:
                summary["first_qual_line_vs_chain_time_disagreement"] += 1
            if decision["first_qual_line_vs_observation_time_disagreement"]:
                summary["first_qual_line_vs_observation_time_disagreement"] += 1
            if decision["gate_ok"]:
                summary["gate_has_qual_buy"] += 1
            if buy.get("pre_trade_reserve_ge30"):
                summary["qual_buy_reserve_ge30"] += 1
            else:
                summary["qual_buy_reserve_lt_30sol"] += 1
            delta = buy.get("deadline_delta_ms")
            if delta is not None and 0 <= delta <= rules.entry_deadline_ms:
                summary["qual_within_deadline"] += 1
            else:
                summary["qual_outside_deadline"] += 1
            if buy.get("chain_delta_ms") == 0:
                summary["qual_same_chain_second"] += 1
            elif buy.get("chain_delta_ms") is not None:
                summary["qual_different_chain_second"] += 1
        else:
            summary["first_min_notional_buy_none"] += 1
        if decision["complete_gate"]:
            summary["complete_gate_accept"] += 1
        for reason in decision["decision_rejection_reasons"]:
            rejection_reasons[reason] += 1
    summary["duplicate_migration_rows_excluded"] = candidates["counts"][
        "canonical_duplicate_migrations_excluded"
    ]
    summary["duplicate_createPool_rows_excluded"] = candidates["counts"][
        "canonical_duplicate_createPools_excluded"
    ]
    summary["duplicate_pumpswap_buy_rows_excluded"] = candidates["counts"][
        "canonical_duplicate_top_level_pumpswap_buys_excluded"
    ]
    summary["quarantined_migration_rows_excluded"] = candidates["counts"].get(
        "quarantined_migrations_excluded", 0
    )
    summary["invalid_migration_rows_excluded"] = candidates["counts"].get(
        "invalid_migrations_excluded", 0
    )
    summary["quarantined_createPool_rows_excluded"] = candidates["counts"].get(
        "quarantined_createPools_excluded", 0
    )
    summary["invalid_createPool_rows_excluded"] = candidates["counts"].get(
        "invalid_createPools_excluded", 0
    )
    summary["quarantined_or_invalid_buy_rows_excluded"] = candidates[
        "counts"
    ].get("quarantined_or_invalid_buys_excluded", 0)
    return {
        "schema_version": "stage1_migrations_v1_1",
        "selection_rules": {
            "min_liquidity_sol": rules.min_liquidity_sol,
            "min_notional_sol": rules.min_notional_sol,
            "min_first_print_sol": rules.min_first_print_sol,
            "max_first_print_sol": rules.max_first_print_sol,
            "entry_deadline_ms": rules.entry_deadline_ms,
            "deadline_clock": rules.deadline_clock,
        },
        "candidate_counts": candidates["counts"],
        "summary": dict(sorted(summary.items())),
        "rejection_reason_counts": dict(sorted(rejection_reasons.items())),
        "decisions": decisions,
    }

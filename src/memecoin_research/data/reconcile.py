"""Independent Shrine <-> PumpAPI reconciliation without merging datasets.

Shrine normalized rows are compared against raw PumpAPI comparison archives.
Provider identities, raw timestamps, and reserve snapshots remain separate.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import orjson

from .io import iter_zstd_json, iter_zstd_lines
from .migrations import SelectionRules
from .validate import digest_archive

WSOL = "So11111111111111111111111111111111111111112"

PROTOCOL_TO_PA_VENUE = {
    "PUMPSWAP": "pump-amm",
    "PUMPFUN": "pump",
    "PUMPFUN_MAYHEM": "pump",
    "ORCA": "orca-whirlpool",
    "METEORA": "meteora-damm-v2",
    "METEORA_DBC": "meteora-launchpad",
    "BONK": "raydium-launchpad",
    "STONKFUN": "raydium-launchpad",
}
PA_LIVE_ONLY_TRADE_VENUES = frozenset(
    {
        "raydium-clmm",
        "raydium-v4",
        "raydium-cpmm",
        "meteora-dlmm",
        "meteora-dlmm-pro",
        "meteora-damm-v1",
    }
)
ARCHIVE_SCOPE_PA_TRADE_VENUES = frozenset(PROTOCOL_TO_PA_VENUE.values())
NOTIONAL_THRESHOLDS = (0.01, 0.5, 10.0)


@dataclass(frozen=True, slots=True)
class PaTrade:
    line: int
    venue: str
    action: str
    signature: str
    pool_id: str | None
    mint: str | None
    quote_mint: str | None
    block: int | None
    tx_index: int | None
    quote_amount: float | None
    token_amount: float | None
    quote_in_pool: float | None
    tokens_in_pool: float | None
    price_sol: float | None
    quote_price_sol: float | None
    timestamp: int | None
    local_timestamp: int | None
    decimals: int | None
    quote_decimals: int | None
    breakdown_len: int


@dataclass(frozen=True, slots=True)
class PaMigration:
    line: int
    venue: str
    signature: str
    block: int | None
    tx_index: int | None
    timestamp: int | None
    local_timestamp: int | None
    pool_id: str | None
    mint: str | None
    quote_mint: str | None
    quote_in_pool: float | None
    tokens_in_pool: float | None
    quote_amount: float | None
    token_amount: float | None


@dataclass(frozen=True, slots=True)
class ShrineTrade:
    line: int
    signature: str
    block: int | None
    tx_index: int | None
    pool: str | None
    mint: str | None
    quote_mint: str | None
    top_action: str | None
    normalized_action: str | None
    normalization_status: str | None
    normalized_notional_sol: float | None
    top_quote_raw: int | None
    top_quote_sol: float | None
    pre_trade_quote_reserve_raw: int | None
    breakdown_len: int | None
    disposition: str | None
    event_net_status: str | None = None


def _num(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _raw_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text[0] == "-":
            return -int(text[1:]) if text[1:].isdigit() else None
        return int(text) if text.isdigit() else None
    return None


def _quantiles(values: list[float]) -> dict[str, Any] | None:
    if not values:
        return None
    ordered = sorted(values)
    n = len(ordered)

    def q(fraction: float) -> float:
        return ordered[round((n - 1) * fraction)]

    return {
        "n": n,
        "min": ordered[0],
        "p50": q(0.50),
        "p95": q(0.95),
        "p99": q(0.99),
        "max": ordered[-1],
        "mean": sum(ordered) / n,
    }


def pa_canonical_notional(trade: PaTrade) -> float | None:
    """PumpAPI PumpSwap top-level quote notional in SOL."""
    if trade.quote_amount is not None and trade.quote_amount > 0:
        if trade.quote_mint == WSOL:
            return float(trade.quote_amount)
        if trade.quote_price_sol is not None and trade.quote_price_sol > 0:
            return float(trade.quote_amount) * float(trade.quote_price_sol)
    if (
        trade.token_amount is not None
        and trade.token_amount > 0
        and trade.price_sol is not None
        and trade.price_sol > 0
    ):
        return float(trade.token_amount) * float(trade.price_sol)
    return None


def load_pumpapi_hour(raw_path: Path, hour_label: str) -> dict[str, Any]:
    """Stream a PumpAPI archive into separate comparison indexes and counts."""
    raw_path = Path(raw_path)
    archive = digest_archive(raw_path)
    counts_action: Counter[str] = Counter()
    counts_venue: Counter[str] = Counter()
    counts_venue_action: Counter[str] = Counter()
    lines = 0
    nonempty_lines = 0
    malformed_lines = 0
    trade_by_sig: dict[str, list[PaTrade]] = defaultdict(list)
    pumpswap_by_sig: dict[str, list[PaTrade]] = defaultdict(list)
    buys_by_pool: dict[str, list[PaTrade]] = defaultdict(list)
    migrations: list[PaMigration] = []
    sigs_by_venue: dict[str, set[str]] = defaultdict(set)
    trade_rows_by_venue_action: Counter[str] = Counter()

    for line_no, raw_line in enumerate(iter_zstd_lines(raw_path), 1):
        lines += 1
        stripped = raw_line.strip()
        if not stripped:
            continue
        nonempty_lines += 1
        try:
            event = orjson.loads(stripped)
        except orjson.JSONDecodeError:
            malformed_lines += 1
            continue
        if not isinstance(event, dict):
            malformed_lines += 1
            continue
        action = str(event.get("action"))
        venue = str(event.get("pool")) if event.get("pool") is not None else ""
        counts_action[action] += 1
        counts_venue[venue] += 1
        counts_venue_action[f"{venue}:{action}"] += 1
        signature = event.get("signature")
        if action in ("buy", "sell") and isinstance(signature, str) and signature:
            sigs_by_venue[venue].add(signature)
            trade_rows_by_venue_action[f"{venue}:{action}"] += 1
        if action == "migrate":
            migrations.append(
                PaMigration(
                    line=line_no,
                    venue=venue,
                    signature=str(signature) if isinstance(signature, str) else "",
                    block=_int(event.get("block")),
                    tx_index=_int(event.get("txIndex")),
                    timestamp=_int(event.get("timestamp")),
                    local_timestamp=_int(event.get("localTimestamp")),
                    pool_id=event.get("poolId"),
                    mint=event.get("mint"),
                    quote_mint=event.get("quoteMint"),
                    quote_in_pool=_num(event.get("quoteInPool")),
                    tokens_in_pool=_num(event.get("tokensInPool")),
                    quote_amount=_num(event.get("quoteAmount")),
                    token_amount=_num(event.get("tokenAmount")),
                )
            )
        if action not in ("buy", "sell") or not isinstance(signature, str):
            continue
        breakdown = event.get("breakdown")
        trade = PaTrade(
            line=line_no,
            venue=venue,
            action=action,
            signature=signature,
            pool_id=event.get("poolId"),
            mint=event.get("mint"),
            quote_mint=event.get("quoteMint"),
            block=_int(event.get("block")),
            tx_index=_int(event.get("txIndex")),
            quote_amount=_num(event.get("quoteAmount")),
            token_amount=_num(event.get("tokenAmount")),
            quote_in_pool=_num(event.get("quoteInPool")),
            tokens_in_pool=_num(event.get("tokensInPool")),
            price_sol=_num(event.get("priceSol")),
            quote_price_sol=_num(event.get("quotePriceSol")),
            timestamp=_int(event.get("timestamp")),
            local_timestamp=_int(event.get("localTimestamp")),
            decimals=_int(event.get("decimals")),
            quote_decimals=_int(event.get("quoteDecimals")),
            breakdown_len=len(breakdown) if isinstance(breakdown, list) else -1,
        )
        trade_by_sig[signature].append(trade)
        if venue == "pump-amm":
            pumpswap_by_sig[signature].append(trade)
            if action == "buy" and isinstance(event.get("poolId"), str):
                buys_by_pool[str(event["poolId"])].append(trade)

    return {
        "report": {
            "provider": "pumpapi",
            "role": "comparison_only",
            "hour": hour_label,
            "raw_archive": {
                "path": str(raw_path),
                "size_bytes": archive.size_bytes,
                "sha256": archive.sha256,
                "lines": lines,
                "nonempty_lines": nonempty_lines,
                "malformed_json_lines": malformed_lines,
            },
            "counts_by_action": dict(sorted(counts_action.items())),
            "counts_by_venue": dict(sorted(counts_venue.items())),
            "counts_by_venue_action": dict(sorted(counts_venue_action.items())),
            "trade_rows_by_venue_action": dict(
                sorted(trade_rows_by_venue_action.items())
            ),
        },
        "pumpswap_by_sig": pumpswap_by_sig,
        "trade_by_sig": trade_by_sig,
        "buys_by_pool": buys_by_pool,
        "migrations": migrations,
        "sigs_by_venue": sigs_by_venue,
    }


def _pa_migration_decision(
    migration: PaMigration,
    buys_by_pool: dict[str, list[PaTrade]],
    rules: SelectionRules,
) -> dict[str, Any]:
    """Mirror the explicit Stage 1 selector on PumpAPI's own records."""
    opening = migration.quote_in_pool
    gate_wsol = migration.quote_mint == WSOL
    reserve_valid = opening is not None and opening > 0
    liquidity_ok = bool(
        reserve_valid and opening is not None and opening >= rules.min_liquidity_sol
    )
    gate = bool(gate_wsol and liquidity_ok)
    decision: dict[str, Any] = {
        "line": migration.line,
        "signature": migration.signature,
        "block": migration.block,
        "txIndex": migration.tx_index,
        "poolId": migration.pool_id,
        "mint": migration.mint,
        "quoteMint": migration.quote_mint,
        "opening_quoteInPool": opening,
        "gate_wsol": gate_wsol,
        "gate_opening_reserve_valid": reserve_valid,
        "gate_opening_reserve_ge30": liquidity_ok,
        "gate_ok": gate,
        "post_buy_count": 0,
        "pre_buy_count": 0,
        "ambiguous_same_tx_buy_count": 0,
        "first_observed_buy": None,
        "first_valid_wsol_buy": None,
        "first_min_notional_buy": None,
        "decision_rejection_reasons": [],
        "complete_gate": False,
    }
    same_mint = [
        buy
        for buy in buys_by_pool.get(str(migration.pool_id), [])
        if buy.mint == migration.mint
    ]
    post: list[PaTrade] = []
    pre_count = 0
    ambiguous_same_tx = 0
    for buy in same_mint:
        same_tx = (
            buy.signature == migration.signature
            and buy.block == migration.block
            and buy.tx_index == migration.tx_index
        )
        if same_tx:
            ambiguous_same_tx += 1
            continue
        if buy.line > migration.line:
            post.append(buy)
        elif buy.line < migration.line:
            pre_count += 1
    decision["post_buy_count"] = len(post)
    decision["pre_buy_count"] = pre_count
    decision["ambiguous_same_tx_buy_count"] = ambiguous_same_tx
    first_observed = min(post, key=lambda buy: buy.line) if post else None
    if first_observed is not None:
        decision["first_observed_buy"] = {
            "line": first_observed.line,
            "signature": first_observed.signature,
            "notional_sol": pa_canonical_notional(first_observed),
        }
    valid_wsol: list[PaTrade] = []
    for buy in post:
        if buy.quote_mint != WSOL:
            continue
        notional = pa_canonical_notional(buy)
        if notional is None or notional <= 0:
            continue
        if buy.quote_in_pool is None or buy.quote_in_pool <= 0:
            continue
        valid_wsol.append(buy)
    first_valid = min(valid_wsol, key=lambda buy: buy.line) if valid_wsol else None
    if first_valid is not None:
        decision["first_valid_wsol_buy"] = {
            "line": first_valid.line,
            "signature": first_valid.signature,
            "notional_sol": pa_canonical_notional(first_valid),
        }
    min_notional = [
        buy
        for buy in valid_wsol
        if (pa_canonical_notional(buy) or 0.0) >= rules.min_notional_sol
    ]
    first_qual = min(min_notional, key=lambda buy: buy.line) if min_notional else None
    if first_qual is None:
        decision["decision_rejection_reasons"] = [
            "no_min_notional_qualified_buy" if valid_wsol else "no_valid_wsol_buy"
        ]
        return decision
    size_sol = float(pa_canonical_notional(first_qual) or 0.0)
    timestamp_delta = (
        first_qual.timestamp - migration.timestamp
        if first_qual.timestamp is not None and migration.timestamp is not None
        else None
    )
    reasons: list[str] = []
    if not gate:
        reasons.append("migration_gate_failed")
    if timestamp_delta is None:
        reasons.append("missing_timestamp")
    elif timestamp_delta < 0:
        reasons.append("negative_latency")
    elif timestamp_delta > rules.entry_deadline_ms:
        reasons.append("deadline_exceeded")
    if size_sol < rules.min_first_print_sol:
        reasons.append("first_print_too_small")
    elif size_sol >= rules.max_first_print_sol:
        reasons.append("first_print_too_large")
    if first_qual.quote_in_pool is None or first_qual.quote_in_pool <= 0:
        reasons.append("buy_reserve_missing_or_nonpositive")
    complete_gate = bool(
        gate
        and timestamp_delta is not None
        and 0 <= timestamp_delta <= rules.entry_deadline_ms
        and rules.min_first_print_sol <= size_sol < rules.max_first_print_sol
        and first_qual.quote_in_pool is not None
        and first_qual.quote_in_pool > 0
    )
    decision["first_min_notional_buy"] = {
        "line": first_qual.line,
        "signature": first_qual.signature,
        "notional_sol": size_sol,
        "reserve_sol": first_qual.quote_in_pool,
        "timestamp_delta_ms": timestamp_delta,
        "complete_gate": complete_gate,
    }
    decision["decision_rejection_reasons"] = reasons
    decision["complete_gate"] = complete_gate
    return decision


def _load_shrine_comparison(normalized_path: Path) -> dict[str, Any]:
    trades: list[ShrineTrade] = []
    trade_signatures: set[str] = set()
    canonical_pumpswap_trade_rows = 0
    for _, row in iter_zstd_json(normalized_path):
        if row.get("canonical_duplicate") or row.get("disposition") == "malformed":
            continue
        action = row.get("action")
        protocol = row.get("protocol")
        if action not in ("buy", "sell"):
            continue
        signature = row.get("signature")
        if isinstance(signature, str) and signature:
            trade_signatures.add(signature)
        if protocol != "PUMPSWAP":
            continue
        canonical_pumpswap_trade_rows += 1
        trade = row.get("trade") or {}
        top_raw = _raw_int(trade.get("top_level_quote_amount_raw"))
        top_sol = (
            top_raw / 1e9
            if top_raw is not None and row.get("quoteMint") == WSOL
            else None
        )
        trades.append(
            ShrineTrade(
                line=int(row["source_line"]),
                signature=str(signature) if isinstance(signature, str) else "",
                block=_int(row.get("block")),
                tx_index=_int(row.get("txIndex")),
                pool=row.get("pool"),
                mint=row.get("mint"),
                quote_mint=row.get("quoteMint"),
                top_action=action,
                normalized_action=trade.get("side"),
                normalization_status=trade.get("normalization_status"),
                normalized_notional_sol=_num(trade.get("normalized_notional_sol")),
                top_quote_raw=top_raw,
                top_quote_sol=top_sol,
                pre_trade_quote_reserve_raw=_raw_int(
                    trade.get("pre_trade_quote_reserve_raw")
                ),
                breakdown_len=_int(trade.get("breakdown_len")),
                disposition=row.get("disposition"),
                event_net_status=trade.get("event_net_status"),
            )
        )
    return {
        "trades": trades,
        "trade_signatures": trade_signatures,
        "canonical_pumpswap_trade_rows": canonical_pumpswap_trade_rows,
    }


def _match_pa_trade(
    trade: ShrineTrade,
    candidates: list[PaTrade],
    *,
    signature_has_other_venue_trade: bool,
) -> tuple[PaTrade | None, str]:
    """Match a Shrine PumpSwap trade to PumpAPI pump-amm rows explicitly."""
    if not candidates:
        if signature_has_other_venue_trade:
            return None, "no_pa_trade_same_sig_venue_but_sig_has_other_venue_trade"
        return None, "no_pa_trade_sig_absent_from_pa_trades"
    if len(candidates) == 1:
        candidate = candidates[0]
        if trade.pool == candidate.pool_id:
            return candidate, "matched_exact_sig_venue_pool"
        if trade.pool in (
            "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
            "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",
            "11111111111111111111111111111111",
            "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL",
        ):
            return candidate, "matched_sig_venue_single_fallback_shrine_pool_program_id"
        return candidate, "matched_sig_venue_single_fallback_pool_mismatch"
    exact_pool = [candidate for candidate in candidates if candidate.pool_id == trade.pool]
    if len(exact_pool) == 1:
        return exact_pool[0], "matched_exact_sig_venue_pool"
    if len(exact_pool) > 1:
        return exact_pool[0], "ambiguous_multiple_pa_rows_same_sig_venue_pool"
    if trade.mint:
        mint_matches = [candidate for candidate in candidates if candidate.mint == trade.mint]
        if len(mint_matches) == 1:
            return mint_matches[0], "matched_sig_venue_mint_fallback"
    return candidates[0], "ambiguous_multiple_pa_rows_same_sig_venue"


def _near(value_a: float, value_b: float, rel: float = 2e-6) -> bool:
    return abs(value_a - value_b) <= max(1e-9, abs(value_b) * rel)


def reconcile_hour(
    normalized_path: Path,
    pumpapi_path: Path,
    hour_label: str,
    *,
    shrine_migration_decisions: dict[str, Any] | None = None,
    rules: SelectionRules | None = None,
) -> dict[str, Any]:
    """Produce one deterministic, scope-aware Shrine vs PumpAPI comparison."""
    rules = rules if rules is not None else SelectionRules()
    shrine = _load_shrine_comparison(Path(normalized_path))
    pa = load_pumpapi_hour(Path(pumpapi_path), hour_label)
    pa_pumpswap = pa["pumpswap_by_sig"]

    match_status: Counter[str] = Counter()
    ps_parity: Counter[str] = Counter()
    norm_abs: list[float] = []
    norm_pct: list[float] = []
    top_abs: list[float] = []
    top_pct: list[float] = []
    threshold_crossings: Counter[str] = Counter()
    top_mismatch_examples: list[dict[str, Any]] = []
    norm_mismatch_examples: list[dict[str, Any]] = []

    for trade in shrine["trades"]:
        signature_trades = pa["trade_by_sig"].get(trade.signature, [])
        matched, status = _match_pa_trade(
            trade,
            pa_pumpswap.get(trade.signature, []),
            signature_has_other_venue_trade=bool(signature_trades),
        )
        match_status[status] += 1
        if matched is None:
            continue
        ps_parity["matched_rows"] += 1
        pa_wsol = matched.quote_mint == WSOL
        if not pa_wsol:
            ps_parity["matched_rows_pa_non_wsol_excluded"] += 1
            continue
        pa_notional = pa_canonical_notional(matched)
        if pa_notional is None:
            ps_parity["matched_rows_pa_notional_missing"] += 1
            continue
        if (
            trade.normalization_status == "ok"
            and trade.normalized_action is not None
            and trade.normalized_notional_sol is not None
        ):
            ps_parity["normalized_wsol_events_compared"] += 1
            diff = abs(trade.normalized_notional_sol - pa_notional)
            pct = diff / max(abs(pa_notional), 1e-12) * 100.0
            norm_abs.append(diff)
            norm_pct.append(pct)
            near = _near(trade.normalized_notional_sol, pa_notional)
            ps_parity["normalized_wsol_near" if near else "normalized_wsol_mismatch"] += 1
            ps_parity[
                "normalized_action_matches_pa"
                if trade.normalized_action == matched.action
                else "normalized_action_mismatch_pa"
            ] += 1
            if not near and len(norm_mismatch_examples) < 5:
                norm_mismatch_examples.append(
                    {
                        "line": trade.line,
                        "signature": trade.signature,
                        "shrine_normalized_notional_sol": trade.normalized_notional_sol,
                        "pa_notional_sol": pa_notional,
                        "abs_diff_sol": diff,
                        "pct_diff": pct,
                    }
                )
        else:
            ps_parity["normalized_wsol_events_excluded"] += 1
            if trade.normalization_status not in (None, "ok"):
                excluded_reason = trade.normalization_status
            elif trade.event_net_status not in (None, "ok", "not_computed"):
                excluded_reason = trade.event_net_status
            else:
                excluded_reason = "no_comparable_normalized_event_net"
            ps_parity[f"normalized_wsol_events_excluded_{excluded_reason}"] += 1
        if (
            trade.top_quote_raw is not None
            and trade.top_quote_raw > 0
            and trade.top_quote_sol is not None
        ):
            ps_parity["top_level_wsol_events_compared"] += 1
            diff = abs(trade.top_quote_sol - pa_notional)
            pct = diff / max(abs(pa_notional), 1e-12) * 100.0
            top_abs.append(diff)
            top_pct.append(pct)
            near = _near(trade.top_quote_sol, pa_notional)
            ps_parity["top_level_wsol_near" if near else "top_level_wsol_mismatch"] += 1
            if not near and len(top_mismatch_examples) < 5:
                top_mismatch_examples.append(
                    {
                        "line": trade.line,
                        "signature": trade.signature,
                        "shrine_top_level_quote_sol": trade.top_quote_sol,
                        "pa_notional_sol": pa_notional,
                        "abs_diff_sol": diff,
                        "pct_diff": pct,
                    }
                )
            for threshold in NOTIONAL_THRESHOLDS:
                if (trade.top_quote_sol < threshold) != (pa_notional < threshold):
                    threshold_crossings[f"{threshold:g}"] += 1

    # Signature coverage, scope-aware across all trade venues.
    shrine_sigs = shrine["trade_signatures"]
    all_pa_sigs: set[str] = set()
    for signature_set in pa["sigs_by_venue"].values():
        all_pa_sigs.update(signature_set)
    pa_only = all_pa_sigs - shrine_sigs
    shrine_only = shrine_sigs - all_pa_sigs
    pa_only_live_only = set()
    pa_only_with_archive_scope = set()
    for signature in pa_only:
        venues = {
            venue
            for venue, signature_set in pa["sigs_by_venue"].items()
            if signature in signature_set
        }
        if venues and venues <= PA_LIVE_ONLY_TRADE_VENUES:
            pa_only_live_only.add(signature)
        elif venues & ARCHIVE_SCOPE_PA_TRADE_VENUES:
            pa_only_with_archive_scope.add(signature)
    signature_coverage = {
        "shrine_unique_trade_signatures": len(shrine_sigs),
        "pumpapi_unique_trade_signatures": len(all_pa_sigs),
        "intersection": len(shrine_sigs & all_pa_sigs),
        "shrine_only": len(shrine_only),
        "pumpapi_only": len(pa_only),
        "pumpapi_only_only_live_only_trade_venues": len(pa_only_live_only),
        "pumpapi_only_includes_archive_scope_trade_venue": len(pa_only_with_archive_scope),
        "pumpapi_only_other_venue": len(pa_only)
        - len(pa_only_live_only)
        - len(pa_only_with_archive_scope),
        "pumpapi_counts_by_venue_action": dict(
            sorted(pa["report"]["trade_rows_by_venue_action"].items())
        ),
    }

    # Migration decision parity.
    if shrine_migration_decisions is None:
        from .migrations import analyze_migration_decisions, collect_candidates

        candidates = collect_candidates(Path(normalized_path))
        shrine_migration_decisions = analyze_migration_decisions(
            candidates, rules=rules
        )
    shrine_decisions = shrine_migration_decisions["decisions"]
    pa_decisions = [
        _pa_migration_decision(migration, pa["buys_by_pool"], rules)
        for migration in pa["migrations"]
        if migration.venue == "pump-amm"
    ]
    pa_by_key = {
        (decision["signature"], decision["block"], decision["txIndex"]): decision
        for decision in pa_decisions
    }
    parity: Counter[str] = Counter()
    notional_abs: list[float] = []
    notional_pct: list[float] = []
    opening_abs: list[float] = []
    opening_pct: list[float] = []
    buy_reserve_abs: list[float] = []
    mismatch_examples: list[dict[str, Any]] = []
    reserve_examples: list[dict[str, Any]] = []
    matched_keys: set[tuple[Any, ...]] = set()
    for shrine_decision in shrine_decisions:
        key = (
            shrine_decision.get("signature"),
            shrine_decision.get("block"),
            shrine_decision.get("txIndex"),
        )
        pa_decision = pa_by_key.get(key)
        if pa_decision is None:
            parity["shrine_only_migration"] += 1
            continue
        matched_keys.add(key)
        if (
            shrine_decision.get("toPool") != pa_decision.get("poolId")
            or shrine_decision.get("mint") != pa_decision.get("mint")
        ):
            parity["matched_key_but_pool_or_mint_mismatch"] += 1
            continue
        parity["matched_migrations"] += 1
        s_gate = bool(shrine_decision.get("gate_ok"))
        p_gate = bool(pa_decision.get("gate_ok"))
        parity[
            "gate_both_ok"
            if s_gate and p_gate
            else "gate_shrine_only_ok"
            if s_gate
            else "gate_pa_only_ok"
            if p_gate
            else "gate_both_fail"
        ] += 1
        s_accept = bool(shrine_decision.get("complete_gate"))
        p_accept = bool(pa_decision.get("complete_gate"))
        if s_accept and p_accept:
            parity["decision_both_accept"] += 1
        elif s_accept and not p_accept:
            parity["decision_shrine_accept_pa_reject"] += 1
        elif p_accept and not s_accept:
            parity["decision_pa_accept_shrine_reject"] += 1
        else:
            parity["decision_both_reject"] += 1
        s_open = shrine_decision.get("opening_quoteInPool_sol")
        p_open = pa_decision.get("opening_quoteInPool")
        if shrine_decision.get("gate_wsol") and pa_decision.get("gate_wsol"):
            if _num(s_open) is not None and _num(p_open) is not None:
                ad = abs(float(s_open) - float(p_open))
                pdiff = ad / max(abs(float(p_open)), 1e-12) * 100.0
                opening_abs.append(ad)
                opening_pct.append(pdiff)
                opening_key = (
                    "opening_reserve_near"
                    if _near(float(s_open), float(p_open))
                    else "opening_reserve_mismatch"
                )
                parity[opening_key] += 1
                if len(reserve_examples) < 5:
                    reserve_examples.append(
                        {
                            "signature": key[0],
                            "kind": "opening_reserve",
                            "shrine_value_sol": float(s_open),
                            "pa_value_sol": float(p_open),
                            "abs_diff_sol": ad,
                            "snapshot_convention": (
                                "Shrine createPool opening vs PumpAPI migrate.quoteInPool"
                            ),
                        }
                    )
        else:
            parity["opening_reserve_non_wsol_not_compared"] += 1
        s_fq = shrine_decision.get("first_min_notional_buy") or {}
        p_fq = pa_decision.get("first_min_notional_buy") or {}
        if s_fq and p_fq:
            parity["both_have_first_min_notional_buy"] += 1
            if s_fq.get("signature") == p_fq.get("signature"):
                parity["same_first_min_notional_buy_signature"] += 1
            else:
                parity["different_first_min_notional_buy_signature"] += 1
            if s_fq.get("signature") == p_fq.get("signature"):
                s_res = s_fq.get("pre_trade_quote_reserve_sol")
                p_res = p_fq.get("reserve_sol")
                if _num(s_res) is not None and _num(p_res) is not None:
                    ad = abs(float(s_res) - float(p_res))
                    buy_reserve_abs.append(ad)
                    buy_reserve_key = (
                        "first_buy_reserve_near"
                        if _near(float(s_res), float(p_res))
                        else "first_buy_reserve_mismatch"
                    )
                    parity[buy_reserve_key] += 1
                    notional = _num(s_fq.get("decision_size_sol"))
                    if notional is not None:
                        post_diff = abs((float(s_res) + notional) - float(p_res))
                        if _near(float(s_res) + notional, float(p_res)):
                            parity["first_buy_reserve_matches_pa_post_trade_plus_notional"] += 1
                        else:
                            parity["first_buy_reserve_unexplained_mismatch"] += 1
                            if len(reserve_examples) < 10:
                                reserve_examples.append(
                                    {
                                        "signature": key[0],
                                        "kind": "first_buy_reserve",
                                        "shrine_pre_trade_reserve_sol": float(s_res),
                                        "pa_buy_reserve_sol": float(p_res),
                                        "first_buy_notional_sol": notional,
                                        "expected_post_trade_residual_sol": post_diff,
                                        "snapshot_convention": (
                                            "Shrine pre-trade vs PumpAPI post-trade/end-of-tx"
                                        ),
                                    }
                                )
            if s_fq.get("signature") == p_fq.get("signature"):
                s_notional = _num(s_fq.get("decision_size_sol"))
                p_notional = _num(p_fq.get("notional_sol"))
                if s_notional is not None and p_notional is not None:
                    ad = abs(s_notional - p_notional)
                    pdiff = ad / max(abs(p_notional), 1e-12) * 100.0
                    notional_abs.append(ad)
                    notional_pct.append(pdiff)
                    notional_key = (
                        "notional_exact_or_near"
                        if _near(s_notional, p_notional)
                        else "notional_mismatch"
                    )
                    parity[notional_key] += 1
        if s_accept != p_accept or s_fq.get("signature") != p_fq.get("signature"):
            if len(mismatch_examples) < 10:
                mismatch_examples.append(
                    {
                        "migration_line": shrine_decision.get("line"),
                        "pa_migration_line": pa_decision.get("line"),
                        "signature": key[0],
                        "shrine_complete_gate": s_accept,
                        "pa_complete_gate": p_accept,
                        "shrine_first_buy": s_fq,
                        "pa_first_buy": p_fq,
                        "shrine_rejection_reasons": shrine_decision.get(
                            "decision_rejection_reasons"
                        ),
                        "pa_rejection_reasons": pa_decision.get(
                            "decision_rejection_reasons"
                        ),
                    }
                )
    for key in pa_by_key:
        if key not in matched_keys:
            parity["pa_only_migration"] += 1

    decision_counts = dict(sorted(parity.items()))
    trade_counts = dict(sorted(ps_parity.items()))
    match_counts = dict(sorted(match_status.items()))
    reconciliation_layers = {
        "migration_decision_agreement": {
            "matched_migrations": parity.get("matched_migrations", 0),
            "decision_both_accept": parity.get("decision_both_accept", 0),
            "decision_both_reject": parity.get("decision_both_reject", 0),
            "decision_shrine_accept_pa_reject": parity.get(
                "decision_shrine_accept_pa_reject", 0
            ),
            "decision_pa_accept_shrine_reject": parity.get(
                "decision_pa_accept_shrine_reject", 0
            ),
            "decision_mismatches": parity.get("decision_shrine_accept_pa_reject", 0)
            + parity.get("decision_pa_accept_shrine_reject", 0),
        },
        "field_level_differences": {
            "matched_shrine_trade_rows": ps_parity.get("matched_rows", 0),
            "normalized_wsol_events_compared": ps_parity.get(
                "normalized_wsol_events_compared", 0
            ),
            "normalized_action_mismatch_pa": ps_parity.get(
                "normalized_action_mismatch_pa", 0
            ),
            "normalized_action_matches_pa": ps_parity.get(
                "normalized_action_matches_pa", 0
            ),
            "top_level_wsol_events_compared": ps_parity.get(
                "top_level_wsol_events_compared", 0
            ),
            "top_level_wsol_mismatch": ps_parity.get("top_level_wsol_mismatch", 0),
            "match_status_counts": match_counts,
        },
        "numerical_discrepancies": {
            "normalized_wsol_near": ps_parity.get("normalized_wsol_near", 0),
            "normalized_wsol_mismatch": ps_parity.get(
                "normalized_wsol_mismatch", 0
            ),
            "top_level_wsol_mismatch": ps_parity.get("top_level_wsol_mismatch", 0),
            "top_level_threshold_crossings_sol": dict(
                sorted(threshold_crossings.items())
            ),
            "first_buy_notional_exact_or_near": parity.get(
                "notional_exact_or_near", 0
            ),
            "first_buy_notional_mismatch": parity.get("notional_mismatch", 0),
        },
        "reserve_and_liquidity_discrepancies": {
            "opening_reserve_near": parity.get("opening_reserve_near", 0),
            "opening_reserve_mismatch": parity.get("opening_reserve_mismatch", 0),
            "first_buy_reserve_matches_pa_post_trade_plus_notional": parity.get(
                "first_buy_reserve_matches_pa_post_trade_plus_notional", 0
            ),
            "first_buy_reserve_unexplained_mismatch": parity.get(
                "first_buy_reserve_unexplained_mismatch", 0
            ),
            "snapshot_convention": (
                "Shrine reserves are pre-trade; PumpAPI buy reserves are "
                "post-trade/end-of-tx; opening migration reserves are distinct "
                "snapshots and are not forced to equal Shrine."
            ),
        },
        "missing_or_unavailable_source_fields": {
            "matched_rows_pa_notional_missing": ps_parity.get(
                "matched_rows_pa_notional_missing", 0
            ),
            "normalized_wsol_events_excluded": ps_parity.get(
                "normalized_wsol_events_excluded", 0
            ),
            "normalized_wsol_events_excluded_by_reason": {
                key: value
                for key, value in trade_counts.items()
                if key.startswith("normalized_wsol_events_excluded_")
                and key != "normalized_wsol_events_excluded"
            },
            "opening_reserve_non_wsol_not_compared": parity.get(
                "opening_reserve_non_wsol_not_compared", 0
            ),
            "shrine_only_migrations": parity.get("shrine_only_migration", 0),
            "pumpapi_only_migrations": parity.get("pa_only_migration", 0),
            "pumpapi_only_trade_signatures": signature_coverage.get(
                "pumpapi_only", 0
            ),
            "shrine_only_trade_signatures": signature_coverage.get(
                "shrine_only", 0
            ),
        },
    }

    return {
        "schema_version": "stage1_reconciliation_v1_1",
        "hour": hour_label,
        "providers": {
            "primary": "shrine",
            "comparison": "pumpapi",
            "merged": False,
            "note": (
                "Separate source rows and snapshots; no records merged and no "
                "missing reserves synthesized."
            ),
        },
        "selection_rules": {
            "min_liquidity_sol": rules.min_liquidity_sol,
            "min_notional_sol": rules.min_notional_sol,
            "min_first_print_sol": rules.min_first_print_sol,
            "max_first_print_sol": rules.max_first_print_sol,
            "entry_deadline_ms": rules.entry_deadline_ms,
            "shrine_deadline_clock": rules.deadline_clock,
            "pumpapi_deadline_clock": "pumpapi_timestamp_ms",
        },
        "shrine_counts": {
            "canonical_pumpswap_trade_rows": shrine[
                "canonical_pumpswap_trade_rows"
            ],
            "shrine_unique_trade_signatures": len(shrine["trade_signatures"]),
        },
        "pumpapi_report": pa["report"],
        "signature_coverage": signature_coverage,
        "reconciliation_layers": reconciliation_layers,
        "pumpswap_trade_parity": {
            "match_status": match_counts,
            "counts": trade_counts,
            "normalized_vs_pa_abs_diff_sol": _quantiles(norm_abs),
            "normalized_vs_pa_pct_diff": _quantiles(norm_pct),
            "top_level_vs_pa_abs_diff_sol": _quantiles(top_abs),
            "top_level_vs_pa_pct_diff": _quantiles(top_pct),
            "top_level_threshold_crossings_sol": dict(
                sorted(threshold_crossings.items())
            ),
            "thresholds_sol": list(NOTIONAL_THRESHOLDS),
            "normalized_mismatch_examples": norm_mismatch_examples,
            "top_level_mismatch_examples": top_mismatch_examples,
            "reserve_snapshot_convention": (
                "Shrine PumpSwap event/breakdown reserves are pre-trade; "
                "PumpAPI buy quoteInPool behaves as a post-trade/end-of-tx snapshot."
            ),
        },
        "migration_decision_parity": {
            "counts": decision_counts,
            "shrine_decisions": len(shrine_decisions),
            "pumpapi_decisions": len(pa_decisions),
            "decision_mismatches": parity.get("decision_shrine_accept_pa_reject", 0)
            + parity.get("decision_pa_accept_shrine_reject", 0),
            "first_buy_notional_abs_diff_sol": _quantiles(notional_abs),
            "first_buy_notional_pct_diff": _quantiles(notional_pct),
            "opening_reserve_abs_diff_sol": _quantiles(opening_abs),
            "opening_reserve_pct_diff": _quantiles(opening_pct),
            "first_buy_reserve_abs_diff_sol": _quantiles(buy_reserve_abs),
            "mismatch_examples": mismatch_examples,
            "reserve_examples": reserve_examples,
            "snapshot_limitations": [
                (
                    "Shrine migration/createPool opening reserves and PumpAPI "
                    "migrate.quoteInPool are distinct snapshots."
                ),
                (
                    "PumpAPI buy quoteInPool is post-trade/end-of-tx while Shrine "
                    "event reserves are pre-trade."
                ),
                (
                    "Decision parity applies only to the sampled verified hours "
                    "and explicit Stage 1 rules."
                ),
            ],
        },
    }

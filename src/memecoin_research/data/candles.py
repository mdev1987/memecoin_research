"""Validated 1-minute candles and deterministic 5m/15m derivation.

Candles are keyed by pool and aligned to UTC epoch boundaries. Chain timestamps
are the only market-event clock and have second resolution. Individual
PumpSwap breakdown swaps are consumed in canonical chain order
``block -> txIndex -> ixIndex -> innerIndex -> breakdown_index``; archive line
numbers and observation timestamps are provenance only.

Phase-level generation keeps carry-forward state across hour boundaries, uses
a Pool universe built from valid migration/createPool records (with creation
boundaries), preserves complete no-trade hours for existing Pools, and treats
quarantined events with unlocalizable chain timestamps as explicit unresolved
coverage (never substituting ``localTimestamp``).
"""

from __future__ import annotations

import hashlib
import math
import os
import pickle
import shutil
import sqlite3
import sys
import tempfile
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from .fetch import parse_hour_label
from .io import ZstdJsonlWriter, iter_zstd_json
from .normalize import infer_token_decimals, is_number, parse_raw_int
from .validate import valid_base58_bytes

WSOL = "So11111111111111111111111111111111111111112"
CANDLE_SCHEMA_VERSION = os.environ.get(
    "STAGE1_CANDLE_SCHEMA_VERSION", "stage1_candles_v1_2"
)


class DataStatus(StrEnum):
    """Per-interval data quality classification."""

    VALID = "valid"
    NO_TRADE = "no_trade"
    MISSING = "missing"


def _iso_utc(epoch_seconds: int) -> str:
    return datetime.fromtimestamp(epoch_seconds, tz=UTC).isoformat().replace("+00:00", "Z")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _second_timestamp(value: Any) -> int | None:
    if _is_int(value):
        return int(value)
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    return None


def _parse_raw_int(value: Any) -> int | None:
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


def _valid_address(value: Any) -> bool:
    return isinstance(value, str) and valid_base58_bytes(value, 32)


def _canonical_bytes(row: dict[str, Any]) -> bytes | None:
    value = row.get("canonical_id")
    if not isinstance(value, str) or len(value) != 32:
        return None
    try:
        return bytes.fromhex(value)
    except ValueError:
        return None


def _row_quote_mint(row: dict[str, Any]) -> Any:
    """Return the explicit quote mint for a row, or None when unknown."""
    value = row.get("quoteMint")
    if value is not None:
        return value
    trade = row.get("trade") or {}
    if trade.get("quote_mint") is not None:
        return trade.get("quote_mint")
    reference = row.get("reference") or {}
    if reference.get("quoteMint") is not None:
        return reference.get("quoteMint")
    return None


def _valid_wsol_ui(raw: int | None, ui: Any) -> bool:
    if raw is None or raw <= 0 or not is_number(ui) or float(ui) <= 0:
        return False
    expected = raw / 1e9
    return abs(float(ui) - expected) <= max(1e-9, abs(expected) * 1e-5)


def _create_pool_reference_valid(reference: dict[str, Any]) -> bool:
    quote_raw = parse_raw_int(reference.get("quoteInPoolRaw"))
    token_raw = parse_raw_int(reference.get("tokensInPoolRaw"))
    if not _valid_wsol_ui(quote_raw, reference.get("quoteInPool")):
        return False
    if token_raw is None or token_raw <= 0:
        return False
    token_ui = reference.get("tokensInPool")
    if not is_number(token_ui) or float(token_ui) <= 0:
        return False
    decimals = infer_token_decimals(reference)
    if decimals is None:
        return False
    expected = token_raw / (10**decimals)
    return abs(float(token_ui) - expected) <= max(1e-9, abs(expected) * 1e-5)


def _eligible_pool_creation(
    row: dict[str, Any],
) -> tuple[str, str, int] | None:
    """Return (pool, mint, creation_epoch) for a valid createPool/migration."""
    if row.get("canonical_duplicate") or row.get("disposition") == "malformed":
        return None
    if row.get("quarantine_reasons"):
        return None
    if row.get("disposition") != "reference_action":
        return None
    timestamp = _second_timestamp(row.get("timestamp"))
    if timestamp is None:
        return None
    reference = row.get("reference") or {}
    protocol = row.get("protocol")
    action = row.get("action")
    if protocol == "PUMPSWAP" and action == "createPool":
        pool = reference.get("pool", row.get("pool"))
        mint = reference.get("mint", row.get("mint"))
        quote_mint = reference.get("quoteMint", row.get("quoteMint"))
        if quote_mint != WSOL or not _valid_address(pool) or not _valid_address(mint):
            return None
        if not _create_pool_reference_valid(reference):
            return None
        return str(pool), str(mint), timestamp
    if protocol == "PUMPFUN" and action == "migrate":
        if reference.get("toProtocol", row.get("toProtocol")) != "PUMPSWAP":
            return None
        pool = reference.get("toPool")
        mint = reference.get("mint", row.get("mint"))
        if not _valid_address(pool) or not _valid_address(mint):
            return None
        return str(pool), str(mint), timestamp
    return None


def _swap_order_key(
    swap: dict[str, Any], row: dict[str, Any]
) -> tuple[int, int, int, int, int] | None:
    order_key = swap.get("order_key")
    if (
        isinstance(order_key, list)
        and len(order_key) == 5
        and all(_is_int(part) for part in order_key)
    ):
        return tuple(int(part) for part in order_key)  # type: ignore[return-value]
    values = (
        row.get("block"),
        row.get("txIndex"),
        swap.get("ixIndex"),
        swap.get("innerIndex"),
        swap.get("breakdown_index", swap.get("index")),
    )
    if all(_is_int(part) for part in values):
        return tuple(int(part) for part in values)  # type: ignore[return-value]
    return None


class _HourCollector:
    """Collect candle input contributions from one or more normalized streams."""

    def __init__(
        self,
        *,
        pools: set[str] | None,
        window_start_epoch: int,
        window_end_epoch: int,
    ) -> None:
        self.pools = pools
        self.window_start_epoch = window_start_epoch
        self.window_end_epoch = window_end_epoch
        self.metadata: dict[str, dict[str, Any]] = {}
        self.candidates: list[dict[str, Any]] = []
        self.affected: dict[tuple[str, int], set[str]] = defaultdict(set)
        self.unlocalized_affected: dict[tuple[str, int], set[str]] = defaultdict(set)
        self.unlocalized_records: list[dict[str, Any]] = []
        self.unlocalized_event_count = 0
        self.unlocalized_count_by_hour: Counter[str] = Counter()
        self.eligible_creation_count = 0
        self.creation_count_by_hour: Counter[str] = Counter()
        # Event-level records carry canonical ids so the phase-level merger can
        # perform canonical deduplication across hour partitions.
        self.creation_events: list[
            tuple[bytes | None, str, str, int, str]
        ] = []
        self.affected_events: list[
            tuple[bytes | None, str, int, tuple[str, ...]]
        ] = []
        self.unlocalized_events: list[
            tuple[
                bytes | None,
                str,
                int | None,
                str,
                tuple[str, ...],
                dict[str, Any] | None,
            ]
        ] = []
        # Quarantined events with a missing/invalid quote mint are resolved
        # only after the complete pool metadata is available. This avoids both
        # ghost WSOL pools and order-dependent missed coverage.
        self.pending_affected_events: list[
            tuple[bytes | None, str, int, tuple[str, ...]]
        ] = []
        self.pending_unlocalized_events: list[
            tuple[
                bytes | None,
                str,
                str,
                int | None,
                str,
                tuple[str, ...],
                dict[str, Any] | None,
            ]
        ] = []
        self.conflicting_pools: set[str] = set()
        self.seen_canonical_ids: set[str] = set()

    def register_metadata(
        self,
        pool: str,
        mint: str,
        *,
        creation_epoch: int | None = None,
        quote_mint: str = WSOL,
        observed_hour_epoch: int | None = None,
    ) -> None:
        previous = self.metadata.get(pool)
        if previous is None:
            previous = {
                "pool": pool,
                "mint": mint,
                "quote_mint": quote_mint,
                "creation_epoch": creation_epoch,
                "first_observed_hour": None,
            }
            self.metadata[pool] = previous
        elif previous.get("mint") != mint or previous.get("quote_mint") != quote_mint:
            self.conflicting_pools.add(pool)
        if creation_epoch is not None:
            current = previous.get("creation_epoch")
            if not _is_int(current) or creation_epoch < current:
                previous["creation_epoch"] = creation_epoch
        observed_candidates: list[int] = []
        if _is_int(observed_hour_epoch):
            observed_candidates.append((int(observed_hour_epoch) // 3600) * 3600)
        if _is_int(creation_epoch):
            observed_candidates.append((int(creation_epoch) // 3600) * 3600)
        if observed_candidates:
            candidate = min(observed_candidates)
            current_observed = previous.get("first_observed_hour")
            if not _is_int(current_observed) or candidate < current_observed:
                previous["first_observed_hour"] = candidate

    @staticmethod
    def _hour_key(source_hour: Any) -> str:
        if isinstance(source_hour, str) and source_hour:
            try:
                return parse_hour_label(source_hour).label
            except ValueError:
                return source_hour
        return "unknown"

    @staticmethod
    def _row_observed_hour(row: dict[str, Any]) -> int | None:
        source_hour = row.get("source_hour")
        if isinstance(source_hour, str) and source_hour:
            try:
                return parse_hour_label(source_hour).start_epoch
            except ValueError:
                pass
        timestamp = _second_timestamp(row.get("timestamp"))
        if timestamp is not None:
            return (timestamp // 3600) * 3600
        return None

    @staticmethod
    def _extract_pool_mint(row: dict[str, Any]) -> tuple[Any, Any]:
        trade = row.get("trade") or {}
        reference = row.get("reference") or {}
        protocol = row.get("protocol")
        action = row.get("action")
        pool = row.get("pool") or trade.get("pool")
        mint = row.get("mint") or trade.get("mint")
        if not pool and protocol == "PUMPSWAP" and action == "createPool":
            pool = reference.get("pool")
        elif not pool and protocol == "PUMPFUN" and action == "migrate":
            pool = reference.get("toPool")
        if not pool:
            pool = reference.get("pool") or reference.get("toPool")
        if not mint:
            mint = reference.get("mint")
        return pool, mint

    def _remember_canonical_id(self, row: dict[str, Any]) -> bool:
        canonical_id = row.get("canonical_id")
        if isinstance(canonical_id, str) and canonical_id:
            if canonical_id in self.seen_canonical_ids:
                return False
            self.seen_canonical_ids.add(canonical_id)
        return True

    def _record_affected(
        self,
        pool: str,
        bucket: int,
        reasons: Iterable[str],
        row: dict[str, Any],
    ) -> None:
        reason_tuple = tuple(sorted({str(item) for item in reasons}))
        self.affected[(pool, bucket)].update(reason_tuple)
        self.affected_events.append(
            (_canonical_bytes(row), pool, bucket, reason_tuple)
        )

    @staticmethod
    def _unlocalized_parts(
        row: dict[str, Any], pool: str, mint: str
    ) -> tuple[int | None, str, tuple[str, ...], dict[str, Any]]:
        source_hour = row.get("source_hour")
        hour_epoch: int | None = None
        if isinstance(source_hour, str) and source_hour:
            try:
                hour_epoch = parse_hour_label(source_hour).start_epoch
            except ValueError:
                hour_epoch = None
        normalization = row.get("normalization") or {}
        reasons = set(str(item) for item in row.get("quarantine_reasons") or [])
        reasons.update(str(item) for item in normalization.get("reasons") or [])
        reasons.add("unlocalized_quarantine_event")
        hour_key = _HourCollector._hour_key(source_hour)
        record = {
            "source_line": row.get("source_line"),
            "source_hour": source_hour,
            "pool": pool,
            "mint": mint,
            "signature": row.get("signature"),
            "protocol": row.get("protocol"),
            "action": row.get("action"),
            "disposition": row.get("disposition"),
            "timestamp": row.get("timestamp"),
            "localTimestamp": row.get("localTimestamp"),
            "reasons": sorted(reasons),
        }
        return hour_epoch, hour_key, tuple(sorted(reasons)), record

    def _record_resolved_unlocalized(
        self,
        canonical_id: bytes | None,
        pool: str,
        hour_epoch: int | None,
        hour_key: str,
        reasons: tuple[str, ...],
        record_payload: dict[str, Any] | None,
        *,
        add_event: bool,
    ) -> None:
        if hour_epoch is not None:
            self.unlocalized_affected[(pool, hour_epoch)].update(reasons)
        self.unlocalized_event_count += 1
        self.unlocalized_count_by_hour[hour_key] += 1
        stored_record: dict[str, Any] | None = None
        if (
            record_payload is not None
            and len(self.unlocalized_records) < 20
        ):
            self.unlocalized_records.append(record_payload)
            stored_record = record_payload
        if add_event:
            self.unlocalized_events.append(
                (
                    canonical_id,
                    pool,
                    hour_epoch,
                    hour_key,
                    reasons,
                    stored_record,
                )
            )

    def _record_unlocalized(
        self, pool: str, mint: str, row: dict[str, Any]
    ) -> None:
        # Quarantined events with valid Pool/Mint but no valid chain timestamp
        # cannot be localized to a minute. Never use localTimestamp as a
        # market clock; mark the provenance hour conservatively as unresolved
        # for this Pool and record explicit unlocalized quarantine coverage.
        hour_epoch, hour_key, reasons, record = self._unlocalized_parts(
            row, pool, mint
        )
        self.register_metadata(pool, mint, observed_hour_epoch=hour_epoch)
        self._record_resolved_unlocalized(
            _canonical_bytes(row),
            pool,
            hour_epoch,
            hour_key,
            reasons,
            record,
            add_event=True,
        )

    def _defer_unlocalized(
        self, pool: str, mint: str, row: dict[str, Any]
    ) -> None:
        hour_epoch, hour_key, reasons, record = self._unlocalized_parts(
            row, pool, mint
        )
        self.pending_unlocalized_events.append(
            (
                _canonical_bytes(row),
                pool,
                mint,
                hour_epoch,
                hour_key,
                reasons,
                record,
            )
        )

    def _defer_affected(
        self,
        pool: str,
        bucket: int,
        reasons: Iterable[str],
        row: dict[str, Any],
    ) -> None:
        reason_tuple = tuple(sorted({str(item) for item in reasons}))
        self.pending_affected_events.append(
            (_canonical_bytes(row), pool, bucket, reason_tuple)
        )

    def resolve_pending(self, metadata: dict[str, dict[str, Any]]) -> list[
        tuple[bytes | None, str, int, tuple[str, ...]]
    ]:
        """Resolve deferred unknown-quote events against known metadata."""
        unresolved: list[tuple[bytes | None, str, int, tuple[str, ...]]] = []
        for cid, pool, bucket, reasons in self.pending_affected_events:
            meta = metadata.get(pool)
            if meta is not None and meta.get("quote_mint") == WSOL:
                self._note_observed_hour(meta, (bucket // 3600) * 3600)
                self.affected[(pool, bucket)].update(reasons)
                self.affected_events.append((cid, pool, bucket, reasons))
            else:
                unresolved.append((cid, pool, bucket, reasons))
        self.pending_affected_events = unresolved
        unresolved_unlocalized: list[
            tuple[
                bytes | None,
                str,
                str,
                int | None,
                str,
                tuple[str, ...],
                dict[str, Any] | None,
            ]
        ] = []
        for (
            cid,
            pool,
            mint,
            hour_epoch,
            hour_key,
            reasons,
            record,
        ) in self.pending_unlocalized_events:
            meta = metadata.get(pool)
            if meta is not None and meta.get("quote_mint") == WSOL:
                if hour_epoch is not None:
                    self._note_observed_hour(
                        meta, (int(hour_epoch) // 3600) * 3600
                    )
                self._record_resolved_unlocalized(
                    cid,
                    pool,
                    hour_epoch,
                    hour_key,
                    reasons,
                    record,
                    add_event=True,
                )
            else:
                unresolved_unlocalized.append(
                    (cid, pool, mint, hour_epoch, hour_key, reasons, record)
                )
        self.pending_unlocalized_events = unresolved_unlocalized
        return unresolved

    @staticmethod
    def _note_observed_hour(meta: dict[str, Any], hour_epoch: int) -> None:
        current = meta.get("first_observed_hour")
        if not _is_int(current) or hour_epoch < current:
            meta["first_observed_hour"] = hour_epoch

    def _record_unlocalized_if_allowed(
        self,
        row: dict[str, Any],
        pool: Any,
        mint: Any,
        *,
        quote_mint: Any,
        known_wsol_creation: bool = False,
    ) -> None:
        if not (_valid_address(pool) and _valid_address(mint)):
            return
        if self.pools is not None and pool not in self.pools:
            return
        pool_text = sys.intern(str(pool))
        mint_text = sys.intern(str(mint))
        previous = self.metadata.get(pool_text)
        if previous is not None:
            if previous.get("quote_mint") != WSOL:
                return
            # A valid non-WSOL quote is outside the WSOL candle lane. A
            # missing/invalid quote mint on an existing WSOL pool is an invalid
            # event for that pool and remains unresolved coverage.
            if quote_mint != WSOL and _valid_address(quote_mint):
                return
            self._record_unlocalized(pool_text, mint_text, row)
            return
        if quote_mint == WSOL or known_wsol_creation:
            self._record_unlocalized(pool_text, mint_text, row)
            return
        if not _valid_address(quote_mint):
            # Unknown/invalid quote mint: resolve only if this pool becomes a
            # known WSOL pool elsewhere in the phase; never create a ghost pool.
            self._defer_unlocalized(pool_text, mint_text, row)

    def process_row(self, row: dict[str, Any]) -> None:
        if row.get("canonical_duplicate"):
            return
        if row.get("disposition") == "malformed":
            return
        protocol = row.get("protocol")
        action = row.get("action")
        if not (
            protocol == "PUMPSWAP"
            or (protocol == "PUMPFUN" and action in ("migrate", "createPool"))
        ):
            return
        if not self._remember_canonical_id(row):
            return
        disposition = row.get("disposition")
        is_quarantined = disposition == "quarantined"
        timestamp = _second_timestamp(row.get("timestamp"))

        if action in ("createPool", "migrate"):
            creation = _eligible_pool_creation(row)
            if creation is not None:
                pool_c, mint_c, created_at = creation
                if self.pools is None or pool_c in self.pools:
                    self.register_metadata(
                        pool_c,
                        mint_c,
                        creation_epoch=created_at,
                        observed_hour_epoch=self._row_observed_hour(row),
                    )
                    source_hour_key = self._hour_key(row.get("source_hour"))
                    self.creation_events.append(
                        (
                            _canonical_bytes(row),
                            pool_c,
                            mint_c,
                            created_at,
                            source_hour_key,
                        )
                    )
                    self.eligible_creation_count += 1
                    self.creation_count_by_hour[source_hour_key] += 1
                return
            # Quarantined reference/creation events with valid Pool/Mint but
            # no valid chain timestamp become explicit unlocalized coverage.
            if is_quarantined and timestamp is None:
                pool_r, mint_r = self._extract_pool_mint(row)
                reference = row.get("reference") or {}
                known_wsol_creation = (
                    protocol == "PUMPFUN"
                    and action == "migrate"
                    and reference.get("toProtocol", row.get("toProtocol"))
                    == "PUMPSWAP"
                )
                self._record_unlocalized_if_allowed(
                    row,
                    pool_r,
                    mint_r,
                    quote_mint=_row_quote_mint(row),
                    known_wsol_creation=known_wsol_creation,
                )
            return

        if protocol != "PUMPSWAP" or action not in ("buy", "sell"):
            # Any other quarantined PumpSwap-lane event with an identifiable
            # Pool/Mint but no chain timestamp is unresolved coverage.
            if is_quarantined and timestamp is None:
                pool_r, mint_r = self._extract_pool_mint(row)
                self._record_unlocalized_if_allowed(
                    row,
                    pool_r,
                    mint_r,
                    quote_mint=_row_quote_mint(row),
                )
            return

        trade = row.get("trade") or {}
        quote_mint = _row_quote_mint(row)
        if quote_mint is None:
            quote_mint = trade.get("quote_mint")
        pool, mint = self._extract_pool_mint(row)
        if not (_valid_address(pool) and _valid_address(mint)):
            return
        if self.pools is not None and pool not in self.pools:
            return
        pool = sys.intern(str(pool))
        mint = sys.intern(str(mint))
        if timestamp is None:
            if is_quarantined:
                self._record_unlocalized_if_allowed(
                    row,
                    pool,
                    mint,
                    quote_mint=quote_mint,
                )
            return
        bucket = (timestamp // 60) * 60
        if bucket < self.window_start_epoch or bucket >= self.window_end_epoch:
            return
        is_accepted = disposition == "accepted_research_trade"
        normalization = row.get("normalization") or {}
        source_hour_key = row.get("source_hour")
        if isinstance(source_hour_key, str):
            source_hour_key = sys.intern(source_hour_key)
        if quote_mint != WSOL:
            # Valid non-WSOL PumpSwap pools are outside the WSOL candle lane
            # and must never create ghost WSOL metadata. A quarantined event
            # with a missing/invalid quote mint may only invalidate a pool
            # known to be WSOL somewhere in the phase; it never creates a WSOL
            # pool and its resolution is deferred until metadata is complete.
            if not _valid_address(quote_mint) and is_quarantined:
                reasons = set(
                    str(item) for item in row.get("quarantine_reasons") or []
                )
                reasons.update(
                    str(item) for item in normalization.get("reasons") or []
                )
                reasons.add("invalid_or_missing_quote_trade_event")
                previous = self.metadata.get(pool)
                if previous is not None and previous.get("quote_mint") == WSOL:
                    self._record_affected(pool, bucket, reasons, row)
                elif previous is None:
                    self._defer_affected(pool, bucket, reasons, row)
            return
        self.register_metadata(
            pool,
            mint,
            observed_hour_epoch=self._row_observed_hour(row),
        )
        if not is_accepted:
            reasons = set(str(item) for item in row.get("quarantine_reasons") or [])
            reasons.update(str(item) for item in normalization.get("reasons") or [])
            if not reasons:
                reasons.add("non_accepted_trade_event")
            self._record_affected(pool, bucket, reasons, row)
            return

        failures: list[str] = []
        if trade.get("normalization_status") != "ok":
            failures.append("normalization_status_not_ok")
        if trade.get("price_status") != "ok":
            failures.append("price_status_not_ok")
        swaps = row.get("swaps")
        if not isinstance(swaps, list) or not swaps:
            failures.append("accepted_trade_without_valid_swaps")
            swaps = []
        parsed_swaps: list[dict[str, Any]] = []
        canonical_id = _canonical_bytes(row)
        for swap in swaps:
            if not isinstance(swap, dict):
                failures.append("invalid_swap_record")
                continue
            if swap.get("valid") is not True:
                failures.append("swap_not_valid")
                continue
            if swap.get("price_status") != "ok":
                failures.append("swap_price_not_ok")
                continue
            side = swap.get("action")
            if side not in ("buy", "sell"):
                failures.append("invalid_swap_side")
                continue
            identity = swap.get("swap_identity") or {}
            swap_id = swap.get("swap_id")
            if not (
                isinstance(swap_id, str)
                and swap_id
                and identity.get("signature") == row.get("signature")
                and _is_int(identity.get("ixIndex"))
                and _is_int(identity.get("innerIndex"))
                and _is_int(identity.get("breakdown_index"))
            ):
                failures.append("missing_or_invalid_swap_identity")
                continue
            order_key = _swap_order_key(swap, row)
            if order_key is None:
                failures.append("missing_or_invalid_swap_order_key")
                continue
            price = swap.get("pool_price_sol")
            if not _is_number(price) or float(price) <= 0:
                failures.append("missing_or_invalid_pool_price")
                continue
            quote_raw = _parse_raw_int(swap.get("trader_quote_amount_raw"))
            if quote_raw is None or quote_raw <= 0:
                failures.append("missing_or_invalid_trader_quote_amount")
                continue
            if swap.get("pool") not in (None, pool) or swap.get("mint") not in (
                None,
                mint,
            ):
                failures.append("swap_pool_or_mint_mismatch")
                continue
            parsed_swaps.append(
                {
                    "pool": pool,
                    "side": sys.intern(str(side)),
                    "timestamp": timestamp,
                    "bucket_start_epoch": bucket,
                    "order_key": order_key,
                    "swap_id": swap_id,
                    "price_sol": float(price),
                    "notional_sol": quote_raw / 1e9,
                    "source_hour": source_hour_key,
                    "canonical_id": canonical_id,
                }
            )
        if failures:
            self._record_affected(pool, bucket, failures, row)
            return
        self.candidates.extend(parsed_swaps)

    def check_conflicts(self) -> None:
        if self.conflicting_pools:
            raise ValueError(
                "conflicting pool metadata for pools: "
                f"{sorted(self.conflicting_pools)}"
            )

def _diagnostics_payload(
    metadata: dict[str, dict[str, Any]],
    unlocalized_affected: dict[tuple[str, int], set[str]],
    *,
    unlocalized_event_count: int,
    unlocalized_count_by_hour: Counter[str],
    unlocalized_records: list[dict[str, Any]],
    eligible_creation_count: int,
    creation_count_by_hour: Counter[str],
) -> dict[str, Any]:
    affected_rows = [
        {
            "pool": pool,
            "hour_start_epoch": hour_epoch,
            "hour": parse_hour_label(
                datetime.fromtimestamp(hour_epoch, tz=UTC).strftime("%Y-%m-%d_%H")
            ).label,
            "reasons": sorted(reasons),
        }
        for (pool, hour_epoch), reasons in sorted(unlocalized_affected.items())
    ]
    return {
        "unlocalized_quarantine_event_count": unlocalized_event_count,
        "unlocalized_quarantine_event_count_by_hour": dict(
            sorted(unlocalized_count_by_hour.items())
        ),
        "unlocalized_affected_pool_hours": affected_rows,
        "unlocalized_quarantine_examples": list(unlocalized_records),
        "eligible_pool_creation_records": eligible_creation_count,
        "eligible_pool_creation_records_by_hour": dict(
            sorted(creation_count_by_hour.items())
        ),
        "pool_universe_size": len(metadata),
        "pools_with_creation_boundary": sum(
            1 for meta in metadata.values() if _is_int(meta.get("creation_epoch"))
        ),
        "pools_with_first_observed_hour": sum(
            1
            for meta in metadata.values()
            if _is_int(meta.get("first_observed_hour"))
        ),
    }


def _collect_trades_and_affected(
    normalized_paths: Sequence[Path],
    *,
    pools: set[str] | None,
    window_start_epoch: int,
    window_end_epoch: int,
    existing_metadata: dict[str, dict[str, Any]] | None = None,
) -> tuple[
    dict[str, dict[str, Any]],
    dict[tuple[str, int], list[dict[str, Any]]],
    dict[tuple[str, int], set[str]],
    dict[tuple[str, int], set[str]],
    dict[str, Any],
]:
    collector = _HourCollector(
        pools=pools,
        window_start_epoch=window_start_epoch,
        window_end_epoch=window_end_epoch,
    )
    for pool, meta in (existing_metadata or {}).items():
        collector.register_metadata(
            pool,
            str(meta["mint"]),
            creation_epoch=meta.get("creation_epoch"),
            quote_mint=str(meta.get("quote_mint", WSOL)),
            observed_hour_epoch=meta.get("first_observed_hour"),
        )
    for path in normalized_paths:
        for _, row in iter_zstd_json(Path(path)):
            collector.process_row(row)
    collector.resolve_pending(collector.metadata)
    collector.check_conflicts()
    # A swap identity (signature + instruction + breakdown index) must be
    # unique across the complete phase, including across hourly archives.
    # Ambiguous duplicate identities fail closed for every affected minute.
    swap_occurrences: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for candidate in collector.candidates:
        swap_occurrences[str(candidate["swap_id"])].append(
            (candidate["pool"], int(candidate["bucket_start_epoch"]))
        )
    for occurrences in swap_occurrences.values():
        if len(occurrences) > 1:
            for pool, bucket in occurrences:
                collector.affected[(pool, bucket)].add("duplicate_swap_identity")
    by_pool_minute: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for candidate in collector.candidates:
        by_pool_minute[
            (candidate["pool"], candidate["bucket_start_epoch"])
        ].append(candidate)
    diagnostics = _diagnostics_payload(
        collector.metadata,
        collector.unlocalized_affected,
        unlocalized_event_count=collector.unlocalized_event_count,
        unlocalized_count_by_hour=collector.unlocalized_count_by_hour,
        unlocalized_records=collector.unlocalized_records,
        eligible_creation_count=collector.eligible_creation_count,
        creation_count_by_hour=collector.creation_count_by_hour,
    )
    return (
        collector.metadata,
        by_pool_minute,
        collector.affected,
        collector.unlocalized_affected,
        diagnostics,
    )


def _stage_hour_worker(
    task: tuple[
        str,
        str,
        str,
        set[str] | None,
        int,
        int,
    ],
) -> None:
    """Extract compact per-hour candle inputs into disk-backed staging files."""
    (
        path_str,
        meta_path_str,
        swaps_path_str,
        pools,
        window_start_epoch,
        window_end_epoch,
    ) = task
    collector = _HourCollector(
        pools=pools,
        window_start_epoch=window_start_epoch,
        window_end_epoch=window_end_epoch,
    )
    for _, row in iter_zstd_json(Path(path_str)):
        collector.process_row(row)
    collector.resolve_pending(collector.metadata)
    collector.check_conflicts()
    candidates = sorted(
        collector.candidates,
        key=lambda item: (
            item["pool"],
            item["bucket_start_epoch"],
            item["order_key"],
            item["swap_id"],
        ),
    )
    compact_candidates = [
        (
            item["pool"],
            int(item["bucket_start_epoch"]),
            str(item["swap_id"]),
            str(item["side"]),
            float(item["price_sol"]),
            float(item["notional_sol"]),
            item.get("source_hour"),
            item.get("canonical_id"),
        )
        for item in candidates
    ]
    meta_payload = {
        "metadata": [
            (
                pool,
                meta["mint"],
                meta.get("creation_epoch"),
                meta.get("quote_mint", WSOL),
                meta.get("first_observed_hour"),
            )
            for pool, meta in sorted(collector.metadata.items())
        ],
        "creation_events": collector.creation_events,
        "affected_events": collector.affected_events,
        "unlocalized_events": collector.unlocalized_events,
        "pending_affected_events": collector.pending_affected_events,
        "pending_unlocalized_events": collector.pending_unlocalized_events,
    }
    with Path(meta_path_str).open("wb") as handle:
        pickle.dump(meta_payload, handle, protocol=pickle.HIGHEST_PROTOCOL)
    with Path(swaps_path_str).open("wb") as handle:
        pickle.dump(compact_candidates, handle, protocol=pickle.HIGHEST_PROTOCOL)


def generate_phase_candles(
    normalized_paths: Sequence[Path],
    *,
    window_start_epoch: int,
    window_end_epoch: int,
    covered_hour_starts: Iterable[int],
    pools: set[str] | None = None,
    staging_dir: Path | None = None,
    max_workers: int = 1,
    on_hour: Callable[[int, list[dict[str, Any]], dict[str, Any]], None] | None = None,
    on_hour_start: Callable[[int, dict[str, Any]], None] | None = None,
    on_hour_chunk: Callable[[int, list[dict[str, Any]]], None] | None = None,
    on_hour_end: Callable[[int], None] | None = None,
    pool_chunk_size: int = 2048,
    reuse_staging_run_dir: Path | None = None,
    resume_from_hour_start: int | None = None,
    initial_carry_state: dict[str, float | None] | None = None,
) -> dict[str, Any]:
    """Generate continuous 1m candles over a phase, hour by hour.

    The Pool universe and creation boundaries are built from the complete phase
    before candle rows are emitted. Canonical ids and accepted swap identities
    are deduplicated across the complete phase, not just within each hour.
    Carry-forward state persists across hour boundaries and missing/unlocalized
    coverage resets it. To keep memory bounded on multi-day phases, normalized
    hours are staged once to compact disk-backed files and emitted one hour at
    a time through ``on_hour``. For very large pool universes, callers may
    instead supply ``on_hour_start``/``on_hour_chunk``/``on_hour_end`` to
    receive deterministic, sorted pool chunks without retaining all hour rows
    in memory at once. Chunk boundaries never split a pool, so derived
    intervals and validation remain semantically identical.
    """
    if window_end_epoch <= window_start_epoch:
        raise ValueError("window_end_epoch must be greater than window_start_epoch")
    if on_hour is not None and on_hour_chunk is not None:
        raise ValueError("on_hour and on_hour_chunk are mutually exclusive")
    if on_hour_chunk is not None and (
        on_hour_start is None or on_hour_end is None
    ):
        raise ValueError(
            "on_hour_start and on_hour_end are required with on_hour_chunk"
        )
    if on_hour_chunk is None and (
        on_hour_start is not None or on_hour_end is not None
    ):
        raise ValueError(
            "on_hour_start/on_hour_end require on_hour_chunk"
        )
    if pool_chunk_size <= 0:
        raise ValueError("pool_chunk_size must be positive")
    if resume_from_hour_start is not None:
        if resume_from_hour_start % 3600 != 0:
            raise ValueError("resume_from_hour_start must align to an hour")
        if on_hour is not None:
            raise ValueError("resume_from_hour_start requires streaming callbacks")
    start_bucket = (window_start_epoch // 60) * 60
    end_bucket = (window_end_epoch // 60) * 60
    covered = set(covered_hour_starts)
    path_by_hour: dict[int, Path] = {}
    for path in normalized_paths:
        path_obj = Path(path)
        hour_label = path_obj.name.removesuffix(".jsonl.zst").removesuffix(".jsonl")
        hour_start = parse_hour_label(hour_label).start_epoch
        if hour_start in path_by_hour:
            raise ValueError(f"duplicate normalized input for hour {hour_label}")
        path_by_hour[hour_start] = path_obj

    owns_work_dir = staging_dir is None
    base_work_dir = (
        Path(tempfile.mkdtemp(prefix="memecoin-phase-candles-"))
        if owns_work_dir
        else Path(staging_dir)
    )
    base_work_dir.mkdir(parents=True, exist_ok=True)
    reuse_run_dir = reuse_staging_run_dir is not None
    if reuse_run_dir:
        run_dir = Path(reuse_staging_run_dir)
        if not run_dir.is_dir():
            raise FileNotFoundError(f"missing staging run dir: {run_dir}")
    else:
        run_dir = Path(tempfile.mkdtemp(prefix="run-", dir=base_work_dir))
    dedup_db_path = run_dir / "phase_dedup.sqlite"
    connection: sqlite3.Connection | None = None
    try:
        tasks: list[tuple[str, str, str, set[str] | None, int, int]] = []
        meta_paths: dict[int, Path] = {}
        swaps_paths: dict[int, Path] = {}
        for hour_start, path in sorted(path_by_hour.items()):
            meta_path = run_dir / f"meta_{hour_start}.pkl"
            swaps_path = run_dir / f"swaps_{hour_start}.pkl"
            meta_paths[hour_start] = meta_path
            swaps_paths[hour_start] = swaps_path
            if reuse_run_dir:
                if not meta_path.exists() or not swaps_path.exists():
                    raise FileNotFoundError(
                        f"incomplete staging run dir for hour {hour_start}: {run_dir}"
                    )
            else:
                tasks.append(
                    (
                        str(path),
                        str(meta_path),
                        str(swaps_path),
                        pools,
                        start_bucket,
                        end_bucket,
                    )
                )
        if len(tasks) == 1 or max_workers <= 1:
            for task in tasks:
                _stage_hour_worker(task)
        elif tasks:
            with ProcessPoolExecutor(
                max_workers=min(max_workers, len(tasks))
            ) as executor:
                list(executor.map(_stage_hour_worker, tasks))

        metadata: dict[str, dict[str, Any]] = {}
        affected: dict[tuple[str, int], set[str]] = defaultdict(set)
        unlocalized: dict[tuple[str, int], set[str]] = defaultdict(set)
        phase_pending_affected: list[
            tuple[bytes | None, str, int, tuple[str, ...]]
        ] = []
        phase_pending_unlocalized: list[
            tuple[
                bytes | None,
                str,
                int | None,
                str,
                tuple[str, ...],
                dict[str, Any] | None,
            ]
        ] = []
        unlocalized_event_count = 0
        unlocalized_count_by_hour: Counter[str] = Counter()
        unlocalized_records: list[dict[str, Any]] = []
        eligible_creation_count = 0
        creation_count_by_hour: Counter[str] = Counter()
        conflicting_pools: set[str] = set()

        def register_metadata(
            pool: str,
            mint: str,
            *,
            creation_epoch: int | None = None,
            quote_mint: str = WSOL,
            observed_hour_epoch: int | None = None,
        ) -> None:
            previous = metadata.get(pool)
            if previous is None:
                previous = {
                    "pool": pool,
                    "mint": mint,
                    "quote_mint": quote_mint,
                    "creation_epoch": creation_epoch,
                    "first_observed_hour": None,
                }
                metadata[pool] = previous
            elif (
                previous.get("mint") != mint
                or previous.get("quote_mint") != quote_mint
            ):
                conflicting_pools.add(pool)
            if creation_epoch is not None:
                current = previous.get("creation_epoch")
                if not _is_int(current) or creation_epoch < current:
                    previous["creation_epoch"] = creation_epoch
            observed_candidates: list[int] = []
            if _is_int(observed_hour_epoch):
                observed_candidates.append(
                    (int(observed_hour_epoch) // 3600) * 3600
                )
            if _is_int(creation_epoch):
                observed_candidates.append((int(creation_epoch) // 3600) * 3600)
            if observed_candidates:
                candidate = min(observed_candidates)
                current_observed = previous.get("first_observed_hour")
                if not _is_int(current_observed) or candidate < current_observed:
                    previous["first_observed_hour"] = candidate

        connection = sqlite3.connect(str(dedup_db_path))
        connection.execute("PRAGMA journal_mode=OFF")
        connection.execute("PRAGMA synchronous=OFF")
        connection.execute("PRAGMA temp_store=FILE")
        connection.execute(
            "CREATE TABLE canonical_seen (cid BLOB PRIMARY KEY) WITHOUT ROWID"
        )
        connection.execute(
            "CREATE TABLE hour_batch (cid BLOB PRIMARY KEY) WITHOUT ROWID"
        )
        connection.execute(
            "CREATE TABLE swap_occurrences "
            "(digest BLOB, pool_idx INTEGER, bucket INTEGER)"
        )
        connection.commit()
        loc_idx_to_pool: list[str] = []
        pool_to_loc_idx: dict[str, int] = {}
        hour_duplicate_cids: dict[int, frozenset[bytes]] = {}

        for hour_start in sorted(path_by_hour):
            with meta_paths[hour_start].open("rb") as handle:
                payload = pickle.load(handle)
            with swaps_paths[hour_start].open("rb") as handle:
                hour_candidates = pickle.load(handle)
            for (
                pool,
                mint,
                creation_epoch,
                quote_mint,
                first_observed_hour,
            ) in payload["metadata"]:
                register_metadata(
                    pool,
                    mint,
                    creation_epoch=creation_epoch,
                    quote_mint=quote_mint,
                    observed_hour_epoch=first_observed_hour,
                )
            # Canonical deduplication across the full phase (not only within
            # one archive hour) happens before any candle inputs are merged.
            hour_cids: set[bytes] = set()
            for event in payload["creation_events"]:
                if event[0] is not None:
                    hour_cids.add(event[0])
            for event in payload["affected_events"]:
                if event[0] is not None:
                    hour_cids.add(event[0])
            for event in payload["unlocalized_events"]:
                if event[0] is not None:
                    hour_cids.add(event[0])
            for event in payload.get("pending_affected_events", []):
                if event[0] is not None:
                    hour_cids.add(event[0])
            for event in payload.get("pending_unlocalized_events", []):
                if event[0] is not None:
                    hour_cids.add(event[0])
            for item in hour_candidates:
                cid = item[7]
                if cid is not None:
                    hour_cids.add(cid)
            duplicate_cids: set[bytes] = set()
            if hour_cids:
                connection.execute("DELETE FROM hour_batch")
                connection.executemany(
                    "INSERT OR IGNORE INTO hour_batch VALUES (?)",
                    ((cid,) for cid in hour_cids),
                )
                duplicate_cids = {
                    row[0]
                    for row in connection.execute(
                        "SELECT b.cid FROM hour_batch b "
                        "JOIN canonical_seen s ON b.cid = s.cid"
                    )
                }
                connection.execute(
                    "INSERT OR IGNORE INTO canonical_seen SELECT cid FROM hour_batch"
                )
                connection.commit()
            if duplicate_cids:
                hour_duplicate_cids[hour_start] = frozenset(duplicate_cids)

            for (
                cid,
                _pool,
                _mint,
                _created_at,
                source_hour_key,
            ) in payload["creation_events"]:
                if cid is not None and cid in duplicate_cids:
                    continue
                eligible_creation_count += 1
                creation_count_by_hour[source_hour_key] += 1
            for cid, pool, bucket, reasons in payload["affected_events"]:
                if cid is not None and cid in duplicate_cids:
                    continue
                affected[(pool, bucket)].update(reasons)
            for (
                cid,
                pool,
                hour_epoch,
                source_hour_key,
                reasons,
                record,
            ) in payload["unlocalized_events"]:
                if cid is not None and cid in duplicate_cids:
                    continue
                if hour_epoch is not None:
                    unlocalized[(pool, hour_epoch)].update(reasons)
                unlocalized_event_count += 1
                unlocalized_count_by_hour[source_hour_key] += 1
                if record is not None and len(unlocalized_records) < 100:
                    unlocalized_records.append(record)
            for cid, pool, bucket, reasons in payload.get(
                "pending_affected_events", []
            ):
                if cid is not None and cid in duplicate_cids:
                    continue
                phase_pending_affected.append((cid, pool, bucket, reasons))
            for (
                cid,
                pool,
                mint,
                hour_epoch,
                source_hour_key,
                reasons,
                record,
            ) in payload.get("pending_unlocalized_events", []):
                if cid is not None and cid in duplicate_cids:
                    continue
                phase_pending_unlocalized.append(
                    (
                        cid,
                        pool,
                        mint,
                        hour_epoch,
                        source_hour_key,
                        reasons,
                        record,
                    )
                )

            pending_swaps: list[tuple[bytes, int, int]] = []
            for item in hour_candidates:
                cid = item[7]
                if cid is not None and cid in duplicate_cids:
                    continue
                pool = item[0]
                bucket = int(item[1])
                swap_id = item[2]
                pool_idx = pool_to_loc_idx.get(pool)
                if pool_idx is None:
                    pool_idx = len(loc_idx_to_pool)
                    pool_to_loc_idx[pool] = pool_idx
                    loc_idx_to_pool.append(pool)
                digest = hashlib.blake2b(
                    swap_id.encode("utf-8"), digest_size=16
                ).digest()
                pending_swaps.append((digest, pool_idx, bucket))
                if len(pending_swaps) >= 50000:
                    connection.executemany(
                        "INSERT INTO swap_occurrences VALUES (?, ?, ?)",
                        pending_swaps,
                    )
                    pending_swaps.clear()
            if pending_swaps:
                connection.executemany(
                    "INSERT INTO swap_occurrences VALUES (?, ?, ?)",
                    pending_swaps,
                )
            connection.commit()
            del hour_candidates
            del payload
        if conflicting_pools:
            raise ValueError(
                "conflicting pool metadata for pools: "
                f"{sorted(conflicting_pools)}"
            )
        for _cid, pool, bucket, reasons in phase_pending_affected:
            meta = metadata.get(pool)
            if meta is not None and meta.get("quote_mint") == WSOL:
                observed_hour = (bucket // 3600) * 3600
                current_observed = meta.get("first_observed_hour")
                if (
                    not _is_int(current_observed)
                    or observed_hour < current_observed
                ):
                    meta["first_observed_hour"] = observed_hour
                affected[(pool, bucket)].update(reasons)
        for (
            _cid,
            pool,
            _mint,
            hour_epoch,
            source_hour_key,
            reasons,
            record,
        ) in phase_pending_unlocalized:
            meta = metadata.get(pool)
            if meta is None or meta.get("quote_mint") != WSOL:
                continue
            if hour_epoch is not None:
                observed_hour = (int(hour_epoch) // 3600) * 3600
                current_observed = meta.get("first_observed_hour")
                if (
                    not _is_int(current_observed)
                    or observed_hour < current_observed
                ):
                    meta["first_observed_hour"] = observed_hour
                unlocalized[(pool, hour_epoch)].update(reasons)
            unlocalized_event_count += 1
            unlocalized_count_by_hour[source_hour_key] += 1
            if record is not None and len(unlocalized_records) < 100:
                unlocalized_records.append(record)

        # Fail closed on duplicate accepted swap identities across the phase.
        connection.execute(
            "CREATE INDEX idx_swap_occurrences_digest ON swap_occurrences(digest)"
        )
        connection.execute(
            "CREATE TABLE duplicate_swap_digest "
            "(digest BLOB PRIMARY KEY) WITHOUT ROWID"
        )
        duplicate_digests = connection.execute(
            "SELECT digest FROM swap_occurrences "
            "GROUP BY digest HAVING COUNT(*) > 1"
        ).fetchall()
        if duplicate_digests:
            connection.executemany(
                "INSERT OR IGNORE INTO duplicate_swap_digest VALUES (?)",
                duplicate_digests,
            )
            for pool_idx, bucket in connection.execute(
                "SELECT s.pool_idx, s.bucket FROM swap_occurrences s "
                "JOIN duplicate_swap_digest d ON s.digest = d.digest"
            ):
                affected[(loc_idx_to_pool[int(pool_idx)], int(bucket))].add(
                    "duplicate_swap_identity"
                )
        connection.commit()
        connection.close()
        connection = None
        dedup_db_path.unlink(missing_ok=True)

        diagnostics = _diagnostics_payload(
            metadata,
            unlocalized,
            unlocalized_event_count=unlocalized_event_count,
            unlocalized_count_by_hour=unlocalized_count_by_hour,
            unlocalized_records=unlocalized_records,
            eligible_creation_count=eligible_creation_count,
            creation_count_by_hour=creation_count_by_hour,
        )
        affected_rows_by_hour: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in diagnostics["unlocalized_affected_pool_hours"]:
            affected_rows_by_hour[str(row["hour"])].append(row)
        records_by_hour: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for record in diagnostics["unlocalized_quarantine_examples"]:
            hour_key = _HourCollector._hour_key(record.get("source_hour"))
            records_by_hour[hour_key].append(record)

        def hour_data_quality(hour_start: int) -> dict[str, Any]:
            label = hour_label_for_start(hour_start)
            return {
                "unlocalized_quarantine_event_count": int(
                    diagnostics["unlocalized_quarantine_event_count_by_hour"].get(
                        label, 0
                    )
                ),
                "unlocalized_affected_pool_hours": affected_rows_by_hour.get(
                    label, []
                ),
                "unlocalized_quarantine_examples": records_by_hour.get(label, []),
                "eligible_pool_creation_records": int(
                    diagnostics["eligible_pool_creation_records_by_hour"].get(
                        label, 0
                    )
                ),
                "pool_universe_size": diagnostics["pool_universe_size"],
                "pools_with_creation_boundary": diagnostics[
                    "pools_with_creation_boundary"
                ],
                "pools_with_first_observed_hour": diagnostics[
                    "pools_with_first_observed_hour"
                ],
            }

        carry_state: dict[str, float | None] = dict(initial_carry_state or {})
        sorted_pools = sorted(metadata)
        first_hour = (start_bucket // 3600) * 3600
        streaming = on_hour_chunk is not None
        for hour_start in range(first_hour, end_bucket, 3600):
            if (
                resume_from_hour_start is not None
                and hour_start < resume_from_hour_start
            ):
                continue
            hour_candles: list[dict[str, Any]] = []
            chunk_pool_count = 0
            hour_start_bucket = max(hour_start, start_bucket)
            hour_end_bucket = min(hour_start + 3600, end_bucket)
            if streaming and on_hour_start is not None:
                on_hour_start(hour_start, hour_data_quality(hour_start))
            swaps_path = swaps_paths.get(hour_start)
            if swaps_path is not None and swaps_path.exists():
                with swaps_path.open("rb") as handle:
                    hour_candidates = pickle.load(handle)
            else:
                hour_candidates = []
            duplicate_cids_for_hour = hour_duplicate_cids.get(hour_start)
            if duplicate_cids_for_hour:
                hour_candidates = [
                    item
                    for item in hour_candidates
                    if not (
                        item[7] is not None
                        and item[7] in duplicate_cids_for_hour
                    )
                ]
            cand_idx = 0
            candidate_count = len(hour_candidates)
            for pool in sorted_pools:
                while (
                    cand_idx < candidate_count
                    and hour_candidates[cand_idx][0] < pool
                ):
                    cand_idx += 1
                pool_cand_end = cand_idx
                while (
                    pool_cand_end < candidate_count
                    and hour_candidates[pool_cand_end][0] == pool
                ):
                    pool_cand_end += 1
                meta = metadata[pool]
                first_observed_hour = meta.get("first_observed_hour")
                if _is_int(first_observed_hour) and hour_start < first_observed_hour:
                    cand_idx = pool_cand_end
                    continue
                creation_epoch = meta.get("creation_epoch")
                creation_minute: int | None = None
                eligible_from_bucket: int | None = None
                if _is_int(creation_epoch):
                    creation_minute = (int(creation_epoch) // 60) * 60
                    eligible_from_bucket = (
                        creation_minute
                        if int(creation_epoch) % 60 == 0
                        else creation_minute + 60
                    )
                    if creation_minute >= hour_end_bucket:
                        cand_idx = pool_cand_end
                        continue
                previous_valid_close = carry_state.get(pool)
                pool_idx = cand_idx
                processed_any = False
                for bucket in range(hour_start_bucket, hour_end_bucket, 60):
                    if creation_minute is not None and bucket < creation_minute:
                        continue
                    processed_any = True
                    partial_creation_bucket = bool(
                        creation_minute is not None
                        and eligible_from_bucket is not None
                        and bucket < eligible_from_bucket
                    )
                    while (
                        pool_idx < pool_cand_end
                        and hour_candidates[pool_idx][1] < bucket
                    ):
                        pool_idx += 1
                    group_start = pool_idx
                    while (
                        pool_idx < pool_cand_end
                        and hour_candidates[pool_idx][1] == bucket
                    ):
                        pool_idx += 1
                    has_group = group_start < pool_idx
                    base = {
                        "schema_version": CANDLE_SCHEMA_VERSION,
                        "provider": "shrine",
                        "interval": "1m",
                        "interval_seconds": 60,
                        "bucket_start_epoch": bucket,
                        "bucket_start_utc": _iso_utc(bucket),
                        "pool": pool,
                        "mint": meta["mint"],
                        "quote_mint": meta["quote_mint"],
                    }
                    if partial_creation_bucket and not has_group:
                        continue
                    if hour_start not in covered:
                        if partial_creation_bucket:
                            continue
                        previous_valid_close = None
                        hour_candles.append(
                            {
                                **base,
                                "status": DataStatus.MISSING.value,
                                "missing_reason": "hour_not_covered",
                                "open": None,
                                "high": None,
                                "low": None,
                                "close": None,
                                "volume_sol": None,
                                "buy_volume_sol": None,
                                "sell_volume_sol": None,
                                "trade_count": None,
                                "source_hours": [],
                            }
                        )
                        continue
                    unlocalized_reasons = unlocalized.get((pool, hour_start))
                    if unlocalized_reasons:
                        previous_valid_close = None
                        hour_candles.append(
                            {
                                **base,
                                "status": DataStatus.MISSING.value,
                                "missing_reason": "unlocalized_quarantine_event",
                                "missing_reasons": sorted(unlocalized_reasons),
                                "open": None,
                                "high": None,
                                "low": None,
                                "close": None,
                                "volume_sol": None,
                                "buy_volume_sol": None,
                                "sell_volume_sol": None,
                                "trade_count": None,
                                "source_hours": [],
                            }
                        )
                        continue
                    affected_reasons = affected.get((pool, bucket))
                    if affected_reasons:
                        previous_valid_close = None
                        hour_candles.append(
                            {
                                **base,
                                "status": DataStatus.MISSING.value,
                                "missing_reason": "quarantined_or_invalid_trade_event",
                                "missing_reasons": sorted(affected_reasons),
                                "open": None,
                                "high": None,
                                "low": None,
                                "close": None,
                                "volume_sol": None,
                                "buy_volume_sol": None,
                                "sell_volume_sol": None,
                                "trade_count": None,
                                "source_hours": [],
                            }
                        )
                        continue
                    if not has_group:
                        if previous_valid_close is None:
                            ohlc = {
                                "open": None,
                                "high": None,
                                "low": None,
                                "close": None,
                            }
                        else:
                            ohlc = {
                                "open": previous_valid_close,
                                "high": previous_valid_close,
                                "low": previous_valid_close,
                                "close": previous_valid_close,
                            }
                        hour_candles.append(
                            {
                                **base,
                                "status": DataStatus.NO_TRADE.value,
                                **ohlc,
                                "volume_sol": 0.0,
                                "buy_volume_sol": 0.0,
                                "sell_volume_sol": 0.0,
                                "trade_count": 0,
                                "source_hours": [],
                            }
                        )
                        continue
                    open_price: float | None = None
                    high_price: float | None = None
                    low_price: float | None = None
                    close_price: float | None = None
                    buy_volume = 0.0
                    sell_volume = 0.0
                    source_hours: set[str] = set()
                    for item in hour_candidates[group_start:pool_idx]:
                        side = item[3]
                        price = item[4]
                        notional = item[5]
                        if open_price is None:
                            open_price = price
                            high_price = price
                            low_price = price
                        elif high_price is not None and price > high_price:
                            high_price = price
                        elif low_price is not None and price < low_price:
                            low_price = price
                        close_price = price
                        if side == "buy":
                            buy_volume += notional
                        else:
                            sell_volume += notional
                        if item[6] is not None:
                            source_hours.add(str(item[6]))
                    assert open_price is not None
                    assert high_price is not None
                    assert low_price is not None
                    assert close_price is not None
                    previous_valid_close = close_price
                    hour_candles.append(
                        {
                            **base,
                            "status": DataStatus.VALID.value,
                            "open": open_price,
                            "high": high_price,
                            "low": low_price,
                            "close": close_price,
                            "volume_sol": buy_volume + sell_volume,
                            "buy_volume_sol": buy_volume,
                            "sell_volume_sol": sell_volume,
                            "trade_count": pool_idx - group_start,
                            "source_hours": sorted(source_hours),
                        }
                    )
                cand_idx = pool_cand_end
                if processed_any:
                    carry_state[pool] = previous_valid_close
                if streaming:
                    chunk_pool_count += 1
                    if chunk_pool_count >= pool_chunk_size:
                        if hour_candles and on_hour_chunk is not None:
                            on_hour_chunk(hour_start, hour_candles)
                        hour_candles = []
                        chunk_pool_count = 0
            # Free this hour's staging arrays before processing the next hour.
            del hour_candidates
            if streaming:
                if hour_candles and on_hour_chunk is not None:
                    on_hour_chunk(hour_start, hour_candles)
                hour_candles = []
                if on_hour_end is not None:
                    on_hour_end(hour_start)
            elif on_hour is not None:
                on_hour(hour_start, hour_candles, hour_data_quality(hour_start))
        return diagnostics
    finally:
        if connection is not None:
            try:
                connection.close()
            except sqlite3.Error:
                pass
        dedup_db_path.unlink(missing_ok=True)
        if not reuse_run_dir:
            shutil.rmtree(run_dir, ignore_errors=True)
        if owns_work_dir:
            shutil.rmtree(base_work_dir, ignore_errors=True)

def _generate_from_collected(
    metadata: dict[str, dict[str, Any]],
    by_pool_minute: dict[tuple[str, int], list[dict[str, Any]]],
    affected: dict[tuple[str, int], set[str]],
    unlocalized_affected: dict[tuple[str, int], set[str]],
    *,
    start_bucket: int,
    end_bucket: int,
    interval_seconds: int,
    covered: set[int],
    previous_valid_close_by_pool: dict[str, float | None] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, float | None]]:
    candles: list[dict[str, Any]] = []
    carry_state: dict[str, float | None] = dict(previous_valid_close_by_pool or {})
    for pool in sorted(metadata):
        meta = metadata[pool]
        previous_valid_close: float | None = carry_state.get(pool)
        first_observed_hour = meta.get("first_observed_hour")
        creation_epoch = meta.get("creation_epoch")
        creation_minute: int | None = None
        eligible_from_bucket: int | None = None
        if _is_int(creation_epoch):
            creation_minute = (int(creation_epoch) // 60) * 60
            eligible_from_bucket = (
                creation_minute
                if int(creation_epoch) % 60 == 0
                else creation_minute + 60
            )
        for bucket in range(start_bucket, end_bucket, interval_seconds):
            if _is_int(first_observed_hour) and bucket < first_observed_hour:
                continue
            if creation_minute is not None and bucket < creation_minute:
                continue
            # The partial minute containing a non-minute-aligned creation is
            # only emitted when an actual valid trade exists in it; no
            # synthetic no_trade/missing candles are invented before creation.
            partial_creation_bucket = bool(
                creation_minute is not None
                and eligible_from_bucket is not None
                and bucket < eligible_from_bucket
            )
            hour_start = (bucket // 3600) * 3600
            minute_key = (pool, bucket)
            base = {
                "schema_version": CANDLE_SCHEMA_VERSION,
                "provider": "shrine",
                "interval": "1m",
                "interval_seconds": interval_seconds,
                "bucket_start_epoch": bucket,
                "bucket_start_utc": _iso_utc(bucket),
                "pool": pool,
                "mint": meta["mint"],
                "quote_mint": meta["quote_mint"],
            }
            if partial_creation_bucket:
                if not by_pool_minute.get(minute_key):
                    continue
            if hour_start not in covered:
                if partial_creation_bucket:
                    continue
                previous_valid_close = None
                candles.append(
                    {
                        **base,
                        "status": DataStatus.MISSING.value,
                        "missing_reason": "hour_not_covered",
                        "open": None,
                        "high": None,
                        "low": None,
                        "close": None,
                        "volume_sol": None,
                        "buy_volume_sol": None,
                        "sell_volume_sol": None,
                        "trade_count": None,
                        "source_hours": [],
                    }
                )
                continue
            unlocalized_reasons = unlocalized_affected.get((pool, hour_start))
            if unlocalized_reasons:
                previous_valid_close = None
                candles.append(
                    {
                        **base,
                        "status": DataStatus.MISSING.value,
                        "missing_reason": "unlocalized_quarantine_event",
                        "missing_reasons": sorted(unlocalized_reasons),
                        "open": None,
                        "high": None,
                        "low": None,
                        "close": None,
                        "volume_sol": None,
                        "buy_volume_sol": None,
                        "sell_volume_sol": None,
                        "trade_count": None,
                        "source_hours": [],
                    }
                )
                continue
            if minute_key in affected:
                if partial_creation_bucket and not by_pool_minute.get(minute_key):
                    continue
                previous_valid_close = None
                candles.append(
                    {
                        **base,
                        "status": DataStatus.MISSING.value,
                        "missing_reason": "quarantined_or_invalid_trade_event",
                        "missing_reasons": sorted(affected[minute_key]),
                        "open": None,
                        "high": None,
                        "low": None,
                        "close": None,
                        "volume_sol": None,
                        "buy_volume_sol": None,
                        "sell_volume_sol": None,
                        "trade_count": None,
                        "source_hours": [],
                    }
                )
                continue
            trades_in_bucket = by_pool_minute.get(minute_key, [])
            if not trades_in_bucket:
                if previous_valid_close is None:
                    ohlc = {"open": None, "high": None, "low": None, "close": None}
                else:
                    ohlc = {
                        "open": previous_valid_close,
                        "high": previous_valid_close,
                        "low": previous_valid_close,
                        "close": previous_valid_close,
                    }
                candles.append(
                    {
                        **base,
                        "status": DataStatus.NO_TRADE.value,
                        **ohlc,
                        "volume_sol": 0.0,
                        "buy_volume_sol": 0.0,
                        "sell_volume_sol": 0.0,
                        "trade_count": 0,
                        "source_hours": [],
                    }
                )
                continue
            ordered = sorted(
                trades_in_bucket,
                key=lambda item: (item["order_key"], item["swap_id"]),
            )
            prices = [item["price_sol"] for item in ordered]
            buy_volume = sum(
                item["notional_sol"] for item in ordered if item["side"] == "buy"
            )
            sell_volume = sum(
                item["notional_sol"] for item in ordered if item["side"] == "sell"
            )
            close = prices[-1]
            previous_valid_close = close
            candles.append(
                {
                    **base,
                    "status": DataStatus.VALID.value,
                    "open": prices[0],
                    "high": max(prices),
                    "low": min(prices),
                    "close": close,
                    "volume_sol": buy_volume + sell_volume,
                    "buy_volume_sol": buy_volume,
                    "sell_volume_sol": sell_volume,
                    "trade_count": len(ordered),
                    "source_hours": sorted(
                        {
                            str(item["source_hour"])
                            for item in ordered
                            if item.get("source_hour") is not None
                        }
                    ),
                }
            )
        carry_state[pool] = previous_valid_close
    return candles, carry_state


def generate_1m_candles_with_diagnostics(
    normalized_paths: Sequence[Path],
    *,
    window_start_epoch: int,
    window_end_epoch: int,
    covered_hour_starts: Iterable[int],
    pools: set[str] | None = None,
    interval_seconds: int = 60,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if interval_seconds != 60:
        raise ValueError("base candles must be 1-minute intervals")
    if window_end_epoch <= window_start_epoch:
        raise ValueError("window_end_epoch must be greater than window_start_epoch")
    start_bucket = (window_start_epoch // interval_seconds) * interval_seconds
    end_bucket = (window_end_epoch // interval_seconds) * interval_seconds
    covered = set(covered_hour_starts)
    metadata, by_pool_minute, affected, unlocalized, diagnostics = (
        _collect_trades_and_affected(
            normalized_paths,
            pools=pools,
            window_start_epoch=start_bucket,
            window_end_epoch=end_bucket,
        )
    )
    candles, _ = _generate_from_collected(
        metadata,
        by_pool_minute,
        affected,
        unlocalized,
        start_bucket=start_bucket,
        end_bucket=end_bucket,
        interval_seconds=interval_seconds,
        covered=covered,
    )
    return candles, diagnostics


def generate_1m_candles(
    normalized_paths: Sequence[Path],
    *,
    window_start_epoch: int,
    window_end_epoch: int,
    covered_hour_starts: Iterable[int],
    pools: set[str] | None = None,
    interval_seconds: int = 60,
) -> list[dict[str, Any]]:
    """Generate continuous 1m candles over ``[window_start, window_end)``.

    Pool metadata/eligibility is built from the supplied normalized files,
    including valid migration/createPool records with creation boundaries.
    Carry-forward state is continuous across hour boundaries; missing intervals
    reset it.
    """
    candles, _ = generate_1m_candles_with_diagnostics(
        normalized_paths,
        window_start_epoch=window_start_epoch,
        window_end_epoch=window_end_epoch,
        covered_hour_starts=covered_hour_starts,
        pools=pools,
        interval_seconds=interval_seconds,
    )
    return candles


def derive_candles(
    candles_1m: Sequence[dict[str, Any]], *, factor: int
) -> list[dict[str, Any]]:
    """Derive deterministic 5m/15m candles only from validated 1m input."""
    if factor <= 1:
        raise ValueError("derivation factor must be greater than 1")
    width_seconds = 60 * factor
    by_pool: dict[str, dict[int, dict[str, Any]]] = defaultdict(dict)
    metadata: dict[str, dict[str, Any]] = {}
    allowed_statuses = {status.value for status in DataStatus}
    for candle in candles_1m:
        if candle.get("interval_seconds") != 60:
            raise ValueError("derive_candles requires 1m candle inputs")
        if candle.get("status") not in allowed_statuses:
            raise ValueError(f"unknown 1m candle status: {candle.get('status')!r}")
        bucket = candle.get("bucket_start_epoch")
        if not _is_int(bucket) or bucket % 60 != 0:
            raise ValueError(f"1m candle bucket is not minute-aligned: {bucket!r}")
        pool = candle["pool"]
        if bucket in by_pool[pool]:
            raise ValueError(f"duplicate 1m candle for pool {pool} at {bucket}")
        by_pool[pool][bucket] = candle
        metadata[pool] = {
            "mint": candle["mint"],
            "quote_mint": candle["quote_mint"],
        }

    derived: list[dict[str, Any]] = []
    for pool in sorted(by_pool):
        minutes = by_pool[pool]
        if not minutes:
            continue
        first_minute = min(minutes)
        last_minute = max(minutes)
        first_bucket = (first_minute // width_seconds) * width_seconds
        if first_minute % width_seconds != 0:
            # A Pool created mid-bucket has no pre-creation constituents;
            # skip the partial bucket rather than inventing missing data.
            first_bucket += width_seconds
        last_bucket = (last_minute // width_seconds) * width_seconds
        previous_valid_close: float | None = None
        window_invalidated = False
        for bucket in range(first_bucket, last_bucket + width_seconds, width_seconds):
            constituents = [
                minutes.get(bucket + minute_index * 60) for minute_index in range(factor)
            ]
            missing_count = sum(
                1
                for item in constituents
                if item is None or item.get("status") == DataStatus.MISSING.value
            )
            no_trade_count = sum(
                1
                for item in constituents
                if item is not None and item.get("status") == DataStatus.NO_TRADE.value
            )
            valid_items = [
                item
                for item in constituents
                if item is not None and item.get("status") == DataStatus.VALID.value
            ]
            base = {
                "schema_version": CANDLE_SCHEMA_VERSION,
                "provider": "shrine",
                "interval": f"{factor}m",
                "interval_seconds": width_seconds,
                "bucket_start_epoch": bucket,
                "bucket_start_utc": _iso_utc(bucket),
                "pool": pool,
                "mint": metadata[pool]["mint"],
                "quote_mint": metadata[pool]["quote_mint"],
                "derived_from": "1m",
                "constituent_minute_count": factor,
                "valid_minute_count": len(valid_items),
                "no_trade_minute_count": no_trade_count,
                "missing_minute_count": missing_count,
            }
            if missing_count:
                previous_valid_close = None
                window_invalidated = True
                derived.append(
                    {
                        **base,
                        "status": DataStatus.MISSING.value,
                        "missing_reason": "constituent_minute_missing",
                        "open": None,
                        "high": None,
                        "low": None,
                        "close": None,
                        "volume_sol": None,
                        "buy_volume_sol": None,
                        "sell_volume_sol": None,
                        "trade_count": None,
                        "source_hours": [],
                    }
                )
                continue
            if not valid_items:
                carry = previous_valid_close
                if carry is None and not window_invalidated:
                    for item in reversed(constituents):
                        if item is not None and _is_number(item.get("close")):
                            carry = float(item["close"])
                            break
                previous_valid_close = carry
                if carry is None:
                    ohlc = {"open": None, "high": None, "low": None, "close": None}
                else:
                    ohlc = {"open": carry, "high": carry, "low": carry, "close": carry}
                derived.append(
                    {
                        **base,
                        "status": DataStatus.NO_TRADE.value,
                        **ohlc,
                        "volume_sol": 0.0,
                        "buy_volume_sol": 0.0,
                        "sell_volume_sol": 0.0,
                        "trade_count": 0,
                        "source_hours": [],
                    }
                )
                continue
            ordered_valid = sorted(
                valid_items, key=lambda item: item["bucket_start_epoch"]
            )
            close = ordered_valid[-1]["close"]
            previous_valid_close = float(close)
            window_invalidated = False
            derived.append(
                {
                    **base,
                    "status": DataStatus.VALID.value,
                    "open": ordered_valid[0]["open"],
                    "high": max(item["high"] for item in ordered_valid),
                    "low": min(item["low"] for item in ordered_valid),
                    "close": close,
                    "volume_sol": sum(item["volume_sol"] for item in ordered_valid),
                    "buy_volume_sol": sum(
                        item["buy_volume_sol"] for item in ordered_valid
                    ),
                    "sell_volume_sol": sum(
                        item["sell_volume_sol"] for item in ordered_valid
                    ),
                    "trade_count": sum(item["trade_count"] for item in ordered_valid),
                    "source_hours": sorted(
                        {
                            hour
                            for item in ordered_valid
                            for hour in item.get("source_hours", [])
                        }
                    ),
                }
            )
    return derived


def write_candles(path: Path, candles: Sequence[dict[str, Any]]) -> None:
    """Write candles as deterministic zstd-compressed JSON Lines."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    try:
        with ZstdJsonlWriter(temp) as writer:
            for candle in candles:
                writer.write(candle)
        temp.replace(path)
    except Exception:
        temp.unlink(missing_ok=True)
        raise


def summarize_candles(candles: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Count intervals by status without altering candle rows."""
    by_status: Counter[str] = Counter()
    by_interval_status: dict[str, Counter[str]] = defaultdict(Counter)
    pools: set[str] = set()
    for candle in candles:
        status = str(candle.get("status"))
        interval = str(candle.get("interval"))
        pools.add(str(candle.get("pool")))
        by_status[status] += 1
        by_interval_status[interval][status] += 1
    return {
        "rows": len(candles),
        "pools": len(pools),
        "by_status": dict(sorted(by_status.items())),
        "by_interval_status": {
            interval: dict(sorted(counts.items()))
            for interval, counts in sorted(by_interval_status.items())
        },
    }


def hour_label_for_start(epoch: int) -> str:
    """Convert a UTC hour-start epoch into the project's archive hour label."""
    dt = datetime.fromtimestamp(epoch, tz=UTC)
    return parse_hour_label(dt.strftime("%Y-%m-%d_%H")).label

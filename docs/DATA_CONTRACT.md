# Data Contract — Stage 1 (`stage1_v1`)

Status: **finalized and verified on the materialized sample hours; full
558-hour accessible-history expansion pending (see §12)**

This document defines the rules that normalized data, migration candidates,
candles, coverage reports, and reconciliation reports satisfy. Any rule change
must be recorded here and covered by an automated test.

Schema version identifiers:

- Normalized Shrine rows and normalize reports: `stage1_v1`
- Candle rows: `stage1_candles_v1`
- Migration reports: `stage1_migrations_v1`
- Reconciliation reports: `stage1_reconciliation_v1`
- Pipeline summary and audit reports: `stage1_*_v1`

## 1. Sources and provenance

- **Shrine Replay is the primary historical source** for market events, pool
  state, reserves, and candles.
- **PumpAPI is a comparison source only.** It is used for reconciliation and is
  never merged into Shrine normalized rows, candidates, or candles.
- Raw archives are immutable local artifacts under `data/raw/`; an existing
  archive is never overwritten with different bytes.
- Every raw archive is recorded in `data/metadata/manifest.json` with provider,
  hour label, URL/request identity, retrieval timestamp, local path, byte size,
  and SHA-256. `uv run python scripts/run_stage1.py verify` re-checks all
  manifest hashes/sizes and writes `data/reports/manifest_verification.json`.
- Normalized rows retain `provider`, `source_hour`, `source_line`, and
  `source_archive_sha256`. `raw_payload_ref` (`archive_sha256`, `hour`, `line`)
  points to the exact immutable raw line; selected raw fields are also copied
  into `reference`.

## 2. Time and ordering

- Chain `timestamp` (integer epoch seconds) is the market-event clock and the
  only clock used for candle boundaries and event-time decisions.
- `localTimestamp` (milliseconds), `pub`, `recv`, `pubUs`, and `recvUs` are
  server observation/transport fields retained for diagnostics only. They are
  never execution timestamps or market ordering keys.
- Archive stream order is preserved by 1-based `source_line`. First eligible
  event selection uses stream order; chain-time and observation-time
  disagreement diagnostics are reported separately.
- Same-transaction relationships require instruction identifiers (`ixIndex`,
  `innerIndex`). Missing or conflicting identifiers are classified as ambiguous
  and excluded/quarantined rather than guessed.

## 3. Canonical identity, duplicates, and reorgs

- **Canonical identity** is the 128-bit BLAKE2b digest (`canonical_id`, hex) of
  the sorted event payload excluding only volatile fields:
  `localTimestamp`, `pub`, `recv`, `pubUs`, `recvUs`.
- Canonical deduplication runs **before** migration, `createPool`, BUY
  candidate, and candle inputs. Duplicates are never dropped silently: every
  row stays in the normalized stream with `disposition=canonical_duplicate`,
  `canonical_duplicate=true`, `raw_duplicate`, and `duplicate_of_line`.
- **Deduplication never uses signature alone.** Multiple economically distinct
  events can share a signature.
- Same signature observed at multiple block/transaction positions is a reorg
  candidate: all affected rows are quarantined with
  `same_signature_multiple_blocks` (or
  `same_signature_multiple_tx_positions`) and flagged `reorg_candidate=true`.
  No automatic reorg winner is selected.
- Same signature/position with a different payload is counted in identity
  diagnostics (`same_identity_different_payload_rows`) instead of being merged.

## 4. Normalized Shrine row schema

Base fields present on every normalized row:

| Field | Meaning |
|---|---|
| `schema_version` | `stage1_v1` |
| `provider` | `shrine` |
| `source_hour` | UTC hour label `YYYY-MM-DD_HH` |
| `source_line` | 1-based raw archive line number |
| `source_archive_sha256` | Raw archive hash |
| `raw_payload_ref` | `{archive_sha256, hour, line}` immutable pointer |
| `canonical_id` | 128-bit canonical payload digest (hex) |
| `canonical_duplicate`, `duplicate_of_line`, `raw_duplicate` | Duplicate diagnostics |
| `reorg_candidate` | Same-signature conflicting position flag |
| `disposition` | Final classification (below) |
| `quarantine_reasons` | Sorted machine-readable reason codes |
| `warnings` | Sorted non-fatal diagnostics |
| `protocol`, `action` | Raw event classification |
| `block`, `txIndex`, `ixIndex`, `innerIndex` | Chain/transaction/instruction position when present |
| `signature` | Transaction signature |
| `timestamp` | Chain timestamp (epoch seconds) |
| `localTimestamp` | Server observation timestamp (ms, diagnostics only) |
| `mint`, `quoteMint`, `pool`, `txSigner` | Token/pool/trader identifiers |

Optional per-row blocks:

- `reference`: raw pool/mint/quote and quote/reserve fields
  (`quoteInPool`, `quoteInPoolRaw`, `tokensInPool`, `tokensInPoolRaw`,
  `quoteAmount`, `quoteAmountRaw`, `tokenAmount`, `tokenAmountRaw`) for
  reference/scope rows.
- `normalization`: full breakdown-level normalization details including raw
  and normalized values, side, notional, price, reserve checks, status, and
  reasons.
- `trade`: compact research-trade view used for candle inputs:
  `pool`, `mint`, `quote_mint`, `side`, `normalization_status`,
  `normalization_reasons`, raw/normalized quote and token amounts and prices,
  `top_level_action_raw`, `top_level_quote_amount_raw`,
  `top_level_quote_amount_sol`, `price_status`, `token_decimals`,
  `pre_trade_quote_reserve_raw`, `pre_trade_quote_reserve_sol`,
  `pre_trade_token_reserve_raw`, `event_reserves_positive`,
  `all_breakdown_reserves_positive`, `reserve_convention`, `breakdown_len`.

Dispositions:

- `accepted_research_trade`: validated PumpSwap WSOL trade with
  `normalization.status == ok` and `price_status == ok`.
- `canonical_duplicate`: duplicate payload retained for audit.
- `quarantined`: suspicious or out-of-lane row retained with reason codes.
- `reference_action`: non-trade PumpSwap/migration reference row.
- `scope_excluded`: valid row outside the PumpSwap WSOL trade lane (for
  example RAYDIUM trading or non-WSOL quote assets).
- `malformed`: malformed JSON or non-object raw line (minimal audit row).

## 5. PumpSwap economics and notional normalization

- For PumpSwap buys/sells, **trader-side breakdown-level quote fields** are the
  source for WSOL notional and economic side. Top-level `action` is retained
  as raw metadata and compared against normalized action
  (`top_level_action_differs_from_normalized` warning when different).
- Top-level Shrine quote fields are retained under `reference` /
  `top_level_quote_amount_raw`, but they are **not** treated as
  PumpAPI-equivalent strategy notional. The two values are stored side by side.
- Normalized action and notional derive from signed net trader-side breakdown
  quote movement (`userQuoteAmountRaw`/`quoteAmountRaw` trader-side accounting
  as implemented in `normalize_pumpswap_trade`). Raw and normalized values
  remain side by side.
- Explicit classifications:
  - `unsupported_non_wsol_quote` (scope excluded, never treated as WSOL),
  - `zero_net_trader_quote` / `zero_net_token`,
  - `invalid_breakdown_amount`, `invalid_breakdown_entry`,
    `invalid_breakdown_action`, `missing_breakdown`,
  - missing/invalid signature, pool, mint, quoteMint, txSigner, timestamp, or
    timestamp outside the archive hour.
- Price validation failures appear as warnings (`price_invalid`,
  `price_zero_net_token`, `price_not_computed`) and do not enter candles.
- Shrine PumpSwap event/breakdown reserves are **pre-trade** reserves
  (`reserve_convention = pre_trade`). Scale consistency checks compare event and
  breakdown reserves; virtual fields are recorded as diagnostics only and never
  substituted for actual reserves.

## 6. Migration, `createPool`, and first-BUY selection

- Candidate collections are built only from canonical-unique normalized Shrine
  rows after duplicate/reorg quarantine.
- Migration pairs supported by the Stage 1 PumpSwap lane:
  `METEORA_DBC -> METEORA` and `PUMPFUN -> PUMPSWAP` (reported separately).
- A migration requires exactly one unambiguous same-transaction `createPool`
  join using signature, block, transaction index, pool, and mint. Missing or
  ambiguous joins fail closed.
- Opening reserves must be present, valid, positive, and WSOL-denominated.
  Missing/invalid/non-WSOL opening reserves fail closed for gate decisions and
  are reported as not compared (`opening_reserve_non_wsol_not_compared`).
- Same-transaction migration/BUY ordering uses transaction/instruction
  indices; if ordering is missing or ambiguous, the relationship is
  quarantined (`same_tx_buy_ambiguous_*`).
- First eligible post-migration BUY is selected by normalized archive stream
  line order. Chain-time and observation-time are evaluated independently for
  latency/deadline diagnostics and disagreement flags.
- Stage 1 audit thresholds (`SelectionRules`, not strategy parameters):
  min opening liquidity 30 SOL, min first-BUY notional 0.01 SOL, first-print
  diagnostic band 0.5–10 SOL, entry deadline 150 ms evaluated against an
  explicitly labelled observation proxy (never used for candle boundaries).
- Rejection reason codes are reported per migration; complete gate acceptance
  requires all checks. Decision parity with PumpAPI is compared without merging
  datasets.

## 7. Protocol lanes and quarantine

- Initial research lane: **PumpSwap WSOL** trades/pools.
- ORCA, METEORA, and METEORA_DBC rows are quarantined from the PumpSwap lane
  (`protocol_quarantined_from_pumpswap_lane`).
- RAYDIUM rows are classified by protocol/action:
  auxiliary actions are `scope_excluded` with `raydium_auxiliary_action`;
  live-only trades carry `raydium_live_only_trade` and never enter PumpSwap
  candles.
- Every exclusion retains source row reference and machine-readable reason
  code. `data/reports/quarantine.json` aggregates dispositions, reason counts,
  warnings, and representative examples per reason.

## 8. Reserves and liquidity

- Only actual historical reserves may be used; virtual, synthetic,
  constant-product, interpolated, or fabricated reserves are never used as
  substitutes.
- Shrine event/breakdown reserves are pre-trade snapshots. PumpAPI trade
  `quoteInPool` behaves as a post-trade/end-of-tx snapshot; PumpAPI migration
  opening reserves are a distinct snapshot. Reconciliation reports these
  conventions and quantifies differences instead of forcing equality.
- Missing/zero/invalid/malformed/unsupported-quote reserves fail closed.
- First-buy reserve checks distinguish exact/near match, explained difference
  consistent with PumpAPI post-trade reserve = Shrine pre-trade reserve + BUY
  notional, and unexplained mismatch.

## 9. Validated candles

Candles are generated only per pool from canonical-unique
`accepted_research_trade` rows with `quote_mint == WSOL`,
`normalization_status == ok`, `price_status == ok`, positive price and notional,
and chain timestamp inside the interval. Quarantined and duplicate rows are
excluded.

1-minute candle fields:

- `schema_version=stage1_candles_v1`, `provider=shrine`, `interval=1m`,
  `interval_seconds=60`
- `bucket_start_epoch`, `bucket_start_utc` (UTC `Z`, minute aligned)
- `pool`, `mint`, `quote_mint`
- `status` ∈ `valid | no_trade | missing`
- `open`, `high`, `low`, `close`, `volume_sol`, `buy_volume_sol`,
  `sell_volume_sol`, `trade_count`
- `source_hours`

Status semantics:

- `valid`: verified covered interval with at least one validated trade; OHLC
  and volumes populated.
- `no_trade`: verified covered interval with zero validated trades; OHLC is
  `null`, volumes are `0.0`, `trade_count=0`.
- `missing`: hour is not verified covered; all price/volume/count fields are
  `null` and are never fabricated.

Derived 5m/15m candles are produced only from validated 1m rows, aligned to UTC
multiples of 300s/900s, and include `derived_from=1m`,
`constituent_minute_count`, `valid_minute_count`, `no_trade_minute_count`, and
`missing_minute_count`. A derived bucket containing any missing minute is
`missing` with all price/volume fields `null`. Valid OHLC is aggregated from
valid minute opens/closes/highs/lows; volume and trade count are sums.

Candle reports include per-interval summaries, validation results, missing
bucket lists, input normalized file identity, and SHA-256/size of each output.
Candle boundaries use chain timestamps only; `localTimestamp` never affects
bucket assignment.

## 10. Reconciliation reports

For selected verified sample hours, `reconcile_hour()` loads Shrine normalized
rows and PumpAPI raw rows separately and reports:

- trade parity grouped by exact signature/venue/pool match, PumpAPI non-WSOL
  exclusions, action/notional near-match, mismatch, and explicit exclusions;
- top-level Shrine WSOL notional parity separately from normalized WSOL parity
  (to show why top-level values must not be treated as strategy notional);
- migration decision parity (matched migrations, gate outcomes, accepted/
  rejected decisions, decision mismatches);
- reserve comparison by snapshot convention, including explained
  post-trade/pre-trade differences and unexplained mismatches;
- signature coverage intersection, PumpAPI-only (live-only/archive-scope), and
  Shrine-only counts.

Reconciliation never merges rows and never claims parity outside the sampled
hours. `data/reports/<hour>.reconciliation.json` stores the per-hour report.

## 11. Coverage, missing data, and determinism

- Saved Shrine coverage evidence in `data/metadata/coverage/`:
  index count `2472`; direct-HEAD status 200 `558` contiguous reachable hours
  `2026-12-03_16` through `2026-12-26_21`; `1914` indexed hours returned
  non-200 and are classed as missing.
- Materialized hours: `2026-12-05_12` and `2026-12-20_12` (two of 558
  reachable). The other 556 reachable hours are explicit missing intervals in
  `data/reports/coverage.json`; they are not downloaded, interpolated, or
  fabricated. Full 558-hour compressed data is ~173.6 GB and is intentionally
  not materialized in this local workspace.
- Repeated processing of identical raw inputs produces identical normalized
  rows, candles, and reports. Reports contain no wall-clock generation
  timestamps; ordered structures and atomic sorted-key JSON are used.
- All artifacts and reports carry source/version identifiers.

## 12. Stage 1 completion checklist

- [x] Finalized normalized event schema and stable field names.
- [x] Verified accessible Shrine archive coverage and documented gaps/404 hours.
- [x] Verified same-transaction ordering fields and quarantine policy on
      archives/tests.
- [x] Confirmed canonical identity fields and duplicate/reorg policy.
- [x] Confirmed PumpSwap WSOL breakdown normalization rule, including
      non-WSOL, zero-net, and malformed records.
- [x] Confirmed reserve snapshot conventions and quantified differences.
- [x] Implemented and tested deterministic 1m/5m/15m candles with no
      fabrication and no look-ahead.
- [x] Produced coverage, missing-data, duplicate/reorg, quarantine, candle,
      and reconciliation reports for the initial verified dataset.
- [ ] Materialize all 558 reachable hours (~173.6 GB) and expand reports to
      full accessible history — pending an operational/storage decision; the
      streaming pipeline and CLI are ready for additional hours without code
      changes.

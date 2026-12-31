# Data Contract — Stage 1 (`stage1_v1_1` normalization, `stage1_v1_2` phase candles)

Document version: **1.2.5 (72-hour validation, mark-to-market V3 exploratory screening, provenance, and StopDistance/risk definitions)**
Revision date: **2026-12-30**
Status: **Stage 1.1 normalization contract preserved at `stage1_v1_1`;
phase-continuous candle, coverage, unlocalized-quarantine, and cumulative-cap
metadata contract implemented at `stage1_v1_2`; 24-hour, 48-hour, and 72-hour
validation results recorded in `docs/STAGE1_PLAN.md`. The 72-hour data-quality
gate passed with evidence at `evidence/stage1_v1_2_72h/` (72/240 contiguous).
Under the revised progressive plan, initial survival eligibility and
mark-to-market-corrected exploratory strategy/Random Entry screening (V3)
were completed for the early 72-hour Train-equivalent window under
`exploratory_72h_screening_v3`; V2 results are superseded for risk-control
purposes; no strategy is promoted. Evidence: `evidence/exploratory_72h_screening/`.
These results are not formal Stage 2/3 or final Validation/Test evidence;
formal work, Validation/Test use, and daily expansion to the 240-hour maximum
remain gated by the full Stage 1 dataset and 10-day feasibility gate.**

The frozen `stage1_v1` baseline and its reports/artifacts remain unchanged at
`data/baseline/stage1_v1/` and the original `data/reports/`,
`data/normalized/`, and `data/candles/` paths. Corrected Stage 1.1
normalization/migration/reconciliation/quarantine outputs remain preserved at
versioned `stage1_v1_1` paths. Revised continuous phase candle, coverage, and
summary outputs are written to new versioned locations without overwriting
`stage1_v1_1`:

- `data/normalized/stage1_v1_1/` (preserved normalization contract)
- `data/candles/stage1_v1_1/` (preserved per-hour pre-review outputs)
- `data/reports/stage1_v1_1/` (preserved normalized/migration/reconciliation/
  quarantine/audit outputs and pre-review candles)
- `data/candles/stage1_v1_2/` (phase-continuous candles)
- `data/reports/stage1_v1_2/` (revised candle/coverage/summary/phase reports)

Schema version identifiers:

- Normalized Shrine rows and normalize reports: `stage1_v1_1`
- Candle rows: `stage1_candles_v1_2`
- Candle hour/phase reports: `stage1_candles_v1_2`,
  `stage1_candles_phase_v1_2`
- Migration reports: `stage1_migrations_v1_1`
- Reconciliation reports: `stage1_reconciliation_v1_1`
- Quarantine and duplicate/reorg reports: `stage1_*_v1_1` (preserved;
  normalization inputs are unchanged)
- Manifest verification: `stage1_manifest_verification_v1_2`
- Coverage and summary reports: `stage1_coverage_report_v1_2`,
  `stage1_summary_v1_2`
- Phase materialization manifest/metadata: `stage1_materialization_phase_v1_2`
  plus per-manifest `materialization_validation` and
  `cumulative_validation`

## 1. Sources, provenance, and versioning

- **Shrine Replay is the primary historical source** for market events, pool
  state, reserves, and candles.
- **PumpAPI is a comparison source only.** It is used for reconciliation and is
  never merged into Shrine normalized rows, candidates, candles, or reports.
- Raw archives are immutable local artifacts under `data/raw/`; an existing
  archive is never overwritten with different bytes.
- Every raw archive is recorded in `data/metadata/manifest.json` with provider,
  hour label, URL/request identity, retrieval timestamp, local path, byte size,
  and SHA-256. `uv run python scripts/run_stage1.py verify` re-checks all
  manifest hashes/sizes and writes
  `data/reports/stage1_v1_2/manifest_verification.json` (the frozen sample
  manifest under `data/metadata/manifest.json` is never rewritten by phase
  materialization; phase provenance lives in separate phase/scope manifests).
- Normalized rows retain `provider`, `source_hour`, `source_line`,
  `source_archive_sha256`, and `raw_payload_ref` (`archive_sha256`, `hour`,
  `line`) pointing to the exact immutable raw line. Selected raw fields are
  copied into `reference`.
- Frozen `stage1_v1` outputs are preserved separately and are not overwritten
  by Stage 1.1 processing.

## 2. Time and ordering

- Chain `timestamp` is the market-event clock and the only clock used for
  candle boundaries and event-time decisions. Timestamps are second-resolution
  integer seconds; fractional/non-integer or non-finite timestamps fail closed
  and are quarantined for trades.
- `localTimestamp` (milliseconds), `pub`, `recv`, `pubUs`, and `recvUs` are
  server observation/transport fields retained for diagnostics only. They are
  never execution timestamps or market ordering keys.
- Archive stream order is preserved by 1-based `source_line` for provenance and
  first-eligible-event selection where explicitly documented. Archive line
  order is never a candle ordering key.
- **Canonical swap/candle ordering** is:
  `block -> txIndex -> ixIndex -> innerIndex -> breakdown_index`.
  Each swap carries an `order_key` with that exact ordering plus a stable
  `swap_id = signature:ixIndex:innerIndex:breakdown_index`.
- Same-transaction relationships require instruction identifiers (`ixIndex`,
  `innerIndex`). Missing or conflicting identifiers are quarantined/ambiguous
  rather than guessed.

## 3. Canonical identity, duplicates, reorgs, and conflicts

- **Canonical identity** is the 128-bit BLAKE2b digest (`canonical_id`, hex) of
  the sorted event payload excluding only volatile fields:
  `localTimestamp`, `pub`, `recv`, `pubUs`, `recvUs`.
- Canonical deduplication runs **before** migration, `createPool`, BUY
  candidate, and candle inputs. Duplicates are never dropped silently: every
  row stays in the normalized stream with `disposition=canonical_duplicate`,
  `canonical_duplicate=true`, `raw_duplicate`, and `duplicate_of_line`.
- **Deduplication never uses signature alone.** Multiple economically distinct
  events/swaps can share a signature and remain independent.
- **Reorg rule — same signature at different blocks:** retain the later block
  as a reorg-related row (`reorg_candidate=true`, `reorg_related=true`,
  `reorg_resolution=retained_later_block`); quarantine superseded earlier-block
  rows with `same_signature_multiple_blocks` and
  `reorg_resolution=superseded_earlier_block`. No earlier-block row enters
  candidates or candles; both rows are flagged `reorg_related=true`.
- **Same signature at the same block with conflicting transaction positions**
  fails closed: all affected rows are quarantined with
  `same_signature_multiple_tx_positions` and marked reorg-related.
- **Same signature / same pool / same block conflicting content** at the same
  instruction identity is quarantined consistently on every affected row with
  `same_identity_different_payload` and `same_identity_conflict=true`.
  Conflict identity keys include `(protocol, signature, block, txIndex, pool,
  ixIndex, innerIndex, breakdown_index)` for PumpSwap trades and
  `(protocol, signature, block, txIndex, ixIndex, innerIndex, pool, mint)` for
  non-trade rows.
- **Distinct valid instruction identities are preserved as legitimate
  independent swaps.** For example, the same signature/pool/block with
  different `innerIndex` or `breakdown_index` values survives as separate
  swaps.
- Conflict diagnostics include row/conflict-group counts, per-protocol/action
  counts, examples, and the `same_identity_conflict_quarantined_rows` counter.

## 4. Normalized Shrine row schema

Base fields present on every normalized row include:

| Field | Meaning |
|---|---|
| `schema_version` | `stage1_v1_1` |
| `provider`, `source_hour`, `source_line`, `source_archive_sha256`, `raw_payload_ref` | Provenance |
| `canonical_id` | 128-bit canonical payload digest (hex) |
| `canonical_duplicate`, `duplicate_of_line`, `raw_duplicate` | Duplicate diagnostics |
| `reorg_candidate`, `reorg_related`, `reorg_resolution` | Reorg diagnostics |
| `same_identity_conflict` | Same instruction identity with conflicting payload |
| `disposition`, `quarantine_reasons`, `warnings` | Classification and audit codes |
| `protocol`, `action` | Raw event classification |
| `block`, `txIndex`, `ixIndex`, `innerIndex` | Chain/transaction/instruction position when present |
| `signature`, `timestamp`, `localTimestamp` | Signature, chain time, observation time |
| `mint`, `quoteMint`, `pool`, `txSigner` | Token/pool/trader identifiers |

Optional per-row blocks:

- `reference`: raw pool/mint/quote/reserve and reference fields.
- `normalization`: full breakdown-level normalization details: `entries`
  (every breakdown including invalid entries), valid `swaps`, per-entry raw and
  UI amounts, fees, actual/virtual reserves, pool/trader prices, status/reasons,
  event-level signed net diagnostics, and reserve/scale counters.
- `trade`: compact event-level research/reconciliation view; event-level net is
  retained for reconciliation and liquidity checks but does not replace
  individual swaps.
- `swaps`: row-level copy of individually valid swap records ordered by
  breakdown index; each has `swap_identity`, `swap_id`, `order_key`, side,
  raw pool/trader amounts, fees, and reserves.

Dispositions:

- `accepted_research_trade`: all breakdown swaps are individually valid WSOL
  swaps with resolved prices and actual reserves. A multi-breakdown event whose
  signed event net is zero may still be accepted when its individual swaps are
  valid; it carries a `zero_net_trader_quote` / `zero_net_token` warning and an
  event-level net diagnostic for reconciliation.
- `canonical_duplicate`: exact canonical duplicate retained for audit.
- `quarantined`: suspicious/invalid/ambiguous/conflicting/reorg-superseded row
  retained with machine-readable reason codes.
- `reference_action`: non-trade PumpSwap/migration reference row.
- `scope_excluded`: valid row outside the PumpSwap WSOL lane (e.g. RAYDIUM or
  valid non-WSOL quote row).
- `malformed`: malformed JSON or non-object raw line (minimal audit row).

## 5. PumpSwap swaps, fees, prices, and reserves

- Every valid PumpSwap breakdown is preserved as an independently identifiable
  swap with identity `(signature, ixIndex, innerIndex, breakdown_index)`.
- Raw pool-side amounts (`quoteAmount*`, `tokenAmount*`), raw trader-side
  amounts (`userQuoteAmount*`, `userTokenAmount*`), original raw strings, and
  fees (`fees` and/or `tokenFees`, raw and UI) are preserved without loss.
- **Prices are separated:**
  - `pool_price_sol` is the pool-side, fee-free price derived from pool
    `quoteAmountRaw` / `tokenAmountRaw` and token decimals.
  - `trader_execution_price_sol` is the trader-side execution price derived
    from trader quantities (`userQuoteAmountRaw`/`userTokenAmountRaw` where
    present; falls back to the matching pool-side raw amount only when that
    user-side raw field is genuinely absent).
  - Missing/invalid user fields, unresolved token decimals, non-positive
    amounts, or non-finite prices make reconstruction ambiguous: the swap is
    invalid, the row is quarantined with `ambiguous_price_reconstruction` (and
    specific reasons), and it is excluded from candles.
- **Actual and virtual reserves are preserved independently** as reserve
  records with raw original value, parsed raw integer, UI value, presence flags,
  nullable support, and validation status (`ok`, `missing`, `missing_raw`,
  `invalid_raw`, `negative`, `zero`, `missing_or_invalid_ui`, `negative_ui`,
  `unresolved_scale`, `scale_mismatch`). Suspicious/negative/zero/mismatched
  values are retained exactly and marked invalid/suspicious; they are never
  dropped.
- Actual reserves are never substituted with virtual reserves. Missing/zero/
  invalid/malformed actual reserves fail closed (`missing_or_nonpositive_reserve`)
  even when virtual reserves are present. Virtual reserves are diagnostics
  only; negative/suspicious virtual values do not replace actual reserves.
- Shrine PumpSwap event/breakdown reserves are pre-trade snapshots
  (`reserve_convention = pre_trade`); top-level and per-breakdown reserves can
  differ and per-breakdown reserves are used for each swap.
- Event-level signed net trader quote is retained only as a diagnostic/
  reconciliation summary; it never replaces individual swaps in candles or
  candidate/swap identity.

## 6. Migration, `createPool`, and first-BUY selection

- Candidate collections are built only from canonical-unique, non-quarantined
  normalized Shrine rows with valid signatures/chain identity, valid
  addresses, valid mint/pool identity, and valid actual opening reserves.
- Invalid/quarantined/reorg-superseded rows are excluded from migrations,
  `createPool`, and BUY candidate lists and are counted explicitly in report
  exclusion counters.
- Migration pairs supported by the Stage 1 PumpSwap lane:
  `METEORA_DBC -> METEORA` and `PUMPFUN -> PUMPSWAP` (reported separately).
- A migration requires exactly one unambiguous same-transaction `createPool`
  join using signature, block, transaction index, pool, and mint. Missing or
  ambiguous joins fail closed. Multiple distinct valid `createPool` candidates
  are ambiguous (`ambiguous_multiple`); conflicting same-identity candidates are
  quarantined and excluded before joins.
- `createPool` opening reserves must be present, positive, scale-valid actual
  reserves (never virtual), and WSOL gate checks are reported separately.
  Invalid-reserve `createPool` events are excluded from candidates. Opening
  reserves are never inferred from later transactions or from migration-row
  decoy fields.
- For BUY candidates, valid accepted WSOL rows with individually valid swaps
  and positive actual pre-trade reserves are required.
- Same-transaction migration/BUY ordering uses instruction indices; missing or
  overlapping instruction order is quarantined/ambiguous (`same_tx_buy_*`) and
  fails closed. Archive stream line order selects the first eligible
  post-migration BUY; chain time and observation time are evaluated
  independently for latency/deadline diagnostics and disagreement flags.
- Stage 1 audit thresholds (`SelectionRules`, not strategy parameters):
  min opening liquidity 30 SOL, min first-BUY notional 0.01 SOL, first-print
  diagnostic band 0.5–10 SOL, entry deadline 150 ms evaluated against an
  explicitly labelled observation proxy (never used for candle boundaries).
- Decision parity with PumpAPI is compared without merging datasets.

## 7. Protocol lanes and quarantine

- Initial research lane: **PumpSwap WSOL** trades/pools.
- ORCA, METEORA, and METEORA_DBC rows are quarantined from the PumpSwap lane
  (`protocol_quarantined_from_pumpswap_lane`).
- RAYDIUM rows are classified by protocol/action: auxiliary actions are
  `scope_excluded` with `raydium_auxiliary_action`; live-only trades carry
  `raydium_live_only_trade` and never enter PumpSwap candles.
- Valid non-WSOL PumpSwap trades are `scope_excluded` and never enter WSOL
  candles and never create ghost WSOL pools. Invalid/quarantined PumpSwap
  trade events with an identifiable `(mint, pool, minute)` make that minute
  `missing`. Quarantined events with an empty/invalid quote mint are resolved
  after complete phase metadata is known: they invalidate an already-known or
  later-proven WSOL pool but never create a WSOL pool themselves.
- Quarantined PumpSwap-lane events with a valid Pool/Mint and missing/invalid
  chain timestamp (including non-trade actions) become explicit
  `unlocalized_quarantine_event` coverage for that pool's provenance
  (`source_hour`) hour through the phase; `localTimestamp` is never used as a
  market clock. Such rows are deferred until WSOL pool status is established,
  so unlocalized coverage is neither lost nor turned into a ghost pool.
- Every exclusion retains source row reference and machine-readable reason
  code. `data/reports/stage1_v1_1/quarantine.json` aggregates dispositions,
  reasons, warnings, and representative examples;
  `data/reports/stage1_v1_1/quarantine_analysis.json` provides the detailed
  quarantine investigation grouped by reason code/category, with parent-event
  and individual-breakdown counts, PumpSwap-specific acceptance/quarantine
  rates, candle missing impact, and candidate-exclusion isolation checks.

## 8. Validated candles

Candles are generated per pool from individually valid swaps of canonical-unique
`accepted_research_trade` rows with `quote_mint == WSOL`, valid swap identity,
chain timestamp inside the interval, positive pool price, and positive trader
notional. Duplicate rows are excluded. Ordering uses the canonical order key
`block -> txIndex -> ixIndex -> innerIndex -> breakdown_index`; archive line and
`localTimestamp` never affect bucket assignment or trade order.

1-minute candle fields include `schema_version=stage1_candles_v1_2`,
`provider=shrine`, `interval=1m`, `interval_seconds=60`,
`bucket_start_epoch`, `bucket_start_utc`, `pool`, `mint`, `quote_mint`,
`status`, `open`, `high`, `low`, `close`, `volume_sol`, `buy_volume_sol`,
`sell_volume_sol`, `trade_count`, and `source_hours`.

Status semantics:

- `valid`: verified covered interval with at least one validated individual
  swap; OHLC and volumes populated; volume/trade count sum individual swaps.
- `no_trade`: verified covered interval with zero validated swaps and no
  quarantined/invalid trade event affecting the minute. OHLC carries the
  previous valid close (or null before any valid close), volumes are `0.0`,
  `trade_count=0`, and EMA state holds (no update and no advance of the
  21-valid-observation warm-up counter).
- `missing`: hour not verified covered, a quarantined/invalid trade event
  affects that `(mint, pool, minute)`, or the pool has
  `unlocalized_quarantine_event` coverage in that archive hour. OHLC, volumes,
  and trade count are `null`; the carry/EMA window is invalidated. Missing is
  never merged with or replaced by `no_trade`, and states are never fabricated.

Phase-level continuity rules:

- Candle generation over a contiguous phase builds the Pool universe from the
  complete phase: valid `migration`/`createPool` records plus observed PumpSwap
  WSOL pools (accepted or quarantined events). Creation boundaries never emit
  candles before creation; a non-minute-aligned creation minute emits only if
  an actual valid swap exists in it.
- A pool observed in the phase is emitted from its first-observed archive hour
  (`source_hour`) through phase end, with complete hourly coverage for each
  existing Pool. Pools first observed later are not backfilled before that
  hour. Carry-forward close/EMA state persists across hour boundaries (no
  per-hour state reset); missing/unlocalized coverage resets carry/EMA state.
- Canonical row identity and accepted breakdown swap identity
  (`signature + ixIndex + innerIndex + breakdown_index`) are deduplicated across
  the entire phase, not only within one hour. Duplicate swap identities across
  hours fail closed and make the affected `(pool, minute)` `missing` in every
  affected occurrence.
- Per-hour output artifacts are a partition of the continuous phase output.
  Phase report `phase_candles_<start>_<end>_<count>h.json` records per-hour
  report identities, aggregate interval status counts/missing reasons,
  phase-candle diagnostics (pool universe, creation/first-observed boundaries,
  unlocalized coverage), and validation that all hour reports/intervals passed.
- `data/candles/stage1_v1_2/` and `data/reports/stage1_v1_2/` are regenerated
  from the unchanged `stage1_v1_1` normalized rows; pre-review
  `stage1_v1_1` candle artifacts/reports remain preserved for comparison.

Derived 5m/15m candles are produced only from validated 1m rows, aligned to UTC
multiples of 300s/900s, and include `derived_from=1m`,
`constituent_minute_count`, `valid_minute_count`, `no_trade_minute_count`, and
`missing_minute_count`. A derived bucket containing any missing minute is
`missing` with all price/volume fields `null`; missing propagates from 1m.
Valid OHLC aggregates valid minute opens/closes/highs/lows; volume and trade
count are sums. A derived all-`no_trade` bucket carries the previous valid close
(or null after a missing bucket) with zero volume and EMA hold.

Candle reports include per-interval summaries, validation results, missing
bucket lists, input normalized file identity, and SHA-256/size of each output.

## 9. Reconciliation reports

For selected verified hours, `reconcile_hour()` loads Shrine normalized rows and
PumpAPI raw rows separately and reports:

- trade parity grouped by exact signature/venue/pool match, PumpAPI non-WSOL
  exclusions, action/notional near-match, mismatch, and explicit exclusions;
- top-level Shrine WSOL notional parity separately from normalized WSOL parity;
- event-level normalized net parity retained for reconciliation while
  individual Shrine swaps remain preserved in normalized rows/candles;
- migration decision parity (matched migrations, gate outcomes, accepted/
  rejected decisions, decision mismatches);
- reserve comparison by snapshot convention, including explained
  post-trade/pre-trade differences and unexplained mismatches;
- signature coverage intersection, PumpAPI-only, and Shrine-only counts.

Reconciliation reports keep five agreement layers explicitly separate in
`reconciliation_layers`: migration decision agreement (matched migrations and
accept/reject decisions), field-level differences (matched rows, action
agreement, normalized vs top-level fields, match-status fallback counts),
numerical discrepancies (notional differences and threshold crossings),
reserve/liquidity discrepancies (snapshot-convention comparisons), and
missing/unavailable source fields (excluded events, missing PumpAPI notionals,
non-WSOL reserve non-comparisons, source-only signatures/migrations). A
migration decision can match while numerical or reserve fields differ; decision
agreement is never presented as field-level parity.

Reconciliation never merges rows and never claims parity outside the sampled
hours. `data/reports/stage1_v1_1/<hour>.reconciliation.json` stores the
per-hour report (unchanged by the candle/coverage revision).

## 10. Coverage, progressive materialization, and determinism

- Saved Shrine coverage evidence in `data/metadata/coverage/` remains source
  availability evidence: index count `2472`; direct-HEAD status 200 `558`
  contiguous reachable hours `2026-12-03_16`–`2026-12-26_21`; `1914` indexed
  hours returned non-200 and are classed missing.
- **Active historical scope is a maximum of 10 consecutive days (240 hours)**,
  materialized progressively in 24-hour increments (24 -> 48 -> 72 -> daily
  -> maximum 240 hours; estimated ~75 GB compressed at ~312 MB/hour). Do not
  download all 556 remaining reachable hours. Previously verified archives are
  reused; expansion stops on validation failure. All hours outside the
  selected/materialized window remain explicit `missing`, never fabricated.
- Progressive phases: Stage 1.1 contract corrections and revised
  phase-continuous candle contract, then 24-hour, 48-hour, and 72-hour
  materialization/integrity/pipeline validation (all passed), then initial
  survival eligibility and exploratory screening (not proof; early
  Train-equivalent window only), then daily validation to 240 hours, then final
  Stage 1 audit.
- **Cumulative research-hour cap and contiguous window:** research phases are
  recorded under `data/metadata/phase_manifests/` and
  `data/metadata/materialization/` (`phase_<start>_<count>h.json`). The cap
  counts unique verified Shrine archive hours across all research phases;
  overlapping or repeated phases never double count. The research dataset must
  be **one continuous historical window of no more than 240 unique UTC hours**:
  exceeding 240 unique hours or introducing a gap (discontiguous window) fails
  before downloading or modifying state. An existing non-contiguous window
  also fails closed. New phases must connect immediately before/after or
  overlap the existing window, and a non-contiguous request is rejected.
  Each research phase manifest records `materialization_validation`
  (`requested_hours`, `existing_research_hours`,
  `overlapping_research_hours`, `new_research_hours`,
  `cumulative_research_hours`, window start/end/span,
  `research_window_contiguous`, `within_hour_limit`,
  `max_initial_hours`, `within_cap`), and the phase materialization record
  records the same under `cumulative_validation`. `within_cap` requires both
  `within_hour_limit` and `research_window_contiguous`. Validation is
  preserved on reruns of an existing phase manifest.
- **Interrupted-phase recovery and manifest-window hardening:** cumulative
  accounting reconstructs hours from **all authoritative phase manifests**,
  including incomplete phases whose final `phase_*.json` materialization
  metadata was never written. Verified archive records are checked against
  their local files (path, size, SHA-256) before counting; failed/partial/
  invalid records are excluded from the count but retained in the accounting
  report. Archive paths must be exactly the logical
  `data/raw/shrine/{hour}.jsonl.zst` path for the record's hour; absolute paths
  and `..` traversal components are rejected while the configured
  `data/raw/shrine` symlink to external HDD storage remains allowed. A phase
  manifest's declared requested window is mandatory:
  `requested_start_hour` and positive integer `requested_hour_count` must be
  present, optional `requested_end_hour` is recomputed and checked, and every
  recorded archive hour must lie inside that window. Every phase manifest must
  declare `schema_version = "stage1_phase_manifest_v1"`; missing/unsupported
  schema versions (including legacy manifests) fail closed and are not counted.
  Materialization metadata must declare
  `schema_version = "stage1_materialization_phase_v1_2"` and its own required
  request window (`start_hour`/`requested_start_hour` and
  `hour_count`/`requested_hour_count`; optional end aliases validated). Metadata
  hours must belong to that request window, match the referenced manifest's
  window, and be backed by verified archive records; `phase_manifest_path` must
  be a traversal-safe root-relative path matching the referenced manifest.
  Corrupt, unreadable, inconsistent, or conflicting manifests/metadata fail
  closed with an explicit validation error. The accounting report distinguishes
  `completed_phases`, `incomplete_phases`, `failed_phases`, and
  `failed_archives`.
- **Diagnostic scopes:** reconciliation/analysis samples outside the approved
  research window are materialized with `scope=diagnostic` into separate
  `data/metadata/diagnostic_manifests/` and
  `data/metadata/diagnostic_materialization/`; they are marked
  `diagnostic_samples_not_counted` and never increase the research hour count.
- The frozen source manifest `data/metadata/manifest.json` remains
  byte-identical; phase manifests are separate files and never copy/mutate the
  frozen manifest.
- **Exploratory screening metric and risk definitions:** `StopDistance` is stop
  distance as a fraction of entry price:
  `(entry_price - initial_stop_price) / entry_price`. Position sizing uses the
  expected executable entry price, current mark-to-market portfolio equity,
  and round-trip costs from actual reserves. The binding drawdown control is
  mark-to-market portfolio equity marked continuously at every 1m close and
  cash-flow event, with the actual equity peak including unrealized gains;
  entries are blocked (latched) when MTM drawdown reaches the approved 10% or
  1 SOL limit. Existing open positions after breach are not force-liquidated;
  they continue to follow shared exits while all subsequent entries are
  blocked. Conservative worst-case open-position exposure and max open
  positions remain additional entry guards. Metrics report realized and
  mark-to-market drawdown separately. Unresolved exits are conservatively
  written off to zero remaining value and included in gross loss and win-rate
  denominator while remaining separately visible. Random Entry uses the same
  shared eligibility universe, matches each strategy/cell accepted trade count
  per seed, samples `StopDistance` from that strategy/cell accepted Train-data
  trade distribution, and records per-seed selected opportunities, valid
  signals, accepted/closed/unresolved/blocked counts; unmatched seeds are
  recorded and never counted as matched.
- **Exploratory evidence provenance:** evidence reports and bundles explicitly
  distinguish `screening_code_commit` (exact clean screening implementation
  commit), `evidence_generation_commit` (clean implementation/repository state
  that produced the experiment results; `d736841` for V3),
  `evidence_bundle_build_base_commit` (`2a38848` clean bundle-assembly base),
  `evidence_bundle_update_commit` (`6560410`, commit that refreshed the V3
  bundle), and `current_repository_head` (`50a28a3`, reviewed repository
  snapshot observed at provenance refresh), in addition to bundle hashes.
  The provenance-metadata correction commit is `9d29076`; original report
  outputs/provenance remain untouched. Historical V2 results are linked to
  their supersession and comparison evidence (`comparison_vs_v2.json`).
- **10-day sample-size feasibility gate:** do not weaken minimum sample
  requirements. At or before 240 hours, check Stage 2 population targets
  (>=300 valid tokens, >=200 with sufficient warm-up) and later unchanged
  Validation/Test minimums (>=200 signals per strategy; >=200 completed Test
  trades and >=30 independent token clusters). If the maximum 10-day dataset
  cannot provide them, classify the result as **insufficient evidence** and
  document the limitation; extending beyond 10 days requires a new approved
  revision.
- Statistical limitation: with 10 days, the final Test spans approximately two
  days; even passing acceptance criteria only supports performance within the
  tested historical population/execution assumptions, not long-term
  profitability across all market regimes. Final reports must document this.
- Repeated processing of identical raw inputs produces identical normalized
  rows, candles, and reports. Reports contain no wall-clock generation
  timestamps; ordered structures and atomic sorted-key JSON are used.
- All artifacts and reports carry source/version identifiers.

## 11. Stage 1 completion checklist

- [x] Finalized normalized event schema and stable field names (`stage1_v1_1`).
- [x] Verified accessible Shrine archive coverage and documented gaps/404 hours.
- [x] Verified same-transaction ordering fields and quarantine policy.
- [x] Confirmed canonical identity fields and corrected duplicate/reorg policy.
- [x] Confirmed individual-breakdown swap preservation, price separation, and
      reserve preservation/no-substitution rules.
- [x] Confirmed reserve snapshot conventions and quantified differences.
- [x] Implemented and tested deterministic canonical-order 1m/5m/15m candles
      with `valid`/`no_trade`/`missing`, carry/EMA, and quarantine->missing
      propagation rules.
- [x] Produced corrected versioned reports for materialized sample hours and
      compared against frozen `stage1_v1`.
- [x] Updated dedicated `tests/data/test_stage1_contract.py` and existing tests.
- [x] Revised phase-continuous candle contract implemented with generalized
      unlocalized quarantine coverage, ghost-pool prevention, cross-hour
      canonical/swap dedup, carry/EMA persistence, phase report, and cumulative
      research-hour cap metadata.
- [x] Progressive 24-hour materialization validation (pre-review Phase 1 PASS
      retained; revised `stage1_v1_2` 24-hour validation recorded in
      `docs/STAGE1_PLAN.md` with Go/No-Go).
- [x] 48-hour data-quality validation (`stage1_v1_2`, 48/48 archives, 48/48
      candle reports, 342/342 revised artifacts verified, 29/29 baseline
      preserved, deterministic repeat matched; evidence
      `evidence/stage1_v1_2_48h/`).
- [x] 72-hour raw materialization (72/240 contiguous verified hours; 3
      completed 24-hour phase manifests; zero incomplete/failed phases or
      archives).
- [x] 72-hour data-quality validation (`stage1_v1_2`, 72/72 archives and candle
      reports, 31,917-pool phase universe, 510/510 revised artifacts verified,
      29/29 baseline preserved, deterministic repeat matched; evidence
      `evidence/stage1_v1_2_72h/`).
- [x] Initial survival eligibility and review-corrected exploratory screening
      on the 72-hour early Train-equivalent window (2,165 tokens, 1,733 valid,
      587 warm-up under valid-only/reset semantics; 227,989 eligible
      pool-minutes; Trend Pullback and Breakout Retest negative net expectancy,
      Volume Momentum only 5 trades/cell positive point estimate far below
      thresholds, none promoted; Random Entry 1,000 seeds/cell with matched-only
      statistics and unmatched seeds recorded; exploratory only, not formal
      Stage 2/3 or final Validation/Test; evidence
      `evidence/exploratory_72h_screening/`).
- [ ] Daily 24-hour expansion to the 240-hour maximum (next robustness gate
      120h requires an explicit decision; no automatic expansion).
- [ ] Final Stage 1 audit and 10-day sample-size feasibility gate.

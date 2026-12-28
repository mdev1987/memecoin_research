# Stage 1 — Data Foundation Plan

Document version: **1.1 (Stage 1.1 contract corrections and 10-day plan)**
Revision date: **2026-12-27**
Status: **Stage 1.1 corrected contract implemented and sample-verified; corrected
reports regenerated under versioned `stage1_v1_1` paths; Phase 1 24-hour formal
validation passed on 24 consecutive hours (`2026-12-05_06`–`2026-12-06_05`);
48-hour then 72-hour validation and daily expansion to the 240-hour maximum
remain next.**

Stage 1 must pass before Stage 2 survival analysis or Stage 3 strategy work
begins. No strategy optimization belongs in this stage. The active project plan
is `docs/PROJECT_PLAN.md` (Revision 2, 2026-12-27); the previous approved plan
is archived unchanged at `docs/archive/PROJECT_PLAN_v1_approved.md`.

The frozen Stage 1 `stage1_v1` baseline (commit `b3d97b9`, 29 artifacts) remains
preserved at `data/baseline/stage1_v1/` and at the original `data/reports/`,
`data/normalized/`, and `data/candles/` paths. Corrected Stage 1.1 outputs are
written to `data/reports/stage1_v1_1/`,
`data/normalized/stage1_v1_1/`, and `data/candles/stage1_v1_1/`.

## 1. Deliverables

| Deliverable | Location | Status |
|---|---|---|
| Reproducible raw archive fetch / preservation flow | `src/memecoin_research/data/fetch.py`, `scripts/materialize_stage1.py` | Implemented; resumable bounded-concurrency materialization with SHA-256 verification and manifest provenance; max 240 consecutive hours per phase |
| Corrected Data Contract | `docs/DATA_CONTRACT.md` | Implemented `stage1_v1_1` contract: reserves, individual swaps, separated prices, canonical ordering, reorg/conflict rules, candle status/EMA semantics, candidate fail-closed rules |
| Normalization pipeline | `src/memecoin_research/data/normalize.py` | Implemented; per-breakdown swaps, actual/virtual reserve records, raw fees/amounts, pool/trader prices, corrected reorg/conflict quarantine |
| Archive validation + manifest | `src/memecoin_research/data/validate.py`, `data/metadata/manifest.json` | Implemented; existing raw archives verify |
| Migration/createPool/BUY analysis | `src/memecoin_research/data/migrations.py` | Implemented; canonical/non-quarantined/valid-identity/reserve candidates; ambiguous joins fail closed; no inferred opening reserves |
| Validated 1m/5m/15m candle generator | `src/memecoin_research/data/candles.py` | Implemented; canonical swap ordering, `valid`/`no_trade`/`missing`, carry/EMA semantics, quarantine->missing propagation to 5m/15m |
| Coverage and missing-data report | `src/memecoin_research/data/coverage.py`, `data/reports/stage1_v1_1/coverage.json` | Implemented; saved availability evidence + progressive materialization gaps |
| Duplicate/reorg report | `scripts/run_stage1.py`, `data/reports/stage1_v1_1/duplicates_reorg.json` | Generated for corrected sample hours |
| Quarantine report | `scripts/run_stage1.py`, `data/reports/stage1_v1_1/quarantine.json` | Generated for corrected sample hours |
| Source reconciliation report | `src/memecoin_research/data/reconcile.py`, `data/reports/stage1_v1_1/<hour>.reconciliation.json` | Generated for corrected sample hours without merging providers |
| Baseline comparison evidence | `scripts/compare_stage1_baseline.py`, `data/reports/stage1_v1_1/comparison_vs_stage1_v1.json` | Generated; verifies all 29 frozen baseline hashes and explains normalized/candle/migration differences |
| Reproducible Stage 1 CLI | `scripts/run_stage1.py` | Implemented: verify/normalize/migrations/reconcile/candles/audit/coverage/summary/all with versioned outputs |
| Progressive materialization | `scripts/materialize_stage1.py`, `data/metadata/materialization/` | Implemented for 24/48/72-hour and daily 24-hour phases up to the 240-hour cap |
| Automated tests | `tests/`, `tests/data/test_stage1_contract.py` | Corrected contract regression suite plus updated existing tests |

## 2. Commands

```bash
# from /home/mdev/Programming/memecoin_research
uv sync
uv run pytest
uv run ruff check .

# verify raw manifest + baseline and corrected summary artifact hashes
uv run python scripts/run_stage1.py verify

# corrected pipeline for materialized sample hours
uv run python scripts/run_stage1.py all --hours 2026-12-05_12 2026-12-20_12

# materialize a progressive phase (example: first 24 consecutive hours)
uv run python scripts/materialize_stage1.py --start-hour 2026-12-05_00 --hours 24

# compare corrected reports with frozen stage1_v1 baseline
uv run python scripts/compare_stage1_baseline.py --hours 2026-12-05_12 2026-12-20_12
```

## 3. Sample verification evidence

Frozen Stage 1 `stage1_v1` baseline:

- Commit `b3d97b9c0679a25f986107cf17206e6d42115cfe` (`Complete Stage 1 data
  foundation`), branch `main`; 29 preserved artifacts with recorded SHA-256 and
  size in `data/baseline/stage1_v1/baseline.json`; baseline reports copy in
  `data/baseline/stage1_v1/reports/`; baseline test evidence `36 passed`.
- Original raw archives (preserved under `data/raw/` and in manifest):

| Provider | Hour | Bytes | SHA-256 |
|---|---|---:|---|
| Shrine | `2026-12-05_12` | 230,342,254 | `22cf3d36be13141134d7fd7f622fe5fd2f204a647ef0598a46e16dea388f7f09` |
| Shrine | `2026-12-20_12` | 267,336,592 | `a7cc0ad632f65a08fb678ccbdf4c077aab6add77397525644b5a07a926ea1fc4` |
| PumpAPI | `2026-12-05_12` | 545,187,738 | `3f021d067e50fc143dba6d0d5edb280e8322fe5564d33c99242e6a60030626da` |
| PumpAPI | `2026-12-20_12` | 450,750,761 | `7c4dd335406c4a37ffda2d9939be76ce72f628c1b8288a1ba6c3be3d219dbc4c` |

Corrected Stage 1.1 normalized artifacts (`stage1_v1_1`):

| Hour | Bytes | SHA-256 | Accepted | Quarantined | Duplicate rows | Reorg related/retained/quarantined | Valid breakdown swaps | `same_identity_different_payload` |
|---|---:|---|---:|---:|---:|---|---:|---|
| `2026-12-05_12` | 454,519,954 | `c025142fd143efd5ad365c97a021d0f93fc2550b479bf666b831db0a12f771ea` | 420,052 | 273,064 | 1,512 | 4/2/2 | 471,742 (50,087 multi-swap rows) | 12,450 rows/5,416 groups |
| `2026-12-20_12` | 526,632,353 | `855aac5bf2aaab95c1e3af1414a940dd1b4df3397cfc53e5129fd55073902c13` | 498,485 | 207,103 | 196 | 0/0/0 | 557,392 (58,398 multi-swap rows) | 16,221 rows/6,493 groups |

Corrected migration/createPool/BUY reports (`stage1_migrations_v1_1`):

- `2026-12-05_12`: 17 migrations, 93 valid createPools (4 invalid reserve excluded; 1 canonical duplicate excluded), 282,795 BUY candidates (640 canonical duplicate and 10,231 quarantined/invalid excluded); createPool missing/ambiguous enrichment 3; complete gate accepted 1; reconciliation decision mismatches 0.
- `2026-12-20_12`: 40 migrations, 143 valid createPools (5 invalid reserve excluded; 0 canonical duplicate excluded), 329,391 BUY candidates (0 canonical duplicate and 14,744 quarantined/invalid excluded); createPool missing/ambiguous enrichment 4; complete gate accepted 1; reconciliation decision mismatches 0.

Corrected candle artifacts (`stage1_candles_v1_1`, all intervals validated;
quarantined/invalid trade events make affected minutes `missing`; `no_trade`
carries previous valid close with zero volume and EMA hold; missing propagates
to 5m/15m):

| Hour | Interval | Rows | Valid | No-trade | Missing | Bytes | SHA-256 |
|---|---|---:|---:|---:|---:|---:|---|
| `2026-12-05_12` | 1m | 135,060 | 16,300 | 118,756 | 4 | 1,838,098 | `863c9c97cc26aead49ba2e9a6a0202421d229fb43d4263d9b5a04ba6b543c1cc` |
| `2026-12-05_12` | 5m | 27,012 | 7,268 | 19,740 | 4 | 779,515 | `b984b64cbf25af9dfadd10e2dd60cdc6809eb5a0423d48e618cf5dd9a8f7cd1e` |
| `2026-12-05_12` | 15m | 9,004 | 4,361 | 4,639 | 4 | 481,574 | `cf2796e61dd80fada64e87a0167a23e9640661a2d1d143e24906dac8d88b6acb` |
| `2026-12-20_12` | 1m | 135,660 | 16,867 | 118,792 | 1 | 1,892,570 | `243ccbcb5a59c35b51ae79164396886bea89be145a62898c2ad0c936e0ac4562` |
| `2026-12-20_12` | 5m | 27,132 | 7,088 | 20,043 | 1 | 787,210 | `c7e96b0ea6f91d75df292ca784c1ea200ed3214cd508cfb019a8db8c60ed793a` |
| `2026-12-20_12` | 15m | 9,044 | 4,213 | 4,830 | 1 | 483,985 | `b3d1fec365eeb768c5e2018d8a31a3b2d34f40ad5aef764d3241a948962d6bcc` |

Reconciliation highlights (Shrine vs PumpAPI, never merged):

- `2026-12-05_12`: 420,065 normalized WSOL events compared (420,064 near, 1 mismatch, 1 excluded: 1 invalid breakdown); top-level WSOL notional mismatches 121,743/420,064; migration decision mismatches 0.
- `2026-12-20_12`: 498,363 normalized WSOL events compared (498,363 near, 0 mismatch, 126 excluded: 1 invalid breakdown, 125 zero-net trader quote); top-level WSOL notional mismatches 146,733/498,361; migration decision mismatches 0.

Baseline comparison and explanations (`comparison_vs_stage1_v1.json`):

- Frozen baseline integrity: 29 artifacts verified = `True` (commit `b3d97b9`).
- `2026-12-05_12` normalized disposition transitions: `accepted_research_trade->quarantined`: 2, `quarantined->accepted_research_trade`: 2, `reference_action->quarantined`: 3926, `scope_excluded->quarantined`: 4938; 1m candle status transitions: `no_trade->no_trade`: 118756, `no_trade->valid`: 7, `valid->missing`: 4, `valid->valid`: 16293; changed 1m rows 83,642/135,060; migration candidate counts baseline->corrected createPools 97->93, BUY candidates 293,020->282,795; decision changes {'createPool_match_status_changed': 3, 'rejection_reasons_changed': 3}; complete-gate accepts 1->1.
- `2026-12-20_12` normalized disposition transitions: `quarantined->accepted_research_trade`: 125, `reference_action->quarantined`: 2932, `scope_excluded->quarantined`: 6444; 1m candle status transitions: `no_trade->no_trade`: 118792, `no_trade->valid`: 2, `valid->missing`: 1, `valid->valid`: 16865; changed 1m rows 88,108/135,660; migration candidate counts baseline->corrected createPools 148->143, BUY candidates 344,132->329,391; decision changes {'createPool_match_status_changed': 4, 'rejection_reasons_changed': 4}; complete-gate accepts 1->1.
- Explanations: normalized changes are the corrected reorg/conflict quarantine, non-WSOL scope preservation, per-breakdown swaps/raw fields/reserve/price records, and accepted zero-net events with individually valid swaps. Candle changes are canonical per-swap ordering and prices, `no_trade` previous-close OHLC carry (replacing null OHLC), quarantined/invalid-event -> `missing` minutes (4 on Dec 5, 1 on Dec 20) with 5m/15m propagation, and per-swap volume/trade counts. Migration changes are invalid-reserve/conflicting `createPool` exclusions (3 on Dec 5, 4 on Dec 20 migrations become `createPool_missing`); complete-gate acceptances are unchanged (1 each).

### Quarantine rate investigation (`quarantine_analysis.json`)

Detailed reason-code analysis is generated by
`uv run python scripts/analyze_quarantine.py --hours 2026-12-05_12 2026-12-20_12`
and stored at `data/reports/stage1_v1_1/quarantine_analysis.json`. Key findings:

- High aggregate quarantine is dominated by the approved PumpSwap-only lane:
  `protocol_quarantined_from_pumpswap_lane` (ORCA/METEORA/METEORA_DBC) accounts
  for 98.56% of quarantined rows on Dec 5 (269,119/273,064) and 98.58% on
  Dec 20 (204,161/207,103). These are not invalid PumpSwap trades.
- Canonical PumpSwap trade rows: 438,068 (Dec 5) and 523,286 (Dec 20). Non-WSOL
  quotes are `scope_excluded` (17,997 / 24,792), not quarantined. Among canonical
  PumpSwap WSOL trades (420,071 / 498,494), accepted is 99.997% overall and
  quarantined is 0.003% (28 rows total across both hours: chain timestamp
  outside archive hour 23 rows, reorg/conflict/invalid breakdown/ambiguous price
  few rows with some overlap).
- `same_identity_different_payload` affects 12,450 rows (Dec 5) and 16,221
  rows (Dec 20) across protocol actions; the vast majority are non-PumpSwap or
  reference/sweep rows. Only 2 PumpSwap `buy` trade rows are affected (Dec 5);
  conflicts are quarantined consistently and excluded from candidates/candles.
- Breakdown-level analysis distinguishes parent events from swaps: in accepted
  parents, invalid breakdown entries = 0; quarantine-affecting invalid entries
  are rare (1 Dec 5, 2 Dec 20); invalid entries in scope-excluded non-WSOL
  parents are retained as diagnostics. Valid breakdown swaps in quarantined
  parents remain preserved in normalized rows (20 Dec 5, 10 Dec 20) but never
  enter candles because the affected minute becomes `missing`.
- Quarantined/invalid events propagate to `missing` minutes: Dec 5 has 4
  missing 1m minutes (2 `same_signature_multiple_blocks`, 1
  `same_identity_different_payload`, 1 invalid breakdown/ambiguous price), with
  4 missing rows at each of 5m/15m; Dec 20 has 1 missing 1m minute (invalid
  breakdown/ambiguous price), propagated to 1 missing 5m and 1 missing 15m.
- Candidate isolation counters confirm quarantined/conflicting/invalid rows are
  excluded from migration/createPool/BUY reconstruction; no accepted row carries
  a quarantine reason. Validation rules were not weakened.

Reconciliation layers are kept separate in each
`<hour>.reconciliation.json` report (`reconciliation_layers`): migration
decision agreement, field-level differences, numerical discrepancies,
reserve/liquidity discrepancies, and missing/unavailable source fields.

## 4. Revised historical data scope — maximum 10 consecutive days

Active scope is a **maximum of 10 consecutive days (240 hours)** from
`docs/PROJECT_PLAN.md` Revision 2 (2026-12-27). The previous long-horizon
requirement and the plan to materialize all 556 remaining reachable Shrine
hours (~173.6 GB) are removed from active implementation. The saved coverage
snapshot remains source availability evidence: 2,472 indexed hours, 558
directly reachable contiguous hours `2026-12-03_16`–`2026-12-26_21`, and 1,914
non-200 indexed hours. Hours outside the selected materialized window remain
explicit `missing`, never fabricated.

Progressive materialization phases (cumulative):

| Phase | Cumulative duration | Estimated compressed size |
| --- | --- | --- |
| Phase 1 | 24 hours | 7.5 GB |
| Phase 2 | 48 hours | 15 GB |
| Phase 3 | 72 hours | 22.5 GB |
| Phase 4 | 96 hours | 30 GB |
| Phase 5 | 120 hours | 37.5 GB |
| Phase 6 | 144 hours | 45 GB |
| Phase 7 | 168 hours | 52.5 GB |
| Phase 8 | 192 hours | 60 GB |
| Phase 9 | 216 hours | 67.5 GB |
| Phase 10 | 240 hours | 75 GB |

Execution sequence:

1. Complete Stage 1.1 Data Contract corrections (this version).
2. Materialize and validate the first 24 consecutive UTC hours; download,
   verify hashes, normalize, reconcile selected PumpAPI records, build candles,
   audit quarantine/reorg, and verify determinism.
3. If validation passes, extend to 48 hours, validate, then 72 hours, validate.
4. Continue adding 24 hours per day after each passing validation, reusing
   previously verified archives, until the 240-hour maximum.
5. Stop expansion immediately on any validation failure; fix before extending.
6. At the 240-hour maximum run the final Stage 1 audit and the 10-day
   sample-size feasibility gate. Do not download all 556 remaining reachable
   hours.

Phase 1 (24-hour real-data materialization and formal validation) completed on
the smallest reachable contiguous 24-hour window selected from saved coverage
evidence: `2026-12-05_06`–`2026-12-06_05` (24 Shrine archives, 6,322,221,323
bytes). Raw archives are preserved under `/mnt/HDD/Shrine_Replay_ZST/` with
worktree symlinks (`data/raw/shrine` and `Shrine_Replay_ZST`); PumpAPI archives
are under `/mnt/HDD/PumpAPI_Replay_Zst/` with matching worktree symlinks. The
phase manifest is `data/metadata/phase_manifests/manifest_2026-12-05_06_24h.json`
and materialization metadata is
`data/metadata/materialization/phase_2026-12-05_06_24h.json`; the frozen source
manifest and all 29 baseline artifacts remain unchanged.

Phase 1 validation evidence (`experiments/stage1_phase_24h/`, key reports copied
to `data/reports/stage1_v1_1/phase_24h/`):

- **Archive integrity (A):** 24/24 raw archives downloaded and verified against
  phase manifest SHA-256/sizes; incomplete partial archive was discarded and
  re-fetched; `verify --root experiments/stage1_phase_24h` verified 24 archives
  and all 173 phase summary artifacts with 0 failures. Frozen baseline manifest
  remains byte-identical and baseline 29/29 hashes verify.
- **Normalization and determinism (B):** 24/24 hours normalized; totals:
  12,023,481 accepted research trades, 5,097,358 quarantined,
  4,754,039 scope-excluded, 69,532 reference actions, 25,930 canonical
  duplicates. Preserved 13,389,100 valid breakdown swaps across 1,350,310
  multi-swap parent rows; 339,070 `same_identity_different_payload` conflict rows;
  2,012 reorg-related rows (1,006 retained, 1,006 superseded/quarantined).
  Independent repeat processing of `2026-12-05_12` in the phase root reproduced
  the exact sample normalized SHA-256
  `c025142fd143efd5ad365c97a021d0f93fc2550b479bf666b831db0a12f771ea` and identical
  1m/5m/15m candle hashes; canonical ordering and raw field preservation are
  covered by contract tests.
- **Candle integrity (C):** 24/24 hours produced 1m/5m/15m artifacts; all
  contract validation flags passed on every artifact. 1m totals:
  433,830 valid, 2,987,386 no_trade, 404 missing; derived 5m: 196,389 valid,
  487,552 no_trade, 383 missing; 15m: 114,411 valid, 113,333 no_trade, 364
  missing. Quarantined/invalid trade events invalidate affected minutes;
  `no_trade` carries previous valid close with zero volume/EMA hold; `missing`
  resets carry/EMA window and propagates to derived intervals.
- **Quarantine analysis (D):** detailed parent-event/breakdown-level 24-hour
  analysis at
  `experiments/stage1_phase_24h/data/reports/stage1_v1_1/quarantine_analysis.json`
  (copied to `data/reports/stage1_v1_1/phase_24h/quarantine_analysis.json`).
  Across 21,944,410 canonical-unique rows, 5,097,358 rows (23.2285%) were
  quarantined. 98.0082% of quarantined rows are protocol-lane exclusions
  (4,995,831: ORCA/METEORA/METEORA_DBC and outside-lane rows).
  `same_identity_different_payload` affects 339,070 rows (6.6519% of quarantined);
  `canonical_duplicate` retains 25,930 rows; `same_signature_multiple_blocks`
  affects 1,006 rows; `chain_timestamp_outside_archive_hour` 521;
  `raydium_auxiliary_action` 355; `ambiguous_price_reconstruction` 52;
  `invalid_breakdown_user_quote_amount` 52; `invalid_breakdown_amount` 25.
  Canonical PumpSwap WSOL trades total 12,026,624: accepted 12,023,481
  (99.9739%), quarantined 3,143 (0.0261%) — primarily identity conflicts
  (2,066), reorg superseded rows (566), out-of-hour timestamps (521), and rare
  invalid/ambiguous breakdowns; 512,338 non-WSOL rows are scope-excluded rather
  than quarantined. Breakdown-level totals: 13,389,100 valid entries; 0 invalid
  entries in accepted parents; 114 invalid entries in quarantined parents;
  3,196 valid breakdown entries in quarantined parents remain preserved for
  audit but are excluded from candles; the remaining invalid entries belong to
  scope-excluded non-WSOL parents. Validation rules were not weakened.
- **Migration reconstruction and reconciliation (E):** 750 migrations, 2,772
  valid `createPool` candidates (148 invalid-reserve and 4 canonical-duplicate
  createPools excluded), 7,930,779 BUY candidates (9,733 canonical duplicates
  and 299,875 quarantined/invalid rows excluded); 126 migrations have no reliable
  `createPool` enrichment; 34 migrations have same-transaction ambiguous BUY
  ordering; 63 complete-gate acceptances; opening reserves never inferred from
  later transactions. Reconciliation on `2026-12-05_12` (the PumpAPI hour
  available inside the window) reports 420,065 normalized WSOL events compared,
  420,064 near / 1 mismatch / 1 excluded invalid breakdown, 0 migration decision
  mismatches; the separate sample hours also remain 0 decision mismatches. The
  five reconciliation layers (decision agreement, field-level, numerical,
  reserve/liquidity, missing/unavailable fields) remain separate. Only one
  PumpAPI archive lies inside this 24-hour window; broader PumpAPI field
  reconciliation remains limited to materialized comparison hours.
- **Reproducibility and baseline protection (F):** phase summary/artifact
  verification passed 173/173; determinism repeat matched exact hashes; 47
  automated tests and lint pass; original `stage1_v1` outputs and all 29 frozen
  baseline artifacts remain untouched; corrected outputs remain versioned under
  `stage1_v1_1` (phase artifacts) and sample corrected reports remain verified.

**Phase 1 Go/No-Go decision:** PASS for all Stage 1.1 24-hour acceptance checks
(A–F). Proceed next to the 48-hour phase, then 72 hours, only after reviewing
this evidence; do not weaken criteria or download the entire archive.

### 10-day sample-size feasibility gate

Minimum sample requirements are preserved; reducing history never weakens them.
At each progressive phase and at the 240-hour cap, evaluate:

- Stage 1 structural gate: migrated-token population, valid-token count,
  indicator warm-up capacity, observation horizons, and right-censoring. If the
  maximum 240-hour dataset cannot support Stage 2's target of at least 300
  valid tokens and at least 200 tokens with sufficient warm-up data, classify
  the dataset as **insufficient evidence**.
- Validation/Test readiness gate: unchanged minimums of at least 200 signals
  per strategy in Validation, at least 200 completed trades and at least 30
  independent token clusters in the single untouched final Test; if the 10-day
  dataset cannot provide these, report insufficient evidence rather than
  weakening thresholds or running an underpowered Test.
- A feasibility failure is an evidence limitation, not a pass/fail strategy
  result. Extending beyond 240 hours requires a new approved, dated revision;
  it is not done ad hoc.

### Statistical limitation of a 10-day dataset

With 10 days, the chronological allocation is 6 days Train (60%), 2 days
Validation (20%), and 2 days Test (20%), partitioned by migration timestamp
with each mint in exactly one partition. The final Test covers only about two
days. Even if all acceptance criteria pass, evidence is limited across market
regimes and supports only performance within the tested historical population
and execution assumptions, not long-term profitability. Final reports must
document this limitation explicitly.

## 5. Data-quality invariants requiring tests

All covered by the updated test suite (including
`tests/data/test_stage1_contract.py`):

- [x] Canonical deduplication occurs before migration, `createPool`, BUY, and
      candle inputs; signature alone is never identity.
- [x] Same signature at different blocks retains the later block and marks
      reorg-related rows; superseded earlier-block rows are quarantined.
- [x] Same signature/same pool/same block conflicting instruction identity and
      `same_identity_different_payload` quarantine all affected rows; distinct
      valid instruction identities remain independent swaps.
- [x] Canonical duplicate/re-emission rows never re-enter candidates/candles.
- [x] Actual and virtual reserves are preserved independently with raw/UI,
      nullable support, statuses, and retained suspicious/negative values;
      virtual reserves are never substituted for actual reserves.
- [x] Every valid PumpSwap breakdown is an independently identified swap
      (`signature + ixIndex + innerIndex + breakdown_index`) with raw pool/trader
      amounts, fees, reserves, pool price, and trader execution price; event net
      is diagnostics/reconciliation only.
- [x] Pool fee-free price is separated from trader execution price; ambiguous
      price reconstruction quarantines the row.
- [x] Candle ordering is canonical `block -> txIndex -> ixIndex -> innerIndex ->
      breakdown_index`; chain timestamps are second resolution; archive line
      and `localTimestamp` are provenance/observation only.
- [x] Quarantined/invalid trade events affecting `(mint, pool, minute)` make
      that minute `missing`; missing propagates to derived 5m/15m.
- [x] `no_trade` carries previous valid close for OHLC, zero volume, EMA hold;
      `missing` has null OHLC/volume and resets carry/EMA window; states never
      merge.
- [x] Migration/createPool/BUY candidates accept only canonical,
      non-quarantined, valid-identity/mint/pool/reserve events; ambiguous joins
      fail closed; opening reserves are never inferred from later transactions.
- [x] First eligible post-migration BUY uses archive line order; latency
      timestamps remain independent diagnostics; same-transaction ordering
      validates instruction identities.
- [x] Non-WSOL, zero-net, malformed, and protocol-lane classifications are
      explicit; top-level Shrine quote is not silently used as PumpAPI notional.
- [x] Shrine vs PumpAPI reconciliation reports snapshot conventions and
      unexplained mismatches without merging sources.
- [x] Repeated processing produces identical normalized rows, candles, and
      reports; raw archives are immutable/hash-verified.
- [x] EMA 50 is marked provisional/unused in `config/strategies.yaml` and is
      not implied to be part of the baseline (baseline uses EMA 9/21 on 5m).
- [x] Corrected outputs use versioned paths while the 29 frozen baseline
      artifacts remain intact with verified hashes.

## 6. Acceptance criteria

Stage 1 acceptance evidence:

- [x] Raw data reproducible and traced to source (manifest + preserved raw
      archives with hashes).
- [x] Archive integrity verified (`verify` passes for raw archives + baseline
      and corrected summary artifacts).
- [x] Stage 1.1 contract corrections implemented, tested, and regenerated on
      both materialized sample hours into versioned paths; baseline preserved
      and differences explained.
- [x] Missing intervals identified (archived 404 ranges, reachable
      unmaterialized hours, candle report validation fields).
- [x] Duplicate/reorg/conflict handling deterministic (`duplicates_reorg.json`,
      tests).
- [x] Suspicious records quarantined; affected candle minutes are explicit
      `missing`, never `no_trade` or fabricated.
- [x] Candle generation reproducible/no-look-ahead with canonical ordering and
      carry/EMA semantics.
- [x] Reconciliation covers selected sample hours and separates snapshot
      conventions from unexplained mismatches.
- [x] Full test suite (`uv run pytest`) and lint (`uv run ruff check .`) pass.
- [x] Progressive 24-hour materialization validation (Phase 1 PASS; 24/24 archives verified, 173/173 artifacts verified, determinism matched).
- [ ] Progressive 48-hour and 72-hour validation.
- [ ] Daily 24-hour expansion through the 240-hour maximum.
- [ ] Final Stage 1 audit and 10-day sample-size feasibility gate.

## 7. Explicit stop condition

Do not proceed to Stage 2 until Stage 1.1 corrections, the compiled progressive
24-hour validation (Phase 1 PASS), subsequent 48/72-hour and daily validations
through the 240-hour maximum (or the recorded feasibility gate outcome), and the
final Stage 1 audit are complete and approved. Stage 2/3 strategy code remains unimplemented
and all strategy configs remain disabled/draft. No strategy implementation,
optimization, paper deployment, VPS changes, or live-trading modifications are
authorized during the data-foundation phase.

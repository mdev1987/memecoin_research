# Stage 1 — Data Foundation Plan

Document version: **1.8 (Stage 1.1 72-hour validation, recovered 48-hour
extension technical validation, mark-to-market drawdown correction, V3
exploratory screening, and revised progressive plan)**
Revision date: **2027-01-01**
Status: **Stage 1.1 corrected contract and revised phase-continuous
`stage1_v1_2` candles validated on 24, 48, and 72 consecutive hours; the
72-hour data-quality gate passed with an evidence bundle at
`evidence/stage1_v1_2_72h/` (72/240 contiguous hours). The recovered 48-hour
extension (`2026-12-08_06`–`2026-12-10_05`) subsequently passed technical
validation (48/48 archives/candles, 341/341 artifacts, deterministic repeat)
with a separate evidence bundle at `evidence/stage1_v1_2_extension/`; it
remains **NOT VALIDATED as approved coverage** pending provider clarification,
cumulative 120-hour technical materialization is not approved, and the
168-hour phase is raw-materialization only. Independent review
corrections to the exploratory harness were implemented with regression tests,
then the binding drawdown control was corrected to mark-to-market portfolio
equity with the actual MTM equity peak and entry blocking, and the 72-hour
exploratory screening was rerun on the existing validated cache under
`exploratory_72h_screening_v3` (status-aware EMA, valid-only warm-up with reset
semantics, one shared eligibility evaluator for all strategies and Random
Entry, independent 3x3 entry/exit delay matrix, non-retroactive 5m trailing-stop
chronology, executable-entry-price/cost sizing, MTM drawdown/max-position
checks, conservative unresolved write-offs, per-seed matched Random Entry with
strategy StopDistance sampling, and explicit evidence provenance). V2 results
are superseded for risk-control purposes. No strategy is promoted;
classification remains **insufficient evidence for formal acceptance**. These
results are exploratory only and are not formal Stage 2/3 or Validation/Test
evidence. Formal Stage 2/3 implementation, optimization, paper/live deployment,
final Validation/Test use, and daily expansion beyond validated phases remain
gated by the full Stage 1 dataset and 10-day feasibility gate, and minimum
sample thresholds are never weakened.**

Formal Stage 2 survival analysis and formal Stage 3 strategy work must remain
gated by full Stage 1 acceptance, including the final Stage 1 audit and the
10-day sample-size feasibility gate. Limited exploratory analysis may proceed
only within explicitly authorized and validated early-window phases; it does
not mean Stage 1 has passed its final acceptance gate and is not formal Stage
2/3 evidence. No strategy optimization belongs in this stage. The active
project plan is `docs/PROJECT_PLAN.md` (Revision 2, 2026-12-27); the previous
approved plan is archived unchanged at
`docs/archive/PROJECT_PLAN_v1_approved.md`.

### Formal Stage 2/3 gate versus authorized exploratory analysis

- **Exploratory analysis** is permitted only within explicitly authorized and
  validated data windows. It may include initial survival eligibility
  analysis, exploratory strategy screening, preliminary comparison against
  Random Entry, and diagnostic analysis of data availability and sample
  adequacy.
- **Exploratory results** are not formal Stage 2 acceptance evidence, are not
  formal Stage 3 strategy acceptance evidence, do not freeze final strategy
  parameters, do not consume the final Validation/Test partitions, do not
  authorize strategy promotion, and do not authorize paper or live deployment.
- **Formal Stage 2** remains gated by the full Stage 1 acceptance requirements
  and the formal sample-size feasibility gate.
- **Formal Stage 3** formal strategy implementation, optimization, acceptance,
  and final evaluation remain gated by the approved data foundation and
  project plan. This plan does not redefine the strategy or risk methodology.
- The existing 72-hour screening is classified as **`EXPLORATORY — NOT FORMAL
  STAGE 2/3 EVIDENCE`**. Its original experiment configuration, evidence,
  historical results, Random Entry comparison, no-promotion decision, and the
  unchanged 60/20/20 final chronological split are preserved; it is not
  retrospectively reclassified as formal Train/Validation/Test evidence.
- Minimum thresholds remain unchanged: `>=300` valid tokens, `>=200` tokens
  with sufficient warm-up, `>=200` Validation signals per strategy, `>=200`
  completed final Test trades, and `>=30` independent final Test token
  clusters; insufficient samples continue to produce an insufficient-evidence
  decision.

The frozen Stage 1 `stage1_v1` baseline (commit `b3d97b9`, 29 artifacts) remains
preserved at `data/baseline/stage1_v1/` and at the original `data/reports/`,
`data/normalized/`, and `data/candles/` paths. Corrected Stage 1.1
normalization/migration/reconciliation/quarantine outputs are written to
`data/reports/stage1_v1_1/` and `data/normalized/stage1_v1_1/`; pre-review
candles remain preserved at `data/candles/stage1_v1_1/`. Revised
phase-continuous candles, coverage, and summary outputs are versioned
separately at `data/candles/stage1_v1_2/` and `data/reports/stage1_v1_2/`.

## 1. Deliverables

| Deliverable | Location | Status |
|---|---|---|
| Reproducible raw archive fetch / preservation flow | `src/memecoin_research/data/fetch.py`, `scripts/materialize_stage1.py` | Implemented; resumable bounded-concurrency materialization with SHA-256 verification and manifest provenance; max 240 consecutive hours per phase |
| Corrected Data Contract | `docs/DATA_CONTRACT.md` | Implemented `stage1_v1_1` contract: reserves, individual swaps, separated prices, canonical ordering, reorg/conflict rules, candle status/EMA semantics, candidate fail-closed rules |
| Normalization pipeline | `src/memecoin_research/data/normalize.py` | Implemented; per-breakdown swaps, actual/virtual reserve records, raw fees/amounts, pool/trader prices, corrected reorg/conflict quarantine |
| Archive validation + manifest | `src/memecoin_research/data/validate.py`, `data/metadata/manifest.json` | Implemented; existing raw archives verify |
| Migration/createPool/BUY analysis | `src/memecoin_research/data/migrations.py` | Implemented; canonical/non-quarantined/valid-identity/reserve candidates; ambiguous joins fail closed; no inferred opening reserves |
| Validated 1m/5m/15m candle generator | `src/memecoin_research/data/candles.py` | Implemented; phase-level continuous pool universe, creation/first-observed boundaries, cross-hour canonical/swap dedup, carry/EMA across hours, generalized unlocalized quarantine coverage, quarantine->missing propagation to 5m/15m |
| Coverage and missing-data report | `src/memecoin_research/data/coverage.py`, `data/reports/stage1_v1_2/coverage.json` | Implemented; saved availability evidence + progressive materialization gaps; pre-review copy remains at `stage1_v1_1` |
| Duplicate/reorg report | `scripts/run_stage1.py`, `data/reports/stage1_v1_1/duplicates_reorg.json` | Generated for corrected sample hours (normalization inputs unchanged) |
| Quarantine report | `scripts/run_stage1.py`, `data/reports/stage1_v1_1/quarantine.json` | Generated for corrected sample hours (normalization inputs unchanged) |
| Source reconciliation report | `src/memecoin_research/data/reconcile.py`, `data/reports/stage1_v1_1/<hour>.reconciliation.json` | Generated for corrected sample hours without merging providers |
| Baseline comparison evidence | `scripts/compare_stage1_baseline.py`, `data/reports/stage1_v1_1/comparison_vs_stage1_v1.json` | Generated; verifies all 29 frozen baseline hashes and explains normalized/candle/migration differences |
| Reproducible Stage 1 CLI | `scripts/run_stage1.py` | Implemented: verify/normalize/migrations/reconcile/candles/audit/coverage/summary/all with versioned outputs |
| Progressive materialization | `scripts/materialize_stage1.py`, `data/metadata/phase_manifests/`, `data/metadata/materialization/` | Implemented for 24/48/72-hour and daily 24-hour phases; enforces one contiguous historical research window and cumulative 240 unique-hour cap; reconstructs verified hours from completed and incomplete phase manifests; requires explicit manifest/metadata schema versions and mandatory requested-window fields; validates request-window membership, logical archive paths (traversal-safe, HDD symlink supported), metadata end-hour/window consistency, and archive integrity; fail-closed corrupt/conflicting/legacy evidence; diagnostic scopes tracked separately |
| Phase candle comparison | `scripts/compare_phase_candle_versions.py` | Compares pre-review `stage1_v1_1` and revised `stage1_v1_2` phase candle reports deterministically |
| Automated tests | `tests/`, `tests/data/test_stage1_contract.py`, `tests/data/test_phase_candles_and_materialization.py` | Corrected contract, phase continuity, unlocalized quarantine, ghost-pool prevention, cumulative cap, and version comparison regression suite |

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

# reprocess an existing materialized phase into revised stage1_v1_2 candles/reports
uv run python scripts/run_stage1.py candles --root experiments/stage1_phase_24h --candle-jobs 6
uv run python scripts/run_stage1.py coverage --root experiments/stage1_phase_24h
uv run python scripts/run_stage1.py summary --root experiments/stage1_phase_24h
uv run python scripts/run_stage1.py verify --root experiments/stage1_phase_24h

# compare preserved stage1_v1_1 and revised stage1_v1_2 phase candle reports
uv run python scripts/compare_phase_candle_versions.py \
  --root experiments/stage1_phase_24h \
  --old-version stage1_v1_1 --new-version stage1_v1_2 \
  --output experiments/stage1_phase_24h/data/reports/stage1_v1_2/comparison_vs_stage1_v1_1.json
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

### Pre-review Phase 1 validation (`stage1_v1_1`; preserved)

Pre-review validation evidence (`experiments/stage1_phase_24h/`, key reports
copied to `data/reports/stage1_v1_1/phase_24h/`):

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

**Pre-review Phase 1 Go/No-Go decision:** PASS for all Stage 1.1 24-hour
acceptance checks (A–F). This pre-review PASS applies only to the pre-review
artifacts; final Stage 1 acceptance and 48-hour expansion remain withheld until
the review corrections and revised `stage1_v1_2` 24-hour revalidation below are
reviewed. Do not weaken criteria or download the entire archive.

### Stage 1.1 review corrections and revised 24-hour revalidation (`stage1_v1_2`)

Review corrections implemented after pre-review Phase 1:

- **Generalized unlocalized quarantine coverage:** quarantined PumpSwap-lane
  events (trades, `createPool`/`migrate`, and other PumpSwap actions) with a
  valid Pool/Mint but missing/invalid chain timestamp are recorded as explicit
  `unlocalized_quarantine_event` coverage for that pool's provenance hour
  (`source_hour`) through the phase, never using `localTimestamp`. Unknown or
  invalid quote-mint events are deferred and resolved only after complete
  phase metadata establishes whether the pool is a WSOL pool; valid non-WSOL
  and unknown-quote events never create ghost WSOL pools. Resolution also
  records the event's observed hour so unlocalized/invalid coverage is not
  silently dropped by first-observed-hour filtering.
- **Phase-continuous candles:** `generate_phase_candles` builds the Pool
  universe from the complete phase (valid migration/createPool records plus
  observed PumpSwap WSOL pools), applies creation boundaries, emits complete
  hourly coverage from each pool's first-observed hour through phase end, and
  keeps carry/EMA state continuous across hour boundaries with no per-hour
  reset. Cross-hour canonical ids and accepted breakdown swap identities are
  deduplicated across the whole phase; duplicate swap identities fail closed
  and mark every affected `(pool, minute)` missing. 5m/15m remain derived only
  from validated 1m and missing propagates across hour boundaries.
- **Phase report and validation:** `scripts/run_stage1.py` writes a
  deterministic `phase_candles_<start>_<end>_<count>h.json` with per-hour report
  identities, interval aggregate totals/missing reasons, diagnostics, and
  validation flags; summary/verify include the phase report. `stage1_v1_1`
  candle/coverage/summary outputs remain preserved; revised outputs are under
  `data/candles/stage1_v1_2/` and `data/reports/stage1_v1_2/`.
- **Cumulative research-hour cap and contiguous window enforcement:**
  separate research phase manifests and materialization records record
  `materialization_validation` / `cumulative_validation` with unique-hour
  counting across phases (overlap not double counted), 240-hour limit, and
  enforced historical contiguity (`within_hour_limit`,
  `research_window_contiguous`, `within_cap`). A discontiguous request or
  existing gap is rejected before download/state changes. Diagnostic scopes use
  separate `diagnostic_manifests`/`diagnostic_materialization` and never count
  toward the research cap. The frozen `data/metadata/manifest.json` remains
  byte-identical (`sha256
  e9aaecee949ea9c1ca2cfc7a0239f6c3d6ed74c5265cc7b9fc41a580dde35134`).
- **Interrupted-phase recovery:** cumulative accounting scans all research
  phase manifests directly in addition to final materialization metadata, so
  successfully downloaded archives in a failed/interrupted phase remain counted
  with unique-hour dedup. Verified records are checked against local archive
  paths, sizes, and SHA-256; failed/partial/invalid records are visible in the
  accounting report but excluded from the count. Corrupt, incomplete,
  conflicting, or inconsistent evidence fails closed. A download failure now
  records successful archives plus explicit failed entries and raises after
  persisting them, without writing final phase metadata.

Revised 24-hour processing reused the already-verified 24 Shrine archives and
the preserved `stage1_v1_1` normalized artifacts (no re-download; normalization,
migrations, reconciliation, quarantine, and duplicate/reorg counts unchanged).
Revised evidence is in `experiments/stage1_phase_24h/data/reports/stage1_v1_2/`
and `data/candles/stage1_v1_2/` with compact copy under
`data/reports/stage1_v1_2/phase_24h/`:

- **Integrity:** 24/24 phase raw archives verified; preserved corrected summary
  artifacts 173/173 verified; revised `stage1_v1_2` summary artifacts 174/174
  verified (including phase report); frozen baseline 29/29 remains verified and
  `data/metadata/manifest.json` is byte-identical.
- **Phase universe and continuity:** 14,857 pools in the phase candle universe
  (3,521 eligible pool-creation records, 2,898 pools with creation boundary,
  14,857 pools with first-observed hour); every hour report present and all
  interval validation checks passed; continuous carry across all 24 hours.
- **Revised candle totals:**
  - 1m: 13,315,772 rows — 433,456 valid, 12,881,549 no_trade, 767 missing.
    Missing-reason occurrences: 767 `quarantined_or_invalid_trade_event`, 383
    `chain_timestamp_outside_archive_hour`, 347
    `same_signature_multiple_blocks`, 27 `ambiguous_price_reconstruction`, 27
    `invalid_breakdown_user_quote_amount`, 25 `invalid_breakdown_amount`, 10
    `same_identity_different_payload` (a missing minute may carry multiple
    reasons).
  - 5m: 2,662,015 rows — 193,877 valid, 2,467,461 no_trade, 677 missing (all
    `constituent_minute_missing`).
  - 15m: 886,380 rows — 111,638 valid, 774,189 no_trade, 553 missing (all
    `constituent_minute_missing`).
  - Real 24-hour data has 0 unlocalized quarantined events with valid
    Pool/Mint and missing/invalid timestamp; generalized unlocalized coverage
    and ghost-pool prevention are exercised by dedicated regression tests.
- **Comparison vs preserved `stage1_v1_1`** (`comparison_vs_stage1_v1_1.json`):
  72/72 candle artifacts changed as expected. Row growth reflects phase-level
  universe coverage through phase end instead of independent per-hour pools:
  1m 3,421,620 -> 13,315,772 (+9,894,152), 5m 684,324 -> 2,662,015
  (+1,977,691), 15m 228,108 -> 886,380 (+658,272). Pre-review valid 1m rows that
  became missing are due to cross-hour quarantined events
  (`chain_timestamp_outside_archive_hour`) now invalidating the affected chain
  minute in the phase (e.g. 13 in `2026-12-05_06`), and creation boundaries now
  suppress pre-creation candles; derived partial creation buckets are not
  fabricated. All differences are explained by the revised contract.
- **Regression tests:** `uv run pytest -q` and `uv run ruff check .` pass;
  tests cover generalized unlocalized quarantine (including non-trade actions
  and cross-hour deferred resolution), ghost-WSOL-pool prevention, phase
  continuous no-trade/carry/missing/creation boundaries, cross-hour canonical
  duplicate deduplication, duplicate-swap-identity fail-closed coverage,
  derived 5m/15m continuity/missing propagation, cumulative 240-hour cap /
  diagnostic scope separation, phase report versioning, and version comparison.
- **Cumulative cap validation:** the 24-hour research phase manifest records
  `cumulative_research_hours=24`, window `2026-12-05_06`–`2026-12-06_05`
  contiguous span 24, `max_initial_hours=240`, `within_cap=True`; repeated
  materialization does not double count and diagnostic samples are tracked
  separately. Frozen source manifest excluded from counting.
- **Determinism:** the revised 24-hour phase candle/coverage/summary pipeline was
  rerun on the same 24 materialized hours and compared bit-for-bit against the
  pre-repeat snapshot: 101 revised `stage1_v1_2` files (72 candle artifacts and
  29 reports) matched exactly with zero changed files, and all preserved
  `stage1_v1_1` candle/report files were unchanged. The repeat evidence is
  `determinism_v1_2.json`. Frozen baseline verification: 29/29 baseline
  artifacts match their recorded SHA-256/size, and the frozen
  `data/metadata/manifest.json` remains byte-identical.

### Independent review corrections (materializer P1 fixes)

Independent review of `94cdcf9` confirmed the continuous candle contract
(phase-level generation, hour-boundary carry, complete no-trade pool coverage,
pool creation boundaries, missing propagation, unlocalized quarantine handling)
and placed a HOLD on 48-hour expansion for two materializer corrections:

1. **Contiguous research-window enforcement (fixed):**
   `validate_cumulative_materialization` now rejects a research request that
   exceeds 240 unique hours **or** creates any gap in the historical window,
   rejects an existing non-contiguous window, requires requested hours to be
   consecutive, and counts overlapping hours once. Returned validation/report
   fields enumerate `within_hour_limit`, `research_window_contiguous`, and
   `within_cap` (`within_cap` true only when both pass). Rejections happen
   before creating phase manifests/downloading archives.
2. **Interrupted materialization recovery (fixed):**
   `collect_materialization_evidence` / `load_materialized_phase_hours` scan all
   JSON phase manifests (including incomplete/failed phases without final
   `phase_*.json` metadata), verify every verified archive against its local
   file path/size/SHA-256, count unique verified hours only, expose failed
   statuses, and fail closed on corrupt, incomplete, conflicting, or
   inconsistent manifests/metadata. `materialize_phase` records successful
   archives and explicit failed entries even when another download fails, then
   raises without writing final phase metadata; a recovery rerun reuses
   verified archives and completes the phase. Accounting reports distinguish
   completed, incomplete, and failed phases.

Regression tests were added for discontiguous rejection, contiguous extension
at the beginning and at the end, overlapping requests without double-counting,
cumulative >240-hour rejection, interrupted partial downloads, recovery and
accounting reports, partial-phase bypass rejection, corrupt/incomplete/manifest
integrity failures, failed/partial archive exclusion, and overlapping/repeated
manifests.

**Revalidated existing 24-hour dataset (no re-download):** the corrected
materializer reconstructs the existing phase from
`data/metadata/phase_manifests/manifest_2026-12-05_06_24h.json` and final
metadata, verifies all 24 archive files against their recorded SHA-256/size,
and reports a single `completed_phases` entry, zero incomplete/failed phases,
zero failed archives, `cumulative_research_hours=24`, window
`2026-12-05_06`–`2026-12-06_05`, `research_window_span_hours=24`,
`research_window_contiguous=true`, `within_hour_limit=true`, `within_cap=true`.
The accounting report is saved as `accounting_report.json` and the phase
manifest/metadata validations were refreshed with the new explicit fields;
candle outputs were not regenerated (unchanged) and 174/174 revised artifacts
plus 29/29 frozen baseline artifacts remain verified. The final test suite has
**73 passed** tests and `ruff check .` passes.

### Follow-up review manifest hardening (P2 corrections)

Independent review of `c02f50c` confirmed both P1 corrections and verified all
20 files in the evidence bundle; it recommended manifest-validation hardening
before historical expansion:

1. **Declared request-window enforcement:** `_evaluate_manifest` now validates
   `requested_start_hour` + `requested_hour_count`, recomputes and checks
   `requested_end_hour` if present, and rejects any recorded archive hour
   (verified or failed) outside the declared requested window.
2. **Traversal-safe logical archive paths with symlink support:**
   `_verify_manifest_archive` rejects absolute paths and `..` components, and
   requires the exact logical path `data/raw/shrine/{hour}.jsonl.zst` matching
   the record's hour. No resolved-physical-path containment check is applied, so
   the approved `data/raw/shrine` symlink to `/mnt/HDD/Shrine_Replay_ZST/`
   remains supported.
3. **Metadata request-window/end-hour consistency:** `_evaluate_metadata`
   validates start/count/end (aliases `requested_start_hour`,
   `requested_hour_count`, `end_hour`, `requested_end_hour`), rejects
   inconsistent end hours, and requires every metadata hour to lie inside the
   declared request window; `collect_materialization_evidence` additionally
   cross-checks metadata hours against the referenced manifest's requested
   window and verified hours.

Four additional regression tests cover: verified archive outside the declared
window; metadata hour outside the declared window; path traversal rejection
with legitimate `data/raw/shrine` symlink acceptance; inconsistent
manifest/metadata end hour rejection. The complete test suite has **77
passed** tests and `ruff check .` plus `compileall` pass.

The existing 24-hour dataset was revalidated with the hardened materializer
(no archive re-download): phase manifest requested window recorded as
`2026-12-05_06`–`2026-12-06_05` (24 hours), all 24 archive files verified,
accounting remains `cumulative_research_hours=24`, `within_hour_limit=true`,
`research_window_contiguous=true`, `within_cap=true`, one completed phase, zero
incomplete/failed phases, zero failed archives, 174/174 revised artifacts,
29/29 frozen baseline artifacts, and frozen manifest byte-identical. Candle
outputs were not regenerated.

A compact, separately shareable evidence bundle for independent audit is
tracked at `evidence/stage1_v1_2_24h/` (reviewed/correction commits, phase
identity, UTC window, contract versions, archive/artifact verification,
normalization and candle summaries, quarantine/migration/reconciliation
reports, determinism and complete artifact hash inventory, baseline
verification, test/lint summaries).

### Final schema-hardening review corrections (P2)

Independent review of `757542b` confirmed the manifest-validation hardening,
archive traversal protection, HDD symlink support, evidence bundle integrity,
and the 24-hour dataset, while identifying one remaining fail-closed gap:
manifests could omit all request-window fields and metadata could omit its
independent request window. The following corrections close that gap:

1. **Mandatory Phase request window:** `_evaluate_manifest` now requires
   `requested_start_hour` and positive integer `requested_hour_count` for every
   phase manifest. `requested_end_hour` remains optional but, when present, must
   equal the recomputed final hour. All verified and failed archive hours must
   lie inside that mandatory declared window; non-conforming manifests are
   rejected and their archives are not counted.
2. **Explicit schema versions:** `_evaluate_manifest` requires
   `schema_version = "stage1_phase_manifest_v1"` (newly materialized manifests
   record it), and `_evaluate_metadata` requires
   `schema_version = "stage1_materialization_phase_v1_2"`. Legacy manifests
   without an explicit schema version fail closed rather than being silently
   interpreted. The existing 24-hour phase manifest was migrated by adding the
   explicit manifest `schema_version`; its existing request range was already
   present and was revalidated against all 24 verified archive files (no
   download or candle regeneration).
3. **Mandatory independent metadata request window:** `_evaluate_metadata`
   requires start/count fields (`start_hour`/`requested_start_hour`,
   `hour_count`/`requested_hour_count`); supplied aliases and optional
   `end_hour`/`requested_end_hour` must agree. Metadata hours must belong to
   that request window, match the referenced manifest's requested window, and
   be supported by verified archive records. `phase_manifest_path` must be a
   traversal-safe root-relative path matching the referenced manifest.

Five regression tests cover missing `requested_start_hour`, missing
`requested_hour_count`, missing all request-window fields with a valid
otherwise-valid archive, metadata missing its required request window (both
start/count and start-without-count), and missing/unsupported manifest or
metadata `schema_version`. The complete suite has **82 passed** tests and
`ruff check .` plus `compileall` pass.

The existing 24-hour dataset was revalidated with the schema-hardened
materializer (no re-download, no candle regeneration): 24/24 archives verified,
`cumulative_research_hours=24`, window `2026-12-05_06`–`2026-12-06_05`
(contiguous span 24), `within_hour_limit=true`,
`research_window_contiguous=true`, `within_cap=true`, one completed phase, zero
incomplete/failed phases, zero failed archives, 174/174 revised artifacts,
29/29 frozen baseline artifacts, and frozen `data/metadata/manifest.json`
byte-identical. The evidence bundle at `evidence/stage1_v1_2_24h/` is refreshed
with the migrated manifest/metadata, accounting report, 82-test verification,
and reviewed/correction commit metadata.

**Revised 24-hour Go/No-Go decision after final schema hardening:** PASS for the
complete contiguous-window/recovery, manifest-validation, and schema-window
contract and existing 24-hour revalidation (24/24 archives, 174/174 artifacts,
29/29 baseline artifacts, contiguous 24/240 hours, deterministic repeat
verified). Recommendation: **Go** for 48-hour expansion after this corrected
evidence is reviewed and approved; no 48-hour archives have been materialized
and 48-hour expansion remains blocked until that approval.

### Progressive 48-hour validation (`stage1_v1_2`, data-quality gate)

The 48-hour phase (`experiments/stage1_phase_48h/`,
`2026-12-05_06`–`2026-12-07_05`) was materialized by adding the 24 archives
`2026-12-06_06`–`2026-12-07_05` (24 new verified archives + 24 reused verified
archives; no re-download of existing hours). Evidence bundle:
`evidence/stage1_v1_2_48h/`, compact copy
`data/reports/stage1_v1_2/phase_48h/`.

- **Archive integrity and cumulative accounting:** 48/48 raw Shrine archives
  verified against the combined manifest (24+24 across two completed phase
  manifests `manifest_2026-12-05_06_24h.json` and
  `manifest_2026-12-06_06_24h.json`); cumulative
  `cumulative_research_hours=48`, `research_window_span_hours=48`,
  `research_window_contiguous=true`, `within_hour_limit=true`,
  `within_cap=true`, `max_initial_hours=240`; zero incomplete/failed phases and
  zero failed archives. Accounting was reconstructed from the 48-hour root
  metadata (not repo-root metadata) to avoid the separate 72-hour placeholder.
- **Normalization and migrations:** 48/48 hours normalized (24 reused hours
  matched the preserved 24-hour normalized archives byte-for-byte). Totals:
  46,306,644 raw lines; 26,862,545 accepted research trades; 9,531,210
  quarantined; 9,747,595 scope-excluded; 137,682 reference actions; 27,612
  canonical duplicates. Canonical-unique rows 46,279,032; PumpSwap WSOL
  accepted rate 99.9839% (quarantined 4,313/26,866,858 = 0.0161%). Migration
  reconstruction: 1,436 migrations, 5,981 canonical-unique createPool
  candidates (294 invalid-reserve and 1 quarantined createPool rows excluded),
  17,525,635 canonical-unique BUY candidates; 1,201 exact-one createPool
  matches, 235 missing createPool enrichment, 135 complete-gate acceptances.
  Reconciliation for the only PumpAPI archive in the window
  (`2026-12-05_12`) reports 420,065 normalized WSOL events compared, 420,064
  near / 1 mismatch / 1 excluded invalid breakdown, `decision_mismatches=0`.
- **Quarantine analysis (48h):** 9,531,210 rows quarantined (20.5951% of
  46,279,032 canonical-unique rows). 9,332,930 quarantined rows (97.9197% of
  quarantined) are protocol-lane exclusions; `same_identity_different_payload`
  affects 687,887 rows (1.4864% of canonical-unique); `canonical_duplicate`
  retains 27,612; `same_signature_multiple_blocks` 1,336;
  `chain_timestamp_outside_archive_hour` 1,315; `raydium_auxiliary_action` 678;
  `ambiguous_price_reconstruction` 273; `invalid_breakdown_user_quote_amount`
  273; `invalid_breakdown_amount` 54. Rules were not weakened.
- **Phase-continuous candles:** 48/48 hour reports and all interval validations
  passed (`all_hour_reports_present=true`,
  `all_interval_validations_passed=true`,
  `continuous_carry_across_hours=true`, `hour_partitioned_output=true`).
  23,842-pool phase universe; 7,411 eligible pool creation records; 6,213 pools
  with creation boundaries; 23,842 pools with first-observed hour; 0
  unlocalized quarantine events. 1m: 41,030,200 rows (868,840 valid,
  40,159,951 no_trade, 1,409 missing); 5m: 8,203,615 rows (384,656 valid,
  7,817,719 no_trade, 1,240 missing); 15m: 2,732,474 rows (221,351 valid,
  2,510,127 no_trade, 996 missing).
- **Comparison vs `stage1_v1_1`:** all 144 changed per-hour candle artifacts
  are explained by the revised phase-continuous contract (complete phase pool
  universe, continuous coverage from first-observed hour, cross-hour
  carry/missing resets, and `stage1_candles_v1_2` schema). Old 48h
  `stage1_v1_1` rows vs new: 1m 6,863,700 -> 41,030,200 (+34,166,500);
  5m 1,372,740 -> 8,203,615 (+6,830,875); 15m 457,580 -> 2,732,474
  (+2,274,894).
- **Verification and determinism:** `summary` verified 342/342 revised
  artifacts; `verify` verified 48/48 archived manifests and 342/342 summary
  artifacts with 0 failures; frozen baseline 29/29 artifacts match and frozen
  `data/metadata/manifest.json` remains byte-identical. Independent repeat of
  the 48-hour phase candles/coverage/comparison/summary/verify produced 197
  revised `stage1_v1_2` files (144 candle artifacts + 53 reports) with zero
  changed files, while all 292 preserved `stage1_v1_1` files were unchanged;
  evidence `determinism_v1_2.json`. Full test suite **82 passed**, Ruff clean,
  compileall passed.

**48-hour data-quality Go/No-Go decision:** PASS for all 48-hour data-quality
checks (contiguous 48/240, archives, normalization/migrations, quarantine,
phase candles, comparison, determinism, baseline protection, tests/lint).
**Go** for 72-hour data-quality work. This decision does not authorize formal
Stage 2/3 optimization, Validation/Test, or paper/live deployment; under the
revised progressive plan, 72-hour data-quality validation is followed by
initial Survival Analysis eligibility and explicitly exploratory screening.

### Revised progressive plan and 72-hour gate (2026-12-29)

- 48h: data-quality gate only.
- 72h: data-quality checks, initial Token Survival Analysis eligibility, then
  exploratory screening of Trend Following + Pullback, Breakout + Retest,
  Volume + Momentum, and Random Entry with identical eligible universe, costs,
  sizing, risk, exit rules, independent 2s/5s/10s entry and exit delays (3x3
  matrix), failed/partial-order handling, and comparison against Random Entry
  (1,000 reproducible random seeds per strategy/cell where feasible). Screening
  is exploratory, not proof.
- 120h: robustness check; 168h: extended validation; 240h maximum: formal
  evaluation if necessary.
- Final 10-day chronological split remains 60% Train (Days 1–6), 20%
  Validation (Days 7–8), 20% final Test (Days 9–10), preserving Validation and
  final Test from premature use. The 72-hour window lies in the first three
  days (early Train-equivalent window), so exploratory screening does not touch
  final Validation/Test partitions.
- Minimum sample thresholds are unchanged: `>=300` valid tokens, `>=200` tokens
  with sufficient warm-up, `>=200` Validation signals per strategy, `>=200`
  completed final Test trades, `>=30` independent final Test token clusters;
  otherwise report **insufficient evidence** without weakening thresholds.

### Progressive 72-hour validation (`stage1_v1_2`, data-quality gate)

The 72-hour phase (`experiments/stage1_phase_72h/`,
`2026-12-05_06`–`2026-12-08_05`) adds the 24 verified archives
`2026-12-07_06`–`2026-12-08_05` to the preserved 48-hour data (no re-download of
existing hours). Evidence bundle: `evidence/stage1_v1_2_72h/`, compact copy
`data/reports/stage1_v1_2/phase_72h/`.

- **Cumulative materialization and archive integrity:** 72/72 raw Shrine
  archives verified across three completed 24-hour phase manifests
  (`manifest_2026-12-05_06_24h.json`,
  `manifest_2026-12-06_06_24h.json`, `manifest_2026-12-07_06_24h.json`);
  `cumulative_research_hours=72`, `research_window_span_hours=72`,
  `research_window_contiguous=true`, `within_hour_limit=true`,
  `within_cap=true`, zero incomplete/failed phases and zero failed archives.
- **Normalization and migrations:** 72/72 hours normalized. Totals: 70,258,694
  raw lines; 41,047,379 accepted research trades; 14,327,393 quarantined;
  14,637,996 scope-excluded; 205,000 reference actions; 40,926 canonical
  duplicates. Canonical-unique rows 70,217,768; quarantined 20.4042%;
  PumpSwap WSOL canonical trade rows 41,053,086 with accepted rate 99.9861%
  and 5,707 quarantined (0.0139%). Migration reconstruction: 2,169 migrations,
  9,060 canonical-unique createPool candidates (532 invalid-reserve and 1
  quarantined createPool rows excluded), 26,884,200 canonical-unique BUY
  candidates; 1,750 exact-one createPool matches, 419 missing createPool
  enrichment, 212 complete-gate acceptances, 139 same-transaction ambiguous
  BUY migrations. Reconciliation for the only PumpAPI archive in the window
  (`2026-12-05_12`) remains `decision_mismatches=0` (420,065 normalized WSOL
  events compared; 420,064 near / 1 mismatch / 1 excluded invalid breakdown).
- **Quarantine analysis (72h):** 14,327,393 rows quarantined (20.4042% of
  70,217,768 canonical-unique rows). 14,030,508 quarantined rows (97.93%) are
  protocol-lane exclusions; `same_identity_different_payload` 1,047,324;
  `canonical_duplicate` retains 40,926; `chain_timestamp_outside_archive_hour`
  1,954; `same_signature_multiple_blocks` 1,913; `ambiguous_price_reconstruction`
  544; `invalid_breakdown_user_quote_amount` 544; `invalid_breakdown_amount` 77;
  `unsupported_non_wsol_quote` 139; `raydium_auxiliary_action` 7. Rules were
  not weakened.
- **Phase-continuous candles:** 72/72 hour reports and all interval validations
  passed. 31,917-pool phase universe; 11,222 eligible pool creation records;
  9,476 pools with creation boundaries; 31,917 pools with first-observed hour;
  0 unlocalized quarantine events. 1m: 81,458,122 rows (1,290,714 valid,
  80,165,392 no_trade, 2,016 missing); 5m: 16,287,888 rows (571,184 valid,
  15,714,938 no_trade, 1,766 missing); 15m: 5,426,138 rows (329,546 valid,
  5,095,173 no_trade, 1,419 missing).
- **Comparison vs `stage1_v1_1`:** all 216 changed per-hour candle artifacts are
  explained by the revised phase-continuous contract. Old vs new row counts:
  1m 10,277,940 -> 81,458,122 (+71,180,182); 5m 2,055,588 -> 16,287,888
  (+14,232,300); 15m 685,196 -> 5,426,138 (+4,740,942).
- **Verification and determinism:** `summary` verified 510/510 revised
  artifacts; `verify` verified 72/72 archive manifests and 510/510 summary
  artifacts with 0 failures; frozen baseline 29/29 artifacts match and frozen
  `data/metadata/manifest.json` remains byte-identical. Independent repeat of
  the 72-hour phase candles/coverage/comparison/summary/verify produced 293
  revised `stage1_v1_2` files (216 candle artifacts + 77 reports) with zero
  changed files, while all 436 preserved `stage1_v1_1` files were unchanged;
  evidence `determinism_v1_2.json`. Full test suite **96 passed**, Ruff clean,
  compileall passed.
- **Exploratory screening preparation:** SQLite market cache built from the
  validated candles and accepted normalized swaps for 2,165 migrated pools
  (4,608,432 1m rows, 920,851 5m rows before swap extraction); all execution
  assumptions are explicit in `config/exploratory_72h.yaml`
  (`exploratory_72h_screening_v3`) and are not frozen formal strategy
  parameters. The corrected exploratory reruns reused this existing validated
  cache without re-downloading or modifying frozen data.

**72-hour data-quality Go/No-Go decision:** PASS for all 72-hour data-quality
checks (contiguous 72/240, archives, normalization/migrations, quarantine,
phase candles, comparison, determinism, baseline protection, tests/lint).
**Go** for initial Survival Analysis eligibility and exploratory 72-hour
screening under the revised progressive plan. This is not approval for formal
Stage 2/3 optimization, Validation/Test, or paper/live deployment.

### Exploratory 72-hour screening results (mark-to-market-corrected V3 rerun, 2026-12-30)

This screening uses only the early 72-hour Train-equivalent window
(`2026-12-05_06`–`2026-12-08_05`) and does not touch final Validation/Test.
Explicit exploratory assumptions are in `config/exploratory_72h.yaml`
(`exploratory_72h_screening_v3`, `exploratory_not_frozen`), not formal frozen
strategy parameters. Evidence bundle: `evidence/exploratory_72h_screening/`,
compact copy `data/reports/stage1_v1_2/phase_72h_exploratory/`. Provenance is
explicit in summary/bundle metadata/manifest/README: `screening_code_commit`
and `evidence_generation_commit` are `d736841` (the clean screening
implementation/repository state that produced the V3 report);
`evidence_bundle_build_base_commit` is `2a38848` (clean base used to assemble
the original bundle); `evidence_bundle_update_commit` is `6560410` (commit
that refreshed the V3 bundle in Git history); and `current_repository_head` is
`50a28a3` (reviewed repository snapshot observed at the provenance refresh).
The provenance-metadata correction was committed as `9d29076`; the original
`exploratory_72h_report.json` is unchanged and retains its original `d736841`
provenance. All 9/9 bundle manifest hashes were regenerated and verified. V2
results (`66cfffd`, `exploratory_72h_screening_v2`) are superseded for
risk-control purposes and retained only in the comparison evidence
(`comparison_vs_v2.json`).

**Review corrections applied before the V3 rerun:**

- **Mark-to-market drawdown is the binding risk-control metric.** Open positions are marked continuously at every 1m close and cash-flow event; portfolio equity includes unrealized PnL and the peak is the actual highest portfolio equity including unrealized gains. When MTM drawdown from that peak reaches 10% or 1 SOL, new entries are blocked and `blocked_by_drawdown` latches true.
- **Existing positions after breach:** open positions are not force-liquidated; they continue to follow their shared exits (stop/partial/trailing/time/emergency), while all subsequent new entries are rejected. Final/post-breach MTM drawdown can therefore exceed the limit only through already-held positions.
- **Explicit realized vs MTM reporting:** metrics report realized and mark-to-market drawdown separately; the engine also reports peak equity and risk-controller-observed MTM/realized drawdowns. Across all 27 strategy cells, metrics MTM drawdown matched risk-controller-observed MTM drawdown within `1e-13` SOL.
- **Regression coverage:** an unrealized-profit peak followed by reversal that breaches the MTM limit blocks new entries while realized-equity drawdown remains below the limit, and the existing position follows its shared time exit instead of being force-liquidated; the test distinguishes the MTM peak from the realized-equity peak. Additional regressions cover interrupted-phase gap-fill recovery and all prior V2 review corrections.
- Status-aware EMA and warm-up: only `valid` 5m observations update EMA and count toward the 21-observation warm-up; `no_trade` carries the prior close and holds EMA without advancing warm-up; `missing` or gaps reset EMA and require 21 fresh valid observations.
- One shared eligibility evaluator (migration known, 30m complete non-missing 1m coverage, 21 valid warm-up observations, post-swap WSOL liquidity >= 10 SOL, trailing 30m swap notional volume >= 1 SOL) used identically by all strategies and Random Entry.
- Independent 3x3 entry/exit delay matrix (`entry_<entry>s_exit_<exit>s`, each delay in 2s/5s/10s).
- Trailing stop from a completed 5m candle becomes effective only for 1m bars starting at/after that 5m close (no retroactive application to the same 5m candle low); exit delay is simulated explicitly.
- Position sizing uses expected executable entry price, current MTM portfolio equity, and round-trip costs (fixed point on actual reserves); conservative worst-case open-position reserve and max open positions are additional entry guards.
- Unresolved exits are written off conservatively to zero remaining value and count in gross loss and win-rate denominator while remaining separately visible.
- Random Entry matches the actual accepted trade count of each strategy/cell per seed, expands eligible samples until matched or exhausted (stopping early when a latched drawdown block makes the target unreachable), samples StopDistance from that strategy/cell accepted Train-data trade distribution, records selected opportunities / valid signals / accepted / closed / unresolved / blocked status per seed, and records mismatched seeds as unmatched without counting them as matched.

**Initial Survival Analysis eligibility (exploratory, not final Stage 2 gate):**
2,165 migrated tokens analyzed; 1,733 valid tokens (at least one evaluable
horizon; `>=300` target passed) and 587 warm-up-sufficient tokens (`>=21`
valid completed 5m observations after migration under valid-only/reset
semantics; `>=200` target passed). Horizon classifications
(alive/dead/unknown/right-censored): 30m 470/1,058/626/11; 60m
337/1,325/485/18; 240m 165/1,471/429/100. These population targets pass at
72h, but the formal 10-day Stage 2 gate remains pending.

**Shared eligibility universe and backtest framework:** 227,989 eligible
pool-minutes across 346/2,165 migrated tokens under the shared policy
(liquidity >= 10 SOL, rolling 30m valid swap notional >= 1 SOL, complete
30m non-missing 1m coverage, >=21 valid 5m warm-up observations). Actual
pre-trade reserves from accepted PumpSwap WSOL swaps (`15,255,350` swap
events; `4,608,432` 1m and `920,851` 5m candle rows) drive constant-product
execution with 1.25% buy and sell fees, 0.25% slippage per side, 0.0001 SOL
priority fee (0 tip), 1% max pool share partial-fill cap, 2% max entry chase,
60s max entry wait, 300s max exit wait; shared exits: 50% partial at +2R,
5m ATR(14) x 2 non-retroactive trailing stop, 60-minute time exit, emergency
liquidity exit below 10 SOL; failed entries cancel, unresolved exits
conservatively written off; portfolio: 10 SOL initial capital, max 2 open
positions, max 0.2 SOL order, 0.25% risk per trade, 10% / 1 SOL mark-to-market
drawdown limit from the actual MTM peak (entry-blocking, latched on breach;
existing positions follow shared exits) plus conservative worst-case
open-position reserve and max-open-position checks. Execution and shared exits
apply identically to strategies and Random Entry. `StopDistance` is defined as
stop distance as a fraction of entry price:
`(entry_price - initial_stop_price) / entry_price`.

**Signals:** Trend Following + Pullback 10,095; Breakout + Retest 380;
Volume + Momentum 30.

**Strategy results (27 entry/exit delay cells, V3 MTM-enforced):**

| Strategy | Entry s | Exit s | Trades | Completed | Unresolved | Net expectancy SOL | Mean return | Win rate | Profit factor | Max MTM DD SOL | Max realized DD SOL |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Trend Following + Pullback | 10 | 10 | 116 | 116 | 0 | -0.007241 | -3.31% | 1.72% | 0.0631 | 0.8828 | 0.8399 |
| Trend Following + Pullback | 10 | 2 | 116 | 116 | 0 | -0.007285 | -3.33% | 1.72% | 0.0625 | 0.8861 | 0.8451 |
| Trend Following + Pullback | 10 | 5 | 116 | 116 | 0 | -0.007258 | -3.32% | 1.72% | 0.0627 | 0.8853 | 0.8419 |
| Trend Following + Pullback | 2 | 10 | 114 | 114 | 0 | -0.007450 | -3.47% | 1.75% | 0.0618 | 0.8951 | 0.8493 |
| Trend Following + Pullback | 2 | 2 | 113 | 113 | 0 | -0.007596 | -3.56% | 1.77% | 0.0590 | 0.9004 | 0.8584 |
| Trend Following + Pullback | 2 | 5 | 114 | 114 | 0 | -0.007524 | -3.52% | 1.75% | 0.0583 | 0.9016 | 0.8578 |
| Trend Following + Pullback | 5 | 10 | 114 | 114 | 0 | -0.007476 | -3.49% | 1.75% | 0.0614 | 0.8948 | 0.8523 |
| Trend Following + Pullback | 5 | 2 | 114 | 114 | 0 | -0.007580 | -3.56% | 1.75% | 0.0577 | 0.9023 | 0.8642 |
| Trend Following + Pullback | 5 | 5 | 114 | 114 | 0 | -0.007549 | -3.54% | 1.75% | 0.0580 | 0.9012 | 0.8606 |
| Breakout + Retest | 10 | 10 | 70 | 69 | 1 | -0.007087 | -1.32% | 31.43% | 0.5820 | 0.7624 | 0.7344 |
| Breakout + Retest | 10 | 2 | 69 | 68 | 1 | -0.007453 | -1.80% | 30.43% | 0.5661 | 0.7809 | 0.7535 |
| Breakout + Retest | 10 | 5 | 69 | 68 | 1 | -0.007769 | -1.85% | 30.43% | 0.5474 | 0.7823 | 0.7549 |
| Breakout + Retest | 2 | 10 | 82 | 80 | 2 | -0.007115 | -1.32% | 34.15% | 0.5720 | 0.6885 | 0.6281 |
| Breakout + Retest | 2 | 2 | 82 | 80 | 2 | -0.007276 | -1.57% | 34.15% | 0.5674 | 0.6918 | 0.6276 |
| Breakout + Retest | 2 | 5 | 80 | 78 | 2 | -0.007239 | -1.41% | 33.75% | 0.5645 | 0.7108 | 0.6477 |
| Breakout + Retest | 5 | 10 | 74 | 73 | 1 | -0.007516 | -1.40% | 31.08% | 0.5525 | 0.7622 | 0.7068 |
| Breakout + Retest | 5 | 2 | 74 | 73 | 1 | -0.007351 | -1.39% | 31.08% | 0.5603 | 0.7674 | 0.7148 |
| Breakout + Retest | 5 | 5 | 74 | 73 | 1 | -0.007719 | -1.65% | 29.73% | 0.5397 | 0.7786 | 0.7270 |
| Volume + Momentum | 10 | 10 | 5 | 5 | 0 | 0.000345 | 0.17% | 60.00% | 1.6061 | 0.0114 | 0.0026 |
| Volume + Momentum | 10 | 2 | 5 | 5 | 0 | 0.000327 | 0.16% | 60.00% | 1.5647 | 0.0115 | 0.0027 |
| Volume + Momentum | 10 | 5 | 5 | 5 | 0 | 0.000327 | 0.16% | 60.00% | 1.5651 | 0.0115 | 0.0027 |
| Volume + Momentum | 2 | 10 | 5 | 5 | 0 | 0.000560 | 0.28% | 60.00% | 2.5835 | 0.0115 | 0.0016 |
| Volume + Momentum | 2 | 2 | 5 | 5 | 0 | 0.000561 | 0.28% | 60.00% | 2.6210 | 0.0115 | 0.0015 |
| Volume + Momentum | 2 | 5 | 5 | 5 | 0 | 0.000561 | 0.28% | 60.00% | 2.6210 | 0.0115 | 0.0015 |
| Volume + Momentum | 5 | 10 | 5 | 5 | 0 | 0.000550 | 0.27% | 60.00% | 2.5103 | 0.0115 | 0.0016 |
| Volume + Momentum | 5 | 2 | 5 | 5 | 0 | 0.000551 | 0.28% | 60.00% | 2.5452 | 0.0115 | 0.0016 |
| Volume + Momentum | 5 | 5 | 5 | 5 | 0 | 0.000543 | 0.27% | 60.00% | 2.4917 | 0.0115 | 0.0016 |

Trend Pullback and Breakout Retest had negative net expectancy after realistic
costs in every entry/exit delay cell. Trend Pullback expectancy ranged
`-0.007596` to `-0.007241` SOL/trade across 113–116 trades/cell
(`1.72–1.77%` win rate), with every cell's max MTM drawdown `0.8828–0.9023`
SOL below the 1 SOL limit (realized `0.8399–0.8642` SOL). Breakout Retest
expectancy ranged `-0.007769` to `-0.007087` SOL/trade across 69–82
trades/cell (`29.73–34.15%` win rate, `1–2` unresolved/cell), max MTM drawdown
`0.6885–0.7823` SOL (realized `0.6276–0.7549` SOL). Volume Momentum remained
at only 5 trades/cell (`+0.000327` to `+0.000561` SOL/trade, `60.00%` win
rate, max MTM `0.0114–0.0115` SOL), far below the `>=200` trades and `>=30`
independent-cluster thresholds, so it is not interpretable as evidence and is
not promoted. No strategy replay cell latched `blocked_by_drawdown=true`
because the MTM/reserve entry guards kept realized replay MTM drawdown below
1 SOL; the regression test directly verifies the breach block/latch and
existing-position policy.

**Comparison vs superseded V2 (`comparison_vs_v2.json`):** the 72h dataset,
shared universe, and signal counts are unchanged (Trend 10,095; Breakout 380;
Volume 30). Full per-cell deltas, rejection-reason deltas, sizing
distributions, and trade-set accounting are recorded in the evidence bundle.

- **Accepted/rejected trades and sizing:** V2 accepted trades were Trend
  118–152, Breakout 71–84, Volume 5 per cell; V3 is Trend 113–116, Breakout
  69–82, Volume 5. Drawdown-limit rejections increased for Trend from
  9,056–9,130 to 9,145–9,225 and Breakout from 5–18 to 8–20; Volume remained
  zero. Because rejecting an earlier entry can free capacity for a later
  signal, accepted trade sets shifted: across 27 cells, Trend had 979 common
  trades (198 V2-only, 52 V3-only), Breakout 673 common (52 V2-only, 1
  V3-only), and Volume all 45 common. MTM-equity sizing changed mean filled
  size from `0.19594–0.19798` to `0.19763–0.19833` SOL for Trend and from
  `0.15797–0.16147` to `0.15624–0.15934` SOL for Breakout (Volume unchanged
  at `0.20000`); 23 common Trend trades and 264 common Breakout trades changed
  filled size/PnL.
- **Net PnL and expectancy:** Trend net PnL per cell moved from
  `-0.9821` to `-0.8683` SOL (V2) to `-0.8642` to `-0.8399` SOL (V3), while
  expectancy narrowed to `-0.007596` to `-0.007241` SOL/trade (V2
  `-0.007565` to `-0.005713`); Breakout net PnL moved from `-0.6496` to
  `-0.4517` SOL to `-0.5966` to `-0.4961` SOL and expectancy to `-0.007769`
  to `-0.007087` (V2 `-0.007734` to `-0.005944`); Volume was unchanged.
  No cell became positive or met sample thresholds.
- **Drawdown:** the V2 P1 breach (Trend entry-10s/exit-10s max MTM drawdown
  `1.0250` SOL with `blocked_by_drawdown=false`) is removed: V3 max MTM
  drawdown is `0.8828` SOL for that cell and `0.8828–0.9023` across Trend
  cells (V2 `0.9117–1.0250`); Breakout max MTM is `0.6885–0.7823` (V2
  `0.7226–0.7823`); Volume unchanged `0.0114–0.0115`. Max realized drawdown
  is separately reported (`0.8399–0.8642` Trend, `0.6276–0.7549` Breakout,
  `0.0015–0.0027` Volume).
- **Delay sensitivity:** the independent 3x3 matrix is preserved and all 27
  cells are shown above. Trend entry-10s/exit-10s remains the least-negative
  V3 cell (`-0.007241` SOL/trade) and entry-2s/exit-2s the worst
  (`-0.007596`); Breakout ranges from `-0.007087` (entry-10s/exit-10s) to
  `-0.007769` (entry-10s/exit-5s); Volume delay differences remain tiny
  (`+0.000327` to `+0.000561`). Delay sensitivity did not alter the
  no-promotion outcome.

**Random Entry comparison (1,000 reproducible seeds per strategy/cell, 27
cells; matched-only statistics, unmatched seeds recorded separately):**
all 1,000 seeds matched in 26/27 cells; Trend entry-2s/exit-10s matched
999/1,000 (1 unmatched seed recorded per seed and excluded). No Random Entry
seed latched `blocked_by_drawdown` in any cell.

- Trend Pullback V3 expectancy `-0.007596` to `-0.007241` SOL/trade was worse
  than 96.1–98.4% of matched Random Entry seeds (percentile `0.016–0.039`;
  matched random mean `-0.005543` to `-0.005393` SOL/trade; V2 percentile
  `0.018–0.110`, random mean `-0.005544` to `-0.004844`). Trend remains worse
  than Random Entry in every cell.
- Breakout Retest V3 expectancy `-0.007769` to `-0.007087` SOL/trade was
  statistically close to Random Entry (percentile `0.352–0.428`; random mean
  `-0.006774` to `-0.006455` SOL/trade; V2 percentile `0.330–0.631`).
- Volume Momentum V3 expectancy `+0.000327` to `+0.000561` SOL/trade
  exceeded matched random mean `-0.006761` to `-0.006159` SOL/trade
  (percentile `0.970–0.984`, unchanged), but with only 5 trades/cell this is
  not evidence of edge.

**Exploratory 72-hour Go/No-Go decision:** **No promotion / insufficient
evidence for formal acceptance.** The 72-hour data-quality gate remains PASS,
and the initial Survival Analysis population minimums are met, but no strategy
is viable or adequately sampled after costs; thresholds were not weakened and
no formal Validation/Test was consumed. **120-hour expansion decision: NOT
JUSTIFIED / ON HOLD.** The corrected MTM-enforced V3 results still show no
promotable strategy (Trend and Breakout negative in every cell, Volume only 5
trades/cell), the background 48-hour extension materialization is tracked
separately and is not approved coverage until it independently passes archive,
accounting, normalization, candle, and evidence checks, and formal Stage 2/3,
optimization, paper/live trading, or final Test remain blocked. Do not proceed
automatically to 120-hour expansion or later gates; revisit only after explicit
review approval and complete independent validation of any expanded window.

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
- [x] Progressive 24-hour materialization validation (pre-review Phase 1 PASS preserved: 24/24 archives verified, 173/173 pre-review artifacts verified, determinism matched).
- [x] Revised phase-continuous 24-hour revalidation (`stage1_v1_2`: 24/24 archives and 174/174 revised artifacts verified; 14,857-pool phase universe; all candle validations passed; cumulative research cap 24/240; comparison vs `stage1_v1_1` explained; determinism repeat matched).
- [x] Independent-review materializer corrections: contiguous research-window enforcement, interrupted-phase recovery/accounting, fail-closed manifest integrity, regression tests; revalidated existing 24 hours (`within_hour_limit=true`, `research_window_contiguous=true`, `within_cap=true`, completed phase, zero failed archives); compact evidence bundle at `evidence/stage1_v1_2_24h/`.
- [x] Follow-up manifest hardening: requested-window archive validation, traversal-safe logical `data/raw/shrine/{hour}.jsonl.zst` paths preserving HDD symlink support, metadata request-window/end-hour consistency, manifest-vs-metadata window cross-checks; 4 additional regression tests; 77 tests pass; existing 24-hour accounting revalidated.
- [x] Final schema hardening: explicit manifest/metadata schema versions, mandatory `requested_start_hour`/`requested_hour_count` on manifests, mandatory independent metadata request window, fail-closed legacy rejection; 5 additional regression tests; 82 tests pass; existing 24-hour accounting and evidence bundle revalidated without re-download or candle regeneration.
- [x] Progressive 48-hour data-quality validation (`stage1_v1_2`: 48/48 archives, 48/48 candle reports, 23,842-pool phase universe, 342/342 artifacts verified, 29/29 baseline preserved, comparison explained, deterministic repeat matched; evidence bundle `evidence/stage1_v1_2_48h/`; 48h Go/No-Go PASS).
- [x] 72-hour raw materialization (72/240 contiguous hours, 3 completed 24-hour phase manifests, within cap/hour limit, zero incomplete/failed phases or archives).
- [x] Progressive 72-hour data-quality validation (`stage1_v1_2`: 72/72 archives, 72/72 candle reports, 31,917-pool phase universe, 510/510 artifacts verified, 29/29 baseline preserved, comparison explained, deterministic repeat matched; evidence bundle `evidence/stage1_v1_2_72h/`; 72h Go/No-Go PASS).
- [x] Independent review corrections implemented with regression tests (V2): status-aware EMA/warm-up and reset semantics, shared eligibility evaluator for all strategies and Random Entry, per-strategy signals tied to eligibility, corrected trailing-stop chronology, executable-entry-price/cost sizing with open-risk drawdown and position limits, conservative unresolved write-offs in win rate/gross loss, independent 3x3 entry/exit delay matrix, and per-seed matched Random Entry with strategy StopDistance sampling and unmatched-seed accounting.
- [x] Mark-to-market drawdown correction and V3 exploratory 72-hour rerun on preserved validated cache (`exploratory_72h_screening_v3`): actual MTM peak including unrealized gains is the binding 10% / 1 SOL drawdown control with entry blocking and explicit post-breach existing-position treatment (not force-liquidated; shared exits continue); regression test distinguishes MTM peak from realized-equity peak; realized vs MTM reporting remains separate; trend/breakout remain negative in every cell, Volume Momentum only 5 trades/cell not evidence; Random Entry 1,000 seeds/cell matched-only (26/27 cells 1000 matched, 1 unmatched recorded); no promotion; classification **insufficient evidence for formal acceptance**; evidence bundle explicitly records `screening_code_commit` (`d736841`), `evidence_generation_commit` (`d736841`), `evidence_bundle_build_base_commit` (`2a38848`), `evidence_bundle_update_commit` (`6560410`), and `current_repository_head` at refresh (`50a28a3`), with provenance correction commit `9d29076`, regenerated verified manifest hashes, preserved original report provenance, and V2/V3 comparison; 109 tests + Ruff + compileall pass.
- [x] Background 48-hour extension materializer recovery and validation: allow retry of an incomplete phase window that fills all existing gaps while preserving fail-closed rejection of unrelated discontiguous windows; regression test added. The three DNS-failed hours (`2026-12-08_06`, `_08`, `_09`) were recovered, all three passed `zstd -t`, the 48-hour phase manifest/metadata verify 48/48 archives, and fresh independent materialization accounting confirms `cumulative_research_hours=120`, span 120 contiguous (`2026-12-05_06`–`2026-12-10_05`), `within_cap=true` (max 240), four completed phases, and zero failed archives. In a separate validation root (`experiments/stage1_phase_48h_extension/`), all 48 extension hours were independently normalized (47,181,777 raw lines; 0 malformed; 27 GB normalized), migration/pool reconstruction completed for 48/48 hours (1,482 migrations, 160 complete-gate accepts), quarantine/duplicates aggregates were generated (9,653,575 quarantined; 3,415 canonical duplicate extra rows), and deterministic resumable streaming/partitioned candle generation was implemented (48/48 hour reports; 1m 490,516,960 rows, 5m 98,100,819, 15m 32,698,077; all interval validations passed), followed by summary/verify (48/48 archives; 341/341 artifacts; 29/29 baseline preserved) and a fresh separate-root deterministic repeat (196/196 `stage1_v1_2` files semantically identical with 144 candle artifacts byte-identical, 152/152 pre-stream snapshot artifacts unchanged, 146/146 preserved `stage1_v1_1` files semantically identical). Compact evidence bundle: `evidence/stage1_v1_2_extension/`. **Blocker for approval only:** hours `2026-12-09_19` and `2026-12-09_20` contain genuine extreme pool-count anomalies (423,798 and 287,281 unique accepted WSOL PumpSwap pools versus 2,541 in `2026-12-09_18`; staging metadata pool counts are 423,799 and 287,283 including non-accepted pools; extension pool universe 724,670 versus 31,917 in the approved 72-hour phase). Diagnostic investigation (`docs/EXTENSION_ANOMALY_INVESTIGATION.md`) confirmed the pool cardinality is already present in the raw Shrine `pool` field rather than introduced by extraction/dedup, concentrated in the `2026-12-09` burst; an on-chain spot check matched real PumpSwap AMM pool accounts and successful transactions at the recorded blocks, and a deterministic systematic evenly spaced sample of 1,000 burst pools (500 sorted staging pool labels per anomaly hour; not random or statistically representative) found 1,000/1,000 existing accounts owned by the PumpSwap AMM program (`evidence/extension_anomaly_investigation/`), but that sample does not establish correctness of the full burst population and Shrine/provider clarification for all 708,683 burst pools remains unresolved before accepting the full population. No pools were dropped to fit memory. The 674,159 `same_identity_different_payload` rows are separate non-accepted-lane identity-key collisions with zero `PUMPSWAP:buy`/`sell` conflicts and do not explain the pool burst. The extension **technically validated** but remains **NOT VALIDATED as approved coverage**, cumulative 120-hour coverage is **not approved**, and it is not folded into prior approved 48h/72h evidence or the 72h exploratory screening. Independent re-verification of the existing 72-hour phase also passed (72/72 archives; 510/510 revised summary artifacts; 0 failures).
- [x] Raw materialization of the next 48-hour phase (`2026-12-10_06`–`2026-12-12_05`): retry recovered the 13 DNS-failed hours, all 13 newly downloaded archives pass `zstd -t`, phase manifest/metadata verify 48/48 archives with zero failures, cumulative raw accounting is 168 contiguous hours (`2026-12-05_06`–`2026-12-12_05`, within cap), and `phase_2026-12-10_06_48h.json` was written. This is **raw materialization only**; the new phase has not been normalized/validated/approved and cumulative 168-hour coverage remains **not approved**.
- [x] Independent read-only review of the extension evidence bundle: all 18 bundle manifest hashes/sizes, 29/29 baseline artifact hashes, frozen manifest SHA-256, accounting/determinism/status consistency, and git diff scope verified; compileall, Ruff (`All checks passed!`), and pytest (`111 passed in 5.94s`) reproduced. Extension pipeline execution artifacts and deterministic repeat were produced in this workspace and hash-verified, not independently re-executed end-to-end by the reviewer. Minor narrative caveats corrected/noted (accepted-vs-staging pool counts in this plan; `quarantine_analysis.json` finding text percentage vs authoritative aggregate fields) without changing hashes or accounting. External provenance attestation recorded at `docs/EXTENSION_PROVENANCE_ATTESTATION.md`; transparent documentation correction preserving the original report at `docs/QUARANTINE_ANALYSIS_CORRECTION.md`.
- [ ] Extension independent review acceptance and coverage approval (technical validation, deterministic repeat, and evidence bundle complete; approval blocked pending provider clarification for the full burst pool population) — extension remains **NOT VALIDATED as approved coverage**.
- [ ] Next robustness gate (120h) and subsequent daily expansion to the 240-hour maximum — **on hold / not justified** after V3 review-corrected exploratory results; explicit decision required, no automatic expansion.
- [ ] Daily 24-hour expansion through the 240-hour maximum.
- [ ] Final Stage 1 audit and 10-day sample-size feasibility gate.

## 7. Explicit stop condition

Formal Stage 2/3 strategy development, optimization, Stage 4 reserve-based
execution work beyond the exploratory screening scope, paper deployment, VPS
changes, and live-trading modifications remain blocked until Stage 1.1
corrections, progressive 48/72-hour and daily validations through the 240-hour
maximum (or the recorded feasibility gate outcome), and the final Stage 1 audit
are complete and approved. The 72-hour exploratory screening explicitly
requested for the revised progressive plan is permitted only after the 72-hour
data-quality checks pass (now passed), uses the preserved early-window
Train-equivalent data, does not consume final Validation/Test, and cannot be
represented as formal acceptance proof. All formal strategy configs remain
draft and disabled; explicit exploratory assumptions live separately in
`config/exploratory_72h.yaml`. The corrected mark-to-market-enforced V3
72-hour exploratory screening produced no promotable strategy; 120h robustness
validation and further expansion are on hold and require an explicit decision
after review and independent validation of any expanded materialization window.

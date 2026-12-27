# Stage 1 — Data Foundation Plan

Status: **implemented and verified on materialized sample hours; full-history
expansion pending review/decision**

Stage 1 must pass before Stage 2 survival analysis or Stage 3 strategy work
begins. No strategy optimization belongs in this stage.

## 1. Deliverables

| Deliverable | Location | Status |
|---|---|---|
| Reproducible raw archive fetch / preservation flow | `src/memecoin_research/data/fetch.py` | Implemented; manifest URL provenance recorded |
| Data Contract | `docs/DATA_CONTRACT.md` | Finalized `stage1_v1` schema and policies |
| Normalization pipeline | `src/memecoin_research/data/normalize.py` | Implemented, tested on samples + synthetic cases |
| Archive validation + manifest | `src/memecoin_research/data/validate.py`, `data/metadata/manifest.json` | Implemented; 4 raw archives verify |
| Migration/createPool/BUY analysis | `src/memecoin_research/data/migrations.py` | Implemented, tested, reports generated |
| Validated 1m/5m/15m candle generator | `src/memecoin_research/data/candles.py` | Implemented for both sample hours, tested |
| Coverage and missing-data report | `src/memecoin_research/data/coverage.py`, `data/reports/coverage.json` | Implemented; index/404 materialization gaps reported |
| Duplicate/reorg report | `scripts/run_stage1.py`, `data/reports/duplicates_reorg.json` | Generated for both sample hours |
| Quarantine report | `scripts/run_stage1.py`, `data/reports/quarantine.json` | Generated for both sample hours |
| Source reconciliation report | `src/memecoin_research/data/reconcile.py`, `data/reports/<hour>.reconciliation.json` | Generated for both sample hours |
| Reproducible Stage 1 CLI | `scripts/run_stage1.py` | Implemented: verify/normalize/migrations/reconcile/candles/audit/coverage/summary/all |
| Automated tests | `tests/` | 36 tests covering invariants, artifacts, determinism, coverage |

## 2. Commands

```bash
# from /home/mdev/Programming/memecoin_research
uv sync
uv run pytest
uv run ruff check .

# verify raw manifest + summary artifact hashes
uv run python scripts/run_stage1.py verify

# run individual stages for selected hours
uv run python scripts/run_stage1.py normalize --hours 2026-12-05_12 2026-12-20_12
uv run python scripts/run_stage1.py migrations --hours 2026-12-05_12 2026-12-20_12
uv run python scripts/run_stage1.py reconcile --hours 2026-12-05_12 2026-12-20_12
uv run python scripts/run_stage1.py candles --hours 2026-12-05_12 2026-12-20_12
uv run python scripts/run_stage1.py audit --hours 2026-12-05_12 2026-12-20_12
uv run python scripts/run_stage1.py coverage --hours 2026-12-05_12 2026-12-20_12
uv run python scripts/run_stage1.py summary --hours 2026-12-05_12 2026-12-20_12

# complete pipeline for discovered raw Shrine hours
uv run python scripts/run_stage1.py all
```

## 3. Sample verification evidence

Verified raw archives (preserved under `data/raw/` and in manifest):

| Provider | Hour | Bytes | SHA-256 |
|---|---|---:|---|
| Shrine | `2026-12-05_12` | 230,342,254 | `22cf3d36be13141134d7fd7f622fe5fd2f204a647ef0598a46e16dea388f7f09` |
| Shrine | `2026-12-20_12` | 267,336,592 | `a7cc0ad632f65a08fb678ccbdf4c077aab6add77397525644b5a07a926ea1fc4` |
| PumpAPI | `2026-12-05_12` | 545,187,738 | `3f021d067e50fc143dba6d0d5edb280e8322fe5564d33c99242e6a60030626da` |
| PumpAPI | `2026-12-20_12` | 450,750,761 | `7c4dd335406c4a37ffda2d9939be76ce72f628c1b8288a1ba6c3be3d219dbc4c` |

Normalized artifacts (deterministic, raw fields preserved, row-level quarantine
and duplicate audit retained):

| Hour | Bytes | SHA-256 | Accepted | Quarantined | Duplicates | Reorg |
|---|---:|---|---:|---:|---:|---:|
| `2026-12-05_12` | 270,907,808 | `2d23b1ce526fe01480891d93f238256a9d5b1c9b28317bdc150698b7816f087b` | 420,052 | 264,200 | 1,512 (1,494 groups) | 4 |
| `2026-12-20_12` | 307,200,780 | `2734a0a8d7102e1636ed66abab4ce72716daa03b2c35a34bfab0835f94688c78` | 498,360 | 197,852 | 196 (95 groups) | 0 |

Migration/createPool/BUY reports:

- `2026-12-05_12`: 17 migrations, 97 createPools, 293,020 canonical-unique BUY
  candidates, 640 duplicate BUY rows excluded; exact-one createPool joins 17/17;
  complete gate accepted 1.
- `2026-12-20_12`: 40 migrations, 148 createPools, 344,132 canonical-unique BUY
  candidates, 0 duplicate BUY rows excluded; exact-one createPool joins 40/40;
  complete gate accepted 1.

Candle artifacts (`stage1_candles_v1`, all intervals validated against
`valid`/`no_trade`/`missing` contract; zero `missing` rows inside covered sample
hours):

| Hour | Interval | Rows | Valid | No-trade | Bytes | SHA-256 |
|---|---|---:|---:|---:|---:|---|
| `2026-12-05_12` | 1m | 135,060 | 16,297 | 118,763 | 1,561,029 | `77ef858ec903fde6d8e11086b8a472a21fc73eb5aab13e8ccca7ba3e3b3f51ba` |
| `2026-12-05_12` | 5m | 27,012 | 7,272 | 19,740 | 721,717 | `de27c20a05c6257182ceb8b3e57470d98f11477573014d282d5c2713f0574669` |
| `2026-12-05_12` | 15m | 9,004 | 4,365 | 4,639 | 463,469 | `725c2f82bead9deb6377003fa47648238cda668fb4f679709e09404809500e09` |
| `2026-12-20_12` | 1m | 135,660 | 16,866 | 118,794 | 1,613,346 | `824cdbb1ba5b95ea2178e4788af056cf3444750a70671718d73ad89dc860341b` |
| `2026-12-20_12` | 5m | 27,132 | 7,088 | 20,044 | 729,299 | `2b60deed74664290d753e3badda32ac1f5da2c56232b9e42df03d9c848460e7d` |
| `2026-12-20_12` | 15m | 9,044 | 4,213 | 4,831 | 463,328 | `78c782b2a4d79a52781ae6efbd1659522b3b9d8c684c5a4ae8a0f15c1e38c99f` |

Reconciliation highlights (Shrine vs PumpAPI, never merged):

- `2026-12-05_12`: 420,065 normalized WSOL events compared (420,064 near,
  1 invalid-breakdown excluded/mismatch); top-level WSOL shows 121,743/420,064
  mismatches, confirming top-level quote is not normalized notional; migration
  decision mismatches 0/17; first-buy reserves: 9 explained by
  post-trade + notional, 5 unexplained.
- `2026-12-20_12`: 498,363 normalized WSOL events compared (498,363 near, 126
  excluded: 125 zero-net, 1 invalid breakdown); top-level WSOL shows
  146,733/498,361 mismatches; migration decision mismatches 0/40; first-buy
  reserves: 19 explained, 15 unexplained.

Coverage evidence (`data/reports/coverage.json`):

- Indexed hours: 2,472.
- Direct-HEAD reachable: 558 contiguous hours `2026-12-03_16`–`2026-12-26_21`.
- Indexed unreachable (non-200): 1,914 hours in three ranges
  `2026-09-14_15`–`2026-09-27_14` (312), `2026-09-27_16`–`2026-10-03_01`
  (130), `2026-10-03_08`–`2026-12-03_15` (1,472).
- Materialized: 2 hours; 556 reachable hours remain explicit `missing` (three
  ranges `2026-12-03_16`–`2026-12-05_11` 44h,
  `2026-12-05_13`–`2026-12-20_11` 359h,
  `2026-12-20_13`–`2026-12-26_21` 153h). ~173.6 GB compressed is required for
  full materialization.

Audit reports:

- `data/reports/stage1_summary.json` — consolidated status, checks, hashes,
  limitations, and linked artifacts.
- `data/reports/manifest_verification.json` — manifest hash/size verification.
- `data/reports/quarantine.json` — aggregate dispositions, reason counts,
  warnings, examples.
- `data/reports/duplicates_reorg.json` — duplicate groups/rows, signatures,
  reorg candidates, candidate duplicate exclusions.
- `data/reports/coverage.json` — index/availability/materialization gaps and
  candle missing-interval summary.

## 4. Data-quality invariants requiring tests

All checked in `tests/` (36 tests passing):

- [x] Canonical deduplication occurs before migration, `createPool`, and trade
      candidate collections.
- [x] Deduplication never uses signature alone.
- [x] Re-emitted events cannot re-enter candidate collections.
- [x] First eligible post-migration BUY selection uses archive stream order;
      timestamps are used independently for latency/deadline checks.
- [x] Timestamp order and stream order disagreement is detected and reported.
- [x] Same-transaction instruction ordering is validated when present;
      ambiguous same-transaction relationships are quarantined.
- [x] Migration enrichment requires exactly one unambiguous matching
      `createPool`; missing/ambiguous joins and missing reserves are rejected.
- [x] PumpSwap WSOL notional is normalized from trader-side breakdown fields;
      raw and normalized values are both preserved.
- [x] Non-WSOL, zero-net, and invalid breakdowns are classified explicitly.
- [x] Top-level Shrine quote amount is never silently used as PumpAPI-equivalent
      strategy notional.
- [x] Empty-signature statistics count each row exactly once.
- [x] ORCA/METEORA records are quarantined from the PumpSwap research lane.
- [x] RAYDIUM is classified by protocol/action rather than blanket-discarded.
- [x] Shrine vs PumpAPI comparison reports snapshot conventions and unexplained
      mismatches rather than forcing parity.
- [x] 1m candles are gap-free only where data is present; `missing` intervals
      are never filled.
- [x] 5m/15m candles are derived only from validated 1m data with UTC alignment.
- [x] Repeated processing of the same raw inputs produces identical normalized
      data and reports.
- [x] Existing raw archive is never overwritten with different bytes; manifest
      conflicts are rejected.

## 5. Acceptance criteria

Stage 1 acceptance evidence:

- [x] Raw data is reproducible and traced to source (manifest + preserved raw
      archives with hashes).
- [x] Archive integrity is verified (`verify` passes for 4 archives + 20 summary
      artifacts).
- [x] Missing intervals are identified (archived 404 ranges, 556 reachable
      unmaterialized hours, candle report validation fields).
- [x] Duplicate and reorg handling is deterministic (`duplicates_reorg.json`,
      tests).
- [x] Suspicious records are excluded from valid candles and visibly
      quarantined (`quarantine.json`, row-level normalized dispositions).
- [x] Candle generation is reproducible and no-look-ahead (deterministic tests;
      chain-timestamp boundary tests).
- [x] Reconciliation with PumpAPI covers selected samples and separates known
      snapshot/convention differences from unexplained mismatches.
- [x] Full test suite (`uv run pytest`) and lint (`uv run ruff check .`) pass.
- [ ] Full accessible-history expansion (558 reachable hours, ~173.6 GB) —
      pending storage/operational decision; pipeline is streaming and requires
      no code changes to add verified hours.

## 6. Explicit stop condition

Do not proceed to Stage 2 until Stage 1 reports and acceptance evidence have
been reviewed and approved, and the full-history expansion decision (if
required before Stage 2) is recorded. Stage 2/3 strategy code remains
unimplemented and all strategy configs remain disabled/draft.

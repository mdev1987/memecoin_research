# memecoin_research

Independent, research-first project for evaluating latency-insensitive Solana
memecoin strategies:

1. Trend Following + Pullback
2. Breakout + Retest
3. Volume + Momentum

The project starts with **Stage 1 (Data Foundation)**. Strategy implementation
and parameter optimization are intentionally out of scope until Stage 1 passes.

## Hard boundaries

- Historical research, reproducible backtesting, validation, and paper forward
  testing only.
- No wallet management, private-key handling, transaction signing, transaction
  broadcasting, or live trading.
- Shrine Replay is the primary historical source. PumpAPI is used only for
  reconciliation/comparison and is never silently merged with Shrine.
- No strategy may rely on sub-second execution. Required entry-latency
  scenarios are 0.5, 2, 5, and 10 seconds, with realistic exit delays and costs.
- Raw archives are immutable, hash-verified, and never overwritten.

## Current status

- **Stage 1.1 Data Contract corrections are implemented and verified on the
  materialized sample hours** `2026-12-05_12` and `2026-12-20_12`, with
  corrected artifacts and reports regenerated and compared against the frozen
  baseline.
  Corrected outputs use versioned locations (`stage1_v1_1`), while the frozen
  Stage 1 `stage1_v1` baseline remains untouched at `data/baseline/stage1_v1/`
  and at the original `data/reports/`, `data/normalized/`, and `data/candles/`
  paths.
- The corrected contract preserves actual and virtual reserves independently,
  individual PumpSwap breakdown swaps with canonical ordering
  (`block -> txIndex -> ixIndex -> innerIndex -> breakdown_index`), separate
  pool and trader execution prices, deterministic reorg/conflict quarantine,
  quarantine/invalid-event -> `missing` candle propagation, and fail-closed
  migration/createPool/BUY candidates.
- Corrected pipeline outputs cover manifest verification, normalization,
  duplicate/reorg/identity-conflict diagnostics, migration/createPool/BUY
  analysis, PumpAPI reconciliation without merging, validated 1m/5m/15m
  candles, coverage/missing-interval reporting, quarantine reports, and a
  deterministic summary. The frozen baseline comparison is documented in
  `docs/STAGE1_PLAN.md`.
- **Revised phase-continuous candle/coverage contract (`stage1_v1_2`)** is
  implemented while the pre-review `stage1_v1_1` candles/reports and
  normalized/audit artifacts remain preserved. Revisions add phase-level
  continuous candles over the complete phase pool universe, first-observed-hour
  coverage through phase end, creation boundaries, cross-hour canonical/swap
  deduplication, carry/EMA persistence across hour boundaries, generalized
  unlocalized-quarantine coverage (`unlocalized_quarantine_event`, never
  `localTimestamp`), ghost-WSOL-pool prevention, a deterministic phase report,
  and cumulative research-hour validation recorded in separate phase manifests.
- **Historical scope is capped at 10 consecutive days (240 hours)** and is
  materialized progressively in 24-hour increments. The materializer enforces
  one contiguous historical research window (no gaps) as well as the 240
  unique-hour cap, reconstructs verified hours from both completed and
  interrupted phase manifests with fail-closed integrity checks, requires
  explicit manifest/metadata schema versions and mandatory requested-window
  fields, validates declared phase request windows, rejects path traversal
  while supporting the configured `data/raw/shrine` HDD symlink, and checks
  metadata start/end-hour and window consistency. Revised
  `stage1_v1_2` 24-hour revalidation (14,857-pool phase universe, 13,315,772 1m
  rows, all interval validations passed, 174/174 revised artifacts verified,
  contiguous 24/240 cap `within_cap=true`, deterministic repeat) and reviewed
  materializer corrections are recorded in `docs/STAGE1_PLAN.md`; a compact
  evidence bundle is at `evidence/stage1_v1_2_24h/` (updated with mandatory
  schema/request-window validation and 82-test verification). 48-hour validation remains
  blocked pending approval of the corrected 24-hour evidence, then 72-hour and
  daily expansion to 240 hours and final Stage 1 audit. All 556 remaining
  reachable Shrine hours are not downloaded.
  Raw replay data lives on `/mnt/HDD/Shrine_Replay_ZST/` and
  `/mnt/HDD/PumpAPI_Replay_Zst/` via worktree symlinks. The saved coverage
  snapshot still records 2,472 indexed hours and 558 directly reachable
  contiguous hours (`2026-12-03_16`–`2026-12-26_21`; 1,914 non-200) as source
  availability evidence; hours outside the selected materialized window remain
  explicit `missing`, never fabricated.
- **10-day sample-size feasibility gate:** minimum sample requirements are not
  reduced. If the maximum 10-day dataset cannot support the Stage 2
  population targets or the unchanged Validation/Final Test minimums, the
  result is classified as `insufficient evidence`. A 10-day Test period
  (~2 days) also carries an explicit market-regime coverage limitation.
- Stage 2 onward is not implemented and remains blocked until Stage 1 reports,
  the revised 24-hour review approval, progressive 48/72-hour validation, the
  240-hour maximum, and the final Stage 1 audit are reviewed/approved.
- Cost fields that require Stage 1/4 calibration remain `null`; all strategy
  configs remain draft and disabled.

## Quick start

```bash
cd /home/mdev/Programming/memecoin_research
uv sync
uv run pytest
uv run ruff check .

# verify manifest and summary artifact hashes
uv run python scripts/run_stage1.py verify

# run complete corrected pipeline for discovered raw Shrine hours
uv run python scripts/run_stage1.py all

# or stage-by-stage for selected hours
uv run python scripts/run_stage1.py all --hours 2026-12-05_12 2026-12-20_12

# materialize a progressive phase (example: first 24 consecutive hours)
uv run python scripts/materialize_stage1.py --start-hour 2026-12-05_00 --hours 24
```

## Key artifacts

- `data/metadata/manifest.json` — raw archive provenance (URL, retrieval time,
  size, SHA-256); `data/metadata/coverage/` — saved Shrine index, availability,
  and coverage snapshot evidence.
- `data/baseline/stage1_v1/` — frozen Stage 1 `stage1_v1` baseline reports,
  metadata, and hashes; original `data/reports/`, `data/normalized/`,
  `data/candles/` remain preserved.
- `data/normalized/stage1_v1_1/<hour>.jsonl.zst` — corrected row-level
  normalized Shrine events with raw references, individual swaps, reserves,
  prices, dispositions, quarantine reasons, and normalization/trade views.
- `data/candles/stage1_v1_1/<hour>.{1m,5m,15m}.jsonl.zst` — preserved
  pre-review validated candles.
- `data/candles/stage1_v1_2/<hour>.{1m,5m,15m}.jsonl.zst` — revised
  phase-continuous UTC candles with `valid` / `no_trade` / `missing` status,
  creation/first-observed coverage, carry/EMA persistence across hours,
  missing propagation, and 5m/15m derived only from 1m.
- `data/reports/stage1_v1_1/<hour>.{normalize,migrations,reconciliation}.json`
  plus preserved pre-review candles, consolidated `quarantine.json`,
  `duplicates_reorg.json`, baseline comparison evidence, and sample
  `stage1_summary.json`.
- `data/reports/stage1_v1_2/<hour>.candles.json`, `coverage.json`,
  `manifest_verification.json`, `stage1_summary.json`, phase report
  `phase_candles_<start>_<end>_<count>h.json`, and phase-candle comparison
  evidence.
- `data/metadata/phase_manifests/` and `data/metadata/materialization/` —
  separate phase provenance with cumulative unique research-hour validation
  (240-hour cap) and separate diagnostic-scope tracking; frozen
  `data/metadata/manifest.json` remains byte-identical.

## Layout

```text
config/                  Draft data, strategy, execution, and risk settings
data/                    Local-only raw, normalized, candle, metadata, and report artifacts
docs/                    Project plan, data contract, and Stage 1 checklist
scripts/run_stage1.py    Reproducible Stage 1 pipeline CLI
src/memecoin_research/
  data/                  Stage 1 fetch, io, validate, normalize, migrations, candles, coverage, reconcile
  features/              Stage 3+ feature modules (not implemented)
  strategies/            Stage 3+ independent strategy modules (not implemented)
  survival/              Stage 2 token survival analysis (not implemented)
  execution/             Stage 4 reserve-based execution simulator (not implemented)
  risk/                  Stage 5 risk and position sizing (not implemented)
  backtest/              Stage 3+ engine, metrics, benchmark (not implemented)
  validation/            Stage 6+ chronological split, bootstrap, reports
  paper/                 Stage 8 paper forward-test harness (not implemented)
tests/                   Automated regression and invariant tests
experiments/             Local experiment records
```

## Stage sequence

| Stage | Scope | Status |
|---|---|---|
| 1 | Data foundation, validation, candles, coverage, reconciliation | Stage 1.1 corrections and revised phase-continuous candles implemented; revised 24-hour validation passed pending review; 48/72-hour -> 240-hour phases blocked |
| 2 | Token survival analysis | Not started (blocked by Stage 1 approval and 10-day feasibility gate) |
| 3 | Strategy implementations and Random Entry baseline | Blocked by Stage 1 |
| 4 | Reserve-based execution simulation and latency testing | Not started |
| 5 | Risk management | Not started |
| 6 | Chronological validation and strategy freeze | Not started |
| 7 | Frozen out-of-sample test | Not started |
| 8 | Paper forward test | Not started |

See `docs/PROJECT_PLAN.md` (Revision 2, 2026-12-27, maximum 10 consecutive
days / 240 hours; archived Revision 1 at
`docs/archive/PROJECT_PLAN_v1_approved.md`), `docs/DATA_CONTRACT.md`
(`stage1_v1_1`), and `docs/STAGE1_PLAN.md` for the corrected schema, policies,
commands, hashes, progressive materialization plan, 10-day sample-size
feasibility gate, coverage limitations, and acceptance evidence.

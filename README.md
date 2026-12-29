# memecoin_research

Independent, research-first project for evaluating latency-insensitive Solana
memecoin strategies:

1. Trend Following + Pullback
2. Breakout + Retest
3. Volume + Momentum

The project starts with **Stage 1 (Data Foundation)**. The 24-hour, 48-hour,
and 72-hour data-quality gates have passed. Under the revised progressive plan,
initial survival eligibility and exploratory strategy/Random Entry screening
are complete for the 72-hour early Train-equivalent window; all three strategy
baselines had negative net expectancy after costs and none is promoted.
Results are exploratory, not proof. Formal Stage 2/3 optimization and final
Validation/Test remain gated until the full Stage 1 dataset and 10-day
sample-size feasibility gate are approved.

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
  schema/request-window validation and 82-test verification).
- **48-hour data-quality gate passed (`2026-12-05_06`–`2026-12-07_05`):**
  48/48 raw archives verified, cumulative research hours `48/240`
  (`research_window_contiguous=true`, `within_hour_limit=true`,
  `within_cap=true`, zero incomplete/failed phases or failed archives),
  23,842-pool phase universe, 48/48 `stage1_v1_2` candle reports passed with
  phase-continuous carry, 342/342 revised artifacts verified, 29/29 frozen
  baseline artifacts preserved, 48-hour `stage1_v1_1` comparison explained,
  deterministic repeat matched, and 82 tests + Ruff + compileall passed.
  Evidence bundle: `evidence/stage1_v1_2_48h/` (compact copy at
  `data/reports/stage1_v1_2/phase_48h/`).
- **72-hour data-quality gate passed (`2026-12-05_06`–`2026-12-08_05`):**
  72/72 raw archives verified, cumulative research hours `72/240`
  (`research_window_contiguous=true`, `within_hour_limit=true`,
  `within_cap=true`, zero incomplete/failed phases or failed archives),
  31,917-pool phase universe, 72/72 `stage1_v1_2` candle reports passed,
  510/510 revised artifacts verified, 29/29 frozen baseline preserved,
  72-hour `stage1_v1_1` comparison explained, deterministic repeat matched,
  96 tests + Ruff + compileall passed. Evidence bundle:
  `evidence/stage1_v1_2_72h/` (compact copy at
  `data/reports/stage1_v1_2/phase_72h/`).
- **Exploratory 72-hour screening completed (early Train-equivalent window):**
  Initial Survival Analysis: 2,165 migrated tokens, 1,733 valid tokens
  (>=300 target passed), 2,136 warm-up-sufficient tokens (>=200 target passed);
  alive at 30m/60m/240m = 470/337/165. Strategy screening with actual-reserve
  execution, identical 10 SOL portfolio / 2 open positions / 0.2 SOL max order /
  0.25% risk / 10% drawdown rules, 2s/5s/10s delays, fees/slippage, partial
  fills and failed-exit handling: all three strategies had negative net
  expectancy (Trend Pullback -0.00541 to -0.00549 SOL/trade, 184–186 trades;
  Breakout Retest -0.00759 to -0.00796 SOL, 92–98 trades; Volume Momentum
  -0.0329 to -0.0331 SOL, 6 trades). Random Entry (1,000 seeds per
  strategy/delay; 257,940 eligible pool-minutes) had negative mean expectancy
  in every benchmark; Trend Pullback was less negative than random
  (percentile ~0.81) but still unprofitable, Breakout Retest was ~random
  (0.46–0.49), and Volume Momentum was worse (0.03–0.05). Classification:
  **insufficient evidence for formal acceptance; no strategy promoted**.
  Evidence bundle: `evidence/exploratory_72h_screening/` (compact copy at
  `data/reports/stage1_v1_2/phase_72h_exploratory/`). All 556 remaining
  reachable Shrine hours are not downloaded.
  Raw replay data lives on `/mnt/HDD/Shrine_Replay_ZST/` and
  `/mnt/HDD/PumpAPI_Replay_Zst/` via worktree symlinks. The saved coverage
  snapshot still records 2,472 indexed hours and 558 directly reachable
  contiguous hours (`2026-12-03_16`–`2026-12-26_21`; 1,914 non-200) as source
  availability evidence; hours outside the selected materialized window remain
  explicit `missing`, never fabricated.
- **Revised progressive plan:** 48h = data-quality gate; 72h = data-quality
  checks, initial Token Survival Analysis eligibility, then exploratory
  screening of Trend Following + Pullback, Breakout + Retest, Volume + Momentum,
  and Random Entry under identical universe/costs/sizing/risk/exit rules,
  2s/5s/10s execution delays, failed/partial-order handling, and comparison
  against Random Entry; 120h = robustness check; 168h = extended validation;
  240h maximum = formal evaluation if necessary. 72h screening is exploratory,
  not proof. The final 10-day split
  remains 60% Train (Days 1–6), 20% Validation (Days 7–8), 20% final Test
  (Days 9–10), preserving Validation/Test from premature use.
- **10-day sample-size feasibility gate:** minimum sample requirements are not
  reduced. If the maximum 10-day dataset cannot support the Stage 2
  population targets or the unchanged Validation/Final Test minimums, the
  result is classified as `insufficient evidence`. A 10-day Test period
  (~2 days) also carries an explicit market-regime coverage limitation.
- Formal Stage 2/3 implementation, optimization, paper/live testing, and VPS
  deployment remain blocked until the full Stage 1 dataset and 10-day
  feasibility gate are complete/approved. The newer user-authorized progressive
  plan permits initial survival eligibility and exploratory screening only
  after the 72-hour data-quality checks pass (now passed); results do not
  replace formal Validation/Test and never weaken minimum sample thresholds (`>=300` valid
  tokens, `>=200` with sufficient warm-up, `>=200` Validation signals per
  strategy, `>=200` completed final Test trades, `>=30` independent final Test
  token clusters; otherwise **insufficient evidence**).
- Cost fields that require Stage 1/4 calibration remain `null`; all formal
  strategy configs remain draft and disabled until exploratory/frozen settings
  are documented separately.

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

# prepare compact exploratory market cache and run 72h exploratory screening
uv run python scripts/prepare_exploratory_72h.py --root experiments/stage1_phase_72h --jobs 6
uv run python scripts/run_exploratory_72h.py --root experiments/stage1_phase_72h --config config/exploratory_72h.yaml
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
  features/              Completed-candle trend/volume/momentum/volatility features
  strategies/            Deterministic exploratory strategy signal modules
  survival/              Initial survival eligibility classification (exploratory 72h)
  execution/             Reserve-based execution simulator, costs, latency helpers
  risk/                  Position sizing and realized-drawdown portfolio controls
  backtest/              Engine, metrics, Random Entry benchmark, SQLite market store
  validation/            Chronological split, cluster bootstrap, exploratory reports
  paper/                 Stage 8 paper forward-test harness (not implemented)
tests/                   Automated regression and invariant tests
experiments/             Local experiment records
```

## Stage sequence

| Stage | Scope | Status |
|---|---|---|
| 1 | Data foundation, validation, candles, coverage, reconciliation | 24h, 48h, and 72h data-quality validation passed with evidence bundles (72/240 contiguous); 96h-240h pending |
| 2 | Token survival analysis | Initial 72h eligibility completed (2,165 tokens, 1,733 valid, 2,136 warm-up); formal Stage 2 blocked by full Stage 1 / 10-day feasibility gate |
| 3 | Strategy implementations and Random Entry baseline | Exploratory 72h screening completed (all three strategies negative net expectancy; Random Entry benchmark complete; no promotion); formal implementation/optimization blocked; formal configs remain draft |
| 4 | Reserve-based execution simulation and latency testing | Exploratory reserve-based execution using actual pre-trade reserves and configured costs tested at 2s/5s/10s; formal Stage 4 pending |
| 5 | Risk management | Exploratory screening enforced plan sizing, max open positions, max order, min liquidity, drawdown limits; formal Stage 5 pending |
| 6 | Chronological validation and strategy freeze | Not started; final 10-day 60/20/20 split preserved |
| 7 | Frozen out-of-sample test | Not started; final Test untouched |
| 8 | Paper forward test | Not started |

See `docs/PROJECT_PLAN.md` (Revision 2, 2026-12-27, maximum 10 consecutive
days / 240 hours; archived Revision 1 at
`docs/archive/PROJECT_PLAN_v1_approved.md`), `docs/DATA_CONTRACT.md`
(`stage1_v1_1`), and `docs/STAGE1_PLAN.md` for the corrected schema, policies,
commands, hashes, progressive materialization plan, 10-day sample-size
feasibility gate, coverage limitations, and acceptance evidence.

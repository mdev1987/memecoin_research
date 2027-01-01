# memecoin_research

Independent, research-first project for evaluating latency-insensitive Solana
memecoin strategies:

1. Trend Following + Pullback
2. Breakout + Retest
3. Volume + Momentum

The project starts with **Stage 1 (Data Foundation)**. The 24-hour, 48-hour,
and 72-hour data-quality gates have passed. Under the revised progressive plan,
initial survival eligibility and mark-to-market-corrected exploratory
strategy/Random Entry screening are complete for the 72-hour early
Train-equivalent window under `exploratory_72h_screening_v3`; V2 results are
superseded for risk-control purposes. No strategy is promoted. Trend Pullback
and Breakout Retest had negative net expectancy after costs in every delay
cell, while Volume Momentum produced only 5 trades per cell with a positive
point estimate far below the unchanged sample thresholds. Results are
exploratory, not proof. Formal Stage 2/3 optimization, 120-hour expansion, and
final Validation/Test remain gated/on hold until review and the full Stage 1
dataset and 10-day sample-size feasibility gate are approved.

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
- **Mark-to-market-corrected exploratory 72-hour screening completed (early
  Train-equivalent window, `exploratory_72h_screening_v3`):** V2 results are
  superseded for risk-control purposes. The binding 10% / 1 SOL drawdown
  control now uses continuously marked-to-market portfolio equity and the
  actual MTM equity peak including unrealized gains, blocking/latching new
  entries on breach; existing open positions are not force-liquidated and
  follow shared exits while subsequent entries are rejected. Realized and MTM
  drawdown remain reported separately (metrics matched risk-observed MTM
  within `1e-13` SOL across all 27 cells), and a regression test distinguishes
  the MTM peak from the realized-equity peak. Screening ran from clean code
  commit `d736841`; the corrected bundle explicitly records
  `screening_code_commit` and `evidence_generation_commit` (`d736841`),
  `evidence_bundle_build_base_commit` (`2a38848`),
  `evidence_bundle_update_commit` (`6560410`), and `current_repository_head`
  at provenance refresh (`50a28a3`), with provenance correction commit
  `9d29076`, regenerated verified manifest hashes, preserved original report
  provenance, and `comparison_vs_v2.json`. Inputs are unchanged from V2: Initial Survival
  Analysis 2,165 migrated tokens, 1,733 valid tokens (`>=300` passed), 587
  warm-up-sufficient (`>=200` passed), alive at 30m/60m/240m = 470/337/165;
  shared eligibility 227,989 pool-minutes across 346 tokens; signals Trend
  Pullback 10,095, Breakout Retest 380, Volume Momentum 30. Strategy screening
  uses actual-reserve execution, identical 10 SOL portfolio / 2 open positions
  / 0.2 SOL max order / 0.25% risk / MTM drawdown and reserve rules,
  executable-entry-price/MTM-equity sizing, non-retroactive 5m trailing stops,
  fees/slippage, partial fills, conservative unresolved write-offs, and an
  independent 3x3 matrix of 2s/5s/10s entry/exit delays. Trend Pullback and
  Breakout Retest had negative net expectancy in every delay cell (Trend
  `-0.007596` to `-0.007241` SOL/trade, 113–116 trades, max MTM DD
  `0.8828–0.9023` SOL; Breakout `-0.007769` to `-0.007087` SOL, 69–82 trades,
  max MTM `0.6885–0.7823` SOL). The V2 P1 breach (Trend entry-10s/exit-10s
  max MTM `1.0250` SOL with no block) is eliminated (`0.8828` SOL in V3);
  realized and MTM drawdowns are reported separately. Volume Momentum had
  only 5 trades/cell (`+0.000327` to `+0.000561` SOL/trade), far below
  `>=200` trades and `>=30` token clusters, so it is not evidence and is not
  promoted. Random Entry (1,000 seeds/cell; matched accepted trade counts;
  StopDistance sampled from each strategy/cell accepted Train-trade
  distribution; per-seed accounting; unmatched seeds excluded from matched
  statistics) matched all 1,000 seeds in 26/27 cells and 999/1,000 in Trend
  entry-2s/exit-10s (1 unmatched recorded). Trend was worse than 96.1–98.4% of
  matched Random Entry seeds (`0.016–0.039` percentile; random mean
  `-0.005543` to `-0.005393`), Breakout was close to random (`0.352–0.428`),
  and Volume Momentum's 5-trade point estimate exceeded random
  (`0.970–0.984`) but is underpowered. Classification: **insufficient
  evidence for formal acceptance; no strategy promoted; 120-hour expansion on
  hold / not justified pending explicit review and independent validation of
  any expanded window**. Evidence bundle: `evidence/exploratory_72h_screening/`
  (compact copy at `data/reports/stage1_v1_2/phase_72h_exploratory/`). The three previously DNS-failed hours
  (`2026-12-08_06`, `_08`, `_09`) were subsequently recovered: the extension
  phase manifest/metadata verify 48/48 archives, and fresh materialization
  accounting confirms 120 contiguous research hours
  (`2026-12-05_06`–`2026-12-10_05`, within the 240-hour cap) with all four
  phases completed and zero failed archives. A separate validation root normalized all 48 extension hours (47,181,777 raw lines, 0
  malformed, 27 GB), completed migration/pool reconstruction for 48/48 hours
  (1,482 migrations, 160 complete-gate accepts), generated quarantine/duplicates
  aggregates, and — after deterministic resumable streaming/partitioned candle
  generation was implemented — completed phase-continuous candles (48/48 hour
  reports; 1m 490,516,960 rows, 5m 98,100,819, 15m 32,698,077; all interval
  validations passed), summary/verify (48/48 archives, 341/341 artifacts, 29/29
  baseline preserved), and a fresh separate-root deterministic repeat (196/196
  `stage1_v1_2` files semantically identical, 152/152 pre-stream snapshot
  artifacts unchanged, 146/146 preserved `stage1_v1_1` files semantically
  identical). Compact evidence bundle: `evidence/stage1_v1_2_extension/`.
  The extension is **NOT VALIDATED as approved coverage**: the pool cardinality
  is already present in the raw Shrine `pool` field and concentrated in
  `2026-12-09_19`–`_20` (423,798 and 287,281 unique WSOL PumpSwap pools;
  extension pool universe 724,670 versus 31,917 in the approved 72-hour phase).
  An on-chain spot check matched real PumpSwap AMM pool accounts and successful
  transactions at the recorded blocks, and a deterministic systematic evenly
  spaced sample of 1,000 burst pools (500 sorted staging pool labels per
  anomaly hour; not random or statistically representative) found 1,000/1,000
  selected accounts existing and owned by the PumpSwap AMM program
  (`evidence/extension_anomaly_investigation/`). The sample supports ownership
  of the selected pool accounts but does not establish correctness of the full
  burst population, and provider clarification for all 708,683 pools in the
  two-hour burst union remains unresolved before accepting the full population.
  No pools were dropped to fit memory. The 674,159
  `same_identity_different_payload` rows are separate non-accepted-lane
  identity-key collisions with zero `PUMPSWAP:buy`/`sell` conflicts and do not
  explain the pool burst. Cumulative 120-hour coverage is **not approved**,
  and the extension is not folded into the approved 48h/72h evidence or this
  72-hour exploratory screening; the 120-hour robustness gate remains on hold.
  External provenance attestation: `docs/EXTENSION_PROVENANCE_ATTESTATION.md`;
  quarantine-analysis scope and narrative correction (original evidence
  preserved unchanged): `docs/QUARANTINE_ANALYSIS_CORRECTION.md`. Separately,
  the next 48-hour raw phase
  (`2026-12-10_06`–`2026-12-12_05`) has been materialized: the retry recovered
  the 13 DNS-failed hours, all 13 newly downloaded archives pass `zstd -t`,
  phase manifest/metadata verify 48/48 archives with zero failures, cumulative
  raw materialization accounting is 168 contiguous hours
  (`2026-12-05_06`–`2026-12-12_05`, within the 240-hour cap), and phase
  metadata `phase_2026-12-10_06_48h.json` is present. This new phase remains
  **raw materialization only**: it has not been normalized, validated,
  reviewed, or approved, and cumulative 168-hour coverage is **not approved**. Raw replay data
  lives on `/mnt/HDD/Shrine_Replay_ZST/` and `/mnt/HDD/PumpAPI_Replay_Zst/`
  via worktree symlinks. The saved coverage snapshot still records 2,472
  indexed hours and 558 directly reachable contiguous hours
  (`2026-12-03_16`–`2026-12-26_21`; 1,914 non-200) as source availability
  evidence; hours outside the selected materialized window remain explicit
  `missing`, never fabricated.
- **Revised progressive plan:** 48h = data-quality gate; 72h = data-quality
  checks, initial Token Survival Analysis eligibility, then exploratory
  screening of Trend Following + Pullback, Breakout + Retest, Volume + Momentum,
  and Random Entry under identical universe/costs/sizing/risk/exit rules,
  independent 2s/5s/10s entry and exit delays (3x3 matrix), failed/partial-order
  handling, and comparison against Random Entry; 120h = robustness check;
  168h = extended validation;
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
  risk/                  Position sizing and mark-to-market drawdown portfolio controls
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
| 2 | Token survival analysis | Initial 72h eligibility completed (2,165 tokens, 1,733 valid, 587 warm-up under valid-only/reset semantics); formal Stage 2 blocked by full Stage 1 / 10-day feasibility gate |
| 3 | Strategy implementations and Random Entry baseline | Mark-to-market-corrected V3 exploratory 72h screening completed (Trend/Breakout negative in every cell, Volume Momentum only 5 trades/cell not evidence; matched Random Entry benchmark with per-seed accounting; no promotion; 120h on hold); formal implementation/optimization blocked; formal configs remain draft |
| 4 | Reserve-based execution simulation and latency testing | Exploratory reserve-based execution using actual pre-trade reserves and configured costs tested on independent entry/exit 2s/5s/10s delay matrix; formal Stage 4 pending |
| 5 | Risk management | Exploratory screening enforced plan sizing, max open positions, max order, min liquidity, and binding mark-to-market 10%/1 SOL drawdown entry blocking with explicit post-breach existing-position policy; formal Stage 5 pending |
| 6 | Chronological validation and strategy freeze | Not started; final 10-day 60/20/20 split preserved |
| 7 | Frozen out-of-sample test | Not started; final Test untouched |
| 8 | Paper forward test | Not started |

See `docs/PROJECT_PLAN.md` (Revision 2, 2026-12-27, maximum 10 consecutive
days / 240 hours; archived Revision 1 at
`docs/archive/PROJECT_PLAN_v1_approved.md`), `docs/DATA_CONTRACT.md`
(`stage1_v1_1`), and `docs/STAGE1_PLAN.md` for the corrected schema, policies,
commands, hashes, progressive materialization plan, 10-day sample-size
feasibility gate, coverage limitations, and acceptance evidence.

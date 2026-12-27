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

- **Stage 1 implementation complete and verified on materialized sample hours**
  `2026-12-05_12` and `2026-12-20_12`; raw Shrine + PumpAPI archives and
  normalized data are preserved with verified hashes.
- Pipeline outputs cover manifest verification, normalization, canonical
  dedup/reorg quarantine, migration/createPool/BUY diagnostics, PumpAPI
  reconciliation, validated 1m/5m/15m candles, coverage/missing-interval
  reporting, quarantine/duplicate reports, and a deterministic summary.
- **Full accessible-history expansion is pending:** the saved Shrine coverage
  snapshot has 2,472 indexed hours, 558 directly reachable contiguous hours
  (`2026-12-03_16`–`2026-12-26_21`; 1,914 non-200), and only two reachable hours
  are materialized locally. The other 556 reachable hours require ~173.6 GB
  compressed and are reported as explicit `missing`, never fabricated.
- Stage 2 onward is not implemented and remains blocked until Stage 1 reports
  and acceptance evidence are reviewed/approved.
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

# run complete pipeline for discovered raw Shrine hours
uv run python scripts/run_stage1.py all

# or stage-by-stage for selected hours
uv run python scripts/run_stage1.py all --hours 2026-12-05_12 2026-12-20_12
```

## Key artifacts

- `data/metadata/manifest.json` — raw archive provenance (URL, retrieval time,
  size, SHA-256); `data/metadata/coverage/` — saved Shrine index, availability,
  and coverage snapshot evidence.
- `data/normalized/<hour>.jsonl.zst` — row-level normalized Shrine events with
  raw references, dispositions, quarantine reasons, normalization, and trade
  view.
- `data/candles/<hour>.{1m,5m,15m}.jsonl.zst` — validated UTC candles with
  `valid` / `no_trade` / `missing` status; 5m/15m derived only from 1m.
- `data/reports/<hour>.{normalize,migrations,reconciliation,candles}.json` and
  consolidated `manifest_verification.json`, `coverage.json`,
  `quarantine.json`, `duplicates_reorg.json`, and `stage1_summary.json`.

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
| 1 | Data foundation, validation, candles, coverage, reconciliation | Implemented; sample-verified, full-history expansion pending review |
| 2 | Token survival analysis | Not started (blocked by Stage 1 approval) |
| 3 | Strategy implementations and Random Entry baseline | Blocked by Stage 1 |
| 4 | Reserve-based execution simulation and latency testing | Not started |
| 5 | Risk management | Not started |
| 6 | Chronological validation and strategy freeze | Not started |
| 7 | Frozen out-of-sample test | Not started |
| 8 | Paper forward test | Not started |

See `docs/PROJECT_PLAN.md`, `docs/DATA_CONTRACT.md`, and
`docs/STAGE1_PLAN.md` for the finalized `stage1_v1` schema, policies, commands,
hashes, coverage limitations, and acceptance evidence.

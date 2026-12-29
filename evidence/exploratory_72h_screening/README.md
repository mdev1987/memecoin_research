# Exploratory 72-hour Screening Evidence (Stage 1 / early Train-equivalent window)

- **Reviewed base commit:** `90aa435`
- **Dataset window:** `2026-12-05_06`–`2026-12-08_05` (72 hours)
- **Status:** `exploratory_only_not_formal_validation_or_test`
- **Config:** `exploratory_72h_config.yaml` (exploratory_72h_screening_v1, `exploratory_not_frozen`)
- **Data-quality gate:** 72h phase validation passed=`True` (hour_count=72); archives verified=72; normalized hours=72
- **Exploratory feasibility classification:** `insufficient_evidence_for_formal_acceptance`

## Initial Survival Analysis eligibility (exploratory, not final Stage 2 gate)

- Tokens/migrations analyzed: 2165
- Valid tokens (at least one evaluable horizon): 1733 (target >=300; passed=True)
- Warm-up sufficient tokens (>=21 completed 5m bars after migration): 2136 (target >=200)

| Horizon | Alive | Dead | Unknown | Right-censored |
|---|---:|---:|---:|---:|
| 240m | 165 | 1471 | 429 | 100 |
| 30m | 470 | 1058 | 626 | 11 |
| 60m | 337 | 1325 | 485 | 18 |

## Signal counts

- `breakout_retest`: 415
- `trend_pullback`: 11148
- `volume_momentum`: 36

## Exploratory strategy backtest results (reserve-based, identical cost/risk/exit framework)

| Strategy | Delay | Signals | Trades | Completed | Unresolved | Net expectancy SOL | Mean return | Win rate | Profit factor | Max DD SOL | Partial fills | Rejected/canceled | Avg hold s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| trend_pullback | 10s | 11148 | 186 | 186 | 0 | -0.005411 | -0.0277 | 0.0215 | 0.0839 | 1.0064 | 0 | 10962 | 979.3 |
| trend_pullback | 2s | 11148 | 184 | 184 | 0 | -0.005487 | -0.0281 | 0.0272 | 0.0775 | 1.0096 | 0 | 10964 | 993.9 |
| trend_pullback | 5s | 11148 | 184 | 184 | 0 | -0.005475 | -0.0281 | 0.0217 | 0.0785 | 1.0073 | 0 | 10964 | 994.3 |
| breakout_retest | 10s | 415 | 92 | 91 | 1 | -0.007957 | -0.0239 | 0.3297 | 0.5514 | 0.9069 | 0 | 323 | 1384.4 |
| breakout_retest | 2s | 415 | 96 | 94 | 2 | -0.007588 | -0.0237 | 0.3511 | 0.5793 | 0.8019 | 0 | 319 | 1420.6 |
| breakout_retest | 5s | 415 | 98 | 97 | 1 | -0.007846 | -0.0251 | 0.3196 | 0.5394 | 0.9005 | 0 | 317 | 1397.5 |
| volume_momentum | 10s | 36 | 6 | 6 | 0 | -0.033079 | -0.1654 | 0.5000 | 0.0225 | 0.2024 | 0 | 30 | 3051.0 |
| volume_momentum | 2s | 36 | 6 | 6 | 0 | -0.032898 | -0.1645 | 0.5000 | 0.0225 | 0.2013 | 0 | 30 | 3041.8 |
| volume_momentum | 5s | 36 | 6 | 6 | 0 | -0.032914 | -0.1646 | 0.5000 | 0.0224 | 0.2013 | 0 | 30 | 3046.7 |

## Random Entry benchmark (matched universe/trade count, identical exits/costs/latency)

| Strategy | Delay | Matched trades | Seeds | Random expectancy mean | Random median | Random p05 | Random p95 | Strategy expectancy | Percentile vs random |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| trend_pullback | 10s | 186 | 1000 | -0.008229 | -0.007973 | -0.013679 | -0.003866 | -0.005411 | 0.8100 |
| trend_pullback | 2s | 184 | 1000 | -0.008179 | -0.007853 | -0.013853 | -0.003892 | -0.005487 | 0.8080 |
| trend_pullback | 5s | 184 | 1000 | -0.008291 | -0.008087 | -0.013598 | -0.003975 | -0.005475 | 0.8120 |
| breakout_retest | 10s | 92 | 1000 | -0.008320 | -0.007482 | -0.015673 | -0.002595 | -0.007957 | 0.4620 |
| breakout_retest | 2s | 96 | 1000 | -0.008288 | -0.007436 | -0.016506 | -0.002804 | -0.007588 | 0.4890 |
| breakout_retest | 5s | 98 | 1000 | -0.008293 | -0.007376 | -0.016156 | -0.003031 | -0.007846 | 0.4640 |
| volume_momentum | 10s | 6 | 1000 | -0.008088 | -0.005383 | -0.027324 | 0.005706 | -0.033079 | 0.0460 |
| volume_momentum | 2s | 6 | 1000 | -0.007444 | -0.005394 | -0.024840 | 0.006079 | -0.032898 | 0.0440 |
| volume_momentum | 5s | 6 | 1000 | -0.007232 | -0.005475 | -0.022572 | 0.005939 | -0.032914 | 0.0280 |

## Limitations

- 72-hour window is far below the 240-hour maximum and lies in early Train-equivalent time only.
- Initial Survival Analysis is an eligibility check, not the formal 10-day Stage 2 gate.
- Exploratory screening does not touch final Validation/Test and cannot prove strategy performance.
- Minimum thresholds remain unchanged; formal acceptance requires full Stage 1 and 10-day feasibility.
- Reserve-based execution uses actual pre-trade reserves and explicit conservative fee/slippage assumptions.
- Unresolvable/failed exits are conservatively written off to zero remaining value.

Full local analysis artifacts remain under `experiments/stage1_phase_72h/analysis/exploratory_72h/`; compact copies under `data/reports/stage1_v1_2/phase_72h_exploratory/`. Raw multi-gigabyte artifacts are not included.

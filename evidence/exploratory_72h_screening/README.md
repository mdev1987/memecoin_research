# Exploratory 72-hour Screening Evidence (Stage 1 / early Train-equivalent window)

- **Reviewed base commit:** `1319389` (review corrections applied in the evidence commit containing this bundle)
- **Dataset window:** `2026-12-05_06`–`2026-12-08_05` (72 hours)
- **Status:** `exploratory_only_not_formal_validation_or_test`
- **Config:** `exploratory_72h_config.yaml` (exploratory_72h_screening_v2, `exploratory_not_frozen`)
- **Data-quality gate:** 72h phase validation passed=`True` (hour_count=72); archives verified=72; normalized hours=72
- **Exploratory feasibility classification:** `insufficient_evidence_for_formal_acceptance`

## Initial Survival Analysis eligibility (exploratory, not final Stage 2 gate)

- Tokens/migrations analyzed: 2165
- Valid tokens (at least one evaluable horizon): 1733 (target >=300; passed=True)
- Warm-up sufficient tokens (>=21 valid completed 5m observations after migration; no_trade holds EMA without counting; missing resets and requires 21 fresh valid observations): 587 (target >=200)

| Horizon | Alive | Dead | Unknown | Right-censored |
|---|---:|---:|---:|---:|
| 30m | 470 | 1058 | 626 | 11 |
| 60m | 337 | 1325 | 485 | 18 |
| 240m | 165 | 1471 | 429 | 100 |

## Shared eligibility and corrected review semantics

- Shared eligibility policy: liquidity >= 10.0 SOL, rolling 30m valid swap notional >= 1.0 SOL, complete non-missing 30m coverage, 21 valid completed 5m observations after migration; policy `shared_all_strategies_and_random_entry`.
- Eligible pool-minutes universe: 227989 across 346/2165 migrated tokens.
- Status-aware EMA: `valid` updates and counts, `no_trade` carries prior close/holds EMA without advancing warm-up, `missing`/gaps reset EMA and require 21 fresh valid observations.
- Entry and exit delay matrix is independent 3x3: entry delays [2.0, 5.0, 10.0] seconds x exit delays [2.0, 5.0, 10.0] seconds (cell keys `entry_<d>s_exit_<d>s`).
- Risk model sizes from expected executable entry price and costs; drawdown check reserves worst-case open exposure; True.
- Trailing stop from a completed 5m candle becomes active only for 1m bars starting at/after that 5m candle close (no retroactive same-candle application).
- Unresolved exits are written off conservatively to zero remaining value, included in gross loss and win-rate denominator, and remain separately visible.
- **StopDistance definition:** StopDistance is stop distance as a fraction of entry price: (entry_price - initial_stop_price) / entry_price
- Random Entry uses the same shared eligibility universe, matches each strategy/cell accepted trade count per seed, samples StopDistance from that strategy/cell accepted Train-data trade distribution, and reports selected opportunities / valid signals / accepted / closed / unresolved per seed. Mismatched seeds are recorded but excluded from matched benchmark summaries.

## Signal counts

- `trend_pullback`: 10095
- `breakout_retest`: 380
- `volume_momentum`: 30

## Exploratory strategy backtest results (reserve-based, identical cost/risk/exit framework)

| Strategy | Entry delay | Exit delay | Signals | Trades | Completed | Unresolved | Net expectancy SOL | Mean return | Win rate | Profit factor | Max MTM DD SOL | Max realized DD SOL | Partial fills | Rejected/canceled | Avg hold s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| trend_pullback | 10s | 10s | 10095 | 152 | 151 | 1 | -0.006461 | -0.0302 | 0.0263 | 0.0839 | 1.0250 | 0.9821 | 0 | 9943 | 1286.3 |
| trend_pullback | 10s | 2s | 10095 | 150 | 150 | 0 | -0.005814 | -0.0276 | 0.0200 | 0.0628 | 0.9131 | 0.8721 | 0 | 9945 | 1089.4 |
| trend_pullback | 10s | 5s | 10095 | 152 | 152 | 0 | -0.005713 | -0.0274 | 0.0263 | 0.0921 | 0.9117 | 0.8683 | 0 | 9943 | 1105.8 |
| trend_pullback | 2s | 10s | 10095 | 122 | 122 | 0 | -0.007458 | -0.0361 | 0.0246 | 0.0861 | 0.9556 | 0.9098 | 0 | 9973 | 1019.0 |
| trend_pullback | 2s | 2s | 10095 | 120 | 120 | 0 | -0.007364 | -0.0347 | 0.0250 | 0.0858 | 0.9257 | 0.8837 | 0 | 9975 | 1023.0 |
| trend_pullback | 2s | 5s | 10095 | 121 | 121 | 0 | -0.007565 | -0.0368 | 0.0248 | 0.0824 | 0.9592 | 0.9154 | 0 | 9974 | 1019.2 |
| trend_pullback | 5s | 10s | 10095 | 121 | 121 | 0 | -0.007455 | -0.0361 | 0.0248 | 0.0914 | 0.9447 | 0.9021 | 0 | 9974 | 1021.0 |
| trend_pullback | 5s | 2s | 10095 | 118 | 118 | 0 | -0.007511 | -0.0353 | 0.0169 | 0.0563 | 0.9245 | 0.8863 | 0 | 9977 | 1005.5 |
| trend_pullback | 5s | 5s | 10095 | 121 | 121 | 0 | -0.007549 | -0.0368 | 0.0248 | 0.0870 | 0.9540 | 0.9134 | 0 | 9974 | 1016.3 |
| breakout_retest | 10s | 10s | 380 | 77 | 76 | 1 | -0.005997 | -0.0087 | 0.3117 | 0.6254 | 0.7624 | 0.7344 | 0 | 303 | 1464.9 |
| breakout_retest | 10s | 2s | 380 | 71 | 70 | 1 | -0.007155 | -0.0175 | 0.3099 | 0.5784 | 0.7809 | 0.7535 | 0 | 309 | 1441.4 |
| breakout_retest | 10s | 5s | 380 | 76 | 75 | 1 | -0.005944 | -0.0082 | 0.3158 | 0.6269 | 0.7823 | 0.7549 | 0 | 304 | 1473.3 |
| breakout_retest | 2s | 10s | 380 | 84 | 82 | 2 | -0.007734 | -0.0172 | 0.3333 | 0.5447 | 0.7512 | 0.6908 | 0 | 296 | 1507.3 |
| breakout_retest | 2s | 2s | 380 | 84 | 82 | 2 | -0.007661 | -0.0182 | 0.3333 | 0.5482 | 0.7389 | 0.6748 | 0 | 296 | 1510.6 |
| breakout_retest | 2s | 5s | 380 | 82 | 80 | 2 | -0.007615 | -0.0175 | 0.3293 | 0.5454 | 0.7226 | 0.6595 | 0 | 298 | 1508.8 |
| breakout_retest | 5s | 10s | 380 | 84 | 83 | 1 | -0.006113 | -0.0094 | 0.3214 | 0.6059 | 0.7656 | 0.7103 | 0 | 296 | 1466.1 |
| breakout_retest | 5s | 2s | 380 | 84 | 83 | 1 | -0.006557 | -0.0127 | 0.3095 | 0.5843 | 0.7674 | 0.7148 | 0 | 296 | 1464.0 |
| breakout_retest | 5s | 5s | 380 | 83 | 82 | 1 | -0.006187 | -0.0098 | 0.3133 | 0.6008 | 0.7785 | 0.7270 | 0 | 297 | 1474.9 |
| volume_momentum | 10s | 10s | 30 | 5 | 5 | 0 | 0.000345 | 0.0017 | 0.6000 | 1.6061 | 0.0114 | 0.0026 | 0 | 25 | 3613.0 |
| volume_momentum | 10s | 2s | 30 | 5 | 5 | 0 | 0.000327 | 0.0016 | 0.6000 | 1.5647 | 0.0115 | 0.0027 | 0 | 25 | 3603.2 |
| volume_momentum | 10s | 5s | 30 | 5 | 5 | 0 | 0.000327 | 0.0016 | 0.6000 | 1.5651 | 0.0115 | 0.0027 | 0 | 25 | 3606.0 |
| volume_momentum | 2s | 10s | 30 | 5 | 5 | 0 | 0.000560 | 0.0028 | 0.6000 | 2.5835 | 0.0115 | 0.0016 | 0 | 25 | 3612.8 |
| volume_momentum | 2s | 2s | 30 | 5 | 5 | 0 | 0.000561 | 0.0028 | 0.6000 | 2.6210 | 0.0115 | 0.0015 | 0 | 25 | 3602.8 |
| volume_momentum | 2s | 5s | 30 | 5 | 5 | 0 | 0.000561 | 0.0028 | 0.6000 | 2.6210 | 0.0115 | 0.0015 | 0 | 25 | 3606.2 |
| volume_momentum | 5s | 10s | 30 | 5 | 5 | 0 | 0.000550 | 0.0027 | 0.6000 | 2.5103 | 0.0115 | 0.0016 | 0 | 25 | 3612.6 |
| volume_momentum | 5s | 2s | 30 | 5 | 5 | 0 | 0.000551 | 0.0028 | 0.6000 | 2.5452 | 0.0115 | 0.0016 | 0 | 25 | 3602.6 |
| volume_momentum | 5s | 5s | 30 | 5 | 5 | 0 | 0.000543 | 0.0027 | 0.6000 | 2.4917 | 0.0115 | 0.0016 | 0 | 25 | 3608.0 |

## Random Entry benchmark (matched universe/trade count, identical exits/costs/latency)

Matched-only statistics: unmatched seeds are recorded per seed in `exploratory_72h_report.json` and excluded from matched distributions.

| Strategy | Entry delay | Exit delay | Target trades | Seeds | Matched seeds | Unmatched seeds | Random expectancy mean | Random median | Random p05 | Random p95 | Strategy expectancy | Percentile vs random |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| trend_pullback | 10s | 10s | 152 | 1000 | 997 | 3 | -0.004857 | -0.004869 | -0.006038 | -0.003729 | -0.006461 | 0.0030 |
| trend_pullback | 10s | 2s | 150 | 1000 | 998 | 2 | -0.004883 | -0.004917 | -0.006052 | -0.003702 | -0.005814 | 0.1022 |
| trend_pullback | 10s | 5s | 152 | 1000 | 993 | 7 | -0.004844 | -0.004888 | -0.005994 | -0.003671 | -0.005713 | 0.1098 |
| trend_pullback | 2s | 10s | 122 | 1000 | 1000 | 0 | -0.005456 | -0.005524 | -0.007016 | -0.003782 | -0.007458 | 0.0220 |
| trend_pullback | 2s | 2s | 120 | 1000 | 1000 | 0 | -0.005522 | -0.005594 | -0.007043 | -0.003877 | -0.007364 | 0.0210 |
| trend_pullback | 2s | 5s | 121 | 1000 | 1000 | 0 | -0.005513 | -0.005561 | -0.007047 | -0.003870 | -0.007565 | 0.0180 |
| trend_pullback | 5s | 10s | 121 | 1000 | 1000 | 0 | -0.005529 | -0.005657 | -0.007127 | -0.003795 | -0.007455 | 0.0230 |
| trend_pullback | 5s | 2s | 118 | 1000 | 1000 | 0 | -0.005493 | -0.005566 | -0.007120 | -0.003828 | -0.007511 | 0.0300 |
| trend_pullback | 5s | 5s | 121 | 1000 | 1000 | 0 | -0.005544 | -0.005583 | -0.007042 | -0.003834 | -0.007549 | 0.0190 |
| breakout_retest | 10s | 10s | 77 | 1000 | 1000 | 0 | -0.006742 | -0.006663 | -0.010781 | -0.002889 | -0.005997 | 0.6130 |
| breakout_retest | 10s | 2s | 71 | 1000 | 1000 | 0 | -0.006875 | -0.006899 | -0.011216 | -0.002517 | -0.007155 | 0.4590 |
| breakout_retest | 10s | 5s | 76 | 1000 | 1000 | 0 | -0.006826 | -0.006733 | -0.010841 | -0.003053 | -0.005944 | 0.6230 |
| breakout_retest | 2s | 10s | 84 | 1000 | 1000 | 0 | -0.006641 | -0.006688 | -0.010169 | -0.002910 | -0.007734 | 0.3300 |
| breakout_retest | 2s | 2s | 84 | 1000 | 1000 | 0 | -0.006662 | -0.006775 | -0.010114 | -0.002909 | -0.007661 | 0.3480 |
| breakout_retest | 2s | 5s | 82 | 1000 | 1000 | 0 | -0.006682 | -0.006726 | -0.010384 | -0.002828 | -0.007615 | 0.3590 |
| breakout_retest | 5s | 10s | 84 | 1000 | 1000 | 0 | -0.006744 | -0.006821 | -0.010118 | -0.002992 | -0.006113 | 0.6310 |
| breakout_retest | 5s | 2s | 84 | 1000 | 1000 | 0 | -0.006683 | -0.006769 | -0.010139 | -0.002827 | -0.006557 | 0.5500 |
| breakout_retest | 5s | 5s | 83 | 1000 | 1000 | 0 | -0.006737 | -0.006782 | -0.010340 | -0.003178 | -0.006187 | 0.5950 |
| volume_momentum | 10s | 10s | 5 | 1000 | 1000 | 0 | -0.006761 | -0.004711 | -0.026252 | -0.001422 | 0.000345 | 0.9760 |
| volume_momentum | 10s | 2s | 5 | 1000 | 1000 | 0 | -0.006222 | -0.004727 | -0.017485 | -0.001384 | 0.000327 | 0.9780 |
| volume_momentum | 10s | 5s | 5 | 1000 | 1000 | 0 | -0.006566 | -0.004683 | -0.024503 | -0.001184 | 0.000327 | 0.9730 |
| volume_momentum | 2s | 10s | 5 | 1000 | 1000 | 0 | -0.006707 | -0.004629 | -0.027394 | -0.001357 | 0.000560 | 0.9800 |
| volume_momentum | 2s | 2s | 5 | 1000 | 1000 | 0 | -0.006222 | -0.004678 | -0.019194 | -0.001349 | 0.000561 | 0.9760 |
| volume_momentum | 2s | 5s | 5 | 1000 | 1000 | 0 | -0.006159 | -0.004603 | -0.018149 | -0.001476 | 0.000561 | 0.9820 |
| volume_momentum | 5s | 10s | 5 | 1000 | 1000 | 0 | -0.006257 | -0.004663 | -0.023432 | -0.000873 | 0.000550 | 0.9700 |
| volume_momentum | 5s | 2s | 5 | 1000 | 1000 | 0 | -0.006351 | -0.004644 | -0.023041 | -0.001752 | 0.000551 | 0.9820 |
| volume_momentum | 5s | 5s | 5 | 1000 | 1000 | 0 | -0.006431 | -0.004703 | -0.023731 | -0.001664 | 0.000543 | 0.9840 |

## Limitations

- 72-hour window is far below the 240-hour maximum and lies in early Train-equivalent time only.
- Initial Survival Analysis is an eligibility check, not the formal 10-day Stage 2 gate.
- Exploratory screening does not touch final Validation/Test and cannot prove strategy performance.
- Minimum thresholds remain unchanged; formal acceptance requires full Stage 1 and 10-day feasibility.
- Reserve-based execution uses actual pre-trade reserves and explicit conservative fee/slippage assumptions.
- Unresolvable/failed exits are conservatively written off to zero remaining value.

Full local analysis artifacts remain under `experiments/stage1_phase_72h/analysis/exploratory_72h/`; compact copies under `data/reports/stage1_v1_2/phase_72h_exploratory/`. Raw multi-gigabyte artifacts are not included.

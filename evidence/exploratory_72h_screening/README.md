# Exploratory 72-hour Screening Evidence (Stage 1 / early Train-equivalent window)

- **Screening code commit:** `d736841a72407e837208ec665f8498f279dbd134` (clean worktree; exact screening implementation/config/tests that produced the V3 results)
- **Evidence generation commit:** `d736841a72407e837208ec665f8498f279dbd134` (clean implementation and repository state that produced the V3 exploratory report/results; matches the original report provenance)
- **Evidence bundle build base commit:** `2a388487296bc71e6d299f0533aad81d0108d997` (clean repository base used to assemble the original V3 bundle; screening implementation unchanged)
- **Evidence bundle update commit:** `6560410359bd716bfe40932b9b70449a2a23b20b` (Git commit that refreshed/added the V3 bundle in repository history)
- **Current repository HEAD at provenance refresh:** `50a28a3bad175c5687747e31813ff3ddf420167a` (reviewed repo snapshot when this provenance metadata was refreshed; the corrected bundle is committed separately in the next commit)
- **Original report provenance preserved:** `exploratory_72h_report.json` is unchanged and retains its original `d736841` provenance.
- **Supersedes:** `exploratory_72h_screening_v2` / `exploratory_72h_evidence_bundle_v2` results for risk-control purposes; V2 realized-equity drawdown enforcement was incomplete and lacked mark-to-market entry blocking.
- **Dataset window:** `2026-12-05_06`–`2026-12-08_05` (72 hours)
- **Status:** `exploratory_only_not_formal_validation_or_test`
- **Config:** `exploratory_72h_config.yaml` (exploratory_72h_screening_v3, `exploratory_not_frozen`)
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

## Shared eligibility and review-corrected risk semantics

- Shared eligibility policy: liquidity >= 10.0 SOL, rolling 30m valid swap notional >= 1.0 SOL, complete non-missing 30m coverage, 21 valid completed 5m observations after migration; policy `shared_all_strategies_and_random_entry`.
- Eligible pool-minutes universe: 227989 across 346/2165 migrated tokens.
- Status-aware EMA: `valid` updates and counts, `no_trade` carries prior close/holds EMA without advancing warm-up, `missing`/gaps reset EMA and require 21 fresh valid observations.
- Entry and exit delay matrix is independent 3x3: entry delays [2.0, 5.0, 10.0] seconds x exit delays [2.0, 5.0, 10.0] seconds (cell keys `entry_<d>s_exit_<d>s`).
- **Binding risk-control metric:** mark-to-market portfolio equity marked continuously at every 1m close/cash-flow event, with actual equity peak including unrealized gains. New entries are blocked as soon as MTM drawdown from that peak reaches either the 10% or 1 SOL approved limit (latched `blocked_by_drawdown=true`).
- **Existing positions after breach:** not force-liquidated; existing open positions continue to follow shared exits while all subsequent entries are blocked.
- Position sizing uses expected executable entry price, current MTM portfolio equity, and round-trip costs; a conservative worst-case open-position reserve and max-open-position check remain additional entry guards.
- Metrics report realized and mark-to-market drawdown separately; the engine also reports peak equity and risk-controller-observed MTM/realized drawdowns.
- Trailing stop from a completed 5m candle becomes active only for 1m bars starting at/after that 5m candle close (no retroactive same-candle application).
- Unresolved exits are written off conservatively to zero remaining value, included in gross loss and win-rate denominator, and remain separately visible.
- **StopDistance definition:** StopDistance is stop distance as a fraction of entry price: (entry_price - initial_stop_price) / entry_price
- Random Entry uses the same shared eligibility universe, matches each strategy/cell accepted trade count per seed, samples StopDistance from that strategy/cell accepted Train-data trade distribution, and reports selected opportunities / valid signals / accepted / closed / unresolved per seed. Mismatched seeds are recorded but excluded from matched benchmark summaries.

## Signal counts

- `trend_pullback`: 10095
- `breakout_retest`: 380
- `volume_momentum`: 30

## Exploratory strategy backtest results (reserve-based, identical cost/risk/exit framework)

| Strategy | Entry delay | Exit delay | Signals | Trades | Completed | Unresolved | Net expectancy SOL | Mean return | Win rate | Profit factor | Max MTM DD SOL | Max realized DD SOL | Risk-seen MTM DD SOL | Blocked by drawdown | Partial fills | Rejected/canceled | Avg hold s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| trend_pullback | 10s | 10s | 10095 | 116 | 116 | 0 | -0.007241 | -0.0331 | 0.0172 | 0.0631 | 0.8828 | 0.8399 | 0.8828 | false | 0 | 9979 | 971.6 |
| trend_pullback | 10s | 2s | 10095 | 116 | 116 | 0 | -0.007285 | -0.0333 | 0.0172 | 0.0625 | 0.8861 | 0.8451 | 0.8861 | false | 0 | 9979 | 963.8 |
| trend_pullback | 10s | 5s | 10095 | 116 | 116 | 0 | -0.007258 | -0.0332 | 0.0172 | 0.0627 | 0.8853 | 0.8419 | 0.8853 | false | 0 | 9979 | 967.0 |
| trend_pullback | 2s | 10s | 10095 | 114 | 114 | 0 | -0.007450 | -0.0347 | 0.0175 | 0.0618 | 0.8951 | 0.8493 | 0.8951 | false | 0 | 9981 | 1008.3 |
| trend_pullback | 2s | 2s | 10095 | 113 | 113 | 0 | -0.007596 | -0.0356 | 0.0177 | 0.0590 | 0.9004 | 0.8584 | 0.9004 | false | 0 | 9982 | 1005.2 |
| trend_pullback | 2s | 5s | 10095 | 114 | 114 | 0 | -0.007524 | -0.0352 | 0.0175 | 0.0583 | 0.9016 | 0.8578 | 0.9016 | false | 0 | 9981 | 1003.6 |
| trend_pullback | 5s | 10s | 10095 | 114 | 114 | 0 | -0.007476 | -0.0349 | 0.0175 | 0.0614 | 0.8948 | 0.8523 | 0.8948 | false | 0 | 9981 | 1005.5 |
| trend_pullback | 5s | 2s | 10095 | 114 | 114 | 0 | -0.007580 | -0.0356 | 0.0175 | 0.0577 | 0.9023 | 0.8642 | 0.9023 | false | 0 | 9981 | 997.7 |
| trend_pullback | 5s | 5s | 10095 | 114 | 114 | 0 | -0.007549 | -0.0354 | 0.0175 | 0.0580 | 0.9012 | 0.8606 | 0.9012 | false | 0 | 9981 | 1000.7 |
| breakout_retest | 10s | 10s | 380 | 70 | 69 | 1 | -0.007087 | -0.0132 | 0.3143 | 0.5820 | 0.7624 | 0.7344 | 0.7624 | false | 0 | 310 | 1461.5 |
| breakout_retest | 10s | 2s | 380 | 69 | 68 | 1 | -0.007453 | -0.0180 | 0.3043 | 0.5661 | 0.7809 | 0.7535 | 0.7809 | false | 0 | 311 | 1467.7 |
| breakout_retest | 10s | 5s | 380 | 69 | 68 | 1 | -0.007769 | -0.0185 | 0.3043 | 0.5474 | 0.7823 | 0.7549 | 0.7823 | false | 0 | 311 | 1471.1 |
| breakout_retest | 2s | 10s | 380 | 82 | 80 | 2 | -0.007115 | -0.0132 | 0.3415 | 0.5720 | 0.6885 | 0.6281 | 0.6885 | false | 0 | 298 | 1500.9 |
| breakout_retest | 2s | 2s | 380 | 82 | 80 | 2 | -0.007276 | -0.0157 | 0.3415 | 0.5674 | 0.6918 | 0.6276 | 0.6918 | false | 0 | 298 | 1515.9 |
| breakout_retest | 2s | 5s | 380 | 80 | 78 | 2 | -0.007239 | -0.0141 | 0.3375 | 0.5645 | 0.7108 | 0.6477 | 0.7108 | false | 0 | 300 | 1527.8 |
| breakout_retest | 5s | 10s | 380 | 74 | 73 | 1 | -0.007516 | -0.0140 | 0.3108 | 0.5525 | 0.7622 | 0.7068 | 0.7622 | false | 0 | 306 | 1503.3 |
| breakout_retest | 5s | 2s | 380 | 74 | 73 | 1 | -0.007351 | -0.0139 | 0.3108 | 0.5603 | 0.7674 | 0.7148 | 0.7674 | false | 0 | 306 | 1495.5 |
| breakout_retest | 5s | 5s | 380 | 74 | 73 | 1 | -0.007719 | -0.0165 | 0.2973 | 0.5397 | 0.7786 | 0.7270 | 0.7786 | false | 0 | 306 | 1499.7 |
| volume_momentum | 10s | 10s | 30 | 5 | 5 | 0 | 0.000345 | 0.0017 | 0.6000 | 1.6061 | 0.0114 | 0.0026 | 0.0114 | false | 0 | 25 | 3613.0 |
| volume_momentum | 10s | 2s | 30 | 5 | 5 | 0 | 0.000327 | 0.0016 | 0.6000 | 1.5647 | 0.0115 | 0.0027 | 0.0115 | false | 0 | 25 | 3603.2 |
| volume_momentum | 10s | 5s | 30 | 5 | 5 | 0 | 0.000327 | 0.0016 | 0.6000 | 1.5651 | 0.0115 | 0.0027 | 0.0115 | false | 0 | 25 | 3606.0 |
| volume_momentum | 2s | 10s | 30 | 5 | 5 | 0 | 0.000560 | 0.0028 | 0.6000 | 2.5835 | 0.0115 | 0.0016 | 0.0115 | false | 0 | 25 | 3612.8 |
| volume_momentum | 2s | 2s | 30 | 5 | 5 | 0 | 0.000561 | 0.0028 | 0.6000 | 2.6210 | 0.0115 | 0.0015 | 0.0115 | false | 0 | 25 | 3602.8 |
| volume_momentum | 2s | 5s | 30 | 5 | 5 | 0 | 0.000561 | 0.0028 | 0.6000 | 2.6210 | 0.0115 | 0.0015 | 0.0115 | false | 0 | 25 | 3606.2 |
| volume_momentum | 5s | 10s | 30 | 5 | 5 | 0 | 0.000550 | 0.0027 | 0.6000 | 2.5103 | 0.0115 | 0.0016 | 0.0115 | false | 0 | 25 | 3612.6 |
| volume_momentum | 5s | 2s | 30 | 5 | 5 | 0 | 0.000551 | 0.0028 | 0.6000 | 2.5452 | 0.0115 | 0.0016 | 0.0115 | false | 0 | 25 | 3602.6 |
| volume_momentum | 5s | 5s | 30 | 5 | 5 | 0 | 0.000543 | 0.0027 | 0.6000 | 2.4917 | 0.0115 | 0.0016 | 0.0115 | false | 0 | 25 | 3608.0 |

## Comparison vs superseded V2 screening

Full per-cell deltas, rejection-reason deltas, sizing distributions, and trade-set accounting are in `comparison_vs_v2.json`. V2 is superseded for risk-control purposes; inputs (72h dataset, signals, survival eligibility) are unchanged.

| Strategy | Accepted trades V2 | Accepted trades V3 | Expectancy V2 (SOL) | Expectancy V3 (SOL) | Max MTM DD V2 (SOL) | Max MTM DD V3 (SOL) | Max realized DD V2 (SOL) | Max realized DD V3 (SOL) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| trend_pullback | 118–152 | 113–116 | -0.007565 to -0.005713 | -0.007596 to -0.007241 | 0.9117 to 1.0250 | 0.8828 to 0.9023 | 0.8683 to 0.9821 | 0.8399 to 0.8642 |
| breakout_retest | 71–84 | 69–82 | -0.007734 to -0.005944 | -0.007769 to -0.007087 | 0.7226 to 0.7823 | 0.6885 to 0.7823 | 0.6595 to 0.7549 | 0.6276 to 0.7549 |
| volume_momentum | 5–5 | 5–5 | 0.000327 to 0.000561 | 0.000327 to 0.000561 | 0.0114 to 0.0115 | 0.0114 to 0.0115 | 0.0015 to 0.0027 | 0.0015 to 0.0027 |

- Signals are byte-for-byte equivalent by count (Trend Pullback 10095, Breakout Retest 380, Volume Momentum 30); the change affects risk control, acceptance, sizing, and downstream Random Entry matching only.
- Delay sensitivity is preserved in direction in every strategy/cell; see the full 27-cell result table and `comparison_vs_v2.json` for per-cell deltas.

## Random Entry benchmark (matched universe/trade count, identical exits/costs/latency)

Matched-only statistics: unmatched seeds are recorded per seed in `exploratory_72h_report.json` and excluded from matched distributions.

| Strategy | Entry delay | Exit delay | Target trades | Seeds | Matched seeds | Unmatched seeds | Blocked seeds | Random expectancy mean | Random median | Random p05 | Random p95 | Strategy expectancy | Percentile vs random |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| trend_pullback | 10s | 10s | 116 | 1000 | 1000 | 0 | 0 | -0.005438 | -0.005554 | -0.007019 | -0.003720 | -0.007241 | 0.0390 |
| trend_pullback | 10s | 2s | 116 | 1000 | 1000 | 0 | 0 | -0.005393 | -0.005495 | -0.006784 | -0.003764 | -0.007285 | 0.0190 |
| trend_pullback | 10s | 5s | 116 | 1000 | 1000 | 0 | 0 | -0.005420 | -0.005484 | -0.006833 | -0.003816 | -0.007258 | 0.0280 |
| trend_pullback | 2s | 10s | 114 | 1000 | 999 | 1 | 0 | -0.005543 | -0.005627 | -0.007125 | -0.003762 | -0.007450 | 0.0270 |
| trend_pullback | 2s | 2s | 113 | 1000 | 1000 | 0 | 0 | -0.005497 | -0.005595 | -0.007063 | -0.003749 | -0.007596 | 0.0220 |
| trend_pullback | 2s | 5s | 114 | 1000 | 1000 | 0 | 0 | -0.005506 | -0.005601 | -0.007080 | -0.003765 | -0.007524 | 0.0240 |
| trend_pullback | 5s | 10s | 114 | 1000 | 1000 | 0 | 0 | -0.005532 | -0.005679 | -0.007059 | -0.003799 | -0.007476 | 0.0280 |
| trend_pullback | 5s | 2s | 114 | 1000 | 1000 | 0 | 0 | -0.005481 | -0.005579 | -0.006976 | -0.003765 | -0.007580 | 0.0160 |
| trend_pullback | 5s | 5s | 114 | 1000 | 1000 | 0 | 0 | -0.005519 | -0.005593 | -0.007041 | -0.003773 | -0.007549 | 0.0250 |
| breakout_retest | 10s | 10s | 70 | 1000 | 1000 | 0 | 0 | -0.006656 | -0.006604 | -0.010888 | -0.002761 | -0.007087 | 0.4140 |
| breakout_retest | 10s | 2s | 69 | 1000 | 1000 | 0 | 0 | -0.006728 | -0.006664 | -0.011021 | -0.002578 | -0.007453 | 0.3800 |
| breakout_retest | 10s | 5s | 69 | 1000 | 1000 | 0 | 0 | -0.006774 | -0.006785 | -0.010802 | -0.002769 | -0.007769 | 0.3520 |
| breakout_retest | 2s | 10s | 82 | 1000 | 1000 | 0 | 0 | -0.006499 | -0.006570 | -0.009947 | -0.002762 | -0.007115 | 0.4280 |
| breakout_retest | 2s | 2s | 82 | 1000 | 1000 | 0 | 0 | -0.006643 | -0.006857 | -0.009907 | -0.002906 | -0.007276 | 0.4280 |
| breakout_retest | 2s | 5s | 80 | 1000 | 1000 | 0 | 0 | -0.006455 | -0.006488 | -0.009964 | -0.002777 | -0.007239 | 0.3840 |
| breakout_retest | 5s | 10s | 74 | 1000 | 1000 | 0 | 0 | -0.006626 | -0.006744 | -0.010287 | -0.002756 | -0.007516 | 0.3700 |
| breakout_retest | 5s | 2s | 74 | 1000 | 1000 | 0 | 0 | -0.006694 | -0.006728 | -0.010634 | -0.002796 | -0.007351 | 0.3910 |
| breakout_retest | 5s | 5s | 74 | 1000 | 1000 | 0 | 0 | -0.006769 | -0.006738 | -0.010836 | -0.002763 | -0.007719 | 0.3540 |
| volume_momentum | 10s | 10s | 5 | 1000 | 1000 | 0 | 0 | -0.006761 | -0.004711 | -0.026252 | -0.001422 | 0.000345 | 0.9760 |
| volume_momentum | 10s | 2s | 5 | 1000 | 1000 | 0 | 0 | -0.006222 | -0.004727 | -0.017485 | -0.001384 | 0.000327 | 0.9780 |
| volume_momentum | 10s | 5s | 5 | 1000 | 1000 | 0 | 0 | -0.006566 | -0.004683 | -0.024503 | -0.001184 | 0.000327 | 0.9730 |
| volume_momentum | 2s | 10s | 5 | 1000 | 1000 | 0 | 0 | -0.006707 | -0.004629 | -0.027394 | -0.001357 | 0.000560 | 0.9800 |
| volume_momentum | 2s | 2s | 5 | 1000 | 1000 | 0 | 0 | -0.006222 | -0.004678 | -0.019194 | -0.001349 | 0.000561 | 0.9760 |
| volume_momentum | 2s | 5s | 5 | 1000 | 1000 | 0 | 0 | -0.006159 | -0.004603 | -0.018149 | -0.001476 | 0.000561 | 0.9820 |
| volume_momentum | 5s | 10s | 5 | 1000 | 1000 | 0 | 0 | -0.006257 | -0.004663 | -0.023432 | -0.000873 | 0.000550 | 0.9700 |
| volume_momentum | 5s | 2s | 5 | 1000 | 1000 | 0 | 0 | -0.006351 | -0.004644 | -0.023041 | -0.001752 | 0.000551 | 0.9820 |
| volume_momentum | 5s | 5s | 5 | 1000 | 1000 | 0 | 0 | -0.006431 | -0.004703 | -0.023731 | -0.001664 | 0.000543 | 0.9840 |

## Limitations

- 72-hour window is far below the 240-hour maximum and lies in early Train-equivalent time only.
- Initial Survival Analysis is an eligibility check, not the formal 10-day Stage 2 gate.
- Exploratory screening does not touch final Validation/Test and cannot prove strategy performance.
- Minimum thresholds remain unchanged; formal acceptance requires full Stage 1 and 10-day feasibility.
- Reserve-based execution uses actual pre-trade reserves and explicit conservative fee/slippage assumptions.
- Unresolvable/failed exits are conservatively written off to zero remaining value.

Full local analysis artifacts remain under `experiments/stage1_phase_72h/analysis/exploratory_72h/`; compact copies under `data/reports/stage1_v1_2/phase_72h_exploratory/`. Raw multi-gigabyte artifacts are not included.

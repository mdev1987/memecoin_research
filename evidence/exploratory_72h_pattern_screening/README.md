# Exploratory 72-hour Pattern Screening — Slow-Accumulation Filter

- **Date:** 2027-01-01
- **Status:** `exploratory_only_not_formal_validation_or_test`
- **Window:** `2026-12-05_06`–`2026-12-08_05` (72 hours; early Train-equivalent time)
- **Verdict:** No robust, scalable, delay-insensitive strategy was established in
  the approved 72-hour exploratory window. The candidate filter below has a
  positive in-sample prototype result and beats matched Random Entry benchmarks,
  but the result is small-sample, top-pool-concentrated, capacity-sensitive,
  threshold-fragile, and only delay-stable inside a narrow regime. No strategy
  was selected, approved, promoted, or frozen.
- **Config:** `config/exploratory_72h.yaml` (unchanged; `exploratory_not_frozen`)
  — SHA-256 `50e7add3fcb5b8204b414e9f3c557de12a2dbefcd3e4bcdf2112028d2c9157d3`
- **Reproduction script:**
  `evidence/exploratory_72h_pattern_screening/reproduce_pattern_screening.py`
  — SHA-256 `cad2dd8e49029a97ddc8032811f6664f7bd06264d443467163c70a1c255eb3a1`
- **Results artifact:**
  `evidence/exploratory_72h_pattern_screening/pattern_screening_results.json`
  — SHA-256 `aac529fe7fd445ccebb05677fde8e9fa51dc732ee889513d1983d9c086b0c85f`

## Approval boundaries preserved

- Formal Stage 2/3 strategy work and strategy promotion remain gated by full
  Stage 1 acceptance; this screening is exploratory only.
- Final Validation/Test partitions (60/20/20 chronological split) were not
  consumed, touched, or redefined; the 72h window predates and is not part of
  formal Validation/Test evidence.
- Frozen thresholds, survival gates, and validation sample thresholds were not
  changed.
- Extension evidence status is unchanged: cumulative 120h coverage is **not
  approved**; 168h remains raw materialization only; Shrine/provider
  clarification requirements remain in force.
- Raw, normalized, and candle data were not modified. The input is the existing
  local ignored analysis cache
  `experiments/stage1_phase_72h/analysis/exploratory_72h/market.sqlite` (4.0 GB)
  plus `experiments/stage1_phase_72h/analysis/exploratory_72h/migrations.json`
  (SHA-256 `f684df323996fc673ff0c4aae120b66e40b0e5965146d12d703d10326c210447`).
- Missing/no-trade/warm-up/quarantine/canonical-order and execution-price
  separation semantics were used through the existing shared eligibility
  evaluator, market store, and backtest engine; none were redefined.

## Reproduce

```bash
cd /home/mdev/Programming/memecoin_research
.venv/bin/python evidence/exploratory_72h_pattern_screening/reproduce_pattern_screening.py \
  > evidence/exploratory_72h_pattern_screening/pattern_screening_results.json
```

Optional faster smoke run without the random benchmarks / grids:

```bash
.venv/bin/python evidence/exploratory_72h_pattern_screening/reproduce_pattern_screening.py \
  --skip-random --skip-grids
```

## Pattern definition

All features use completed 5-minute bars and the shared eligible pool-minute
universe (`227,989` eligible pool-minutes across `346` pools). No feature uses
future data.

| Feature | Definition |
|---|---|
| `r12` | Close-to-close return over the last 12 completed 5m bars = **60 minutes** |
| `nvalid24` | Count of `valid` 5m bars in the last 24 completed bars = **120 minutes** |
| `bf24` | `buy_volume_sol / (buy_volume_sol + sell_volume_sol)` over the last 24 completed 5m bars = **120 minutes** |
| `age_h` | Hours since the pool's migration timestamp |

- **Base filter:** `r12` in `[0.01, 0.08]`, `nvalid24 >= 22`, `bf24 > 0.55`.
- **Candidate filter:** base filter plus `age_h >= 18` and `bf24 >= 0.60`.
- **Prototype signal/exit assumptions (exploratory, not frozen):** signal at a
  completed 5m bar close; stop reference = `-15%` from that close (used for
  sizing and initial stop); trailing stop `2.0 x ATR(14)` on 5m bars; time exit
  `480m`; partial take-profit disabled; entry/exit delays `2s/2s` for the
  prototype baseline; shared costs and risk controls from
  `config/exploratory_72h.yaml`.
- **Tested configurations:**
  - **Baseline:** candidate filter, crossover-only signal state (new qualification
    after a non-qualifying bar), `120m` cooldown, `max_open_positions=2`.
  - **Variant B:** candidate filter, no crossover requirement, `60m` cooldown,
    `max_open_positions=5`.
- `max_open_positions` is varied only as an exploratory sensitivity scenario
  using `EngineConfig` overrides; no repository config or risk limit was
  changed. All other cost, sizing, drawdown, and execution controls are shared.
- In the engine, `fixed15` acts mainly as position sizing because the `2.0x ATR`
  trailing stop tightens the active stop very quickly; exit-grid sensitivity is
  therefore concentrated in trailing multiplier, time exit, and partial TP.

## Record-level screening (44,831 records across 321 pools)

| Filter | Records | Pools | `f_4h` n (missing) | `f_4h` median | `f_4h` mean | `f_4h` p10 | `f_4h` `< -80%` | Pools with `>=3` `f_4h` | Equal-weight mean of pool medians | Equal-weight mean of pool means | Mean pool catastrophe rate |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Base | 5,501 | 96 | 4,928 (573) | +6.18% | +35.50% | -98.90% | 12.74% | 69 | -10.59% | -13.05% | 14.81% |
| Candidate (`age>=18, bf>=0.60`) | 2,274 | 33 | 2,077 (197) | +6.66% | +3.54% | +3.44% | 6.40% | 27 | -10.62% | -12.77% | 17.81% |

Record-level positive medians are driven by repeated qualifying bars in a small
number of pools; equal-weight pool-level averages are negative because a
substantial subset of pools has catastrophic (rug/crash) forward returns. The
record-level distribution must not be read as a broad cross-sectional edge.

## Prototype results (`entry=2s, exit=2s`, base exit grid)

| Metric | Baseline (`max_open=2`) | Variant B (`max_open=5`) |
|---|---:|---:|
| Signals | 67 | 233 |
| Accepted trades | 37 | 87 |
| Completed / unresolved | 37 / 0 | 85 / 2 |
| Pools traded | 19 | 21 |
| Win rate | 29.7% | 35.6% |
| Mean return per trade | +3.63% | +3.64% |
| Net expectancy (SOL) | +0.005354 | +0.005264 |
| Net PnL (SOL) | +0.1981 | +0.4579 |
| Profit factor | 3.195 | 1.927 |
| Max MTM / realized drawdown (SOL) | 0.0511 / 0.0158 | 0.3144 / 0.2773 |
| Blocked by drawdown | false | false |
| Top pool trade share | 21.6% | 19.5% |
| PnL excluding top 3 trades (SOL) | +0.0094 | +0.2487 |
| PnL excluding top 3 pools (SOL) | **-0.0027** | **-0.2096** |
| Day 1 / 2 / 3 PnL (SOL) | +0.0304 / +0.0645 / +0.1032 | +0.1340 / +0.0848 / +0.2391 |
| Exit reasons | stop_loss 27, time_exit 3, missing_data_exit 7 | stop_loss 55, time_exit 18, missing_data_exit 12, emergency_liquidity 2 |
| Rejections | max_open 23, entry_no_swap 6, invalidated 1 | max_open 103, drawdown_limit 29, entry_no_swap 14 |

## Robustness diagnostics

### Pool-cluster bootstrap (20,000 iterations) and concentration

- **Baseline:** naive return t-stat `1.52`; cluster-bootstrap mean return p05 /
  median / p95 = `-0.06% / +3.51% / +8.72%`, `P(mean<=0)=5.4%`; bootstrap PnL p05
  / median / p95 = `+0.0087 / +0.1906 / +0.4142` SOL, `P(PnL<=0)=4.0%`; only
  `7/19` pools are PnL-positive. Worst leave-one-pool-out removes `B7H5PtZ...`
  (remaining PnL `+0.1117` SOL), but excluding the top 3 pools makes PnL
  negative (`-0.0027` SOL).
- **Variant B:** naive return t-stat `1.55`; cluster-bootstrap mean return p05 /
  median / p95 = `-3.09% / +3.62% / +9.45%`, `P(mean<=0)=17.7%`; bootstrap PnL
  p05 / median / p95 = `-0.3122 / +0.4520 / +1.2572` SOL, `P(PnL<=0)=16.5%`;
  only `7/21` pools are PnL-positive. Worst leave-one-pool-out removes
  `8jUrjZan...` (remaining PnL `+0.2234` SOL); excluding the top 3 pools gives
  `-0.2096` SOL.

### Capacity / `max_open_positions` sensitivity

| Configuration | `max_open` | Trades | Pools | Expectancy SOL | PnL SOL | PnL ex-top-3-pools SOL | Day PnL (1/2/3) SOL |
|---|---:|---:|---:|---:|---:|---:|---|
| Baseline | 1 | 17 | 12 | +0.012660 | +0.2152 | +0.0136 | +0.0304 / +0.0665 / +0.1183 |
| Baseline | 2 | 37 | 19 | +0.005354 | +0.1981 | -0.0027 | +0.0304 / +0.0645 / +0.1032 |
| Baseline | 3 | 49 | 27 | -0.000024 | -0.0012 | -0.2018 | +0.0304 / +0.0509 / -0.0826 |
| Baseline | 4–12 | 53 | 28 | +0.000735 | +0.0389 | -0.1699 | +0.0304 / +0.0770 / -0.0685 |
| Variant B | 1 | 22 | 13 | +0.002717 | +0.0598 | -0.1160 | +0.0304 / -0.0689 / +0.0983 |
| Variant B | 2 | 44 | 20 | +0.005129 | +0.2257 | -0.1299 | +0.0589 / +0.0711 / +0.0957 |
| Variant B | 4 | 73 | 21 | +0.005705 | +0.4164 | -0.1727 | +0.1099 / +0.0594 / +0.2471 |
| Variant B | 5 | 87 | 21 | +0.005264 | +0.4579 | -0.2096 | +0.1340 / +0.0848 / +0.2391 |
| Variant B | 8–12 | 82 | 20 | +0.002307 | +0.1892 | -0.4084 | +0.1340 / -0.0176 / +0.0728 |

Increasing capacity does not scale the edge: the baseline collapses to zero /
negative expectancy at `max_open>=3`; Variant B peaks at 4–5 then deteriorates
and triggers many drawdown-limit rejections. The only configuration with
positive PnL excluding top 3 pools and all days positive is the tiny-sample
baseline `max_open=1` (17 trades), which is far below formal thresholds.

### Filter threshold sensitivity

One-at-a-time changes around the candidate filter (baseline execution,
`max_open=2`) show a narrow, non-smooth sweet spot:

- `age_min`: 12h `exp=-0.00653`; 15h `-0.00715`; **18h `+0.00535`**; 20h
  `-0.00070`; 24h `-0.01281`; 30h `-0.00277`.
- `bf_min`: 0.55 `-0.00478`; 0.58 `-0.00293`; 0.59 `+0.00059`; **0.60
  `+0.00535`**; 0.61 `+0.00936` (24 trades); 0.62 `+0.00856` (25 trades); 0.65
  `+0.00063`.
- `r12` upper bound tightening to 0.05 / 0.06 gives `+0.00028 / +0.00157`;
  widening to `[0.02,0.08]` gives 18 trades and `+0.01724`.
- `nvalid_min` 23 or 24 drops expectancy to `+0.00183` and makes day 3 negative;
  18 drops to `-0.00168`.
- `age x bf` cells away from `(18, 0.60)` are mostly negative (e.g. `age12/bf60
  -0.00653`, `age24/bf58 -0.01870`). Full table in
  `filter_threshold_sensitivity` in the JSON.

### Exit sensitivity

- The response surface is narrow. Baseline is positive mainly near trailing
  `2.0–2.5` with time exit `360–720m` and partial TP disabled; `t=240m` is near
  breakeven, `trailing=1.5` is mostly negative, and `trailing=3.0` reduces or
  turns PnL negative in several cells (e.g. baseline `t480/tr3.0 = +0.00132`
  exp vs `t480/tr2.0 = +0.00535`).
- Variant B shows the same pattern; `t120–240` and `tr=1.5/999` cells are much
  weaker or negative. Full grids are in `exit_sensitivity` in the JSON.

### Delay sensitivity

- **Baseline:** 1–60s entry delays are roughly stable (`+0.0040` to `+0.0062`
  SOL expectancy, with accepted trade count drifting from 37 to 41); 75–90s
  entry turns negative (`-0.00015`), 120s `+0.00497`, 180s `+0.00137`, 300s
  `-0.00383`. Exit delays 2–180s remain near `+0.0050` to `+0.0054`; at 300s
  expectancy drops to `+0.00116` (35 trades). The accepted set changes with
  delay because sizing/risk/entry-wait rejections interact with the signal set.
- **Variant B:** 1–60s entry `+0.0043` to `+0.0064`; 75–120s `+0.0036` to
  `+0.0019`; 180–600s drifts to `+0.0036`–`+0.0045`; 900s is negative
  (`-0.00017`) and 1200–1800s is only `+0.0010`. Exit delays 2–180s are stable
  (`+0.0052`–`+0.0055`); 300s drops to `+0.00329`.
- Thus the candidate is delay-tolerant only in the approximate `entry <= 60s`
  and `exit <= 180s` band; it is not robust to slower execution.

## Random Entry benchmarks

### Broad matched eligible Random Entry (`1000` seeds)

The engine matches each strategy's accepted trade count using eligible
opportunities and samples stop distances from the strategy's accepted trade
distribution. Unmatched seeds are counted and excluded from matched summaries.

| Benchmark | Target trades | Matched seeds | Random exp p05 / p50 / p95 / max | Candidate exp | Exp percentile | Random PnL p05 / p50 / p95 / max | Candidate PnL | PnL percentile | Catastrophe trades in random seeds |
|---|---:|---:|---|---:|---:|---|---:|---:|---:|
| Baseline | 37 | 1000 | -0.01880 / -0.00939 / +0.00143 / +0.01521 | +0.005354 | 98.5% | -0.6956 / -0.3476 / +0.0531 / +0.5626 | +0.1981 | 98.5% | 1669 |
| Variant B | 87 | 942 (58 unmatched) | -0.00909 / -0.00528 / +0.00108 / +0.01157 | +0.005264 | 99.26% | -0.7908 / -0.4597 / +0.0938 / +1.0065 | +0.4579 | 99.26% | 2624 |

### Time-matched baseline benchmark

For the 37 baseline accepted trade timestamps, each trial samples a random
eligible pool at the same timestamp with stop distance sampled from the
baseline accepted trade distribution (`1000` trials; trial trade counts vary
with engine constraints, so this is a timestamp-matched opportunity benchmark
rather than an equal-trade-count benchmark).

- Random expectancy p05 / median / p95 / max: `-0.03778 / -0.01549 / +0.00183
  / +0.02226` SOL; candidate `+0.005354` (97.2nd percentile).
- Random PnL p05 / median / p95 / max: `-0.54665 / -0.21708 / +0.01759 /
  +0.37835` SOL; candidate `+0.1981` (99.8th percentile).
- Random mean return p05 / median / p95: `-25.34% / -10.09% / +1.07%`;
  candidate `+3.63%` (97.9th percentile).

Because trial trade counts vary under engine risk/max-open constraints, the
PnL percentile above is not equal-trade-count matched; expectancy and mean
return are the more comparable diagnostics. The candidate beats random
eligible pools even when timestamps are matched, so the filter carries some
in-sample selection information. That does not rescue robustness: the economic
result remains concentrated and fragile as shown above.

## Interpretation / decision

1. The slow-accumulation pattern is the best signal-filter family tested in the
   approved 72h window: moderate positive 60-minute return, high valid-bar
   coverage, and buy-volume dominance over the last 2 hours, with token age
   `>=18h` and buy fraction `>=0.60`; it is a swing-style signal that does not
   require block-level MEV/HFT/sniper execution.
2. However, a **profitable, robust, delay-insensitive strategy was not
   established**:
   - tiny sample (`37` or `87` trades; `17` at `max_open=1`);
   - PnL is concentrated in a few pools/trades; PnL excluding top 3 pools is
     negative for both reported configurations;
   - only 7/19 and 7/21 pools are profitable, and record-level forward returns
     are negative in equal-weight pool terms with a fat crash tail;
   - filter thresholds, exit grid, and capacity are all knife-edge sensitive;
   - delay stability only holds for roughly `<=60s` entry and `<=180s` exit;
   - the pattern was selected after extensive multiple testing on the same 72h
     window, with no independent or out-of-sample confirmation.
3. Therefore no candidate is promoted or frozen, and no formal Stage 2/3 or
   Validation/Test conclusion is drawn. If pursued later, the candidate filter
   should be pre-specified and tested on approved independent data only after
   the Stage 1 / extension coverage prerequisites are satisfied.

## Limitations

- The 72h window is early Train-equivalent time and far below formal feasibility
  duration; it cannot prove strategy performance.
- Prototype exits and cooldown/crossover choices were exploratory research
  choices, not frozen Stage 3 parameters; the existing `config/exploratory_72h.yaml`
  was not modified.
- Record-level statistics over-weight pools with many persistent qualifying
  bars; pool-level statistics are more conservative and are reported alongside.
- Random Entry benchmarks use the same shared eligible universe, costs, exits,
  risk controls, and latency framework; Variant B's 58 unmatched seeds are
  excluded from matched percentiles as documented by the harness.
- The local market cache is an ignored analysis artifact, not committed source
  data; the script and this README are the reproducible artifact.

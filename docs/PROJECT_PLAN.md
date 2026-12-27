# Project Plan: Latency-Insensitive Solana Memecoin Trading Strategies

Document version: **2.0 (Revision 2)**
Revision date: **2026-12-27**
Status: **active revision**
Previous approved version: archived at `docs/archive/PROJECT_PLAN_v1_approved.md`

## Revision Date and Change History

| Version | Revision date | Summary |
| --- | --- | --- |
| 1.0 | 2026-12-05 | Initial approved project plan (archived unchanged). |
| 2.0 | 2026-12-27 | Replaced the previous long-horizon/full-accessible-history requirement with a maximum of 10 consecutive days (240 hours) materialized progressively in 24-hour increments; preserved all minimum sample requirements, statistical acceptance criteria, risk parameters, chronological partitioning by migration timestamp, and the single untouched final Test; explicitly documented the statistical limitation of a 10-day dataset and the 10-day sample-size feasibility gate. |

## 1. Project Objective

Develop, implement, backtest, and validate three independent Solana memecoin
trading strategy families:

1. **Trend Following + Pullback**
2. **Breakout + Retest**
3. **Volume + Momentum**

The primary objective is to identify a strategy that can generate positive,
repeatable net returns **without competing with high-speed trading bots or
depending on millisecond-level entry and exit execution**.

This is a research-first project. Strategies must be evaluated using historical
data, realistic execution assumptions, and paper forward testing before any
consideration of live trading.

### Core Design Principle: Latency Insensitivity

The strategies must not depend on:

- Buying immediately after a token migration.
- Entering on the first trade or first price movement.
- Detecting and reacting to market events within milliseconds.
- Buying before other automated trading systems.
- Selling faster than competing bots.
- Capturing extremely short-lived price movements.

Instead, the system should identify opportunities that remain available after a
meaningful delay. A valid strategy should:

- Wait for market confirmation before entering.
- Have a persistent entry opportunity rather than a single entry price.
- Use completed candles and market structure for decision-making.
- Tolerate delayed execution.
- Avoid relying on the initial launch pump.
- Maintain acceptable performance when entry and exit execution are delayed by
  several seconds.

**A strategy that is profitable only with sub-second execution must be rejected,
even if its zero-latency backtest looks attractive.**

## 2. Project Architecture

Separate Python project:

`/home/mdev/Programming/memecoin_research/`

Do not modify or interfere with the existing trading application, its
Migration/Paper/Live execution paths, or its existing strategy
implementations.

Use Python, `uv`, reusable and independently testable modules, reproducible
datasets and experiments, and automated unit/integration tests. No Rust is
required at this stage.

This project must not contain: wallet management, private-key handling,
transaction signing, transaction broadcasting, or live trading functionality.
Initial scope is historical research, backtesting, validation, and paper
forward testing.

Suggested structure (implemented as a scaffold; modules are populated only
when their stage begins):

```text
memecoin_research/
├── pyproject.toml
├── README.md
├── config/
│   ├── data.yaml
│   ├── strategies.yaml
│   ├── execution.yaml
│   └── risk.yaml
├── data/
│   ├── raw/
│   ├── normalized/
│   ├── candles/
│   ├── metadata/
│   └── reports/
├── src/memecoin_research/
│   ├── data/
│   │   ├── fetch.py
│   │   ├── normalize.py
│   │   ├── validate.py
│   │   ├── candles.py
│   │   └── coverage.py
│   ├── features/
│   │   ├── trend.py
│   │   ├── volume.py
│   │   ├── momentum.py
│   │   └── volatility.py
│   ├── strategies/
│   │   ├── base.py
│   │   ├── trend_pullback.py
│   │   ├── breakout_retest.py
│   │   └── volume_momentum.py
│   ├── survival/analysis.py
│   ├── execution/
│   │   ├── simulator.py
│   │   ├── latency.py
│   │   └── costs.py
│   ├── risk/
│   │   ├── position_sizing.py
│   │   └── portfolio.py
│   ├── backtest/
│   │   ├── engine.py
│   │   ├── metrics.py
│   │   └── benchmark.py
│   ├── validation/
│   │   ├── split.py
│   │   ├── bootstrap.py
│   │   └── reports.py
│   └── paper/forward_test.py
├── tests/
├── scripts/
├── experiments/
└── docs/
```

Keep modules independent and avoid unnecessary abstractions before the data
contract is stable.

## 3. Strategy 1: Trend Following + Pullback

### Objective

Identify established upward trends and enter during temporary price
corrections. The purpose is to avoid buying an initial price spike and instead
enter after the market has demonstrated a sustained upward structure.

### 3.1 Market Trend Detection

Use 5-minute candles as the primary trend timeframe. Initial candidate
indicators: EMA 9, EMA 21, EMA 50; higher highs and higher lows; optional ADX or
another trend-strength measure.

Initial trend condition:

```text
EMA 9 > EMA 21
EMA 21 > EMA 50
```

Evaluate using completed candles only. Do not use future candle information or
unfinished candles. Evaluate whether the trend is sufficiently established and
whether price is excessively extended from moving averages.

### 3.2 Pullback Detection

After confirming an upward trend:

1. Wait for price to correct toward EMA 21.
2. Confirm the correction does not invalidate upward market structure.
3. Identify a potential support area.
4. Avoid entering during a strong downward move.
5. Wait for evidence buyers are returning.

A pullback should not automatically generate an entry signal.

### 3.3 Entry Confirmation

Use 1-minute candles for entry confirmation. Initial candidate conditions:

- 5-minute upward trend remains valid.
- Price approaches or tests the EMA 21 area.
- A completed 1-minute candle closes bullish.
- The candle closes above the previous candle's high, or another predefined
  bullish confirmation condition is satisfied.
- The pullback low remains intact.
- The entry remains valid after the configured execution delay.

The final entry rule must be deterministic and testable.

### 3.4 Entry Opportunity Window

Do not enter at a single historical signal price. After confirmation, define an
entry opportunity window during which market structure must remain valid.
Evaluate whether price remains above the invalidation level, whether it has
moved too far from the original setup, and whether reward-to-risk remains
acceptable. Evaluate whether entry is still executable after 2, 5, and 10
seconds. If the setup becomes invalid during delay, cancel the entry. The exact
window duration must be tested on Train data and frozen before final Validation.

### 3.5 Stop-Loss

Initial candidate: place the structural stop below the pullback low, include a
predefined volatility buffer if necessary, do not assume the stop fills exactly
at its theoretical price, and simulate the first realistically executable exit
after the configured latency.

### 3.6 Strategy Invalidation

Cancel when EMA trend alignment is lost; the pullback breaks predefined market
structure; price falls below the structural invalidation level; liquidity
becomes insufficient; the entry opportunity expires; or expected reward-to-risk
becomes unacceptable.

## 4. Strategy 2: Breakout + Retest

### Objective

Identify meaningful resistance levels, wait for a confirmed breakout, and enter
only after the market successfully retests the broken resistance. Avoid buying
the initial breakout candle where automated competition may be strongest.

### 4.1 Resistance Detection

Use completed 5-minute candles. Initial candidate method: identify the highest
high of the previous 12 completed candles and treat this level as candidate
resistance. Exclude the current candle. Never use future information.
Alternative methods may be evaluated on Train data, but the selected method
must be frozen before Validation.

### 4.2 Breakout Confirmation

A breakout occurs when a completed candle closes above resistance, exceeds a
predefined minimum price buffer, volume is sufficient, the breakout is not
immediately invalidated, and liquidity/data-quality conditions are satisfied.
Do not enter immediately when resistance is broken.

### 4.3 Retest Detection

After confirmed breakout:

1. Wait for price to return toward broken resistance.
2. Allow a predefined tolerance around that level.
3. Confirm price does not establish a sustained close below the invalidation
   level.
4. Wait for a completed bullish confirmation candle.
5. Verify breakout structure remains valid.

Initial candidate parameters: resistance lookback 12 completed 5-minute
candles; maximum retest waiting period 15 minutes; retest tolerance determined
on Train data; confirmation timeframe 1-minute candles. These are initial
research parameters, not permanently approved values.

### 4.4 Entry Confirmation

Consider entry when breakout is confirmed, retest occurred, a completed
1-minute candle confirms a rebound, price remains above invalidation, entry
remains valid after execution delay, and expected reward-to-risk is acceptable.
Do not enter if price has already moved too far above the retest level.

### 4.5 Stop-Loss

Place stop below retest low; include appropriate volatility buffer; simulate
realistic execution and slippage; account for delayed stop execution.

### 4.6 Strategy Invalidation

Cancel when price closes below breakout invalidation; retest fails; retest
waiting period expires; entry becomes too expensive; liquidity falls below
minimum; or reward-to-risk is no longer acceptable.

## 5. Strategy 3: Volume + Momentum

### Objective

Identify tokens with sustained increases in trading activity and persistent
buying pressure. Distinguish genuine buying interest from isolated volume
spikes, wash-like activity, temporary liquidity changes, and short-lived price
manipulation. Never enter merely because one candle has unusually high volume.

### 5.1 Volume Analysis

Use completed candles. Initial candidate condition:

```text
Current volume > 2 × median volume of previous 20 candles
```

Evaluate volume across multiple consecutive candles rather than relying on a
single observation. Possible features: quote volume, base-token volume, buy
volume, sell volume, buy/sell volume ratio, number of buy trades, number of
sell trades, unique trader count when reliably available, volume acceleration,
rolling median volume. Do not assume high transaction count necessarily means
strong buying pressure.

### 5.2 Buying Pressure Detection

Calculate buying pressure using economically consistent trade-side
information. Initial candidate indicators: buy volume relative to sell volume,
net buying volume, consecutive positive-volume candles, positive price movement
relative to traded volume, persistence of buying activity. Avoid interpreting
an increase in total volume as bullish without confirming direction.

### 5.3 Momentum Confirmation

Evaluate price momentum using completed candles. Possible indicators: ROC,
EMA 9, EMA 21, consecutive higher closes, higher highs and higher lows,
relative volume, price acceleration. Select the final combination using Train
data and avoid excessive indicator complexity and redundant features.

### 5.4 Entry Confirmation

Initial candidate entry conditions:

1. Volume is above its rolling historical baseline.
2. Buying pressure is consistently positive.
3. Price momentum is positive.
4. The signal persists across the predefined confirmation period.
5. Price has not already become excessively extended.
6. Liquidity is sufficient.
7. The setup remains valid after configured execution delay.

A single high-volume candle must never be sufficient by itself.

### 5.5 Entry Opportunity Window

After volume and momentum confirmation, define a persistent entry window.
Evaluate whether buying pressure and momentum remain valid after 2, 5, and 10
seconds. If the volume surge disappears or price structure deteriorates during
delay, cancel the entry.

### 5.6 Stop-Loss

Place stop below signal candle low or nearest validated structural support; use
a volatility buffer when appropriate; simulate actual executable exit prices
rather than assuming exact stop fills.

### 5.7 Strategy Invalidation

Cancel when buying pressure reverses; momentum becomes negative; volume
activity disappears; signal becomes excessively extended; liquidity
deteriorates; or entry opportunity expires.

## 6. Shared Exit and Position Management

All three strategies initially use the same exit framework for fair comparison:

### 6.1 Partial Profit Taking

Close 50% of the position at +2R, where R is initial risk between entry and
stop-loss.

### 6.2 Trailing Stop

For the remaining position, use a 5-minute ATR(14)-based trailing stop. Initial
candidate multiplier: 2 × ATR(14). The trailing stop must move deterministically
and never be adjusted using future information.

### 6.3 Time-Based Exit

Close remaining position after 60 minutes. Evaluate at the first realistically
executable price after the configured delay.

### 6.4 Emergency Liquidity Exit

Close or attempt to close when pool WSOL liquidity falls below 10 SOL. Never
assume immediate execution. Simulate available executable liquidity, include
slippage and price impact, record partial fills and failed exits, and if an exit
is impossible record the position as unresolved or apply a predefined
conservative write-off policy. Finalize emergency-exit behavior before Stage 3.

## 7. Data Foundation

Use Shrine Replay as the primary historical data source. PumpAPI may be used
for reconciliation and comparison, but the two sources must not be silently
merged.

Data requirements:

- Preserve original raw archives; verify integrity; calculate SHA-256 hashes;
  maintain reproducible manifests.
- Normalize events into a documented schema.
- Detect duplicates and reorgs; quarantine ambiguous records.
- Preserve source provenance.
- Generate validated 1-minute candles; derive 5-minute and 15-minute candles
  from 1-minute data.
- Use chain timestamps for market-event ordering and candle construction.
  Server observation timestamps must not be treated as execution timestamps.
- Distinguish `valid`: complete data with trades; `no_trade`: complete data
  with no trades; `missing`: incomplete or unreliable data.
- Never fabricate candles across missing data.
- Only economically validated trade prices enter OHLC calculations.
- Use actual reserves for execution simulation. Never substitute virtual
  reserves for actual reserves.
- Before strategy development, verify historical coverage, missing intervals,
  price consistency, reserve consistency, and event ordering.

### 7.1 Historical Data Scope and Progressive Materialization

For the initial research version, the maximum historical dataset is **10
consecutive days (240 hours)**. The previous long-horizon requirement and the plan to materialize the entire
558-hour accessible Shrine archive (~173.6 GB) are removed from the active
implementation plan. The archived Revision 1 remains
available for audit only.

Maximum dataset duration: **240 hours**, estimated **~75 GB compressed** at the
observed average of approximately 312 MB per archive hour. Actual storage may
differ.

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

1. Complete Stage 1.1 Data Contract corrections.
2. Download and validate the first 24 consecutive hours.
3. Run the complete data-processing pipeline and review archive integrity,
   normalization, deduplication/reorg handling, reserve handling, candle
   generation, coverage, and source reconciliation.
4. If validation passes, extend the dataset to 48 hours; repeat validation at
   72 hours.
5. Continue adding 24 hours per day after each passing validation, reusing all
   previously verified archives rather than downloading them again.
6. Stop increasing the dataset immediately if any validation fails or if the
   sample-size feasibility gate classifies the dataset as insufficient
   evidence; resolve the issue before any further expansion.
7. Do not download all 556 remaining reachable Shrine hours. At the 240-hour
   maximum, run the final Stage 1 audit.

### 7.2 Sample-Size Feasibility Gate

Reducing the historical window to a maximum of 10 days does not reduce any
minimum sample requirement. The 10-day dataset must pass an explicit feasibility
gate:

- **Structural data gate (Stage 1, at each progressive phase):** after every
  24-hour expansion, report migrated-token population, valid-token count,
  indicator warm-up capacity, observation horizons, and right-censoring. At
  240 hours, if the available data cannot support the Stage 2 minimum of at
  least 300 valid tokens and at least 200 tokens with sufficient warm-up data,
  classify the dataset as **insufficient evidence** and do not lower the target.
- **Signal/trade feasibility gate (Validation/Test preparation):** before final
  Test, confirm the frozen candidate's Validation signal count and expected
  Test trade/cluster capacity against the unchanged minimums (at least 200
  Validation signals per strategy, at least 200 Test completed trades, and at
  least 30 independent token clusters). If the 10-day dataset cannot provide
  these minimums, classify the result as **insufficient evidence** rather than
  weakening the thresholds or running an underpowered final Test.
- The initial version stops at the 240-hour maximum. Extending beyond 10 days
  requires a newly approved, dated revision of this plan; it must not be done
  ad hoc during an experiment.
- A feasibility failure is not a strategy pass or fail: it is an evidence
  limitation and must be reported explicitly.

### 7.3 Statistical Limitation of a 10-Day Dataset

With 10 consecutive days of history, the chronological allocation gives an
approximately two-day final Test period. Even if every acceptance criterion is
satisfied, the evidence remains limited across different market regimes. A
successful result supports only the conclusion that the selected strategy
performed well within the tested historical population and execution
assumptions. It does not establish long-term profitability or prove that the
strategy remains profitable under all future market conditions. The final
report must state this limitation explicitly.

## 8. Stage 1 — Data Foundation

### Tasks

1. Inspect existing data-fetching implementation.
2. Verify current Shrine Replay archive availability.
3. Download a small initial dataset.
4. Validate archive integrity.
5. Implement raw-data preservation.
6. Define and document the Data Contract.
7. Implement normalization.
8. Implement duplicate and reorg detection.
9. Implement quarantine handling.
10. Generate 1-minute candles.
11. Derive 5-minute and 15-minute candles.
12. Generate data-quality and coverage reports.
13. Compare selected records with PumpAPI without merging datasets.
14. Complete Stage 1.1 Data Contract corrections (reorg, reserves, per-swap
    candles, versioned reports, contract tests).
15. Progressively materialize and validate 24, 48, and 72 consecutive hours,
    then expand by 24 hours per day to a maximum of 10 consecutive days
    (240 hours), reusing verified archives and stopping on validation failure.
16. Apply the 10-day sample-size feasibility gate and run the final Stage 1
    audit at or before the 240-hour maximum.

### Deliverables

Reproducible raw archive downloader; Data Contract documentation; normalization
pipeline; validated candle generator; coverage report; missing-data report;
duplicate/reorg report; quarantine report; source reconciliation report;
automated tests.

### Acceptance Criteria

Stage 1 passes only when:

- Raw data can be reproduced and traced to its source.
- Archive integrity is verified.
- Missing intervals are identified.
- Duplicate and reorg handling is deterministic.
- Suspicious records are excluded from valid candles.
- Candle generation is reproducible.
- No look-ahead data is introduced.
- Progressive materialization validation passes at 24, 48, and 72 hours and at
  every subsequent daily expansion up to the 240-hour maximum.
- The 10-day sample-size feasibility gate is evaluated and documented; if the
  maximum dataset cannot satisfy minimum sample requirements, the result is
  classified as insufficient evidence.

Do not proceed to strategy optimization until the data foundation is reliable.

## 9. Stage 2 — Token Survival Analysis

Identify tokens that remain sufficiently active and liquid for meaningful
strategy research. This stage must not generate trading signals.

Initial eligibility definition: a token is alive when pool WSOL liquidity is at
least 10 SOL and valid trading volume during the previous 30 minutes is at
least 1 SOL. Evaluate survival at 30, 60, and 240 minutes after Migration.

Classification:

- `alive`: both eligibility conditions are satisfied.
- `dead`: data coverage is valid, but eligibility conditions fail.
- `unknown`: data coverage is incomplete.
- `right_censored`: insufficient future observations exist to evaluate the
  complete horizon.

Never classify a token as dead merely because available historical data ends
before the evaluation horizon.

Initial research target: at least 300 valid tokens and at least 200 tokens with
sufficient warm-up data. Determine warm-up requirements using indicators and
actual historical data; an initial estimate for EMA 21 on 5-minute candles is
approximately 105 minutes, but this must be validated.

## 10. Stage 3 — Strategy Implementation and Baseline Backtesting

Implement three strategies as separate modules using a shared strategy
interface. Each strategy must receive validated market data, calculate
features, generate deterministic signals, define entry conditions, invalidation
conditions, stop-loss levels, use the shared exit framework, support
configurable execution latency, and produce reproducible trade records.

Run independent experiments for all three strategies and implement a Random
Entry baseline. Random Entry must use the same eligible token universe,
comparable trading windows, same position sizing, exit framework, execution
costs, and latency assumptions, with matched trade counts where possible. Use
at least 1,000 reproducible random seeds.

Use Train data for initial parameter selection. Do not optimize on Validation
or Test data. Record all parameter changes, experiment identifiers, random
seeds, and dataset versions.

## 11. Stage 4 — Execution Simulation and Latency Testing

Evaluate whether strategies remain profitable without fast execution. Required
entry latency scenarios: at least 0.5, 2, 5, and 10 seconds. Apply realistic
exit delays. The simulator must account for price changes during delay, reserve
changes, available pool liquidity, buy/sell fees, slippage, price impact,
priority fees, tips when applicable, failed transactions/non-fills, partial
fills, unavailable liquidity, and delayed stop execution. Do not calculate
execution PnL from candle closing prices alone when reserve-based execution
information is available.

Introduce **Latency Degradation**: change in net expectancy as execution
latency increases. Report net expectancy, profit factor, win rate, maximum
drawdown, average entry/exit price deterioration, failed/unavailable exits, and
invalidated signals during delay at every latency. A strategy that only works
with sub-second execution must be rejected. Primary selection objective is a
strategy viable at 5- and 10-second delays.

## 12. Stage 5 — Risk Management

Initial portfolio assumptions:

| Parameter | Value |
|---|---:|
| Starting capital | 10 SOL |
| Maximum open positions | 2 |
| Maximum order size | 0.2 SOL |
| Maximum risk per trade | 0.25% of equity |
| Maximum portfolio drawdown | 10% |
| Maximum drawdown in SOL | 1 SOL |

Position sizing:

```text
Size = min(
    0.2,
    (0.0025 × Equity - FixedCost)
    / (StopDistance + VariableCost)
)
```

`Equity` is current account equity in SOL; `FixedCost` is fixed round-trip cost
in SOL; `StopDistance` is stop distance as a fraction of entry price;
`VariableCost` is percentage-based round-trip cost including fees and expected
slippage. Express all percentages as decimal fractions (2% = 0.02). If the
numerator is zero or negative, do not open a position.

The risk engine must enforce maximum open positions, maximum order size,
available capital, minimum liquidity, portfolio drawdown limits, and aggregate
exposure limits. Stops must not be assumed to execute at theoretical prices.

## 13. Stage 6 — Chronological Validation

For the initial maximum 10-day (240-hour) dataset, partition chronologically by
each token's Migration timestamp: 6 days (60%) Train, 2 days (20%) Validation,
2 days (20%) Test. Preserve the chronological ordering of market observations.
Every Mint must belong to exactly one partition; never allow the same Mint
across partitions. Any additional exclusion required to prevent data leakage
must be documented. The same migration-timestamp partitioning rule applies to
each smaller progressive phase without changing the single untouched final Test
requirement.

Use Train for feature development, strategy implementation, parameter
exploration, initial cost-model calibration, and warm-up analysis. Use
Validation to compare strategies, evaluate latency sensitivity, compare against
Random Entry, and select one strategy. Target at least 200 signals per strategy
during Validation. Select only one final strategy. Freeze strategy logic,
parameters, entry/exit rules, cost assumptions, execution assumptions, random
seeds, and acceptance criteria before Test. No further optimization on Test.

## 14. Stage 7 — Final Out-of-Sample Test

Run the frozen strategy once on the final Test partition. Final Test must
contain at least 200 trades and 30 independent token clusters. Use Mint-level
cluster bootstrap rather than treating trades from the same token as
independent. Acceptance criteria:

1. Net expectancy is positive.
2. Lower bound of 95% confidence interval for net expectancy is above zero.
3. Lower 95% confidence bound for difference from Random Entry is above zero.
4. Expectancy remains positive after removing the two best tokens.
5. Maximum drawdown does not exceed 10% of initial equity.
6. Performance does not depend on sub-second execution.
7. Latency results show acceptable behavior at 5 and 10 seconds.

If any mandatory condition fails, the strategy does not pass. Do not reuse Test
data to optimize. The initial dataset has a maximum of 10 consecutive days, so
the final Test period covers approximately two days. Before running the single
final Test, confirm the unchanged minimums (at least 200 completed trades and at
least 30 independent token clusters); if the 10-day dataset cannot provide them,
report **insufficient evidence** instead of weakening the thresholds or treating
the Test as completed. Explicitly document the 10-day regime-coverage
limitation in the final report.

## 15. Stage 8 — Paper Forward Testing

After passing historical Test, run selected strategy in paper mode. Minimum
duration 14 days and at least 100 trades. Do not change parameters during
forward test. Record signal timestamps, intended entry prices, observed
executable prices, entry delays, exit delays, buy/sell costs, slippage, failed
exits, partial fills, liquidity changes, realized/unrealized PnL, drawdown, and
latency degradation. Compare with historical backtest expectations. If net
expectancy is not positive, stop and investigate. Passing paper forward testing
does not automatically authorize live trading.

## 16. Required Research Reports

For every strategy: description; exact entry/exit/invalidation rules; parameter
values; eligible tokens; generated signals; completed trades; win rate; net
expectancy; profit factor; maximum drawdown; average/median holding time; total
fees and execution costs; performance by liquidity category, token age, and
market condition; performance at every latency scenario; latency degradation;
comparison against Random Entry; bootstrap confidence intervals.

Also produce a comparative report showing all three strategies side by side.
Clearly identify whether profitability is robust or concentrated in a few
tokens.

## 17. Final Strategy Selection

Do not select the highest headline backtest return. Selection priority:

1. Positive net expectancy after realistic costs.
2. Robust performance at 5- and 10-second latency.
3. Statistically significant improvement over Random Entry.
4. Stability across tokens and market conditions.
5. Acceptable maximum drawdown.
6. Low sensitivity to individual exceptional trades.
7. Repeatable behavior during paper forward testing.

A strategy with lower headline returns but stable performance under delayed
execution is preferable to one requiring sub-second execution.

## 18. Implementation Rules and Development Workflow

1. Complete one stage at a time.
2. Do not start strategy optimization before Stage 1 passes.
3. Do not mix data validation with strategy performance evaluation.
4. Keep all three strategies independent.
5. Use a shared execution simulator and risk engine.
6. Make every experiment reproducible.
7. Write automated tests for all critical rules.
8. Prevent look-ahead bias.
9. Prevent data leakage between Train, Validation, and Test.
10. Preserve all raw historical data.
11. Never silently discard suspicious records.
12. Record every assumption in configuration and documentation.
13. Report failed experiments rather than hiding them.
14. Do not introduce additional indicators or complex machine-learning models
    without measurable justification.
15. Do not enable live trading in this project.

### Freeze the Rules Before Stage 3

Before comparative experiments, finalize and document: breakout confirmation
threshold; retest tolerance; retest expiration; volume and buying-pressure
confirmation rules; momentum confirmation rules; entry opportunity-window
duration; emergency liquidity exit behavior; baseline entry/exit latency
assumptions; exact treatment of failed and unavailable exits.

## Expected Final Deliverables

1. Reproducible historical data pipeline.
2. Validated token survival dataset.
3. Three independent strategy implementations.
4. Random Entry benchmark.
5. Realistic reserve-based execution simulator.
6. Configurable entry and exit latency simulation.
7. Common risk and position-sizing engine.
8. Chronological Train/Validation/Test partitions.
9. Statistical and cluster-bootstrap evaluation.
10. Comparative strategy report.
11. Frozen final strategy configuration.
12. Paper forward-test report.

## Final Objective

Discover a statistically defensible trading strategy that identifies
persistent opportunities, enters after confirmation, tolerates realistic
execution delays, and generates positive net returns without relying on speed
advantages over competing bots.

**Central research question:** Can Trend Following + Pullback, Breakout +
Retest, or Volume + Momentum produce a statistically significant positive net
expectancy when entries and exits are delayed by 5–10 seconds and all realistic
execution costs are included?

The project must answer this through reproducible experiments rather than
assumptions.

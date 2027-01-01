# Quarantine Analysis Documentation Correction

- **Date:** 2027-01-01
- **Scope:** Recovered 48-hour extension (`2026-12-08_06`–`2026-12-10_05`) evidence bundle
- **Status:** Documentation clarification only. No evidence JSON, normalized data, candles, reports, thresholds, or Data Contract semantics were changed.

## Original report preserved unchanged

The original report is:

- `evidence/stage1_v1_2_extension/quarantine_analysis.json`
- Committed in evidence commit `941d38da924de036ae5a67d476b8a13839f4c7a9`
- SHA-256: `aec5ee71e0c0616ff4770dd5f9e8565d8dc8b80ff6acecd4769577cc630acf5f`
- Size: `1038890` bytes

The original report remains byte-identical and is preserved under its existing
bundle manifest entry. It was not edited or regenerated.

## Inconsistent finding prose

The second entry of the report's `findings` list states:

> "Of canonical PumpSwap trade rows, the remainder is almost entirely non-WSOL
> quotes (scope_excluded, not quarantined). Among canonical PumpSwap WSOL trade
> rows, accepted is 99.997% and quarantined is 0.003%, so the PumpSwap-specific
> quarantine rate is very low."

The two percentages in that prose (`99.997%` and `0.003%`) are inconsistent
with the report's own authoritative aggregate counts and percentage fields.

## Authoritative aggregate counts and recalculated percentages

The report's `aggregate` section contains the authoritative counts:

| Aggregate field | Value |
|---|---:|
| `pumpswap_canonical_wsol_trade_rows` | 27,303,778 |
| `pumpswap_quarantined_wsol_trade_rows` | 2,487 |
| `pumpswap_trade_dispositions.accepted_research_trade` | 27,301,291 |
| `pumpswap_trade_dispositions.quarantined` | 2,544 |
| `pumpswap_trade_dispositions.scope_excluded` | 1,200,838 |
| `pumpswap_accepted_rate_of_canonical_wsol_trades_pct` | 99.9909 |
| `pumpswap_quarantine_rate_of_canonical_wsol_trades_pct` | 0.0091 |

For canonical PumpSwap WSOL trade rows:

- Accepted: `27,301,291 / 27,303,778 = 99.990891...%`, reported by the
  aggregate field as **99.9909%**.
- Quarantined: `2,487 / 27,303,778 = 0.009108...%`, reported by the
  aggregate field as **0.0091%**.

The broader canonical PumpSwap trade-row aggregates remain as recorded:
accepted `95.7783%` and quarantined `0.0089%` (the remainder is non-WSOL
`scope_excluded`, not quarantined).

## Authoritative source and impact

- The report's aggregate counts and percentage fields are authoritative; the
  inconsistent `99.997%` / `0.003%` prose statement is not used in the evidence
  bundle README or status accounting.
- The extension README already cites the authoritative aggregate counts
  (`27,301,291` accepted, `2,544` quarantined, `1,200,838` scope-excluded).
- This correction is a documentation clarification only. It does not alter the
  underlying evidence, bundle hashes, accounting, deterministic-repeat result,
  approval status, or strategy classification.
- The extension remains **NOT VALIDATED as approved coverage** pending provider
  clarification for the full burst pool population; cumulative 120-hour and
  168-hour coverage remain **not approved**; the 120-hour robustness experiment
  remains **on hold**; no strategy is promoted.

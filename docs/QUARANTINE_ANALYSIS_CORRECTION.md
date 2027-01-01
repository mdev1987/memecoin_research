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
They are preserved here only as a quotation of the immutable original report;
they are not used in project status or decision documentation.

## Quarantine Aggregate Scope Reconciliation

The report contains two different quarantine counts because they measure two
different populations. Both counts are correct for their stated scope:

| Field | Value | Population counted |
|---|---:|---|
| `pumpswap_canonical_wsol_trade_rows` | 27,303,778 | Canonical-unique PUMPSWAP `buy`/`sell` rows with `quoteMint == WSOL` |
| `pumpswap_trade_dispositions.accepted_research_trade` | 27,301,291 | Canonical-unique PUMPSWAP `buy`/`sell` rows with final disposition `accepted_research_trade` |
| `pumpswap_quarantined_wsol_trade_rows` | 2,487 | WSOL-quoted PUMPSWAP trade rows not accepted (`27,303,778 - 27,301,291`) |
| `pumpswap_trade_dispositions.quarantined` | 2,544 | All canonical-unique PUMPSWAP `buy`/`sell` rows with final disposition `quarantined`, across both WSOL and non-WSOL quote mints |
| `pumpswap_trade_dispositions.scope_excluded` | 1,200,838 | All canonical-unique PUMPSWAP `buy`/`sell` rows with final disposition `scope_excluded` |
| `quarantine_reasons.unsupported_non_wsol_quote.rows_total` | 1,200,895 | All canonical-unique PUMPSWAP `buy`/`sell` rows with a non-WSOL quote mint |
| `quarantine_reasons.unsupported_non_wsol_quote.rows_quarantined` | 57 | Non-WSOL PUMPSWAP trade rows whose final disposition was overridden to `quarantined` by an additional fail-closed reason |
| Non-WSOL remainder (`rows_total - rows_quarantined`, equal to `pumpswap_trade_dispositions.scope_excluded` and the summed per-hour `hours.<hour>.quarantine_reasons.unsupported_non_wsol_quote.rows_scope_excluded_or_reference` fields) | 1,200,838 | Non-WSOL PUMPSWAP trade rows left in `scope_excluded` |

### Why the counts differ by 57

`2,544 - 2,487 = 57` because the all-PumpSwap `quarantined` disposition count
includes 57 non-WSOL PUMPSWAP trade rows that were also quarantined for a
fail-closed reason. The 2,487 WSOL count excludes those non-WSOL rows.

Source-code trace (`src/memecoin_research/data/normalize.py` and
`scripts/analyze_quarantine.py`):

- `scripts/analyze_quarantine.py` counts `pumpswap_trade_analysis.dispositions`
  over all canonical-unique PUMPSWAP `buy`/`sell` rows, regardless of quote
  mint, and separately counts `canonical_wsol_trade_rows` where
  `quoteMint == WSOL`.
- The aggregate field `pumpswap_quarantined_wsol_trade_rows` is computed as
  `max(0, canonical_wsol_trade_rows - accepted_research_trade)`. This is exact
  because no non-WSOL row can be accepted (it always carries
  `unsupported_non_wsol_quote`), and no WSOL trade row is left in
  `scope_excluded`; every non-accepted WSOL trade row is quarantined.
- In `normalize.py`, a non-WSOL PumpSwap event receives the reason
  `unsupported_non_wsol_quote`. It is assigned `scope_excluded` only when that
  is its **only** reason. A pre-disposition reason such as
  `chain_timestamp_outside_archive_hour`, or a post-normalization fail-closed
  conflict/reorg reason such as `same_signature_multiple_blocks`, makes the
  reason set larger than `{unsupported_non_wsol_quote}` and the row's final
  disposition becomes `quarantined`.
- The report's aggregate confirms the non-WSOL split:
  `quarantine_reasons.unsupported_non_wsol_quote` has `rows_total=1,200,895`
  and `rows_quarantined=57`; `1,200,895 - 57 = 1,200,838`, which equals
  `pumpswap_trade_dispositions.scope_excluded` and the sum of the 48 per-hour
  `hours.<hour>.quarantine_reasons.unsupported_non_wsol_quote.rows_scope_excluded_or_reference`
  fields. The aggregate `quarantine_reasons.unsupported_non_wsol_quote` object
  omits `rows_scope_excluded_or_reference`; the derived value is therefore
  stated from the aggregate counts and verified against the per-hour records.
  Also `1,200,838 + 57 = 1,200,895`, and
  `27,301,291 accepted + 2,544 quarantined + 1,200,838 scope_excluded =
  28,504,673` total canonical PumpSwap trade rows.

A read-only scan of the preserved normalized rows for the 18 hours with a
nonzero per-hour difference (no files modified) found the 57 non-WSOL
quarantined rows split as follows:

| Reason set on the 57 non-WSOL quarantined PUMPSWAP trade rows | Rows |
|---|---:|
| `chain_timestamp_outside_archive_hour` + `unsupported_non_wsol_quote` | 40 |
| `same_signature_multiple_blocks` + `unsupported_non_wsol_quote` | 17 |
| **Total** | **57** |

Per-hour differences
(`dispositions.quarantined - quarantined_wsol_trade_rows`) sum to 57 across
18 hours: `2026-12-08_07` (2), `_08` (1), `_12` (1), `_16` (1), `_18` (7),
`_20` (1), `2026-12-09_00` (13), `_07` (2), `_11` (1), `_12` (2), `_13` (1),
`_15` (1), `_18` (2), `_19` (2), `_20` (4), `_21` (6), `2026-12-10_03` (3),
and `_04` (7).

A standalone read-only audit record for this 40/17/57 breakdown, including the
18 input artifact paths and SHA-256 hashes, exact predicates, reproduction
script, command, and output hash, is maintained outside the original extension
bundle at `evidence/quarantine_scope_audit/README.md`.

## Percentage calculations and denominators

For canonical PumpSwap **WSOL** trade rows (`27,303,778` denominator):

- Accepted: `27,301,291 / 27,303,778 × 100 = 99.990891...%`, reported as
  `pumpswap_accepted_rate_of_canonical_wsol_trades_pct = 99.9909`.
- Quarantined: `2,487 / 27,303,778 × 100 = 0.0091086...%`, reported as
  `pumpswap_quarantine_rate_of_canonical_wsol_trades_pct = 0.0091`.
- `99.990891% + 0.009109% ≈ 100%` for the WSOL population.

For all canonical PumpSwap **trade** rows (`28,504,673` denominator):

- Accepted: `27,301,291 / 28,504,673 × 100 = 95.778299...%`, reported as
  `pumpswap_accepted_rate_of_canonical_trades_pct = 95.7783`.
- Quarantined: `2,544 / 28,504,673 × 100 = 0.0089248...%`, reported as
  `pumpswap_quarantine_rate_of_canonical_trades_pct = 0.0089`.
- The remainder is non-WSOL `scope_excluded` (`1,200,838` rows), not
  quarantined.

The recorded aggregate percentage fields are mathematically consistent with
their respective denominators. The original finding prose remains
inconsistent with the WSOL aggregate and is preserved unchanged in the
original JSON.

## Authoritative source and impact

- The report's aggregate counts and percentage fields are authoritative for
  their stated scopes; the inconsistent `99.997%` / `0.003%` prose statement is
  not used in the evidence bundle README or status accounting.
- The 2,544 all-PumpSwap quarantine count and the 2,487 WSOL quarantine count
  are not interchangeable: the former includes all 2,544 quarantined PUMPSWAP
  trade rows, while the latter counts only WSOL-quoted quarantined rows. The
  57-row difference is fully resolved by the scope and fail-closed-reason
  explanation above.
- The extension README cites the broader all-PumpSwap dispositions
  (`27,301,291` accepted, `2,544` quarantined, `1,200,838` scope-excluded),
  which are consistent with the all-PumpSwap population of 28,504,673 rows.
- This correction is a documentation clarification only. It does not alter the
  underlying evidence, bundle hashes, accounting, deterministic-repeat result,
  approval status, or strategy classification.
- The extension remains **NOT VALIDATED as approved coverage** pending provider
  clarification for the full burst pool population; cumulative 120-hour and
  168-hour coverage remain **not approved**; the 120-hour robustness experiment
  remains **on hold**; no strategy is promoted.

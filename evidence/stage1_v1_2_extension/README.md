# Stage 1.1 / `stage1_v1_2` Recovered 48-Hour Extension Evidence Bundle

- **Code validation base commit:** `ac4cd98` (evidence-packaging commits follow; this is not an approval commit)
- **Approval status:** **NOT VALIDATED as approved coverage** — technical validation passed, but Shrine/provider clarification is still pending for the extreme `2026-12-09_19`–`_20` burst pool population
- **Correction commit:** not applicable (extension validation only; frozen Data Contract unchanged)
- **Phase ID:** `2026-12-08_06_48h_extension` (recovered extension for phase manifest `manifest_2026-12-08_06_48h.json`)
- **Extension historical UTC window:** `2026-12-08_06`–`2026-12-10_05` (48 consecutive hours)
- **Cumulative materialized research window (fresh accounting):** `2026-12-05_06`–`2026-12-10_05` (120 contiguous hours; 240-hour cap; `within_cap=true`)
- **Requested / successfully materialized extension hours:** 48 / 48
- **Verified raw extension archives:** 48 / 48
- **Verified revised artifacts:** 341 / 341
- **Verified frozen baseline artifacts:** 29 / 29
- **Frozen `data/metadata/manifest.json` SHA-256:** `e9aaecee949ea9c1ca2cfc7a0239f6c3d6ed74c5265cc7b9fc41a580dde35134`
- **Data Contract version:** 1.2
- **Normalization version:** `stage1_v1_1`
- **Candle version:** `stage1_v1_2`
- **Latest phase manifest schema version:** `stage1_phase_manifest_v1`
- **Latest materialization metadata schema version:** `stage1_materialization_phase_v1_2`

## Status boundaries

- The extension **technically validated**: 48/48 raw archives and normalized hours, 48/48 phase-continuous candle hour reports, 341/341 summary artifacts, 29/29 frozen baseline artifacts preserved, fresh 120-hour materialization accounting, and a fresh deterministic repeat.
- The extension is **NOT VALIDATED as approved coverage** while Shrine/provider clarification is unresolved for the ~708k-pool burst in `2026-12-09_19` and `2026-12-09_20`. The on-chain sample evidence supports genuineness of sampled pools/transactions but does not approve the full burst population.
- Cumulative 120-hour coverage is **not approved**. The extension is kept separate from the approved 24h/48h/72h evidence and from the 72-hour exploratory screening.
- Cumulative 168-hour coverage is **not approved**. The next 48-hour phase (`2026-12-10_06`–`2026-12-12_05`) is **raw materialization only** (48/48 archives; 168 contiguous raw hours within the 240-hour cap); it has not been normalized, validated, reviewed, or approved.
- The 120-hour robustness experiment remains **on hold / not approved**. No strategy is promoted, no thresholds are weakened, and the final 10-day 60% Train / 20% Validation / 20% final Test split is unchanged.

## Materialization revalidation

- Fresh materialization accounting reconstructs all four completed phases (`manifest_2026-12-05_06_24h.json`, `manifest_2026-12-06_06_24h.json`, `manifest_2026-12-07_06_24h.json`, `manifest_2026-12-08_06_48h.json`), 120 contiguous verified research hours (`2026-12-05_06`–`2026-12-10_05`), zero failed phases, zero failed archives, zero incomplete phases, `within_cap=true` (max 240), and `within_hour_limit=true`.
- Latest phase manifest request window: `2026-12-08_06`–`2026-12-10_05`, 48 hours.
- Latest materialization metadata window: `2026-12-08_06`–`2026-12-10_05`, 48 hours.
- Phase candle validation: hour_count=48, all_hour_reports_present=True, all_interval_validations_passed=True, continuous_carry_across_hours=True, hour_partitioned_output=True.
- Phase candle diagnostics: 724,670-pool universe; 7,721 eligible pool creation records; 6,477 pools with creation boundary; 0 unlocalized quarantine events.
- Candle rows: 1m 490,516,960 (missing 1,003); 5m 98,100,819 (missing 860); 15m 32,698,077 (missing 703); all validations passed.
- Verification commands: `111 passed in 4.48s`; Ruff clean (`All checks passed!`); compileall returncode 0.

`phase_manifest.json` and `materialization.json` are verbatim copies of the retained phase metadata and preserve nested cumulative recovery fields (the historical three DNS-failed hours / incomplete phase state) verbatim. Fresh accounting in `accounting_report.json` and `bundle_metadata.json` is the authoritative final validation accounting.

## Aggregates and diagnostics

- Normalization: 47,181,777 raw lines; 0 malformed; 27,301,291 accepted research trades; 139,282 reference actions; 10,084,214 scope-excluded; 9,653,575 quarantined; 3,415 canonical duplicate rows (2,148 groups).
- Quarantine analysis: 47,178,362 canonical-unique rows; 20.4619% quarantined; 11 quarantine reason codes. PumpSwap research-trade dispositions: 27,301,291 accepted, 2,544 quarantined, 1,200,838 scope-excluded.
- Duplicate/reorg: 3,415 canonical duplicate extra rows; 725 reorg-quarantined rows from 1,450 reorg candidates; 674,159 `same_identity_different_payload` rows (298,611 groups) confined to non-accepted protocol/action lanes (zero `PUMPSWAP:buy`/`sell` conflicts).
- Migrations: 1,482 migrations (1,482 `PUMPFUN->PUMPSWAP` pairs); 1,245 exact-one createPool matches; 237 missing createPool enrichments; 160 complete-gate acceptances; 141 same-transaction ambiguous BUY migrations.
- Pool anomaly: extension pool universe 724,670 versus 31,917 in the approved 72-hour phase. The `2026-12-09_19` and `2026-12-09_20` hours contain 423,798 and 287,281 unique accepted WSOL PumpSwap pools (raw and normalized counts match); the raw Shrine `pool` field already carries the fan-out. The 1,000-pool deterministic burst sample found 1,000/1,000 existing accounts owned by the PumpSwap AMM program, and the 10/10 burst transaction sample matched successful transactions at recorded blocks. This finite sample does not resolve all ~708k burst pools; provider clarification remains required. See `docs/EXTENSION_ANOMALY_INVESTIGATION.md` and `evidence/extension_anomaly_investigation/`. Pools were not dropped merely to fit memory; streaming/resumable phase candle generation preserved every Data Contract semantic.

## Determinism

- Pre-stream snapshot: 152/152 artifacts unchanged.
- Fresh separate-root deterministic repeat: 196/196 `stage1_v1_2` files matched (144 candle data artifacts byte-identical; 52 JSON reports semantically identical after normalizing absolute phase-root paths and the recorded byte sizes/hashes of root-path-dependent reports). Repeat verify passed 48/48 archives and 341/341 artifacts.
- Preserved `stage1_v1_1` files: 146/146 unchanged semantically (97 exact raw-byte matches, including all 48 normalized data artifacts, 48 migration reports, and the duplicates/reorg report; 48 normalize reports and `quarantine.json` differed only by absolute root path / path length).
- `comparison_vs_stage1_v1_1.json` is intentionally omitted: no independent pre-review `stage1_v1_1` candle artifacts exist for the recovered extension hours; comparison evidence was not fabricated.

## Key reports

- `phase_manifest.json`, `materialization.json`, `accounting_report.json`
- `archive_manifest_verification.json`, `artifact_hashes.json`, `baseline_verification.json`
- `normalization_summary.json`, `migrations_summary.json`
- `quarantine_summary.json`, `quarantine_analysis.json`, `duplicates_reorg_summary.json`
- `coverage.json`, `summary.json`, `candle_validation_phase_48h.json`
- `determinism_v1_2.json`, `test_and_lint_summary.json`, `bundle_metadata.json`

The full local artifacts remain under `experiments/stage1_phase_48h_extension/`; raw multi-gigabyte archives are not included.

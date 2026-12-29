# Stage 1.1 / `stage1_v1_2` 48-hour Evidence Bundle

- **Reviewed/approved base commit:** `8aee423`
- **Correction commit:** none required (expanded from the approved prior phase)
- **Phase ID:** `2026-12-05_06_48h`
- **Historical UTC window:** `2026-12-05_06`–`2026-12-07_05` (48 consecutive hours)
- **Requested / successfully materialized hours:** 48 / 48
- **Verified raw archives:** 48 / 48
- **Verified revised artifacts:** 342 / 342
- **Verified frozen baseline artifacts:** 29 / 29
- **Frozen `data/metadata/manifest.json` SHA-256:** `e9aaecee949ea9c1ca2cfc7a0239f6c3d6ed74c5265cc7b9fc41a580dde35134`
- **Data Contract version:** 1.2
- **Normalization version:** `stage1_v1_1`
- **Candle version:** `stage1_v1_2`
- **Latest phase manifest schema version:** `stage1_phase_manifest_v1`
- **Latest materialization metadata schema version:** `stage1_materialization_phase_v1_2`

## Materialization revalidation

- Cumulative unique research hours: 48 / 240 (`within_hour_limit=true`)
- Research window contiguous: `true` (span 48 hours)
- `within_cap`: `true`
- Completed phases: `manifest_2026-12-05_06_24h.json`, `manifest_2026-12-06_06_24h.json`
- Incomplete phases: none
- Failed phases: none
- Failed archives: none
- Latest phase manifest request window: `2026-12-06_06`–`2026-12-07_05`, 24 hours
- Latest materialization metadata window: `2026-12-06_06`–`2026-12-07_05`, 24 hours
- Phase candle validation: hour_count=48, all_hour_reports_present=True, all_interval_validations_passed=True, continuous_carry_across_hours=True
- Verification commands: 82 passed in 8.84s; Ruff clean; compileall passed

## Additional validation notes

Accounting and materialization evidence were reconstructed from the 48-hour phase root metadata (two completed 24-hour phases); the separately materialized 72-hour raw phase is not counted in this 48-hour bundle.

## Key reports

- `phase_manifest.json`, `materialization.json`, `accounting_report.json`
- `archive_manifest_verification.json`, `artifact_hashes.json`, `baseline_verification.json`
- `normalization_summary.json`, `migrations_summary.json`, `reconciliation_2026-12-05_12.json`
- `quarantine_summary.json`, `quarantine_analysis.json`, `duplicates_reorg_summary.json`
- `coverage.json`, `summary.json`, `candle_validation_phase_48h.json`
- `comparison_vs_stage1_v1_1.json`, `determinism_v1_2.json`
- `test_and_lint_summary.json`

`phase_manifest.json` and `materialization.json` describe the latest 24-hour increment (`2026-12-06_06`–`2026-12-07_05`, 24h) with cumulative validation across all completed phases; `accounting_report.json` reconstructs all completed phases and every verified archive in the cumulative research window. `archive_manifest_verification.json` verifies the combined raw manifest for all materialized hours.

The full local artifacts remain under `experiments/stage1_phase_48h/` and compact copies under `data/reports/stage1_v1_2/phase_48h/`; raw multi-gigabyte archives are not included.

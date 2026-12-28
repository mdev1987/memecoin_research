# Stage 1.1 / `stage1_v1_2` 24-hour Evidence Bundle

- **Reviewed commit:** `757542b`
- **Correction commit:** `c93b4a6` (mandatory manifest/metadata schema versions and requested-window fields)
- **Phase ID:** `2026-12-05_06_24h`
- **Historical UTC window:** `2026-12-05_06`–`2026-12-06_05` (24 consecutive hours)
- **Requested / successfully materialized hours:** 24 / 24
- **Verified raw archives:** 24 / 24
- **Verified revised artifacts:** 174 / 174
- **Verified frozen baseline artifacts:** 29 / 29
- **Frozen `data/metadata/manifest.json` SHA-256:** `e9aaecee949ea9c1ca2cfc7a0239f6c3d6ed74c5265cc7b9fc41a580dde35134`
- **Data Contract version:** 1.2
- **Normalization version:** `stage1_v1_1`
- **Candle version:** `stage1_v1_2`
- **Phase manifest schema version:** `stage1_phase_manifest_v1`
- **Materialization metadata schema version:** `stage1_materialization_phase_v1_2`

## Materialization revalidation

- Cumulative unique research hours: 24 / 240 (`within_hour_limit=true`)
- Research window contiguous: `true` (span 24 hours)
- `within_cap`: `true`
- Completed phases: `manifest_2026-12-05_06_24h.json`
- Incomplete phases: none
- Failed phases: none
- Failed archives: none
- Phase manifest request window: `2026-12-05_06`–`2026-12-06_05`, 24 hours (mandatory and validated)
- Verification commands: 82 tests passed; Ruff clean; compileall passed

## Key reports

- `phase_manifest.json`, `materialization.json`, `accounting_report.json`
- `archive_manifest_verification.json`, `artifact_hashes.json`, `baseline_verification.json`
- `normalization_summary.json`, `migrations_summary.json`, `reconciliation_2026-12-05_12.json`
- `quarantine_summary.json`, `quarantine_analysis.json`, `duplicates_reorg_summary.json`
- `coverage.json`, `summary.json`, `candle_validation_phase_24h.json`
- `comparison_vs_stage1_v1_1.json`, `determinism_v1_2.json`
- `test_and_lint_summary.json`

The full local artifacts remain under `experiments/stage1_phase_24h/` and compact copies under `data/reports/stage1_v1_2/phase_24h/`; raw multi-gigabyte archives are not included.

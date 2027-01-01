# External Provenance Attestation — Stage 1.1 Recovered 48-Hour Extension

- **Attestation date (UTC):** 2027-01-01T12:43:14Z
- **Scope:** Recovered extension `2026-12-08_06`–`2026-12-10_05` and compact evidence bundle `evidence/stage1_v1_2_extension/`
- **Status:** External provenance record only. It is stored outside the evidence bundle so the reviewed bundle files and their manifest hashes remain unchanged.

## Purpose

The committed evidence bundle records `reviewed_commit=null` and
`correction_commit=null`. Those fields were intentionally left null so the
bundle would not contain a self-referential commit hash for the commit that
first added the bundle, and so the already-verified bundle manifest would not
be rewritten merely to insert provenance metadata. This external attestation
records the complete commit lineage and frozen manifest identity without
modifying the bundle.

## Provenance fields

| Field | Value |
|---|---|
| Screened/streaming code commits | `7999e1489186146d7a487bfb1609523cc953a73a` (`7999e14`, deterministic streamed/partitioned phase candle generation); `e8f45cf8b82ed5737065d963f69287c7122a0258` (`e8f45cf`, resumable streaming from retained staging; final extension production source state) |
| Evidence-generation commit | `ac4cd9854c82e6cff83e3b60d0c1338cf633ee54` (`ac4cd98`, repository HEAD and clean source state when final repeat candles, summary/verify, determinism comparison, and the compact evidence bundle were produced) |
| Evidence-bundle build base commit | `ac4cd9854c82e6cff83e3b60d0c1338cf633ee54` (`ac4cd98`) |
| Evidence-bundle update commit | `941d38da924de036ae5a67d476b8a13839f4c7a9` (`941d38d`, initial committed bundle and documentation; no earlier committed bundle revision exists) |
| Final evidence/repository commit at attestation | `941d38da924de036ae5a67d476b8a13839f4c7a9` (`941d38d`) |
| Remote state at attestation | `origin/main` = `941d38da924de036ae5a67d476b8a13839f4c7a9`; working tree clean |
| Frozen manifest path | `data/metadata/manifest.json` |
| Frozen manifest SHA-256 | `e9aaecee949ea9c1ca2cfc7a0239f6c3d6ed74c5265cc7b9fc41a580dde35134` |
| Extension bundle manifest SHA-256 | `844db6ad69bfd47e9a74733b752230e43a747dec563af2f502e4e8cb0bcdf94a` |

Production source trees were checked between the final code commit and the
evidence commit: `git diff e8f45cf ac4cd98 -- src scripts tests` is empty, and
`git diff ac4cd98 941d38d -- src scripts tests` is empty. Commit `ac4cd98`
adds the broader on-chain PumpSwap pool sample evidence; the extension
pipeline code was unchanged from `e8f45cf`.

This attestation document is committed as a documentation-only descendant of
`941d38d`. Its own commit hash cannot be embedded in this file without
circularity; Git history records that final documentation commit.

## Reviewed bundle identity

- Bundle directory: `evidence/stage1_v1_2_extension/`
- Files in directory: 19 (18 listed in `bundle_manifest.json` plus the manifest itself)
- Manifest lists all non-manifest files: yes
- Independent hash/size verification: 18/18 matched
- Baseline artifacts independently re-hashed: 29/29 matched
- Frozen manifest byte-identical to required SHA-256: yes

## Verification scope distinction

The extension outputs and deterministic repeat were produced in this workspace
and their evidence artifacts were independently hash-verified. The independent
reviewer also verified baseline integrity, report consistency, status boundaries,
and reran compileall, Ruff, and pytest. The reviewer did **not** independently
rerun the full raw-to-candle pipeline end-to-end from the original raw archives.
The deterministic repeat itself was executed in the workspace from a separate
root and compared against the first extension root.

## Status boundaries at attestation

- Extension technical validation: **PASS**
- Extension approved historical coverage: **NOT VALIDATED / NOT APPROVED**
- Approved historical coverage: **72 hours** (`2026-12-05_06`–`2026-12-08_05`)
- Cumulative technical materialization: **120 contiguous hours** (`2026-12-05_06`–`2026-12-10_05`)
- Next phase `2026-12-10_06`–`2026-12-12_05`: **raw materialization only**; 168-hour coverage not approved
- Provider clarification: **REQUIRED** for the full ~708k burst pool population
  (708,683-pool union in `2026-12-09_19`–`_20`; 724,670 extension universe)
- 120-hour robustness experiment: **ON HOLD / NOT APPROVED**
- Strategy promotion: **NONE**
- Final 10-day Train/Validation/Test split: **UNCHANGED** (60/20/20)
- Thresholds: **UNCHANGED**

Related documentation clarification: `docs/QUARANTINE_ANALYSIS_CORRECTION.md`
records the original report's prose percentage inconsistency without altering
the preserved evidence file or its hashes.

# External Provenance Attestation — Stage 1.1 Recovered 48-Hour Extension

- **Attestation date (UTC):** 2027-01-01T13:40:34Z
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

| Field | Verified value |
|---|---|
| Screening/streaming commits | `7999e1489186146d7a487bfb1609523cc953a73a` (`7999e14`, deterministic streamed/partitioned phase candle generation); `e8f45cf8b82ed5737065d963f69287c7122a0258` (`e8f45cf`, resumable streaming from retained staging) |
| Final extension production-source commit | `e8f45cf8b82ed5737065d963f69287c7122a0258` (`e8f45cf`; final production-source state, unchanged through evidence generation and bundle commit) |
| Evidence-generation commit | `ac4cd9854c82e6cff83e3b60d0c1338cf633ee54` (`ac4cd98`, repository HEAD and clean source state when final repeat candles, summary/verify, determinism comparison, and the compact evidence bundle were produced) |
| Evidence-bundle build base commit | `ac4cd9854c82e6cff83e3b60d0c1338cf633ee54` (`ac4cd98`) |
| Evidence-bundle update commit | `941d38da924de036ae5a67d476b8a13839f4c7a9` (`941d38d`, commit that added the compact evidence bundle and docs; no earlier committed bundle revision exists) |
| Final evidence commit | `941d38da924de036ae5a67d476b8a13839f4c7a9` (`941d38d`; the evidence bundle and its manifest are byte-identical in all subsequent documentation-only commits) |
| First documentation-only descendant commit (added initial attestation and correction docs) | `9641bf821fc3abed4737f52d8822d81be43d55cc` (`9641bf8`; parent is `941d38da924de036ae5a67d476b8a13839f4c7a9`) |
| Documentation correction commit (reconciled extension evidence and provenance) | `e4dfddb73dd44e7115567cd12f417b643d20d6b0` (`e4dfddb`; parent is `9641bf8`; documentation-only, no evidence or source changes) |
| Repository state observed before this follow-up attestation edit | Local `HEAD` = `origin/main` = `e4dfddb73dd44e7115567cd12f417b643d20d6b0` (`e4dfddb`); working tree clean; `origin/main` was confirmed at this commit after the prior push |
| Parent commit of this documentation-only follow-up commit | `e4dfddb73dd44e7115567cd12f417b643d20d6b0` (`e4dfddb`, verified local `HEAD` at edit time) |
| Frozen manifest local working-copy path (ignored by Git) | `data/metadata/manifest.json` |
| Frozen manifest tracked frozen-baseline copy | `data/baseline/stage1_v1/metadata/manifest.json` |
| Frozen manifest SHA-256 (both paths observed identical in workspace) | `e9aaecee949ea9c1ca2cfc7a0239f6c3d6ed74c5265cc7b9fc41a580dde35134` |
| Extension bundle manifest SHA-256 | `844db6ad69bfd47e9a74733b752230e43a747dec563af2f502e4e8cb0bcdf94a` |

Production source trees were independently checked:

- `git diff --exit-code e8f45cf ac4cd98 -- src scripts tests` — empty (exit 0).
- `git diff --exit-code ac4cd98 941d38d -- src scripts tests` — empty (exit 0).
- `git diff --exit-code 941d38d -- data/baseline/stage1_v1 evidence/stage1_v1_2_extension` — empty (exit 0).

The local working-copy path `data/metadata/manifest.json` is ignored by Git and
is not expected to be present in repository snapshots. The tracked
frozen-baseline copy is `data/baseline/stage1_v1/metadata/manifest.json`. In
this workspace both paths were observed to have the same SHA-256
(`e9aaecee949ea9c1ca2cfc7a0239f6c3d6ed74c5265cc7b9fc41a580dde35134`) and size
(`2,899` bytes). They are two paths to the same frozen manifest identity, not
two independent baseline artifacts; the tracked copy is the one included in
committed snapshots.

Commit `ac4cd98` adds the broader on-chain PumpSwap pool sample evidence; the
extension pipeline code was unchanged from `e8f45cf`. Commit `941d38d` adds the
compact evidence bundle and documentation without changing production source
files.

## Commit identity and self-reference

- `941d38d` identifies the existing evidence-bundle commit.
- `9641bf8` is the first documentation-only descendant of `941d38d`; it added
  the initial provenance attestation and quarantine-correction documents without
  modifying evidence or source code.
- `e4dfddb` is the subsequent documentation-only descendant of `9641bf8` that
  reconciled the extension evidence documentation and provenance attestation;
  it did not modify the evidence bundle, frozen baseline, or source code.
- This follow-up attestation revision is maintained outside the evidence bundle
  and is committed as a further documentation-only descendant of the final
  evidence commit `941d38d`, with verified parent `e4dfddb`.
- This document intentionally does **not** embed its own correction-commit
  hash. The exact commit that introduced this revision can be recovered from
  Git history using `git log --follow -- docs/EXTENSION_PROVENANCE_ATTESTATION.md`.
  No later documentation commit changes the evidence bundle or frozen baseline.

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
- Provider clarification: **REQUIRED** for the full burst pool population
  (708,683-pool union in `2026-12-09_19`–`_20`; 724,670 extension universe)
- 120-hour robustness experiment: **ON HOLD / NOT APPROVED**
- Strategy promotion: **NONE**
- Final 10-day Train/Validation/Test split: **UNCHANGED** (60/20/20)
- Thresholds: **UNCHANGED**

Related documentation clarification: `docs/QUARANTINE_ANALYSIS_CORRECTION.md`
records the original report's prose percentage inconsistency and resolves the
2,544-versus-2,487 scope difference without altering the preserved evidence
file or its hashes.

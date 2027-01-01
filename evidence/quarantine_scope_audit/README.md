# Quarantine Scope Audit Record — 40/17/57 Breakdown

- **Date:** 2027-01-01
- **Status:** Standalone read-only audit record. The original evidence bundle
  `evidence/stage1_v1_2_extension/` and frozen baseline were not modified.
- **Purpose:** Reproducibly establish the 57 non-WSOL quarantined PUMPSWAP trade
  rows that reconcile `pumpswap_trade_dispositions.quarantined = 2,544` with
  `pumpswap_quarantined_wsol_trade_rows = 2,487`.

## Inputs

The scan reads the 18 per-hour normalized artifacts with a nonzero
`dispositions.quarantined - quarantined_wsol_trade_rows` difference under
`experiments/stage1_phase_48h_extension/data/normalized/stage1_v1_1/`.
These are local ignored experiment artifacts, not committed source files; the
hashes below record their identity. Each input SHA-256 and size below matches
the `normalized_file` entry in the corresponding
`experiments/stage1_phase_48h_extension/data/reports/stage1_v1_1/<hour>.normalize.json`.

| Hour | Input artifact path | Size (bytes) | SHA-256 |
|---|---|---:|---|
| `2026-12-08_07` | `experiments/stage1_phase_48h_extension/data/normalized/stage1_v1_1/2026-12-08_07.jsonl.zst` | 491351999 | `d9323f26b7400c5d3cd3c69ec1fcb0fdc33cd86b9723fcccd6785ce299109225` |
| `2026-12-08_08` | `experiments/stage1_phase_48h_extension/data/normalized/stage1_v1_1/2026-12-08_08.jsonl.zst` | 499563552 | `fc12acf0f7cd5e261ab59925f2d9fe1f3d41875ffad5bb0f7212933156aa3446` |
| `2026-12-08_12` | `experiments/stage1_phase_48h_extension/data/normalized/stage1_v1_1/2026-12-08_12.jsonl.zst` | 451734389 | `fa6fb192c400554f852a1469bc70cb1a4f604f19659a4b83de31c346583ca3a4` |
| `2026-12-08_16` | `experiments/stage1_phase_48h_extension/data/normalized/stage1_v1_1/2026-12-08_16.jsonl.zst` | 643872200 | `cabd349b13df5eda2e033f8b52a3fb05e1148d14c95b7859bb0c2dca1646f408` |
| `2026-12-08_18` | `experiments/stage1_phase_48h_extension/data/normalized/stage1_v1_1/2026-12-08_18.jsonl.zst` | 701828890 | `2d6bbb5a80cf7ca660c00bb9be0ab27b4ef2623e8dca793f64b403ba70f336d6` |
| `2026-12-08_20` | `experiments/stage1_phase_48h_extension/data/normalized/stage1_v1_1/2026-12-08_20.jsonl.zst` | 632215527 | `d5c96ee5591515852407a52bf848f6847ca1739cefd29aac0998e1fd329356b9` |
| `2026-12-09_00` | `experiments/stage1_phase_48h_extension/data/normalized/stage1_v1_1/2026-12-09_00.jsonl.zst` | 669418510 | `d6e861ce16823131b79ff14f50f3120cba988e4659552a7547abdce0befc832e` |
| `2026-12-09_07` | `experiments/stage1_phase_48h_extension/data/normalized/stage1_v1_1/2026-12-09_07.jsonl.zst` | 525715308 | `a9718d1733067e85735bf9d93155afb27c28ac46074459256048c0e51b08fa6d` |
| `2026-12-09_11` | `experiments/stage1_phase_48h_extension/data/normalized/stage1_v1_1/2026-12-09_11.jsonl.zst` | 484113353 | `d6b1f25d7fbe7a1c9ee14a37d95b1d0b25f0d061a93138f83ba723279887938c` |
| `2026-12-09_12` | `experiments/stage1_phase_48h_extension/data/normalized/stage1_v1_1/2026-12-09_12.jsonl.zst` | 519277948 | `f6592b873fda2730fe178ec1b7da548306c16f6f9ba4ce209a6b625b40befae6` |
| `2026-12-09_13` | `experiments/stage1_phase_48h_extension/data/normalized/stage1_v1_1/2026-12-09_13.jsonl.zst` | 558371186 | `f3d7fe57a04c968e890ff70c8af7e6a9b4d3b2863ef9085fc9ed7aec42aa37d3` |
| `2026-12-09_15` | `experiments/stage1_phase_48h_extension/data/normalized/stage1_v1_1/2026-12-09_15.jsonl.zst` | 574354522 | `64b639600bb90fc77436832f38c65a21019b553f4572b1efbc270986bcc88d49` |
| `2026-12-09_18` | `experiments/stage1_phase_48h_extension/data/normalized/stage1_v1_1/2026-12-09_18.jsonl.zst` | 706917816 | `b3c78ac214bf5a583526a7d4607f7e0ff60b2b5209172c070ce2b1fdd2390eb6` |
| `2026-12-09_19` | `experiments/stage1_phase_48h_extension/data/normalized/stage1_v1_1/2026-12-09_19.jsonl.zst` | 853549454 | `e48cafe7038bacb29d00f0e915c9f449afe989f1c8add8687ed1c1e37c335fc5` |
| `2026-12-09_20` | `experiments/stage1_phase_48h_extension/data/normalized/stage1_v1_1/2026-12-09_20.jsonl.zst` | 733649315 | `9927706bf36dc3fb0b69d6565c91f491b4d9230d9041a0f8479c559c89d2037d` |
| `2026-12-09_21` | `experiments/stage1_phase_48h_extension/data/normalized/stage1_v1_1/2026-12-09_21.jsonl.zst` | 663034420 | `7f812dd12ebeaa764c8f4cb03f36854c8a93b92eec3fc299f32a36a6c3e81a84` |
| `2026-12-10_03` | `experiments/stage1_phase_48h_extension/data/normalized/stage1_v1_1/2026-12-10_03.jsonl.zst` | 594976244 | `8ede210a3bb048d152cf11e2c99e56f4922e6f3d59cf4657c13360fd7ddb4dab` |
| `2026-12-10_04` | `experiments/stage1_phase_48h_extension/data/normalized/stage1_v1_1/2026-12-10_04.jsonl.zst` | 667125836 | `5d730fb4805d5190139f3f589e1f236cb9826cabbfa03fb9559c3a782e134cba` |

## Exact aggregation procedure

Script: `evidence/quarantine_scope_audit/reproduce_quarantine_scope.py`
(SHA-256: `d46c3871dacb2563b5aaa8218e8052762f7beb7f8ed1ad8556c43794c314d73c`).

1. Stream-decompress each of the 18 normalized `.jsonl.zst` files and parse
   each non-empty JSONL row.
2. Keep a row only if all of these predicates hold:
   - `protocol == "PUMPSWAP"`
   - `action in {"buy", "sell"}`
   - `canonical_duplicate` is not true (canonical unique row)
   - `quoteMint != "So11111111111111111111111111111111111111112"` (non-WSOL)
   - `disposition == "quarantined"`
   - `"unsupported_non_wsol_quote"` is present in `quarantine_reasons`
3. Group the retained rows by the sorted tuple of their complete
   `quarantine_reasons` set, count rows per reason set per hour, and sum across
   all 18 hours. The script asserts the total is exactly 57.
4. Emit deterministic compact sorted JSON to stdout.

Reproduction command from repository root:

```bash
.venv/bin/python evidence/quarantine_scope_audit/reproduce_quarantine_scope.py \
  > evidence/quarantine_scope_audit/quarantine_scope_results.json
```

## Result

- `chain_timestamp_outside_archive_hour + unsupported_non_wsol_quote`: **40** rows
- `same_signature_multiple_blocks + unsupported_non_wsol_quote`: **17** rows
- **Total:** **57** rows across 18 hours

Output artifact:
`evidence/quarantine_scope_audit/quarantine_scope_results.json`
(SHA-256: `37dea1e6c5085b334792e507ea60dd251124ee2a9b1a1d24c5549da05cdeba9e`).

Per-hour counts are: `2026-12-08_07` (2), `_08` (1), `_12` (1), `_16` (1),
`_18` (7), `_20` (1), `2026-12-09_00` (13), `_07` (2), `_11` (1), `_12` (2),
`_13` (1), `_15` (1), `_18` (2), `_19` (2), `_20` (4), `_21` (6),
`2026-12-10_03` (3), and `_04` (7).

This audit record establishes only the 40/17/57 reason-set breakdown from the
preserved normalized inputs. It does not modify or revalidate the original
quarantine analysis, data contract, coverage approval, or strategy status.

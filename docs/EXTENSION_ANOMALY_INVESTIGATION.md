# Recovered 48-Hour Extension — Pool-Count and Identity-Conflict Investigation

**Date:** 2026-12-31 (updated 2027-01-01)  
**Scope:** Recovered historical extension `2026-12-08_06`–`2026-12-10_05`  
**Affected hours:** `2026-12-09_19` and `2026-12-09_20`  
**Status:** Diagnostic investigation complete; extension technical validation subsequently completed via resumable streaming/partitioned candle generation (48/48 candles, summary/verify, deterministic repeat, evidence bundle `evidence/stage1_v1_2_extension/`). The extension remains **NOT VALIDATED as approved coverage** pending Shrine/provider clarification for the full 708,683-pool two-hour burst union (724,670-pool extension universe). No approved evidence, frozen baseline artifacts, or Data Contract semantics were changed.

## 1. Summary

The extreme extension pool universe (724,670 pools) is not caused by this
repository's extraction code treating arbitrary transaction accounts as pool
addresses. The cardinality is already present in the immutable Shrine raw
events as the provider's explicit `pool` field:

- Normalization copies `pool` directly from raw `event["pool"]`.
- Raw unique WSOL PumpSwap trade pools and normalized accepted unique pools
  match exactly for both anomaly hours.
- Every present raw `pool` address validated as 32-byte base58 in the
  normalization audit; sampled/all-checked accepted rows had `pool` distinct
  from `mint`, `quoteMint`, and `txSigner`.
- Canonical deduplication and reorg handling did not create the expansion
  (canonical duplicates and reorg quarantines are small relative to the pool
  counts).

The expansion is an upstream Shrine event-stream burst concentrated in roughly
`19:50`–`20:07 UTC` on `2026-12-09`, peaking at `19:57` (98,007 accepted
PumpSwap trades / 97,403 unique pools in one minute) and `20:01` (87,529
accepted / 86,876 unique pools). It is dominated by single-trade pools and
multi-swap events carrying the `zero_net_token` warning.

The 674,159 `same_identity_different_payload` rows are a separate issue. They
are caused by identity-key collisions between distinct action/event types in
the same transaction (for example `PUMPFUN_MAYHEM:create` + `buy`, or
`ORCA:add` + `remove`) because the current identity key for non-PumpSwap-trade
rows does not include `action`. They occur in protocols/actions outside the
accepted PumpSwap research-trade lane; there are **zero** conflict rows for
`PUMPSWAP:buy` or `PUMPSWAP:sell`.

After the diagnostic investigation, the extension was technically validated
without dropping any pool: streaming/resumable phase candle generation produced
48/48 hour reports over the full 724,670-pool universe, summary/verify passed
48/48 archives and 341/341 artifacts, and a fresh separate-root deterministic
repeat matched all 196 `stage1_v1_2` files and preserved 146 `stage1_v1_1` files
semantically (details in `evidence/stage1_v1_2_extension/`). This technical
completion does **not** approve coverage: provider clarification for the full
burst pool population remains unresolved, cumulative 120-hour coverage is not
approved, and no 120h/168h robustness experiment or strategy promotion is
authorized.

## 2. Pool-Count Stage Reconciliation

### `2026-12-09_19`

| Stage | Count |
|---|---:|
| Raw lines | 1,397,799 |
| Malformed JSON lines | 0 |
| Raw PUMPSWAP records | 900,891 |
| Raw PUMPSWAP WSOL `buy`/`sell` records | 872,731 |
| Normalized accepted research trades | 872,586 |
| Unique raw PUMPSWAP WSOL-trade pools | 423,798 |
| Unique normalized accepted pools | 423,798 |
| Staging metadata pool count | 423,799 |
| Accepted rows with valid actual reserves | 872,586 |
| Accepted rows with computed price | 451,095 |
| Accepted rows with `zero_net_token` warning | 421,491 |
| Accepted rows with multiple swaps | 476,176 |
| Canonical duplicate extra rows | 40 |
| Reorg-quarantined rows | 0 |
| Same-identity conflict rows | 15,586 |

The staging metadata count of 423,799 is one higher than accepted WSOL-trade
pools because candle staging retains one additional non-accepted pool label for
quarantine/missing accounting.

### `2026-12-09_20`

| Stage | Count |
|---|---:|
| Raw lines | 1,196,684 |
| Raw PUMPSWAP records | 754,665 |
| Raw PUMPSWAP WSOL `buy`/`sell` records | 721,401 |
| Normalized accepted research trades | 721,348 |
| Unique raw PUMPSWAP WSOL-trade pools | 287,281 |
| Unique normalized accepted pools | 287,281 |
| Staging metadata pool count | 287,283 |
| Accepted rows with valid actual reserves | 721,348 |
| Accepted rows with computed price | 441,170 |
| Accepted rows with `zero_net_token` warning | 280,178 |
| Accepted rows with multiple swaps | 339,055 |
| Canonical duplicate extra rows | 145 |
| Reorg-quarantined rows | 98 |
| Same-identity conflict rows | 30,884 |

The staging metadata count of 287,283 includes two additional non-accepted pool
labels for quarantine/missing accounting.

### Adjacent normal hours and phase universe

| Hour/window | Unique pools |
|---|---:|
| `2026-12-09_18` | 2,541 |
| `2026-12-09_21` | 2,769 |
| 46 extension hours excluding `_19` and `_20` | 27,021 union |
| `_19` + `_20` | 708,683 union |
| Overlap between burst union and other 46 hours | 11,034 |
| Burst pools not observed in other 46 hours | 697,649 |
| Full 48-hour extension union | 724,670 |

The two anomaly hours overlap by only 2,399 pools with each other. The normal
46-hour extension pool universe (27,021) is in line with normal hourly
cardinality and the approved 72-hour universe (31,917).

## 3. Burst Timing and Raw-Event Evidence

Minute-level normalized accepted PumpSwap activity shows a sharp burst:

| Minute (UTC) | Accepted trades | Unique pools | `zero_net_token` rows |
|---|---:|---:|---:|
| 19:50 | 4,020 | 3,105 | 2,965 |
| 19:52 | 6,696 | 6,191 | 6,037 |
| 19:54 | 9,834 | 9,271 | 9,030 |
| 19:55 | 62,386 | 61,646 | 61,331 |
| 19:56 | 90,229 | 89,557 | 89,195 |
| 19:57 | 98,007 | 97,403 | 97,136 |
| 19:58 | 76,915 | 76,390 | 76,149 |
| 19:59 | 70,553 | 69,824 | 69,520 |
| 20:00 | 72,121 | 71,398 | 71,069 |
| 20:01 | 87,529 | 86,876 | 86,565 |
| 20:02 | 29,238 | 28,609 | 28,275 |
| 20:03 | 11,109 | 10,484 | 10,129 |
| 20:04 | 70,304 | 67,637 | 66,308 |
| 20:05 | 23,573 | 15,926 | 13,858 |
| 20:06 | 9,074 | 4,093 | 2,628 |
| 20:07 | 6,763 | 2,318 | 1,226 |

In the other 50 minutes of hour `_19`, unique pools per minute ranged from
346 to 846 (median 388); outside the `19:50`–`20:07` burst, the adjacent hours
are normal.

For the peak minute `19:57`, direct streaming of the raw Shrine archive found:

- 98,204 raw PUMPSWAP rows in the minute; 98,200 `buy`/`sell` rows, of which
  98,007 were WSOL-quoted.
- All 98,007 WSOL `buy`/`sell` rows carried `pool`, `mint`, positive reserve
  fields, a non-empty `breakdown`, and a `signature`.
- 97,403 unique accepted pools and 97,288 unique mints.
- 286 distinct blocks, 716 distinct `txSigner` wallets, and 34,575 distinct
  signatures across those 98,007 accepted rows.
- Across all raw WSOL PumpSwap trades in the full hour, `pool` was never equal
  to `mint`, `quoteMint`, or `txSigner`.
- Normalization's address audit reported all 1,365,502 present normalized
  `pool` fields valid as 32-byte base58 (normalization copies the raw `pool`
  field directly).

The raw archive itself therefore contains the pool fan-out, with reserve,
breakdown, mint, quote, signature, and block context. Normalization did not
derive these pool addresses from transaction account lists.

### On-chain spot check

A deterministic spot check of 10 accepted WSOL PumpSwap trades (9 distinct
pools) across 10 burst minutes from `19:55` to `20:07` on `2026-12-09` used
Solana mainnet RPC (`getMultipleAccounts` and `getTransaction` with
`maxSupportedTransactionVersion=1`; artifact
`evidence/extension_anomaly_investigation/onchain_spotcheck_2026-12-31.json`):

- 10/10 pool accounts exist and are owned by the PumpSwap AMM program
  (`pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA`).
- 10/10 transactions are found, successful (`meta.err` is null), and contain
  the sampled pool address in their account keys.
- 10/10 transaction slots equal the raw `block` recorded for the normalized
  trade.

The sampled burst trades are therefore real successful on-chain PumpSwap
transactions involving real PumpSwap pool accounts. This does not by itself
prove every one of the 708,683 pools in the two-hour burst union or all
historical event fields, but it rules out fabricated pool labels or extraction
of arbitrary transaction accounts for the sampled transactions.

A broader deterministic systematic pool-account sample (50 evenly spaced
sorted staging pool labels per anomaly hour, 100 unique pools total) checked
through `getMultipleAccounts` found 100/100 existing and owned by the PumpSwap
AMM program (artifact
`evidence/extension_anomaly_investigation/onchain_pool_account_sample_2026-12-31.json`).

A still broader deterministic systematic sample selected 1,000 unique burst
pools. From the sorted staging pool labels for each anomaly hour, 500 evenly
spaced labels were selected per hour (500 from `2026-12-09_19` and 500 from
`2026-12-09_20`; 1,000 total; 423,799 and 287,283 staging metadata pools in
the two hours respectively) and verified through Solana mainnet RPC
`getMultipleAccounts` in 10 batches (artifact
`evidence/extension_anomaly_investigation/onchain_pool_account_sample_1000_2026-12-31.json`).
The result was 1,000/1,000 selected pool accounts existing and owned by the
PumpSwap AMM program, with 0 missing.

This sample is **deterministic and systematic** (evenly spaced entries from
sorted staging pool labels), **not random and not a statistically
representative probability sample** of the full burst population.

What the sample establishes:

- The selected pool accounts exist on-chain and are owned by the PumpSwap AMM
  program.

What the sample does **not** prove:

- The correctness of all 708,683 burst-pool identities.
- The completeness of Shrine's event population.
- The validity of every historical event.
- The absence of missing or duplicated events across the entire population.
- The correctness of every pool's historical metadata.
- The validity of the entire 724,670-pool extension universe.

AMM ownership alone is not sufficient to prove the correctness of all
historical event fields. The sample therefore reduces the likelihood that the
pool fan-out is fabricated or mis-extracted, but it does not substitute for
Shrine/provider clarification or establish correctness of the full burst
population.

## 4. Same-Identity Conflict Diagnosis

Across the 48 extension hour reports, `same_identity_different_payload`
quarantined 674,159 rows. The largest contributing protocol/action pairs are:

| Protocol:action | Rows |
|---|---:|
| `PUMPFUN:sweep` | 150,372 |
| `PUMPSWAP:sweep` | 148,608 |
| `ORCA:add` | 70,456 |
| `ORCA:remove` | 61,234 |
| `PUMPFUN_MAYHEM:buy` | 47,495 |
| `PUMPFUN_MAYHEM:create` | 47,495 |
| `PUMPFUN:buy` | 45,333 |
| `PUMPFUN:create` | 34,456 |
| `ORCA:buy` | 21,724 |
| `ORCA:sell` | 18,815 |
| `RAYDIUM:add` | 7,102 |
| `RAYDIUM:remove` | 7,102 |
| `PUMPSWAP:add` | 4,343 |
| `PUMPSWAP:remove` | 4,343 |
| Other actions/protocols | smaller tail |

PumpSwap conflicts are only `sweep` (148,608), `add` (4,343), and `remove`
(4,343); there are **no** `PUMPSWAP:buy`/`PUMPSWAP:sell` conflicts across all
48 hours. Those actions are already reference/liquidity or quarantined/non-
research-lane rows.

Examples show the same transaction/pool/mint producing multiple raw event
types, such as `PUMPFUN_MAYHEM:create` and `PUMPFUN_MAYHEM:buy`, which collide
under the current non-trade identity key
`(protocol, signature, block, txIndex, ixIndex, innerIndex, pool, mint)`
because `action` is not part of that key. The conflict rule is fail-closed and
these rows remain excluded from accepted PumpSwap research trades. Fixing the
key to distinguish actions would be a versioned contract change and must not be
applied silently to already-approved historical outputs.

## 5. Interpretation and Decision

1. **The unusually large pool cardinality already exists in the raw Shrine
   `pool` field.** Repository extraction and deduplication are not established
   as the source of the burst. It is concentrated in one short burst and
   consists overwhelmingly of one-trade, multi-breakdown, `zero_net_token`
   events.
2. **On-chain verification supports genuineness of the sampled pool accounts
   and transactions, but the sample does not establish correctness of the full
   burst population.** The 10/10 matched transaction sample confirms real
   PumpSwap pools and successful transactions at the recorded blocks, and the
   deterministic systematic 1,000-pool sample found 1,000/1,000 selected
   accounts existing and owned by the PumpSwap AMM program. However, that
   finite, non-random sample does not prove the correctness of all 708,683
   burst-pool identities or all historical event fields, and the missing
   PumpAPI comparison coverage for those hours leaves upstream correctness
   unresolved.
3. **Shrine/provider clarification remains necessary before approving expanded
   coverage.** The extraordinary one-minute fan-out (tens of thousands of
   distinct pools across a few hundred blocks) still requires provider
   clarification before accepting the full population. The extension remains
   technically validated but **NOT VALIDATED as approved coverage**;
   cumulative 120-hour and 168-hour coverage remain **not approved**; the
   120-hour robustness experiment remains **on hold**; no strategy is promoted.
4. **Do not drop pools merely to fit memory.** Deterministic streaming and
   resumable partition generation have been implemented and used to technically
   validate the complete extension while preserving every Data Contract
   semantic. If the burst is confirmed valid, the existing technical validation
   can be considered for review/approval. If the burst is an upstream artifact,
   define a reviewed, versioned handling/quarantine policy; do not silently
   remove rows or weaken validation.
5. **The 674,159 conflicts are a separate, non-accepted-lane identity-key
   collision.** They do not explain the pool-count burst and do not remove any
   accepted PumpSwap buy/sell trade in this extension.

## 6. Status Boundaries

- Recovered 48-hour extension: technical validation passed (48/48 raw archives,
  48/48 candles, 341/341 artifacts, deterministic repeat matched; evidence
  bundle `evidence/stage1_v1_2_extension/`) but **NOT VALIDATED as approved
  coverage** pending provider clarification for the full burst population.
- Cumulative 120-hour coverage: **not approved**.
- Cumulative 168-hour coverage: **not approved**; materialization alone does
  not approve coverage. The next 48-hour phase (`2026-12-10_06`–`2026-12-12_05`)
  is raw materialization only and has not been normalized or validated.
- 120-hour/168-hour robustness experiments: **on hold / not approved**.
- Strategy promotion: **none**.
- Approved 24h/48h/72h data-quality gates, Evidence Bundles, and frozen baseline
  remain unchanged; thresholds and the final 60/20/20 split are unchanged.

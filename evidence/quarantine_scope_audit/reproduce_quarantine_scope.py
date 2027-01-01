#!/usr/bin/env python3
"""Read-only reproduction of the 57-row quarantine reason-set breakdown."""
from __future__ import annotations

import json
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import orjson
import zstandard as zstd

ROOT = Path(__file__).resolve().parents[2]
NORM = ROOT / "experiments/stage1_phase_48h_extension/data/normalized/stage1_v1_1"
HOURS = [
    "2026-12-08_07",
    "2026-12-08_08",
    "2026-12-08_12",
    "2026-12-08_16",
    "2026-12-08_18",
    "2026-12-08_20",
    "2026-12-09_00",
    "2026-12-09_07",
    "2026-12-09_11",
    "2026-12-09_12",
    "2026-12-09_13",
    "2026-12-09_15",
    "2026-12-09_18",
    "2026-12-09_19",
    "2026-12-09_20",
    "2026-12-09_21",
    "2026-12-10_03",
    "2026-12-10_04",
]
WSOL = "So11111111111111111111111111111111111111112"


def scan(hour: str) -> tuple[str, Counter[tuple[str, ...]]]:
    counts: Counter[tuple[str, ...]] = Counter()
    path = NORM / f"{hour}.jsonl.zst"
    with path.open("rb") as raw:
        with zstd.ZstdDecompressor().stream_reader(raw) as reader:
            buf = b""
            while True:
                chunk = reader.read(16 * 1024 * 1024)
                if not chunk:
                    break
                parts = (buf + chunk).split(b"\n")
                buf = parts.pop()
                for line in parts:
                    if not line:
                        continue
                    if b"PUMPSWAP" not in line:
                        continue
                    if b'"buy"' not in line and b'"sell"' not in line:
                        continue
                    if b'"quarantined"' not in line:
                        continue
                    if (
                        b'"canonical_duplicate":true' in line
                        or b'"canonical_duplicate": true' in line
                    ):
                        continue
                    row = orjson.loads(line)
                    if row.get("protocol") != "PUMPSWAP":
                        continue
                    if row.get("action") not in ("buy", "sell"):
                        continue
                    if row.get("canonical_duplicate"):
                        continue
                    if row.get("quoteMint") == WSOL:
                        continue
                    if row.get("disposition") != "quarantined":
                        continue
                    reasons = tuple(sorted(row.get("quarantine_reasons") or []))
                    if "unsupported_non_wsol_quote" not in reasons:
                        continue
                    counts[reasons] += 1
    return hour, counts


def main() -> None:
    rows_by_hour: dict[str, dict[str, int]] = {}
    reason_totals: Counter[str] = Counter()
    with ProcessPoolExecutor(max_workers=6) as pool:
        for hour, counts in pool.map(scan, HOURS):
            row_map = {
                "+".join(reasons): count for reasons, count in sorted(counts.items())
            }
            if row_map:
                rows_by_hour[hour] = row_map
            for key, count in row_map.items():
                reason_totals[key] += count
    results = {
        "reason_set_counts": dict(sorted(reason_totals.items())),
        "rows_by_hour": dict(sorted(rows_by_hour.items())),
        "total_rows": sum(reason_totals.values()),
    }
    if results["total_rows"] != 57:
        raise SystemExit(f"expected 57 rows, found {results['total_rows']}")
    sys.stdout.write(json.dumps(results, sort_keys=True, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()

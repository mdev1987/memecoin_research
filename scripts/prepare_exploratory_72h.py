#!/usr/bin/env python3
"""Prepare compact SQLite market data for exploratory 72-hour screening.

Reads the validated stage1_v1_2 phase candles and stage1_v1_1 normalized rows
(accepted PumpSwap WSOL swaps only), filters to migrated pools from the
migration reports, and writes a local analysis database. No raw or validated
Stage 1 artifact is modified.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing
import sqlite3
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from memecoin_research.data.io import ZstdJsonlWriter, iter_zstd_json

WSOL = "So11111111111111111111111111111111111111112"


def _load_migrations(root: Path) -> list[dict[str, Any]]:
    reports = sorted((root / "data/reports/stage1_v1_1").glob("*.migrations.json"))
    by_pool: dict[str, dict[str, Any]] = {}
    for report_path in reports:
        payload = json.loads(report_path.read_text(encoding="utf-8"))
        for decision in payload.get("decisions", []):
            pool = decision.get("toPool") or decision.get("pool")
            mint = decision.get("mint")
            timestamp = decision.get("timestamp")
            quote_mint = decision.get("quoteMint")
            if not pool or not mint:
                continue
            if quote_mint not in (None, WSOL):
                continue
            opening = decision.get("opening_quoteInPool_sol")
            opening_float = (
                float(opening)
                if isinstance(opening, (int, float)) and opening > 0
                else None
            )
            record = {
                "pool": str(pool),
                "mint": str(mint),
                "migration_ts": int(timestamp) if isinstance(timestamp, int) else None,
                "source_hour": decision.get("source_hour"),
                "opening_quote_reserve_sol": opening_float,
                "signature": decision.get("signature"),
                "gate_ok": bool(decision.get("gate_ok")),
                "complete_gate": bool(decision.get("complete_gate")),
            }
            previous = by_pool.get(str(pool))
            if previous is not None and previous["migration_ts"] != record["migration_ts"]:
                # Keep the earliest migration timestamp for a pool deterministically.
                if record["migration_ts"] < previous["migration_ts"]:
                    by_pool[str(pool)] = record
            else:
                by_pool[str(pool)] = record
    return sorted(
        by_pool.values(),
        key=lambda r: (
            r["migration_ts"] if isinstance(r["migration_ts"], int) else 10**18,
            r["pool"],
        ),
    )


def _create_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        PRAGMA journal_mode=WAL;
        DROP TABLE IF EXISTS migrations;
        DROP TABLE IF EXISTS candles_1m;
        DROP TABLE IF EXISTS candles_5m;
        DROP TABLE IF EXISTS swaps;
        CREATE TABLE migrations(
            pool TEXT PRIMARY KEY,
            mint TEXT NOT NULL,
            migration_ts INTEGER,
            source_hour TEXT,
            opening_quote_reserve_sol REAL,
            signature TEXT,
            gate_ok INTEGER NOT NULL,
            complete_gate INTEGER NOT NULL
        );
        CREATE TABLE candles_1m(
            pool TEXT NOT NULL,
            ts INTEGER NOT NULL,
            status TEXT,
            open REAL,
            high REAL,
            low REAL,
            close REAL,
            volume_sol REAL,
            buy_volume_sol REAL,
            sell_volume_sol REAL,
            PRIMARY KEY(pool, ts)
        );
        CREATE TABLE candles_5m(
            pool TEXT NOT NULL,
            ts INTEGER NOT NULL,
            status TEXT,
            open REAL,
            high REAL,
            low REAL,
            close REAL,
            volume_sol REAL,
            buy_volume_sol REAL,
            sell_volume_sol REAL,
            PRIMARY KEY(pool, ts)
        );
        CREATE TABLE swaps(
            pool TEXT NOT NULL,
            ts INTEGER NOT NULL,
            block INTEGER,
            tx_index INTEGER,
            ix_index INTEGER,
            inner_index INTEGER,
            breakdown_index INTEGER,
            side TEXT,
            price REAL,
            notional REAL,
            quote_reserve REAL,
            token_reserve REAL,
            quote_delta REAL
        );
        """
    )


def _insert_migrations(connection: sqlite3.Connection, migrations: list[dict[str, Any]]) -> None:
    connection.executemany(
        "INSERT INTO migrations VALUES (?,?,?,?,?,?,?,?)",
        [
            (
                r["pool"],
                r["mint"],
                r["migration_ts"],
                r["source_hour"],
                r["opening_quote_reserve_sol"],
                r["signature"],
                int(r["gate_ok"]),
                int(r["complete_gate"]),
            )
            for r in migrations
        ],
    )


def _load_candles(
    connection: sqlite3.Connection,
    root: Path,
    pools: set[str],
) -> dict[str, int]:
    counts = {"1m": 0, "5m": 0}
    candle_dir = root / "data/candles/stage1_v1_2"
    for interval in ("1m", "5m"):
        table = "candles_1m" if interval == "1m" else "candles_5m"
        sql = f"INSERT INTO {table} VALUES (?,?,?,?,?,?,?,?,?,?)"
        batch: list[tuple[Any, ...]] = []
        for path in sorted(candle_dir.glob(f"*.{interval}.jsonl.zst")):
            for _, row in iter_zstd_json(path):
                pool = row.get("pool")
                if pool not in pools:
                    continue
                batch.append(
                    (
                        pool,
                        int(row["bucket_start_epoch"]),
                        row.get("status"),
                        row.get("open"),
                        row.get("high"),
                        row.get("low"),
                        row.get("close"),
                        row.get("volume_sol"),
                        row.get("buy_volume_sol"),
                        row.get("sell_volume_sol"),
                    )
                )
                if len(batch) >= 5000:
                    connection.executemany(sql, batch)
                    counts[interval] += len(batch)
                    batch.clear()
        if batch:
            connection.executemany(sql, batch)
            counts[interval] += len(batch)
        connection.commit()
        print(f"loaded candles_{interval} rows={counts[interval]}", flush=True)
    return counts


def _parse_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            return int(text)
        if text.startswith("-") and text[1:].isdigit():
            return -int(text[1:])
    return None


def _extract_hour_worker(
    task: tuple[str, str, str, str, str],
) -> tuple[str, int, int]:
    hour, normalized_path, output_path, pools_path, migration_output_path = task
    pools = set(json.loads(Path(pools_path).read_text(encoding="utf-8")))
    count = 0
    migration_count = 0
    with (
        ZstdJsonlWriter(Path(output_path)) as writer,
        ZstdJsonlWriter(Path(migration_output_path)) as migration_writer,
    ):
        for _, row in iter_zstd_json(Path(normalized_path)):
            if row.get("disposition") == "reference_action":
                action = row.get("action")
                reference = row.get("reference") or {}
                timestamp = row.get("timestamp")
                if not isinstance(timestamp, int):
                    continue
                if action == "migrate":
                    target_pool = reference.get("toPool")
                    if (
                        reference.get("toProtocol") == "PUMPSWAP"
                        and target_pool in pools
                    ):
                        migration_writer.write(
                            {
                                "p": target_pool,
                                "m": reference.get("mint") or row.get("mint"),
                                "t": timestamp,
                                "k": "migrate",
                            }
                        )
                        migration_count += 1
                elif action == "createPool":
                    target_pool = row.get("pool") or reference.get("pool")
                    if target_pool in pools:
                        migration_writer.write(
                            {
                                "p": target_pool,
                                "m": reference.get("mint") or row.get("mint"),
                                "t": timestamp,
                                "k": "createPool",
                            }
                        )
                        migration_count += 1
                continue
            if row.get("disposition") != "accepted_research_trade":
                continue
            pool = row.get("pool")
            if pool not in pools:
                continue
            timestamp = row.get("timestamp")
            if not isinstance(timestamp, int):
                continue
            for swap in row.get("swaps") or []:
                if not isinstance(swap, dict) or swap.get("valid") is not True:
                    continue
                if swap.get("price_status") != "ok":
                    continue
                side = swap.get("action")
                if side not in ("buy", "sell"):
                    continue
                price = swap.get("pool_price_sol")
                notional_raw = _parse_int(swap.get("trader_quote_amount_raw"))
                if not isinstance(price, (int, float)) or price <= 0:
                    continue
                if notional_raw is None or notional_raw <= 0:
                    continue
                reserves = swap.get("actual_reserves") or {}
                quote_res = (reserves.get("quote") or {}).get("ui")
                token_res = (reserves.get("token") or {}).get("ui")
                if not (
                    isinstance(quote_res, (int, float))
                    and isinstance(token_res, (int, float))
                    and quote_res > 0
                    and token_res > 0
                ):
                    continue
                quote_delta_raw = _parse_int(swap.get("pool_quote_amount_raw"))
                quote_delta = (
                    quote_delta_raw / 1e9
                    if quote_delta_raw is not None and quote_delta_raw > 0
                    else float(swap.get("pool_quote_amount") or 0.0)
                )
                order_key = swap.get("order_key")
                if isinstance(order_key, list) and len(order_key) >= 5:
                    block, tx_index, ix_index, inner_index, breakdown_index = order_key[:5]
                else:
                    block = row.get("block")
                    tx_index = row.get("txIndex")
                    ix_index = row.get("ixIndex")
                    inner_index = row.get("innerIndex")
                    breakdown_index = swap.get("index")
                writer.write(
                    {
                        "t": timestamp,
                        "p": pool,
                        "sd": side,
                        "pr": float(price),
                        "n": notional_raw / 1e9,
                        "qr": float(quote_res),
                        "tr": float(token_res),
                        "qd": float(quote_delta),
                        "b": block,
                        "tx": tx_index,
                        "ix": ix_index,
                        "in": inner_index,
                        "bd": breakdown_index,
                    }
                )
                count += 1
    return hour, count, migration_count


def _load_swaps(connection: sqlite3.Connection, raw_dir: Path) -> int:
    total = 0
    sql = "INSERT INTO swaps VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)"
    batch: list[tuple[Any, ...]] = []
    for path in sorted(raw_dir.glob("*.jsonl.zst")):
        for _, row in iter_zstd_json(path):
            batch.append(
                (
                    row["p"],
                    int(row["t"]),
                    row.get("b"),
                    row.get("tx"),
                    row.get("ix"),
                    row.get("in"),
                    row.get("bd"),
                    row.get("sd"),
                    row.get("pr"),
                    row.get("n"),
                    row.get("qr"),
                    row.get("tr"),
                    row.get("qd"),
                )
            )
            if len(batch) >= 10000:
                connection.executemany(sql, batch)
                total += len(batch)
                batch.clear()
        connection.commit()
    if batch:
        connection.executemany(sql, batch)
        total += len(batch)
        connection.commit()
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_swaps_pool_ts ON swaps("
        "pool, ts, block, tx_index, ix_index, inner_index, breakdown_index)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_candles_1m_pool_ts ON candles_1m(pool, ts)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_candles_5m_pool_ts ON candles_5m(pool, ts)"
    )
    connection.commit()
    return total


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default="experiments/stage1_phase_72h")
    parser.add_argument(
        "--out-dir",
        default="experiments/stage1_phase_72h/analysis/exploratory_72h",
    )
    parser.add_argument("--jobs", type=int, default=6)
    parser.add_argument("--stage", choices=("all", "candles", "swaps"), default="all")
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[1]
    root = (repo / args.root).resolve() if not Path(args.root).is_absolute() else Path(args.root)
    out_dir = (
        (repo / args.out_dir).resolve()
        if not Path(args.out_dir).is_absolute()
        else Path(args.out_dir)
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    migrations = _load_migrations(root)
    (out_dir / "migrations.json").write_text(
        json.dumps(migrations, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    pools = {r["pool"] for r in migrations}
    pools_path = out_dir / "pools.json"
    pools_path.write_text(json.dumps(sorted(pools), indent=2) + "\n", encoding="utf-8")
    print(f"migrations={len(migrations)} pools={len(pools)}", flush=True)

    db_path = out_dir / "market.sqlite"
    candles_meta_path = out_dir / "market_metadata_candles.json"
    candle_counts: dict[str, int] = {}
    if args.stage in ("all", "candles"):
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(db_path) + suffix)
            if candidate.exists():
                candidate.unlink()
        connection = sqlite3.connect(db_path)
        _create_schema(connection)
        _insert_migrations(connection, migrations)
        connection.commit()
        candle_counts = _load_candles(connection, root, pools)
        connection.close()
        candles_meta_path.write_text(
            json.dumps(candle_counts, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    elif candles_meta_path.exists():
        candle_counts = json.loads(candles_meta_path.read_text(encoding="utf-8"))
    if args.stage == "candles":
        print(json.dumps({"candle_rows": candle_counts}, sort_keys=True), flush=True)
        return

    raw_dir = out_dir / "swaps_raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    for old in raw_dir.glob("*.jsonl.zst"):
        old.unlink()
    migrations_raw_dir = out_dir / "migrations_raw"
    migrations_raw_dir.mkdir(parents=True, exist_ok=True)
    for old in migrations_raw_dir.glob("*.jsonl.zst"):
        old.unlink()
    hours = sorted(
        p.name.removesuffix(".jsonl.zst")
        for p in (root / "data/normalized/stage1_v1_1").glob("*.jsonl.zst")
    )
    tasks = [
        (
            hour,
            str(root / "data/normalized/stage1_v1_1" / f"{hour}.jsonl.zst"),
            str(raw_dir / f"{hour}.jsonl.zst"),
            str(pools_path),
            str(migrations_raw_dir / f"{hour}.jsonl.zst"),
        )
        for hour in hours
    ]
    print(f"extracting swaps for {len(tasks)} hours with {args.jobs} workers", flush=True)
    total_swap_events = 0
    context = multiprocessing.get_context("fork")
    with ProcessPoolExecutor(max_workers=args.jobs, mp_context=context) as executor:
        for hour, count, _migration_count in executor.map(_extract_hour_worker, tasks):
            total_swap_events += count
            print(f"extracted {hour} swaps={count}", flush=True)
    migrate_ts: dict[str, int] = {}
    create_ts: dict[str, int] = {}
    for path in sorted(migrations_raw_dir.glob("*.jsonl.zst")):
        for _, row in iter_zstd_json(path):
            target = migrate_ts if row["k"] == "migrate" else create_ts
            pool = row["p"]
            ts = int(row["t"])
            if pool not in target or ts < target[pool]:
                target[pool] = ts
    missing_ts = 0
    for record in migrations:
        pool = record["pool"]
        ts = migrate_ts.get(pool, create_ts.get(pool))
        if ts is None:
            missing_ts += 1
        record["migration_ts"] = ts
    if missing_ts:
        print(f"warning: migration timestamp missing for {missing_ts} pools", flush=True)
    migrations = sorted(
        migrations,
        key=lambda r: (
            r["migration_ts"] if isinstance(r["migration_ts"], int) else 10**18,
            r["pool"],
        ),
    )
    (out_dir / "migrations.json").write_text(
        json.dumps(migrations, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    connection = sqlite3.connect(db_path)
    connection.executemany(
        "UPDATE migrations SET migration_ts = ? WHERE pool = ?",
        [(record["migration_ts"], record["pool"]) for record in migrations],
    )
    connection.commit()
    loaded_swaps = _load_swaps(connection, raw_dir)
    connection.close()
    metadata = {
        "schema_version": "exploratory_72h_market_cache_v1",
        "root": args.root,
        "migrations_count": len(migrations),
        "pool_count": len(pools),
        "candle_rows": candle_counts,
        "extracted_swap_events": total_swap_events,
        "loaded_swaps": loaded_swaps,
        "migrations_missing_timestamp": missing_ts,
        "hours_count": len(hours),
        "database": (
            db_path.relative_to(repo).as_posix()
            if repo in db_path.parents
            else str(db_path)
        ),
    }
    (out_dir / "market_metadata.json").write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(metadata, sort_keys=True), flush=True)


if __name__ == "__main__":
    sys.exit(main())

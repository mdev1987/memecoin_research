import sqlite3

from memecoin_research.backtest.store import SQLiteMarketStore


def test_sqlite_market_store_queries(tmp_path):
    db = tmp_path / "market.sqlite"
    con = sqlite3.connect(db)
    con.executescript(
        """
        CREATE TABLE candles_1m(pool TEXT, ts INTEGER, status TEXT, open REAL, high REAL, low REAL,
            close REAL, volume_sol REAL, buy_volume_sol REAL, sell_volume_sol REAL);
        CREATE TABLE candles_5m(pool TEXT, ts INTEGER, status TEXT, open REAL, high REAL, low REAL,
            close REAL, volume_sol REAL, buy_volume_sol REAL, sell_volume_sol REAL);
        CREATE TABLE swaps(pool TEXT, ts INTEGER, block INTEGER, tx_index INTEGER, ix_index INTEGER,
            inner_index INTEGER, breakdown_index INTEGER, side TEXT, price REAL, notional REAL,
            quote_reserve REAL, token_reserve REAL, quote_delta REAL);
        """
    )
    con.execute(
        "INSERT INTO candles_1m VALUES ('p', 60, 'valid', 1, 1.1, 0.9, 1.0, 2.0, 1.5, 0.5)"
    )
    con.execute(
        "INSERT INTO candles_5m VALUES ('p', 0, 'valid', 1, 1.1, 0.9, 1.0, 2.0, 1.5, 0.5)"
    )
    con.execute(
        "INSERT INTO swaps VALUES ('p', 10, 1, 1, 1, 0, 0, 'buy', 1.0, 0.2, 20.0, 20.0, 0.2)"
    )
    con.commit()
    con.close()
    store = SQLiteMarketStore(db)
    try:
        assert store.rows_1m("p")[0]["bucket_start_epoch"] == 60
        assert store.rows_5m("p")[0]["volume_sol"] == 2.0
        swap = store.first_swap_at_or_after("p", 5, 15)
        assert swap is not None and swap["quote_delta"] == 0.2
        assert len(store.swaps_between("p", 0, 20)) == 1
        assert store.last_swap_at_or_before("p", 20)["ts"] == 10
        assert len(store.atr_5m_series("p")) == 1
    finally:
        store.close()

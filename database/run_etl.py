from pathlib import Path

import duckdb

BASE = Path(__file__).resolve().parent
DB_PATH = BASE.parent / "data" / "market_dwh.duckdb"
SQL_PATH = BASE / "etl_pipeline.sql"
TABEL = ["dim_saham", "dim_broker", "dim_date",
         "fact_stock_daily", "fact_broker_summary", "fact_orderbook_quote"]


def run_etl(log=print):
    con = duckdb.connect(str(DB_PATH))
    try:
        con.execute(SQL_PATH.read_text(encoding="utf-8"))
        hasil = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABEL}
    finally:
        con.close()
    log("ETL selesai. Jumlah baris sekarang:")
    for t, n in hasil.items():
        log(f"  {t:<22} {n}")
    return hasil


if __name__ == "__main__":
    run_etl()
    con = duckdb.connect(str(DB_PATH), read_only=True)
    print("\nTop 5 broker berdasarkan nilai transaksi:")
    print(con.execute("""
        SELECT d.full_date, b.broker_code, b.broker_name, f.trade_value, f.frequency
        FROM fact_broker_summary f
        JOIN dim_broker b USING (broker_key)
        JOIN dim_date d USING (date_key)
        ORDER BY d.full_date DESC, f.trade_value DESC LIMIT 5
    """).df().to_string(index=False))
    print("\nBid-Ask spread per saham:")
    print(con.execute("""
        SELECT d.full_date, s.ticker, f.source, f.bid, f.ask, f.spread, f.spread_pct
        FROM fact_orderbook_quote f
        JOIN dim_saham s USING (saham_key)
        JOIN dim_date d USING (date_key)
        ORDER BY f.source, s.ticker
    """).df().to_string(index=False))
    con.close()
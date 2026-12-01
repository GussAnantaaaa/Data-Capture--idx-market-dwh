from pathlib import Path

import duckdb

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "market_dwh.duckdb"
DB_PATH.parent.mkdir(exist_ok=True)

STATEMENTS = [
    # ---------- Sequence: penghasil nomor ID otomatis ----------
    "CREATE SEQUENCE IF NOT EXISTS seq_stg_stock START 1",
    "CREATE SEQUENCE IF NOT EXISTS seq_stg_broker START 1",
    "CREATE SEQUENCE IF NOT EXISTS seq_stg_quote START 1",
    "CREATE SEQUENCE IF NOT EXISTS seq_saham START 1",
    "CREATE SEQUENCE IF NOT EXISTS seq_broker START 1",
    "CREATE SEQUENCE IF NOT EXISTS seq_fact_quote START 1",

    # ---------- LAYER 1: STAGING (data mentah) ----------
    """CREATE TABLE IF NOT EXISTS stg_stock_summary (
        stg_id        BIGINT DEFAULT nextval('seq_stg_stock'),
        captured_at   TIMESTAMP DEFAULT current_timestamp,
        trade_date    DATE,
        stock_code    VARCHAR,
        stock_name    VARCHAR,
        previous      DOUBLE,
        open_price    DOUBLE,
        high          DOUBLE,
        low           DOUBLE,
        close_price   DOUBLE,
        price_change  DOUBLE,
        trade_volume  DOUBLE,
        trade_value   DOUBLE,
        frequency     DOUBLE,
        bid           DOUBLE,
        bid_volume    DOUBLE,
        offer         DOUBLE,
        offer_volume  DOUBLE,
        foreign_buy   DOUBLE,
        foreign_sell  DOUBLE
    )""",
    """CREATE TABLE IF NOT EXISTS stg_broker_summary (
        stg_id        BIGINT DEFAULT nextval('seq_stg_broker'),
        captured_at   TIMESTAMP DEFAULT current_timestamp,
        trade_date    DATE,
        broker_code   VARCHAR,
        broker_name   VARCHAR,
        trade_volume  DOUBLE,
        trade_value   DOUBLE,
        frequency     DOUBLE
    )""",
    """CREATE TABLE IF NOT EXISTS stg_orderbook_quote (
        stg_id        BIGINT DEFAULT nextval('seq_stg_quote'),
        captured_at   TIMESTAMP DEFAULT current_timestamp,
        source        VARCHAR,
        ticker        VARCHAR,
        bid           DOUBLE,
        ask           DOUBLE,
        bid_size      DOUBLE,
        ask_size      DOUBLE,
        last_price    DOUBLE
    )""",

    # ---------- LAYER 2: DIMENSI ----------
    """CREATE TABLE IF NOT EXISTS dim_saham (
        saham_key     INTEGER PRIMARY KEY DEFAULT nextval('seq_saham'),
        ticker        VARCHAR UNIQUE NOT NULL,
        nama_emiten   VARCHAR,
        sektor        VARCHAR
    )""",
    """CREATE TABLE IF NOT EXISTS dim_broker (
        broker_key    INTEGER PRIMARY KEY DEFAULT nextval('seq_broker'),
        broker_code   VARCHAR UNIQUE NOT NULL,
        broker_name   VARCHAR
    )""",
    """CREATE TABLE IF NOT EXISTS dim_date (
        date_key      INTEGER PRIMARY KEY,
        full_date     DATE UNIQUE NOT NULL,
        year          INTEGER,
        month         INTEGER,
        day           INTEGER,
        day_name      VARCHAR,
        is_weekend    BOOLEAN
    )""",

    # ---------- LAYER 2: FAKTA ----------
    """CREATE TABLE IF NOT EXISTS fact_orderbook_quote (
        quote_id      BIGINT PRIMARY KEY DEFAULT nextval('seq_fact_quote'),
        date_key      INTEGER REFERENCES dim_date(date_key),
        saham_key     INTEGER REFERENCES dim_saham(saham_key),
        captured_at   TIMESTAMP,
        source        VARCHAR,
        bid           DOUBLE,
        ask           DOUBLE,
        bid_size      DOUBLE,
        ask_size      DOUBLE,
        spread        DOUBLE,
        spread_pct    DOUBLE
    )""",
    """CREATE TABLE IF NOT EXISTS fact_broker_summary (
        date_key      INTEGER REFERENCES dim_date(date_key),
        broker_key    INTEGER REFERENCES dim_broker(broker_key),
        trade_volume  DOUBLE,
        trade_value   DOUBLE,
        frequency     DOUBLE,
        PRIMARY KEY (date_key, broker_key)
    )""",

    # ---------- SEED: isi awal dimensi ----------
    """INSERT OR IGNORE INTO dim_saham (ticker, nama_emiten, sektor) VALUES
        ('BBCA', 'Bank Central Asia Tbk.', 'Keuangan'),
        ('BBRI', 'Bank Rakyat Indonesia (Persero) Tbk.', 'Keuangan'),
        ('BMRI', 'Bank Mandiri (Persero) Tbk.', 'Keuangan'),
        ('TLKM', 'Telkom Indonesia (Persero) Tbk.', 'Infrastruktur'),
        ('ASII', 'Astra International Tbk.', 'Perindustrian'),
        ('ADRO', 'Alamtri Resources Indonesia Tbk.', 'Energi'),
        ('ICBP', 'Indofood CBP Sukses Makmur Tbk.', 'Konsumer Primer')""",
    """INSERT OR IGNORE INTO dim_date
        SELECT CAST(strftime(d, '%Y%m%d') AS INTEGER),
               d, year(d), month(d), day(d), dayname(d), isodow(d) >= 6
        FROM (SELECT CAST(t AS DATE) AS d
              FROM generate_series(DATE '2026-01-01', DATE '2027-12-31',
                                   INTERVAL 1 DAY) AS g(t))""",
]

con = duckdb.connect(str(DB_PATH))
for sql in STATEMENTS:
    con.execute(sql)

print("Database:", DB_PATH)
print("\nDaftar tabel:")
for (nama,) in con.execute("SHOW TABLES").fetchall():
    jumlah = con.execute(f"SELECT COUNT(*) FROM {nama}").fetchone()[0]
    print(f"  {nama:<22} {jumlah} baris")

print("\nIsi dim_saham:")
print(con.execute("SELECT * FROM dim_saham ORDER BY saham_key").df().to_string(index=False))
con.close()
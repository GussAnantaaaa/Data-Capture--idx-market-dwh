-- ETL: Staging -> Star Schema. Aman dijalankan berulang kali (idempotent).

-- 0. Tabel fakta tambahan: ringkasan perdagangan harian per saham
CREATE TABLE IF NOT EXISTS fact_stock_daily (
    date_key       INTEGER REFERENCES dim_date(date_key),
    saham_key      INTEGER REFERENCES dim_saham(saham_key),
    previous_price DOUBLE,
    open_price     DOUBLE,
    high_price     DOUBLE,
    low_price      DOUBLE,
    close_price    DOUBLE,
    price_change   DOUBLE,
    trade_volume   DOUBLE,
    trade_value    DOUBLE,
    frequency      DOUBLE,
    foreign_buy    DOUBLE,
    foreign_sell   DOUBLE,
    PRIMARY KEY (date_key, saham_key)
);

-- 1. dim_broker: ambil kode & nama broker unik dari staging
INSERT INTO dim_broker (broker_code, broker_name)
SELECT broker_code, arg_max(broker_name, captured_at)
FROM stg_broker_summary
GROUP BY broker_code
ON CONFLICT (broker_code) DO NOTHING;

-- 2. fact_broker_summary: satu baris per broker per hari (capture terbaru menang)
INSERT INTO fact_broker_summary (date_key, broker_key, trade_volume, trade_value, frequency)
SELECT d.date_key, b.broker_key, s.trade_volume, s.trade_value, s.frequency
FROM (
    SELECT *, row_number() OVER (
        PARTITION BY trade_date, broker_code ORDER BY captured_at DESC
    ) AS rn
    FROM stg_broker_summary
) s
JOIN dim_date   d ON d.full_date   = s.trade_date
JOIN dim_broker b ON b.broker_code = s.broker_code
WHERE s.rn = 1
ON CONFLICT (date_key, broker_key) DO UPDATE SET
    trade_volume = excluded.trade_volume,
    trade_value  = excluded.trade_value,
    frequency    = excluded.frequency;

-- 3. fact_stock_daily: satu baris per saham per hari (capture terbaru menang)
INSERT INTO fact_stock_daily
SELECT d.date_key, sh.saham_key, s.previous, s.open_price, s.high, s.low, s.close_price,
       s.price_change, s.trade_volume, s.trade_value, s.frequency, s.foreign_buy, s.foreign_sell
FROM (
    SELECT *, row_number() OVER (
        PARTITION BY trade_date, stock_code ORDER BY captured_at DESC
    ) AS rn
    FROM stg_stock_summary
) s
JOIN dim_date  d  ON d.full_date = s.trade_date
JOIN dim_saham sh ON sh.ticker   = s.stock_code
WHERE s.rn = 1
ON CONFLICT (date_key, saham_key) DO UPDATE SET
    previous_price = excluded.previous_price,
    open_price     = excluded.open_price,
    high_price     = excluded.high_price,
    low_price      = excluded.low_price,
    close_price    = excluded.close_price,
    price_change   = excluded.price_change,
    trade_volume   = excluded.trade_volume,
    trade_value    = excluded.trade_value,
    frequency      = excluded.frequency,
    foreign_buy    = excluded.foreign_buy,
    foreign_sell   = excluded.foreign_sell;

-- 4. fact_orderbook_quote
--    - IDX_EOD: data penutupan, SATU baris per saham per hari (capture terbaru menang)
--    - YAHOO  : snapshot dari waktu ke waktu, semua capture disimpan
--    - Data kotor dibuang: bid/ask kosong, nol, atau ask < bid

-- 4a. Bangun ulang bagian IDX_EOD dari staging (staging menyimpan seluruh riwayat)
DELETE FROM fact_orderbook_quote WHERE source = 'IDX_EOD';

INSERT INTO fact_orderbook_quote
    (date_key, saham_key, captured_at, source, bid, ask, bid_size, ask_size, spread, spread_pct)
SELECT d.date_key, sh.saham_key, x.captured_at, x.source,
       x.bid, x.ask, x.bid_size, x.ask_size,
       x.ask - x.bid,
       round((x.ask - x.bid) / x.bid * 100, 4)
FROM (
    SELECT q.*, s.trade_date AS q_date,
           row_number() OVER (
               PARTITION BY q.ticker, s.trade_date ORDER BY q.captured_at DESC
           ) AS rn
    FROM stg_orderbook_quote q
    ASOF JOIN stg_stock_summary s
         ON q.ticker = s.stock_code AND q.captured_at >= s.captured_at
    WHERE q.source = 'IDX_EOD'
) x
JOIN dim_saham sh ON sh.ticker   = x.ticker
JOIN dim_date  d  ON d.full_date = x.q_date
WHERE x.rn = 1
  AND x.bid > 0 AND x.ask > 0 AND x.ask >= x.bid;

-- 4b. Tambahkan snapshot YAHOO yang belum ada
INSERT INTO fact_orderbook_quote
    (date_key, saham_key, captured_at, source, bid, ask, bid_size, ask_size, spread, spread_pct)
SELECT d.date_key, sh.saham_key, q.captured_at, q.source,
       q.bid, q.ask, q.bid_size, q.ask_size,
       q.ask - q.bid,
       round((q.ask - q.bid) / q.bid * 100, 4)
FROM stg_orderbook_quote q
JOIN dim_saham sh ON sh.ticker   = q.ticker
JOIN dim_date  d  ON d.full_date = CAST(q.captured_at AS DATE)
WHERE q.source = 'YAHOO'
  AND q.bid > 0 AND q.ask > 0 AND q.ask >= q.bid
  AND NOT EXISTS (
      SELECT 1 FROM fact_orderbook_quote f
      WHERE f.saham_key = sh.saham_key
        AND f.captured_at = q.captured_at
        AND f.source = 'YAHOO'
  );
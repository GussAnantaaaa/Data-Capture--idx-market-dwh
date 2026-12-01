import duckdb

c = duckdb.connect("data/market_dwh.duckdb", read_only=True)
print(c.execute("""
    SELECT source, count(*) AS baris, max(captured_at) AS capture_terakhir
    FROM fact_orderbook_quote GROUP BY 1 ORDER BY 1
""").df().to_string(index=False))
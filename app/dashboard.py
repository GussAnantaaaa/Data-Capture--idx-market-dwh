import sys
import tempfile
from datetime import datetime
from pathlib import Path

import duckdb
import plotly.express as px
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))            # supaya "database" bisa di-import
sys.path.insert(0, str(ROOT / "capture"))  # supaya "capture_worker" bisa di-import

from capture_worker import run_capture
from database.run_etl import run_etl

DB_PATH = ROOT / "data" / "market_dwh.duckdb"
TABEL_STAGING = ["stg_stock_summary", "stg_broker_summary", "stg_orderbook_quote"]
TABEL_DWH = ["fact_orderbook_quote", "fact_broker_summary", "fact_stock_daily"]

st.set_page_config(page_title="IDX Market DWH", page_icon="📊", layout="wide")


# ---------- Helper database ----------
# Koneksi DuckDB SELALU dibuka sebentar lalu ditutup lagi. Ini penting: kalau ada
# koneksi yang menggantung, tombol capture (yang menulis ke database) akan error.
def query(sql, params=None):
    con = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        return con.execute(sql, params or []).df()
    finally:
        con.close()


def hitung_baris(daftar_tabel):
    """Jumlah baris per tabel. Tabel yang belum ada (ETL belum pernah jalan) -> None."""
    con = duckdb.connect(str(DB_PATH), read_only=True)
    hasil = {}
    try:
        for t in daftar_tabel:
            try:
                hasil[t] = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            except duckdb.CatalogException:
                hasil[t] = None
    finally:
        con.close()
    return hasil


def tampil(n):
    return "belum ada" if n is None else f"{n:,}"


# ---------- Header ----------
st.title("📊 IDX Market Data Capture & Data Warehouse")
st.caption("7 emiten: BBCA, BBRI, BMRI, TLKM, ASII, ADRO, ICBP  |  "
           "Sumber: IDX Official API & Yahoo Finance  |  DWH: DuckDB (Star Schema)")

tab1, tab2, tab3, tab4 = st.tabs([
    "🚀 Live Capture",
    "📈 Orderbook",
    "🏦 Broker Summary",
    "🗄️ Data Warehouse",
])

# ---------- Tab 1: Live Capture ----------
with tab1:
    st.subheader("Live Data Capture")
    st.write("Tombol di bawah menjalankan satu siklus penuh: **capture** dari IDX dan "
             "Yahoo Finance ke tabel Staging, lalu **ETL** ke tabel Dimensi dan Fakta.")

    if st.button("▶ Jalankan Data Capture Sekarang", type="primary"):
        baris_log = []

        def catat(teks):
            baris_log.append(f"[{datetime.now():%H:%M:%S}] {teks}")

        hasil = None
        with st.spinner("Mengambil data dari sumber..."):
            try:
                hasil = run_capture(log=catat)
                run_etl(log=catat)
            except Exception as e:
                catat(f"ERROR: {type(e).__name__}: {e}")
        st.session_state["log"] = baris_log

        if hasil is None:
            st.error("Proses berhenti karena error. Lihat log di bawah.")
        elif hasil["stock_summary"] == 0 or hasil["broker_summary"] == 0:
            st.warning("Sebagian data IDX gagal diambil (lihat log). "
                       "Data Yahoo tetap tersimpan. Coba lagi beberapa saat.")
        else:
            st.success(f"Capture selesai dalam {hasil['detik']} detik.")

    if "log" in st.session_state:
        st.markdown("**Log eksekusi terakhir**")
        st.code("\n".join(st.session_state["log"]), language="text")

    st.divider()
    st.markdown("**Status database sekarang**")

    st.caption("Layer Staging (data mentah, bertambah tiap capture)")
    kolom = st.columns(3)
    for k, (tabel, n) in zip(kolom, hitung_baris(TABEL_STAGING).items()):
        k.metric(tabel, tampil(n))

    st.caption("Layer Data Warehouse (data bersih, tanpa duplikat)")
    kolom = st.columns(3)
    for k, (tabel, n) in zip(kolom, hitung_baris(TABEL_DWH).items()):
        k.metric(tabel, tampil(n))

    terakhir = query("SELECT max(captured_at) AS t FROM stg_orderbook_quote")["t"][0]
    st.caption(f"Capture terakhir: {terakhir if terakhir is not None else 'belum ada'}")

# ---------- Tab 2-4: dikerjakan di tahap berikutnya ----------
with tab2:
    st.subheader("Monitoring Orderbook & Bid-Ask Spread")
    st.write("**Spread** = selisih harga jual terendah (Ask) dan harga beli tertinggi (Bid). "
             "Makin kecil spread, makin mudah saham itu diperjualbelikan.")

    NAMA_SUMBER = {
        "IDX_EOD": "IDX: posisi penutupan (dengan volume antrean)",
        "YAHOO": "Yahoo Finance: snapshot terbaru (tanpa volume antrean)",
    }
    sumber = st.radio("Sumber data", list(NAMA_SUMBER), horizontal=True,
                      format_func=lambda x: NAMA_SUMBER[x])

    try:
        df = query("""
            SELECT s.ticker, d.full_date AS tanggal, f.captured_at,
                   f.bid, f.ask, f.spread, f.spread_pct, f.bid_size, f.ask_size
            FROM fact_orderbook_quote f
            JOIN dim_saham s USING (saham_key)
            JOIN dim_date  d USING (date_key)
            WHERE f.source = ?
            QUALIFY row_number() OVER (
                PARTITION BY f.saham_key ORDER BY f.captured_at DESC) = 1
            ORDER BY s.ticker
        """, [sumber])
    except duckdb.CatalogException:
        df = None

    if df is None or df.empty:
        st.info("Belum ada data orderbook. Jalankan capture di tab Live Capture.")
    else:
        kecil = df.loc[df["spread_pct"].idxmin()]
        besar = df.loc[df["spread_pct"].idxmax()]
        m1, m2, m3 = st.columns(3)
        m1.metric("Spread terkecil", f"{kecil['ticker']}  {kecil['spread_pct']:.3f}%")
        m2.metric("Spread terbesar", f"{besar['ticker']}  {besar['spread_pct']:.3f}%")
        m3.metric("Data per", str(df["captured_at"].max())[:19])

        st.dataframe(
            df.drop(columns="captured_at").rename(columns={
                "ticker": "Saham", "tanggal": "Tanggal", "bid": "Bid", "ask": "Ask",
                "spread": "Spread", "spread_pct": "Spread %",
                "bid_size": "Volume Bid", "ask_size": "Volume Ask"}),
            hide_index=True, width="stretch")

        fig = px.bar(df, x="ticker", y="spread_pct", text_auto=".3f",
                     labels={"ticker": "Saham", "spread_pct": "Spread (%)"},
                     title="Spread per saham (% dari harga Bid)")
        st.plotly_chart(fig, width="stretch")

        if sumber == "IDX_EOD":
            vol = df.melt(id_vars="ticker", value_vars=["bid_size", "ask_size"],
                          var_name="sisi", value_name="volume")
            vol["sisi"] = vol["sisi"].map({"bid_size": "Bid (antrean beli)",
                                           "ask_size": "Ask (antrean jual)"})
            fig = px.bar(vol, x="ticker", y="volume", color="sisi", barmode="group",
                         labels={"ticker": "Saham", "volume": "Volume antrean", "sisi": ""},
                         title="Antrean beli vs antrean jual (posisi penutupan IDX)")
            st.plotly_chart(fig, width="stretch")
        else:
            st.caption("Yahoo hanya menyediakan harga Bid/Ask, tanpa volume antrean. "
                       "Pilih sumber IDX untuk melihat perbandingan antrean beli/jual.")

    st.divider()
    st.markdown("**Pergerakan spread dari waktu ke waktu (snapshot Yahoo)**")
    try:
        waktu = query("""
            SELECT s.ticker, f.captured_at, f.spread_pct
            FROM fact_orderbook_quote f
            JOIN dim_saham s USING (saham_key)
            WHERE f.source = 'YAHOO'
            ORDER BY f.captured_at
        """)
    except duckdb.CatalogException:
        waktu = None

    if waktu is None or waktu["captured_at"].nunique() < 2:
        st.info("Grafik ini butuh minimal 2 kali capture. "
                "Jalankan capture lagi di tab Live Capture, atau biarkan scheduler berjalan.")
    else:
        fig = px.line(waktu, x="captured_at", y="spread_pct", color="ticker", markers=True,
                      labels={"captured_at": "Waktu capture", "spread_pct": "Spread (%)",
                              "ticker": "Saham"})
        st.plotly_chart(fig, width="stretch")
with tab3:
    st.subheader("Analisis Broker Summary")
    st.caption("Catatan sumber data: angka IDX ini adalah total transaksi tiap sekuritas di "
               "SELURUH pasar (bukan hanya 7 emiten kita), dan tidak memisahkan sisi beli/jual. "
               "Jadi net buy/sell per saham tidak bisa dihitung dari sumber ini.")

    try:
        riwayat = query("""
            SELECT d.full_date AS tanggal, b.broker_code AS kode, b.broker_name AS nama,
                   f.trade_value AS nilai, f.trade_volume AS volume, f.frequency AS frekuensi
            FROM fact_broker_summary f
            JOIN dim_broker b USING (broker_key)
            JOIN dim_date   d USING (date_key)
        """)
    except duckdb.CatalogException:
        riwayat = None

    if riwayat is None or riwayat.empty:
        st.info("Belum ada data broker. Jalankan capture di tab Live Capture.")
    else:
        riwayat["nilai_miliar"] = riwayat["nilai"] / 1e9
        daftar_tanggal = sorted(riwayat["tanggal"].unique(), reverse=True)
        tgl = st.selectbox("Tanggal perdagangan", daftar_tanggal,
                           format_func=lambda t: str(t)[:10])

        hari = riwayat[riwayat["tanggal"] == tgl].copy()
        hari["label"] = hari["kode"] + " - " + hari["nama"]
        total = hari["nilai"].sum()
        hari["porsi_pct"] = hari["nilai"] / total * 100
        # nilai rata-rata per transaksi (juta Rp); NaN bila broker tidak bertransaksi
        hari["rata_juta"] = hari["nilai"] / hari["frekuensi"].where(hari["frekuensi"] > 0) / 1e6
        hari = hari.sort_values("nilai", ascending=False)

        aktif = int((hari["frekuensi"] > 0).sum())
        porsi_top5 = hari.head(5)["nilai"].sum() / total * 100
        c1, c2, c3 = st.columns(3)
        c1.metric("Total nilai semua broker", f"Rp {total / 1e12:,.2f} T")
        c2.metric("Broker aktif", f"{aktif} dari {len(hari)}")
        c3.metric("Porsi 5 broker teratas", f"{porsi_top5:.1f}%")

        n = st.slider("Tampilkan berapa broker teratas?", 5, 30, 10)
        fig = px.bar(hari.head(n), x="nilai_miliar", y="label", orientation="h",
                     text_auto=",.0f",
                     labels={"nilai_miliar": "Nilai transaksi (Rp miliar)", "label": ""},
                     title=f"{n} broker dengan nilai transaksi terbesar")
        fig.update_layout(yaxis=dict(autorange="reversed"))
        st.plotly_chart(fig, width="stretch")

        st.markdown("**Frekuensi vs nilai transaksi** (tiap titik = 1 broker)")
        titik = hari[(hari["frekuensi"] > 0) & (hari["nilai"] > 0)]
        fig = px.scatter(titik, x="frekuensi", y="nilai_miliar", hover_name="label",
                         log_x=True, log_y=True,
                         labels={"frekuensi": "Jumlah transaksi (skala log)",
                                 "nilai_miliar": "Nilai (Rp miliar, skala log)"})
        st.plotly_chart(fig, width="stretch")
        st.caption("Titik yang tinggi namun ke kiri = sedikit transaksi bernilai besar "
                   "(ciri broker institusi). Titik di kanan bawah = banyak transaksi kecil "
                   "(ciri broker ritel).")

        with st.expander("Tabel lengkap semua broker"):
            tabel = hari[["kode", "nama", "nilai_miliar", "porsi_pct",
                          "frekuensi", "rata_juta"]].round(2)
            st.dataframe(tabel.rename(columns={
                "kode": "Kode", "nama": "Broker", "nilai_miliar": "Nilai (Rp miliar)",
                "porsi_pct": "Porsi (%)", "frekuensi": "Frekuensi",
                "rata_juta": "Rata-rata per transaksi (Rp juta)"}),
                hide_index=True, width="stretch")

        st.divider()
        st.markdown("**Tren nilai transaksi harian per broker**")
        if len(daftar_tanggal) < 2:
            st.info("Tren butuh data minimal 2 hari bursa. Capture lagi di hari bursa berikutnya "
                    "(setelah pukul 16.30 WIB), atau biarkan scheduler berjalan.")
        else:
            nama_label = dict(zip(hari["kode"], hari["label"]))
            pilihan = st.multiselect("Pilih broker", list(nama_label),
                                     default=list(hari.head(5)["kode"]),
                                     format_func=lambda k: nama_label[k])
            tren = riwayat[riwayat["kode"].isin(pilihan)].sort_values("tanggal")
            if tren.empty:
                st.info("Pilih minimal 1 broker.")
            else:
                fig = px.line(tren, x="tanggal", y="nilai_miliar", color="kode", markers=True,
                              labels={"tanggal": "Tanggal", "nilai_miliar": "Nilai (Rp miliar)",
                                      "kode": "Broker"})
                st.plotly_chart(fig, width="stretch")
with tab4:
    st.subheader("Eksplorasi Data Warehouse & Export")

    LAYER = {
        "dim_saham": "Dimensi", "dim_broker": "Dimensi", "dim_date": "Dimensi",
        "fact_orderbook_quote": "Fakta", "fact_broker_summary": "Fakta",
        "fact_stock_daily": "Fakta",
        "stg_stock_summary": "Staging", "stg_broker_summary": "Staging",
        "stg_orderbook_quote": "Staging",
    }

    def tabel_ke_bytes(nama_tabel, format_file):
        """Isi tabel sebagai bytes (CSV atau Parquet) untuk tombol unduh.
        Parquet dibuat oleh DuckDB sendiri, jadi tidak perlu library tambahan."""
        con = duckdb.connect(str(DB_PATH), read_only=True)
        try:
            if format_file == "csv":
                return con.execute(f"SELECT * FROM {nama_tabel}").df().to_csv(
                    index=False).encode("utf-8")
            with tempfile.TemporaryDirectory() as tmp:
                f = Path(tmp) / f"{nama_tabel}.parquet"
                path_sql = f.as_posix().replace("'", "''")
                con.execute(f"COPY (SELECT * FROM {nama_tabel}) TO '{path_sql}' (FORMAT PARQUET)")
                return f.read_bytes()
        finally:
            con.close()

    def ekspor_semua():
        """Tulis semua tabel ke data/exports/ dalam format Parquet dan CSV."""
        folder = ROOT / "data" / "exports"
        folder.mkdir(parents=True, exist_ok=True)
        ditulis = []
        con = duckdb.connect(str(DB_PATH), read_only=True)
        try:
            for t in LAYER:
                try:
                    for ext, opsi in (("parquet", "FORMAT PARQUET"), ("csv", "FORMAT CSV, HEADER")):
                        path_sql = (folder / f"{t}.{ext}").as_posix().replace("'", "''")
                        con.execute(f"COPY (SELECT * FROM {t}) TO '{path_sql}' ({opsi})")
                    ditulis.append(t)
                except duckdb.CatalogException:
                    pass  # tabel belum ada (ETL belum pernah jalan)
        finally:
            con.close()
        return folder, ditulis

    # ----- Diagram Star Schema -----
    DOT_STAR = r"""
    digraph star {
      rankdir=LR;
      node [shape=box, style="rounded,filled", fontname="Helvetica", fontsize=11];
      dim_saham  [label="dim_saham\nticker, nama, sektor", fillcolor="#cfe8ff"];
      dim_broker [label="dim_broker\nkode & nama broker", fillcolor="#cfe8ff"];
      dim_date   [label="dim_date\ntanggal, bulan, hari", fillcolor="#cfe8ff"];
      fact_orderbook_quote [label="fact_orderbook_quote\nbid, ask, spread, volume antrean", fillcolor="#ffe0b8"];
      fact_stock_daily     [label="fact_stock_daily\nOHLC, volume, nilai", fillcolor="#ffe0b8"];
      fact_broker_summary  [label="fact_broker_summary\nnilai, volume, frekuensi", fillcolor="#ffe0b8"];
      fact_orderbook_quote -> dim_saham;  fact_orderbook_quote -> dim_date;
      fact_stock_daily     -> dim_saham;  fact_stock_daily     -> dim_date;
      fact_broker_summary  -> dim_broker; fact_broker_summary  -> dim_date;
    }
    """
    with st.expander("Diagram Star Schema", expanded=True):
        st.graphviz_chart(DOT_STAR)
        st.caption("Biru = tabel Dimensi (konteks: saham apa, broker siapa, tanggal berapa). "
                   "Oranye = tabel Fakta (angka yang diukur). Panah = foreign key.")

    # ----- Penjelajah tabel -----
    st.markdown("**Jelajahi dan unduh tabel**")
    tabel = st.selectbox("Pilih tabel", list(LAYER),
                         format_func=lambda t: f"{t}  ({LAYER[t]})")
    n_baris = hitung_baris([tabel])[tabel]

    if n_baris is None:
        st.info("Tabel ini belum ada. Jalankan capture di tab Live Capture "
                "(ETL akan membuatnya).")
    else:
        skema = query(f"DESCRIBE {tabel}")
        k1, k2 = st.columns(2)
        k1.metric("Jumlah baris", f"{n_baris:,}")
        k2.metric("Jumlah kolom", len(skema))
        with st.expander("Struktur kolom"):
            st.dataframe(skema[["column_name", "column_type"]].rename(
                columns={"column_name": "Kolom", "column_type": "Tipe data"}),
                hide_index=True, width="stretch")

        n_tampil = st.number_input("Jumlah baris yang ditampilkan", 5, 500, 20, step=5)
        st.dataframe(query(f"SELECT * FROM {tabel} LIMIT {int(n_tampil)}"),
                     hide_index=True, width="stretch")

        d1, d2 = st.columns(2)
        d1.download_button("⬇ Unduh CSV", tabel_ke_bytes(tabel, "csv"),
                           file_name=f"{tabel}.csv", mime="text/csv",
                           key=f"csv_{tabel}")
        d2.download_button("⬇ Unduh Parquet", tabel_ke_bytes(tabel, "parquet"),
                           file_name=f"{tabel}.parquet", mime="application/octet-stream",
                           key=f"parquet_{tabel}")

    # ----- Contoh kueri analitik -----
    st.divider()
    st.markdown("**Contoh kueri analitik di atas Star Schema**")
    CONTOH = {
        "Rata-rata spread per sektor": """SELECT s.sektor, f.source,
       round(avg(f.spread_pct), 3) AS rata_spread_pct,
       count(*)                    AS jumlah_snapshot
FROM fact_orderbook_quote f
JOIN dim_saham s USING (saham_key)
GROUP BY s.sektor, f.source
ORDER BY s.sektor, f.source""",
        "Ringkasan perdagangan saham per hari": """SELECT d.full_date AS tanggal, s.ticker,
       f.close_price, f.trade_volume,
       round(f.trade_value / 1e9, 1) AS nilai_miliar
FROM fact_stock_daily f
JOIN dim_saham s USING (saham_key)
JOIN dim_date  d USING (date_key)
ORDER BY d.full_date DESC, f.trade_value DESC""",
        "10 broker terbesar per hari": """SELECT d.full_date AS tanggal, b.broker_code, b.broker_name,
       round(f.trade_value / 1e9, 1) AS nilai_miliar
FROM fact_broker_summary f
JOIN dim_broker b USING (broker_key)
JOIN dim_date   d USING (date_key)
QUALIFY row_number() OVER (PARTITION BY d.full_date ORDER BY f.trade_value DESC) <= 10
ORDER BY d.full_date DESC, f.trade_value DESC""",
    }
    pilih = st.selectbox("Pilih kueri", list(CONTOH))
    st.code(CONTOH[pilih], language="sql")
    try:
        st.dataframe(query(CONTOH[pilih]), hide_index=True, width="stretch")
    except duckdb.CatalogException:
        st.info("Tabel untuk kueri ini belum ada. Jalankan capture dulu.")

    # ----- Ekspor semua -----
    st.divider()
    st.markdown("**Ekspor seluruh Data Warehouse**")
    if st.button("💾 Simpan semua tabel ke folder data/exports"):
        folder, ditulis = ekspor_semua()
        st.success(f"{len(ditulis)} tabel disimpan (Parquet dan CSV) di: {folder}")
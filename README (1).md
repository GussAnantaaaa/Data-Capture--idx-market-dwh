# 📊 IDX Market Data Capture & Data Warehouse (7-Ticker Edition)

Proyek Tugas Akhir (UAS) Mata Kuliah **Data Warehouse**. Sistem ini mengambil data pasar saham Indonesia (*Data Capture*) dari sumber publik tanpa login/PIN, memprosesnya ke dalam **Data Warehouse Star Schema** berbasis **DuckDB**, dan menyajikannya lewat dashboard web **Streamlit**. Pengambilan data berjalan otomatis lewat **scheduler** (APScheduler).

> **Catatan jujur tentang sumber data:** IDX tidak menyediakan API publik yang terdokumentasi. Proyek ini memakai endpoint JSON yang dipakai situs web idx.co.id sendiri, sehingga bentuk dan ketersediaannya dapat berubah sewaktu-waktu. Keterbatasan yang ditemukan selama pengerjaan dirangkum di **Bagian 10**.

---

## 1. Alur Proyek

```text
[SUMBER DATA PUBLIK]
 ├── 1. Endpoint publik situs idx.co.id
 │       ├── GetStockSummary  ─► ringkasan harian semua saham (OHLC, volume, nilai,
 │       │                        Bid/Offer + volume antrean posisi akhir hari)
 │       └── GetBrokerSummary ─► total volume/nilai/frekuensi per sekuritas (seluruh pasar)
 └── 2. Yahoo Finance (yfinance) ─► harga Bid/Ask terkini (tanpa volume antrean)
          │
          ▼  Metode: HTTP request + TLS impersonation (curl_cffi, safari17_0) + retry
[ENGINE CAPTURE - capture/capture_worker.py]
 ├── Target: 7 emiten (BBCA, BBRI, BMRI, TLKM, ASII, ADRO, ICBP)
 ├── Dipisah menjadi 2 job: Yahoo (ringan, tiap 10 menit) dan IDX (harian, 1x sore)
 ├── Dipicu: scheduler otomatis (capture/scheduler.py) atau tombol di dashboard
 └── Output mentah ──► Layer Staging
          │
          ▼
[DATA WAREHOUSE - DuckDB (data/market_dwh.duckdb)]
 ├── Layer 1 Staging : stg_stock_summary, stg_broker_summary, stg_orderbook_quote
 ├── ETL (SQL)       : database/etl_pipeline.sql  (deduplikasi, validasi, hitung spread)
 └── Layer 2 Star Schema
      ├── Dimensi : dim_saham, dim_broker, dim_date
      └── Fakta   : fact_orderbook_quote, fact_broker_summary, fact_stock_daily
          │
          ▼
[DASHBOARD STREAMLIT - app/dashboard.py]
 ├── Tab 1 Live Capture    : tombol capture + log + status database
 ├── Tab 2 Orderbook       : Bid/Ask, spread, antrean beli vs jual, tren spread
 ├── Tab 3 Broker Summary  : peringkat broker, konsentrasi pasar, ukuran transaksi, tren harian
 └── Tab 4 Data Warehouse  : diagram Star Schema, jelajah tabel, kueri analitik, ekspor CSV/Parquet
```

---

## 2. Kebutuhan

* **Python** 3.10 atau lebih baru
* **Editor:** VS Code
* **Browser:** Chrome / Edge / Firefox

**`requirements.txt`**

```text
curl_cffi
yfinance
duckdb
pandas
streamlit
plotly
apscheduler
```

| Library | Fungsi |
|---|---|
| `curl_cffi` | Request ke IDX/Yahoo dengan meniru sidik jari TLS browser (agar tidak ditolak proteksi anti-bot) |
| `yfinance` | Harga Bid/Ask 7 saham dari Yahoo Finance (memakai sesi `curl_cffi` yang sama) |
| `duckdb` | Database analitik lokal satu file; juga dipakai membuat file Parquet |
| `pandas` | Pengolahan tabel di dashboard |
| `streamlit`, `plotly` | Dashboard web dan grafik interaktif |
| `apscheduler` | Penjadwal capture otomatis |

**7 emiten target:** BBCA, BBRI, BMRI (Keuangan), TLKM (Infrastruktur), ASII (Perindustrian), ADRO (Energi), ICBP (Konsumer Primer).

---

## 3. Struktur Folder

```text
idx-market-dwh/
├── capture/
│   ├── capture_worker.py   # Penarik data: run_capture_idx (harian), run_capture_yahoo (ringan), run_capture (gabungan)
│   ├── scheduler.py        # Penjadwal otomatis: Yahoo tiap 10 menit, IDX 1x sore 
├── database/
│   ├── init_dwh.py         # Membuat skema Staging, Dimensi, Fakta + seed data
│   ├── etl_pipeline.sql    # SQL transformasi Staging -> Star Schema
│   └── run_etl.py          # Menjalankan etl_pipeline.sql
├── data/
│   ├── market_dwh.duckdb   # Database utama
│   └── exports/            # Hasil ekspor Parquet & CSV
├── app/
│   └── dashboard.py        # Dashboard Streamlit (output utama)
├── cek_data.py             # Cek cepat isi fact_orderbook_quote
├── requirements.txt
└── README.md
```

---

## 4. Skema Database

**Staging (data mentah, bertambah setiap capture; tiap baris punya `captured_at`)**

| Tabel | Isi |
|---|---|
| `stg_stock_summary` | Ringkasan harian 7 saham dari IDX |
| `stg_broker_summary` | Total per sekuritas (±88 broker) dari IDX |
| `stg_orderbook_quote` | Bid/Ask: `source` = `IDX_EOD` (dengan volume) atau `YAHOO` (tanpa volume) |

**Dimensi**

| Tabel | Kolom utama |
|---|---|
| `dim_saham` | `saham_key`, `ticker`, `nama_emiten`, `sektor` (7 baris, seed) |
| `dim_broker` | `broker_key`, `broker_code`, `broker_name` (diisi otomatis oleh ETL dari data IDX) |
| `dim_date` | `date_key` (format YYYYMMDD), `full_date`, tahun, bulan, hari, `is_weekend` (2026-01-01 s.d. 2027-12-31, 730 baris) |

**Fakta**

| Tabel | Grain (satu baris =) | Ukuran |
|---|---|---|
| `fact_orderbook_quote` | satu saham per snapshot per sumber (IDX_EOD: satu per saham per hari) | bid, ask, bid_size, ask_size, spread, spread_pct |
| `fact_broker_summary` | satu broker per hari | trade_volume, trade_value, frequency |
| `fact_stock_daily` | satu saham per hari | open/high/low/close, volume, nilai, frekuensi, foreign buy/sell |

`fact_stock_daily` dibuat oleh ETL (bukan oleh `init_dwh.py`).

**Aturan ETL** (`database/etl_pipeline.sql`) — aman dijalankan berulang kali (idempotent):

1. `dim_broker` diisi dari kode & nama broker unik di staging.
2. `fact_broker_summary` dan `fact_stock_daily`: satu baris per kunci per hari; bila ada beberapa capture di hari yang sama, **capture terbaru yang dipakai**.
3. `fact_orderbook_quote`: baris IDX_EOD dibangun ulang dari staging (satu per saham per hari); snapshot Yahoo ditambahkan bila belum ada.
4. Baris dengan bid/ask kosong, nol, atau ask < bid dibuang.
5. `spread = ask - bid`, `spread_pct = spread / bid * 100`.

---

## 5. Cara Menjalankan

```bash
# 1. Environment
python -m venv venv
venv\Scripts\activate            # Windows  (Mac/Linux: source venv/bin/activate)
pip install -r requirements.txt

# 2. Buat database (sekali saja)
python database/init_dwh.py

# 3. Capture pertama + ETL
python capture/capture_worker.py
python database/run_etl.py

# 4. Dashboard
streamlit run app/dashboard.py     # buka http://localhost:8501

# 5. (Opsional) Capture otomatis, di terminal terpisah
python capture/scheduler.py
#    atau di Windows: klik dua kali jalankan.bat (scheduler + dashboard sekaligus)

# 6. Periksa kesiapan sebelum presentasi
python gladi_bersih.py
```

Uji manual tanpa menunggu jadwal: `python capture/scheduler.py --yahoo` (hanya Yahoo), `--idx` (hanya IDX), atau `--sekarang` (semuanya). Uji penjadwalan otomatis tanpa menunggu jam bursa: `python capture/uji_scheduler.py` (±3,5 menit; jumlah baris `YAHOO` di `python cek_data.py` bertambah 21). Periksa koneksi: `python capture/cek_koneksi.py`.

---

## 6. Dashboard

1. **Live Capture** — tombol *Jalankan Data Capture Sekarang* menjalankan capture (IDX + Yahoo) + ETL (biasanya < 10 detik) dan menampilkan log eksekusi serta jumlah baris tiap tabel.
2. **Orderbook** — pilihan sumber IDX / Yahoo; tabel Bid, Ask, Spread, Spread %; grafik spread per saham; grafik antrean beli vs jual (IDX); tren spread dari snapshot Yahoo.
3. **Broker Summary** — peringkat N broker teratas, porsi pasar, porsi 5 teratas, grafik frekuensi vs nilai, rata-rata nilai per transaksi, tren harian per broker.
4. **Data Warehouse** — diagram Star Schema, penjelajah 9 tabel (struktur kolom, pratinjau baris), unduh CSV/Parquet, tiga kueri analitik contoh, dan tombol ekspor seluruh tabel ke `data/exports/`.

---

## 7. Jadwal Otomatis (`scheduler.py`)

Zona waktu WIB, hari Senin–Jumat. Setiap penyalaan menjalankan capture lalu ETL.

| Job | Waktu | Isi |
|---|---|---|
| `yahoo_10menit` | tiap 10 menit, 09:00 s.d. 15:50 WIB (42 snapshot per hari) | Bid/Ask 7 saham dari Yahoo (ringan, ±2-4 detik) |
| `idx_sore` | 16:30 WIB | Stock Summary + Broker Summary IDX (data harian, terbit setelah bursa tutup) |

* Bila job IDX gagal, atau datanya masih milik hari sebelumnya (belum terbit), job diulang sampai **2 kali** dengan jeda 20 menit.
* Sebelum mengambil data Yahoo, dilakukan cek koneksi 5 detik; bila Yahoo tidak terjangkau, siklus itu dilewati (tidak menggantung). Bila 2 saham berturut-turut gagal, siklus dihentikan.
* Database baru dibuka setelah data selesai diambil dari jaringan, sehingga terkunci hanya sesaat.
* Job yang gagal dicatat di terminal dan tidak mematikan scheduler. Komputer harus menyala dan terminal tetap terbuka.
* Jam pada log mengikuti jam komputer. Jadwal dihitung dalam WIB, jadi pada komputer berzona WITA log terlihat 1 jam lebih lambat dari jadwal.

---

## 8. Pemecahan Masalah

| Gejala | Penyebab & solusi |
|---|---|
| `HTTP 403` / halaman "Just a moment..." dari IDX | Proteksi anti-bot menolak. Capture otomatis mencoba ulang 3x dengan sesi baru. Bila tetap gagal, tunggu beberapa menit lalu ulangi; data Yahoo dan data yang sudah tersimpan tetap dapat dipakai. |
| `Stock Summary IDX: GAGAL setelah semua percobaan` | Lihat baris `HTTP ...` di atasnya pada log untuk penyebabnya. |
| Error database terkunci / `IO Error` | DuckDB hanya mengizinkan satu penulis pada satu waktu. Jangan menekan tombol capture tepat saat scheduler menulis; ulangi sesaat kemudian. |
| `Timeout` pada IDX **dan** Yahoo sekaligus | Jalankan `python capture/cek_koneksi.py`. Bila Google pun gagal, periksa WiFi, matikan VPN, coba hotspot HP. Bila browser bisa membuka situs tetapi Python tidak, kemungkinan sidik jari TLS tertentu terblokir di komputer/jaringan itu (terjadi pada pengembangan proyek ini: `chrome120`+ dan `firefox133` Timeout, hanya `safari17_0` lolos). Ganti nilai `IMPERSONATE` di `capture/capture_worker.py` dengan sidik jari lain yang tembus (misalnya `safari17_0`, `safari15_5`, `chrome110`). |
| Tab menampilkan "Tabel belum ada" | ETL belum pernah jalan. Jalankan capture di Tab 1 atau `python database/run_etl.py`. |
| Grafik tren kosong dengan pesan "butuh minimal 2" | Data baru satu hari / satu snapshot. Biarkan scheduler berjalan beberapa hari bursa. |

---

## 9. Hasil Pengujian

| Pengujian | Hasil |
|---|---|
| Capture IDX (7 saham, 88 broker) + Yahoo (7 saham) | Berhasil, ±4,5 detik |
| ETL dijalankan berulang | Idempotent: `fact_*` tidak menggandakan data |
| `fact_broker_summary` | 88 broker × 3 hari bursa = 264 baris |
| `fact_stock_daily` | 7 saham × 3 hari bursa = 21 baris |
| Scheduler (`--yahoo`, `--idx`, `uji_scheduler.py`) | Berhasil sesuai jadwal uji |

---

## 10. Keterbatasan Sumber Data (temuan selama pengerjaan)

| # | Keterbatasan | Dampak & penanganan |
|---|---|---|
| 1 | Endpoint IDX **tidak terdokumentasi** (dipakai situs web IDX) | Dapat berubah atau diblokir sewaktu-waktu. Frekuensi dibatasi (IDX 1x per hari, Yahoo tiap 10 menit) dan ditujukan untuk keperluan akademik. |
| 2 | **Proteksi anti-bot** (Cloudflare) | Request biasa ditolak HTTP 403. Diatasi dengan impersonasi sidik jari TLS browser (`safari17_0` di komputer pengembang), kunjungan ke halaman IDX untuk cookie, dan retry 3x dengan sesi baru. Penolakan juga bisa terjadi **acak**; setiap penolakan dicatat di log. Sidik jari yang tembus dapat berbeda antar komputer. |
| 3 | **Orderbook hanya level 1** (best bid/offer), bukan kedalaman multi-level | Data IDX_EOD adalah posisi **akhir hari**, bukan real-time. Yahoo memberi Bid/Ask tanpa volume antrean (`bidSize`/`askSize` selalu 0) dan tidak dijamin real-time. |
| 4 | **Satuan volume antrean IDX** (lot atau lembar) belum diverifikasi | Di dashboard diberi label netral "Volume antrean". |
| 5 | **Broker Summary = total seluruh pasar per broker**, tanpa pemisahan beli/jual dan tanpa penanda asing/lokal, serta tidak per saham | **Net Buy/Sell** dan **Asing vs Lokal** tidak dapat dihitung dari sumber ini. Sebagai gantinya dianalisis: peringkat & porsi pasar, konsentrasi 5 teratas, rata-rata nilai per transaksi (indikasi pola institusi vs ritel, bukan klasifikasi resmi), dan tren harian. |
| 6 | Data harian IDX **terbit setelah bursa tutup** | Selama jam bursa, capture memakai hari bursa terakhir yang datanya tersedia (tanggalnya tertulis di log). |
| 7 | Data historis hanya terkumpul **selama capture berjalan** | Grafik tren butuh minimal 2 hari bursa / 2 snapshot. |
| 8 | `dim_date` hanya mencakup 2026-01-01 s.d. 2027-12-31 | Data bertanggal di luar rentang tidak masuk tabel fakta; perpanjang rentang di `init_dwh.py` bila perlu. |
| 9 | Waktu `captured_at` mengikuti jam komputer; scheduler memakai WIB | Perhatikan perbedaan zona waktu (mis. WITA = WIB + 1 jam). |
| 10 | Scheduler tidak mengenal hari libur bursa | Pada hari libur data yang sama masuk ke staging lagi; ETL membuangnya sebagai duplikat. Job IDX juga mengulang 2x sebelum menyerah. |

---

## 11. Skenario Demo Presentasi (± 7 menit)

1. **Arsitektur (1 mnt)** — Tab 4, buka *Diagram Star Schema*; jelaskan Fakta vs Dimensi.
2. **Capture langsung (1,5 mnt)** — Tab 1, klik tombol. Tunjukkan log (sumber, jumlah baris, durasi) dan bahwa angka Staging naik sedangkan tabel DWH tidak menggandakan data.
3. **Orderbook (1,5 mnt)** — Tab 2: spread terkecil/terbesar, bandingkan sumber IDX vs Yahoo, tunjukkan saham dengan antrean beli/jual paling timpang.
4. **Broker (1,5 mnt)** — Tab 3: broker teratas, porsi 5 teratas, rata-rata nilai per transaksi (contoh: broker institusi vs broker ritel). Sampaikan keterbatasan #5 (Bagian 10).
5. **Data Warehouse (1,5 mnt)** — Tab 4: jalankan satu kueri analitik; bandingkan `stg_broker_summary` (banyak baris) dengan `fact_broker_summary` (satu per broker per hari) sebagai bukti ETL membersihkan duplikat; unduh Parquet atau klik ekspor.
6. **Ketahanan (± 1 mnt)** — Sebutkan retry otomatis dan catatan HTTP di log, serta keterbatasan sumber data (Bagian 10).

---

## 12. Keterangan Pendaftaran Spreadsheet Kelas

* **Kategori Tugas:** Data Capture (Orderbook & Broksum Saham)
* **Tech Stack & Metode:** *Sumber: endpoint publik idx.co.id & Yahoo Finance | Metode: HTTP request + TLS Impersonation (curl_cffi, safari17_0) dengan retry; dipicu scheduler APScheduler | DWH: DuckDB (Staging + Star Schema, ekspor Parquet/CSV) | Output: Web App (Streamlit)*

import time
from datetime import date, timedelta
from pathlib import Path

import duckdb
import yfinance as yf
from curl_cffi import requests as cffi_requests

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "market_dwh.duckdb"
TICKERS = ["BBCA", "BBRI", "BMRI", "TLKM", "ASII", "ADRO", "ICBP"]
HALAMAN = "https://www.idx.co.id/id/data-pasar/ringkasan-perdagangan/ringkasan-saham/"
IDX_BASE = "https://www.idx.co.id/primary/TradingSummary"
HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "id-ID,id;q=0.9,en;q=0.8",
    "Referer": HALAMAN,
    "X-Requested-With": "XMLHttpRequest",
}
MAKS_PERCOBAAN = 3
# Sidik jari browser yang dipakai. Di komputer ini chrome120+ dan firefox133 macet (Timeout),
# sedangkan safari17_0 tembus dan lolos Cloudflare IDX (hasil diag_fingerprint.py).
IMPERSONATE = "safari17_0"
TIMEOUT = 15               # detik; respons normal IDX hanya ±1 detik
MAKS_GAGAL_BERUNTUN = 2    # Yahoo: berhenti bila 2 saham berturut-turut gagal

SQL_QUOTE = """INSERT INTO stg_orderbook_quote
               (source, ticker, bid, ask, bid_size, ask_size, last_price)
               VALUES (?,?,?,?,?,?,?)"""


# ======================================================================
# Bagian IDX
# ======================================================================
def _buat_sesi():
    s = cffi_requests.Session(impersonate=IMPERSONATE)
    try:
        s.get(HALAMAN, timeout=TIMEOUT)  # ambil cookie; status 403 di sini tidak fatal
    except Exception:
        pass
    return s


def _ambil_idx(sesi, endpoint, log, max_mundur=7):
    """Cari data hari bursa terbaru. Return (tanggal, data, ditolak).
    ditolak=True artinya IDX menolak / error jaringan (layak dicoba ulang),
    bukan sekadar data kosong."""
    for i in range(max_mundur):
        tanggal = date.today() - timedelta(days=i)
        if tanggal.weekday() >= 5:
            continue
        url = f"{IDX_BASE}/{endpoint}?length=9999&start=0&date={tanggal:%Y%m%d}"
        try:
            r = sesi.get(url, headers=HEADERS, timeout=TIMEOUT)
        except Exception as e:
            log(f"  {endpoint} {tanggal}: error {type(e).__name__}")
            return None, [], True
        if r.status_code != 200:
            log(f"  {endpoint} {tanggal}: HTTP {r.status_code} (ditolak)")
            return None, [], True  # berhenti, jangan menekan server terus-menerus
        data = r.json().get("data", [])
        if data:
            return tanggal, data, False
    return None, [], False


def _ambil_dengan_retry(endpoint, log):
    """Coba sampai MAKS_PERCOBAAN kali, tiap kali dengan sesi baru."""
    for n in range(1, MAKS_PERCOBAAN + 1):
        sesi = _buat_sesi()
        tgl, data, ditolak = _ambil_idx(sesi, endpoint, log)
        if data:
            if n > 1:
                log(f"  {endpoint}: berhasil pada percobaan ke-{n}")
            return tgl, data
        if not ditolak:
            return None, []  # tidak ada data = bukan masalah blokir
        if n < MAKS_PERCOBAAN:
            log(f"  {endpoint}: percobaan {n}/{MAKS_PERCOBAAN} gagal, ulangi dengan sesi baru...")
            time.sleep(2 * n)
    return None, []


def _tgl(teks):
    return teks[:10] if teks else None  # '2026-11-23T00:00:00' -> '2026-11-23'


def run_capture_idx(log=print):
    """Ambil Stock Summary + Broker Summary dari IDX ke Staging.
    Data IDX bersifat harian (terbit setelah bursa tutup), jadi cukup dijalankan 1x sehari.
    Return: {'stock_summary', 'broker_summary', 'tanggal_data', 'detik'}"""
    mulai = time.time()
    log("Mengambil data dari IDX...")

    # 1) Ambil dari jaringan DULU. Database belum dibuka, jadi tidak mengunci pengguna lain.
    tgl, data = _ambil_dengan_retry("GetStockSummary", log)
    stok = [r for r in data if r.get("StockCode") in TICKERS]
    tgl_b, broker = _ambil_dengan_retry("GetBrokerSummary", log)

    # 2) Baru tulis ke database (cepat, hanya beberapa milidetik)
    con = duckdb.connect(str(DB_PATH))
    try:
        if stok:
            con.executemany(
                """INSERT INTO stg_stock_summary
                   (trade_date, stock_code, stock_name, previous, open_price, high, low,
                    close_price, price_change, trade_volume, trade_value, frequency,
                    bid, bid_volume, offer, offer_volume, foreign_buy, foreign_sell)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                [(_tgl(r.get("Date")), r["StockCode"], r.get("StockName"),
                  r.get("Previous"), r.get("OpenPrice"), r.get("High"), r.get("Low"),
                  r.get("Close"), r.get("Change"), r.get("Volume"), r.get("Value"),
                  r.get("Frequency"), r.get("Bid"), r.get("BidVolume"),
                  r.get("Offer"), r.get("OfferVolume"),
                  r.get("ForeignBuy"), r.get("ForeignSell")) for r in stok],
            )
            # Bid/Ask IDX (dengan volume lot) -> stg_orderbook_quote
            con.executemany(
                SQL_QUOTE,
                [("IDX_EOD", r["StockCode"], r.get("Bid"), r.get("Offer"),
                  r.get("BidVolume"), r.get("OfferVolume"), r.get("Close")) for r in stok],
            )
            log(f"Stock Summary IDX  : {len(stok)} saham (tanggal data {tgl})")
        else:
            log("Stock Summary IDX  : GAGAL setelah semua percobaan")

        if broker:
            con.executemany(
                """INSERT INTO stg_broker_summary
                   (trade_date, broker_code, broker_name, trade_volume, trade_value, frequency)
                   VALUES (?,?,?,?,?,?)""",
                [(_tgl(r.get("Date")), r["IDFirm"], r.get("FirmName"),
                  r.get("Volume"), r.get("Value"), r.get("Frequency")) for r in broker],
            )
            log(f"Broker Summary IDX : {len(broker)} broker (tanggal data {tgl_b})")
        else:
            log("Broker Summary IDX : GAGAL setelah semua percobaan")
    finally:
        con.close()

    return {"stock_summary": len(stok), "broker_summary": len(broker),
            "tanggal_data": tgl, "detik": round(time.time() - mulai, 1)}


# ======================================================================
# Bagian Yahoo
# ======================================================================
def _yahoo_terjangkau(log):
    """Cek cepat (maks. 5 detik) apakah Yahoo bisa dihubungi. Respons HTTP apa pun
    (termasuk 401/404/429) berarti jaringan jalan; hanya error koneksi yang dianggap gagal.
    Tanpa cek ini, koneksi mati membuat satu siklus menggantung beberapa menit."""
    try:
        cffi_requests.get("https://query1.finance.yahoo.com/v8/finance/chart/BBCA.JK",
                          impersonate=IMPERSONATE, timeout=5)
        return True
    except Exception as e:
        log(f"Yahoo tidak terjangkau ({type(e).__name__}), siklus dilewati")
        return False


def run_capture_yahoo(log=print):
    """Ambil snapshot Bid/Ask 7 saham dari Yahoo ke Staging. Ringan (±2-4 detik),
    aman dijalankan tiap 10 menit.
    Return: {'yahoo_quote', 'detik'}"""
    mulai = time.time()

    if not _yahoo_terjangkau(log):
        log("Quote Yahoo        : 0 saham")
        return {"yahoo_quote": 0, "detik": round(time.time() - mulai, 1)}

    # 1) Ambil dari jaringan DULU (database belum dibuka)
    # yfinance memakai sesi bawaan dengan penyamaran "chrome" yang macet di sini,
    # jadi kita berikan sesi dengan sidik jari yang tembus.
    sesi_yahoo = cffi_requests.Session(impersonate=IMPERSONATE)
    baris = []
    gagal_beruntun = 0
    for kode in TICKERS:
        try:
            info = yf.Ticker(f"{kode}.JK", session=sesi_yahoo).info
            baris.append(("YAHOO", kode, info.get("bid"), info.get("ask"),
                          info.get("bidSize"), info.get("askSize"),
                          info.get("regularMarketPrice")))
            gagal_beruntun = 0
        except Exception as e:
            log(f"Yahoo {kode} gagal: {type(e).__name__}")
            gagal_beruntun += 1
            if gagal_beruntun >= MAKS_GAGAL_BERUNTUN:
                # Yahoo/koneksi bermasalah: jangan buang waktu menunggu sisa saham
                log("Yahoo tidak terjangkau, siklus dihentikan lebih awal")
                break

    # 2) Baru tulis ke database
    if baris:
        con = duckdb.connect(str(DB_PATH))
        try:
            con.executemany(SQL_QUOTE, baris)
        finally:
            con.close()
    log(f"Quote Yahoo        : {len(baris)} saham")
    return {"yahoo_quote": len(baris), "detik": round(time.time() - mulai, 1)}


# ======================================================================
# Gabungan (dipakai tombol di dashboard)
# ======================================================================
def run_capture(log=print):
    """Jalankan seluruh capture (IDX + Yahoo). Parameter `log` memudahkan dashboard
    menampilkan log. Tetap kompatibel dengan versi sebelumnya."""
    mulai = time.time()
    hasil = {}
    hasil.update(run_capture_idx(log))
    hasil.update(run_capture_yahoo(log))
    hasil["detik"] = round(time.time() - mulai, 1)
    log(f"Selesai dalam {hasil['detik']} detik")
    return hasil


if __name__ == "__main__":
    run_capture()

    con = duckdb.connect(str(DB_PATH), read_only=True)
    print("\nIsi tabel staging sekarang:")
    for t in ["stg_stock_summary", "stg_broker_summary", "stg_orderbook_quote"]:
        print(f"  {t:<22} {con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]} baris")
    print("\nContoh stg_orderbook_quote (14 baris terbaru):")
    print(con.execute(
        "SELECT source, ticker, bid, ask, bid_size, ask_size, last_price "
        "FROM stg_orderbook_quote ORDER BY captured_at DESC, source, ticker LIMIT 14"
    ).df().to_string(index=False))
    con.close()
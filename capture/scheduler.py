import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger

# Supaya folder "database" bisa di-import dari dalam folder "capture"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from capture_worker import run_capture, run_capture_idx, run_capture_yahoo
from database.run_etl import run_etl

ZONA = "Asia/Jakarta"      # WIB
SELANG_ULANG_MENIT = 20    # jeda sebelum job IDX diulang
MAKS_ULANG_IDX = 2         # berapa kali job IDX boleh diulang

SCHED = None  # diisi di main(); dipakai job IDX untuk menjadwalkan pengulangan


def _jam():
    return f"{datetime.now():%Y-%m-%d %H:%M:%S}"


def job_yahoo():
    """Snapshot Bid/Ask Yahoo (tiap 10 menit saat jam bursa) lalu ETL."""
    print(f"\n[{_jam()}] === Job 'yahoo_10menit' mulai ===")
    try:
        run_capture_yahoo()
        hasil = run_etl(log=lambda teks: None)  # ETL dibuat senyap agar log tidak ramai
        print(f"[{_jam()}] selesai. fact_orderbook_quote = {hasil['fact_orderbook_quote']} baris")
    except Exception as e:
        # Job yang gagal tidak boleh mematikan scheduler
        print(f"[{_jam()}] Job 'yahoo_10menit' GAGAL: {type(e).__name__}: {e}")


def job_idx(percobaan=0):
    """Data harian IDX (Stock Summary + Broker Summary) lalu ETL.
    Bila gagal atau datanya masih milik hari sebelumnya (belum terbit), diulang
    sampai MAKS_ULANG_IDX kali dengan jeda SELANG_ULANG_MENIT menit."""
    print(f"\n[{_jam()}] === Job 'idx_sore' mulai (percobaan ke-{percobaan + 1}) ===")
    lengkap = False
    try:
        hasil = run_capture_idx()
        run_etl()
        tgl = hasil.get("tanggal_data")
        lengkap = (hasil["stock_summary"] > 0 and hasil["broker_summary"] > 0
                   and tgl is not None and tgl >= date.today())
        if not lengkap:
            print(f"[{_jam()}] data IDX hari ini belum lengkap/terbit (tanggal data: {tgl})")
    except Exception as e:
        print(f"[{_jam()}] Job 'idx_sore' GAGAL: {type(e).__name__}: {e}")

    if not lengkap and percobaan < MAKS_ULANG_IDX and SCHED is not None:
        waktu = datetime.now(SCHED.timezone) + timedelta(minutes=SELANG_ULANG_MENIT)
        SCHED.add_job(job_idx, DateTrigger(run_date=waktu), args=[percobaan + 1],
                      id=f"idx_ulang_{percobaan + 1}", replace_existing=True)
        print(f"[{_jam()}] diulang {SELANG_ULANG_MENIT} menit lagi "
              f"(ulang ke-{percobaan + 1} dari {MAKS_ULANG_IDX})")
    elif lengkap:
        print(f"[{_jam()}] Job 'idx_sore' selesai, data lengkap")


JADWAL = {
    # Senin-Jumat, tiap 10 menit pukul 09:00 s.d. 15:50 WIB (jam bursa)
    "yahoo_10menit": (CronTrigger(day_of_week="mon-fri", hour="9-15",
                                  minute="0,10,20,30,40,50", timezone=ZONA), job_yahoo),
    # Senin-Jumat, 1x pukul 16:30 WIB (data harian IDX terbit setelah bursa tutup)
    "idx_sore": (CronTrigger(day_of_week="mon-fri", hour=16, minute=30,
                             timezone=ZONA), job_idx),
}


def main():
    global SCHED

    # ----- Mode uji manual (tanpa menunggu jadwal) -----
    if "--sekarang" in sys.argv:      # semuanya: IDX + Yahoo + ETL
        print(f"[{_jam()}] === Job manual (semua) ===")
        run_capture()
        run_etl()
        return
    if "--yahoo" in sys.argv:         # hanya Yahoo
        job_yahoo()
        return
    if "--idx" in sys.argv:           # hanya IDX (tanpa pengulangan otomatis)
        job_idx()
        return

    # ----- Mode scheduler -----
    SCHED = BlockingScheduler(timezone=ZONA)
    for nama, (trigger, fungsi) in JADWAL.items():
        SCHED.add_job(fungsi, trigger, id=nama, coalesce=True, misfire_grace_time=300)

    print("Scheduler aktif (zona waktu WIB). Tekan Ctrl+C untuk berhenti.")
    for job in SCHED.get_jobs():
        berikut = job.trigger.get_next_fire_time(None, datetime.now(job.trigger.timezone))
        print(f"  {job.id:<16} -> berikutnya: {berikut}")
    try:
        SCHED.start()
    except (KeyboardInterrupt, SystemExit):
        print("\nScheduler dihentikan.")


if __name__ == "__main__":
    main()
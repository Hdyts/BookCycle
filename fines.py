"""Logika perhitungan jatuh tempo dan denda keterlambatan pengembalian buku."""

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

FINE_PER_DAY = 500  # Rp 500 per hari keterlambatan
LOAN_DURATION_DAYS = 7  # Masa peminjaman 7 hari
# Python date.weekday(): Senin=0, Selasa=1, Rabu=2, Kamis=3, Jumat=4, Sabtu=5, Minggu=6
EXEMPT_WEEKDAYS = {4, 5, 6}  # Jumat, Sabtu, Minggu tidak dihitung denda

try:
    LOCAL_TZ = ZoneInfo("Asia/Jakarta")
except ZoneInfoNotFoundError:
    LOCAL_TZ = timezone(timedelta(hours=7))

DAY_NAMES_ID = {
    0: "Senin",
    1: "Selasa",
    2: "Rabu",
    3: "Kamis",
    4: "Jumat",
    5: "Sabtu",
    6: "Minggu",
}


def now_local() -> datetime:
    """Mengembalikan waktu lokal WIB (Asia/Jakarta, tanpa mikrodetik)."""
    return datetime.now(LOCAL_TZ).replace(tzinfo=None, microsecond=0)


def parse_date(value: str) -> date:
    """Parse string tanggal format YYYY-MM-DD menjadi objek date."""
    return date.fromisoformat(value.strip()[:10])


def calculate_due_date(borrow_dt: datetime) -> date:
    """Menghitung tanggal batas pengembalian (7 hari dari tanggal peminjaman)."""
    return (borrow_dt + timedelta(days=LOAN_DURATION_DAYS)).date()


def calculate_fine(due_date: date, return_date: date | None = None) -> dict:
    """Menghitung keterlambatan dan total denda.

    Aturan:
    - Denda Rp 500 per hari keterlambatan.
    - Hari Jumat, Sabtu, dan Minggu tidak dihitung dendanya.
    - Contoh: jatuh tempo 23 Nov (Senin), dikembalikan 26 Nov (Kamis):
      24 Nov (Selasa), 25 Nov (Rabu), 26 Nov (Kamis) = 3 hari -> Rp 1.500.
    """
    if return_date is None:
        return_date = now_local().date()

    if return_date <= due_date:
        return {
            "due_date": due_date.isoformat(),
            "return_date": return_date.isoformat(),
            "is_late": False,
            "calendar_late_days": 0,
            "chargeable_late_days": 0,
            "exempt_days": 0,
            "fine_per_day": FINE_PER_DAY,
            "fine_amount": 0,
            "breakdown": [],
        }

    calendar_late_days = (return_date - due_date).days
    chargeable_late_days = 0
    exempt_days = 0
    breakdown = []

    current = due_date + timedelta(days=1)
    while current <= return_date:
        wd = current.weekday()
        is_exempt = wd in EXEMPT_WEEKDAYS
        if is_exempt:
            exempt_days += 1
        else:
            chargeable_late_days += 1

        breakdown.append(
            {
                "date": current.isoformat(),
                "day_name": DAY_NAMES_ID[wd],
                "is_exempt": is_exempt,
                "fine": 0 if is_exempt else FINE_PER_DAY,
            }
        )
        current += timedelta(days=1)

    return {
        "due_date": due_date.isoformat(),
        "return_date": return_date.isoformat(),
        "is_late": True,
        "calendar_late_days": calendar_late_days,
        "chargeable_late_days": chargeable_late_days,
        "exempt_days": exempt_days,
        "fine_per_day": FINE_PER_DAY,
        "fine_amount": chargeable_late_days * FINE_PER_DAY,
        "breakdown": breakdown,
    }

"""Lapisan basis data SQLite & Turso (libSQL) untuk sistem BookCycle."""

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from fines import LOAN_DURATION_DAYS, calculate_due_date, calculate_fine, now_local, parse_date

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "bookcycle.db"
TMP_DB_PATH = Path("/tmp/bookcycle.db")
SESSION_TTL_HOURS = 24
_INITIALIZED_KEYS: set[str] = set()


def _get_session_secret() -> bytes:
    secret = (
        os.environ.get("APP_SECRET")
        or os.environ.get("VERCEL_PROJECT_ID")
        or "bookcycle-local-dev-secret-change-in-prod"
    )
    return secret.encode("utf-8")


def _get_turso_config() -> tuple[str | None, str | None]:
    url = (os.environ.get("TURSO_DATABASE_URL") or "").strip()
    token = (os.environ.get("TURSO_AUTH_TOKEN") or "").strip()
    if url:
        # Konversi skema libsql:// ke https:// agar stabil di lingkungan serverless Vercel (HTTP API)
        if url.startswith("libsql://"):
            url = "https://" + url[len("libsql://") :]
        return url, token or None
    return None, None


def get_db_path() -> Path:
    env_path = os.environ.get("BOOKCYCLE_DB_PATH")
    if env_path:
        return Path(env_path)
    if os.environ.get("VERCEL") or not os.access(DEFAULT_DB_PATH.parent, os.W_OK):
        return TMP_DB_PATH
    return DEFAULT_DB_PATH


# --- Adaptor Kompatibilitas SQLite <-> Turso HTTP Client ---

class _DictRow(dict):
    """Mendukung akses kolom via nama key (row['col']) maupun indeks (row[0])."""

    def __init__(self, columns: list[str], values: tuple | list):
        super().__init__(zip(columns, values))
        self._values = tuple(values)

    def __getitem__(self, key: str | int) -> Any:
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


class _TursoCursor:
    def __init__(self, result_set: Any):
        columns = list(getattr(result_set, "columns", []) or [])
        raw_rows = list(getattr(result_set, "rows", []) or [])
        self._rows = [_DictRow(columns, r) for r in raw_rows]
        self.lastrowid = getattr(result_set, "last_insert_rowid", None)
        self.rowcount = getattr(result_set, "rows_affected", len(self._rows))

    def fetchone(self) -> _DictRow | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[_DictRow]:
        return self._rows


class _TursoConnectionWrapper:
    """Membungkus libsql_client.ClientSync agar antarmukanya identik dengan sqlite3.Connection."""

    def __init__(self, url: str, auth_token: str | None):
        import libsql_client  # Diimpor hanya saat Turso dikonfigurasi

        self._client = libsql_client.create_client_sync(url=url, auth_token=auth_token)

    def execute(self, sql: str, params: tuple | list = ()) -> _TursoCursor:
        res = self._client.execute(sql, list(params))
        return _TursoCursor(res)

    def executescript(self, script: str) -> None:
        statements = [stmt.strip() for stmt in script.split(";") if stmt.strip()]
        if statements:
            self._client.batch(statements)

    def commit(self) -> None:
        # Setiap perintah di libSQL HTTP client langsung ter-commit otomatis
        pass

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        self._client.close()


@contextmanager
def get_connection(db_path: Path | None = None):
    turso_url, turso_token = _get_turso_config()
    if turso_url and db_path is None:
        conn = _TursoConnectionWrapper(turso_url, turso_token)
        try:
            yield conn
        finally:
            conn.close()
        return

    path = db_path or get_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def ensure_db_initialized(db_path: Path | None = None) -> None:
    turso_url, _ = _get_turso_config()
    if turso_url and db_path is None:
        key = f"turso:{turso_url}"
        if key not in _INITIALIZED_KEYS:
            init_db(None)
            _INITIALIZED_KEYS.add(key)
        return

    path = db_path or get_db_path()
    key = f"sqlite:{path.resolve()}"
    if key not in _INITIALIZED_KEYS or not path.exists():
        init_db(path)
        _INITIALIZED_KEYS.add(key)


def hash_password(password: str, salt: str | None = None) -> str:
    if salt is None:
        salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        salt, _ = stored_hash.split("$", 1)
    except ValueError:
        return False
    actual = hash_password(password, salt)
    return hmac.compare_digest(actual, stored_hash)


def init_db(db_path: Path | None = None) -> None:
    """Inisialisasi tabel dan akun admin awal jika tabel users masih kosong."""
    admin_user = (os.environ.get("ADMIN_USERNAME") or "admin").strip() or "admin"
    admin_pass = os.environ.get("ADMIN_PASSWORD") or "admin123"
    admin_name = (os.environ.get("ADMIN_FULL_NAME") or "Petugas Perpustakaan").strip() or "Petugas Perpustakaan"

    with get_connection(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                full_name TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'petugas',
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS loans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL CHECK (source IN ('LOCAL_SYSTEM', 'OPAC_EXTERNAL')),
                nim TEXT NOT NULL,
                borrower_name TEXT NOT NULL,
                book_code TEXT NOT NULL,
                book_title TEXT NOT NULL,
                borrowed_at TEXT,
                due_date TEXT NOT NULL,
                returned_at TEXT,
                status TEXT NOT NULL CHECK (status IN ('BORROWED', 'RETURNED')),
                calendar_late_days INTEGER NOT NULL DEFAULT 0,
                chargeable_late_days INTEGER NOT NULL DEFAULT 0,
                fine_amount INTEGER NOT NULL DEFAULT 0,
                fine_paid INTEGER NOT NULL DEFAULT 0,
                fine_paid_at TEXT,
                notes TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL,
                returned_by TEXT,
                created_at TEXT NOT NULL,
                renewal_count INTEGER NOT NULL DEFAULT 0,
                last_renewed_at TEXT
            );

            CREATE TABLE IF NOT EXISTS opac_members (
                nim TEXT PRIMARY KEY,
                full_name TEXT NOT NULL,
                member_type TEXT NOT NULL DEFAULT '',
                inst_name TEXT NOT NULL DEFAULT '',
                expire_date TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS opac_books (
                book_code TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                call_number TEXT NOT NULL DEFAULT '',
                authors TEXT NOT NULL DEFAULT ''
            );

            CREATE INDEX IF NOT EXISTS idx_loans_nim_status ON loans(nim, status);
            CREATE INDEX IF NOT EXISTS idx_loans_source_status ON loans(source, status);
            CREATE INDEX IF NOT EXISTS idx_loans_created_at ON loans(created_at);
            CREATE INDEX IF NOT EXISTS idx_opac_members_nim_lower ON opac_members(LOWER(nim));
            CREATE INDEX IF NOT EXISTS idx_opac_books_code_lower ON opac_books(LOWER(book_code));
            """
        )

        # Migrasi non-destruktif untuk database yang sudah ada sebelumnya
        existing_cols = {r["name"] for r in conn.execute("PRAGMA table_info(loans)").fetchall()}
        if "renewal_count" not in existing_cols:
            conn.execute("ALTER TABLE loans ADD COLUMN renewal_count INTEGER NOT NULL DEFAULT 0")
        if "last_renewed_at" not in existing_cols:
            conn.execute("ALTER TABLE loans ADD COLUMN last_renewed_at TEXT")

        # Hanya buat akun admin awal saat tabel users masih benar-benar kosong,
        # sehingga perubahan password dari dalam aplikasi tidak tertimpa saat cold start.
        total_users = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()["cnt"]
        if total_users == 0:
            now_str = now_local().isoformat(sep=" ")
            conn.execute(
                """
                INSERT INTO users (username, full_name, role, password_hash, created_at)
                VALUES (?, ?, 'admin', ?, ?)
                """,
                (admin_user, admin_name, hash_password(admin_pass), now_str),
            )


# --- Auth & Users ---

def _sign_session_token(user: dict, expires_at: datetime) -> str:
    payload = {
        "id": user["id"],
        "username": user["username"],
        "full_name": user["full_name"],
        "role": user["role"],
        "exp": expires_at.isoformat(sep=" "),
        "jti": secrets.token_hex(8),
    }
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(_get_session_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def _verify_session_token(token: str) -> dict | None:
    if not token or "." not in token:
        return None
    try:
        b64, sig = token.rsplit(".", 1)
        expected_sig = hmac.new(_get_session_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            return None
        padded = b64 + "=" * (-len(b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        expires_at = datetime.fromisoformat(payload["exp"])
        if now_local() > expires_at:
            return None
        return {
            "id": payload["id"],
            "username": payload["username"],
            "full_name": payload["full_name"],
            "role": payload["role"],
        }
    except Exception:
        return None


def authenticate_user(username: str, password: str, db_path: Path | None = None) -> dict | None:
    ensure_db_initialized(db_path)
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT id, username, full_name, role, password_hash FROM users WHERE username = ?",
            (username.strip(),),
        ).fetchone()
        if not row or not verify_password(password, row["password_hash"]):
            return None

        user_dict = {
            "id": row["id"],
            "username": row["username"],
            "full_name": row["full_name"],
            "role": row["role"],
        }
        now = now_local()
        expires = now + timedelta(hours=SESSION_TTL_HOURS)
        token = _sign_session_token(user_dict, expires)
        conn.execute(
            "INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (token, row["id"], now.isoformat(sep=" "), expires.isoformat(sep=" ")),
        )
        return {"token": token, "user": user_dict}


def get_session_user(token: str | None, db_path: Path | None = None) -> dict | None:
    if not token:
        return None
    if "." in token and _verify_session_token(token) is None:
        return None

    ensure_db_initialized(db_path)
    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT u.id, u.username, u.full_name, u.role, s.expires_at
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token = ?
            """,
            (token,),
        ).fetchone()
        if not row:
            return None
        expires_at = datetime.fromisoformat(row["expires_at"])
        if now_local() > expires_at:
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
            return None
        return {
            "id": row["id"],
            "username": row["username"],
            "full_name": row["full_name"],
            "role": row["role"],
        }


def delete_session(token: str | None, db_path: Path | None = None) -> None:
    if not token:
        return
    ensure_db_initialized(db_path)
    with get_connection(db_path) as conn:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))


def change_user_password(
    user_id: int, old_password: str, new_password: str, db_path: Path | None = None
) -> tuple[bool, str]:
    ensure_db_initialized(db_path)
    if len(new_password) < 6:
        return False, "Password baru minimal 6 karakter."
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row or not verify_password(old_password, row["password_hash"]):
            return False, "Password lama tidak sesuai."
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (hash_password(new_password), user_id),
        )
        return True, "Password berhasil diperbarui."


def list_users(db_path: Path | None = None) -> list[dict]:
    ensure_db_initialized(db_path)
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT id, username, full_name, role, created_at FROM users ORDER BY id ASC"
        ).fetchall()
        return [dict(r) for r in rows]


def create_user(
    username: str, full_name: str, password: str, role: str = "petugas", db_path: Path | None = None
) -> tuple[bool, str, dict | None]:
    ensure_db_initialized(db_path)
    uname = username.strip()
    fname = full_name.strip()
    if not uname or not fname:
        return False, "Username dan nama lengkap wajib diisi.", None
    if len(uname) < 3:
        return False, "Username minimal 3 karakter.", None
    if " " in uname:
        return False, "Username tidak boleh mengandung spasi.", None
    if len(password) < 6:
        return False, "Password minimal 6 karakter.", None
    if role not in ("admin", "petugas"):
        role = "petugas"

    with get_connection(db_path) as conn:
        exists = conn.execute("SELECT id FROM users WHERE username = ?", (uname,)).fetchone()
        if exists:
            return False, f"Username '{uname}' sudah digunakan.", None
        now_str = now_local().isoformat(sep=" ")
        cur = conn.execute(
            """
            INSERT INTO users (username, full_name, role, password_hash, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (uname, fname, role, hash_password(password), now_str),
        )
        return (
            True,
            "Akun berhasil dibuat.",
            {
                "id": cur.lastrowid,
                "username": uname,
                "full_name": fname,
                "role": role,
                "created_at": now_str,
            },
        )


# --- Loans & Returns ---

def _row_to_loan_dict(row: Any, include_live_fine: bool = False) -> dict:
    item = dict(row)
    if include_live_fine and item["status"] == "BORROWED":
        due_d = parse_date(item["due_date"])
        fine_info = calculate_fine(due_d, now_local().date())
        item["live_fine"] = fine_info
    elif item["status"] == "RETURNED":
        due_d = parse_date(item["due_date"])
        ret_d = parse_date(item["returned_at"]) if item["returned_at"] else now_local().date()
        item["live_fine"] = calculate_fine(due_d, ret_d)
    return item


def create_local_loan(
    nim: str,
    borrower_name: str,
    book_code: str,
    book_title: str,
    created_by: str,
    notes: str = "",
    borrowed_at: datetime | None = None,
    db_path: Path | None = None,
) -> tuple[bool, str, dict | None]:
    ensure_db_initialized(db_path)
    nim_clean = nim.strip()
    name_clean = borrower_name.strip()
    code_clean = book_code.strip()
    title_clean = book_title.strip()
    notes_clean = notes.strip()

    if not all([nim_clean, name_clean, code_clean, title_clean]):
        return False, "NIM, Nama, Kode Buku, dan Nama Buku wajib diisi.", None

    borrow_dt = (borrowed_at or now_local()).replace(microsecond=0)
    due_d = calculate_due_date(borrow_dt)
    borrow_str = borrow_dt.isoformat(sep=" ")
    due_str = due_d.isoformat()

    with get_connection(db_path) as conn:
        dup = conn.execute(
            """
            SELECT id FROM loans
            WHERE nim = ? AND book_code = ? AND status = 'BORROWED'
            """,
            (nim_clean, code_clean),
        ).fetchone()
        if dup:
            return (
                False,
                f"NIM {nim_clean} masih memiliki peminjaman aktif untuk kode buku {code_clean}.",
                None,
            )

        cur = conn.execute(
            """
            INSERT INTO loans (
                source, nim, borrower_name, book_code, book_title,
                borrowed_at, due_date, status, notes, created_by, created_at
            )
            VALUES ('LOCAL_SYSTEM', ?, ?, ?, ?, ?, ?, 'BORROWED', ?, ?, ?)
            """,
            (
                nim_clean,
                name_clean,
                code_clean,
                title_clean,
                borrow_str,
                due_str,
                notes_clean,
                created_by,
                borrow_str,
            ),
        )
        row = conn.execute("SELECT * FROM loans WHERE id = ?", (cur.lastrowid,)).fetchone()
        return True, "Peminjaman berhasil dicatat (masa pinjam 7 hari).", _row_to_loan_dict(row, True)


def lookup_active_loans_by_nim(nim: str, db_path: Path | None = None) -> dict:
    ensure_db_initialized(db_path)
    nim_clean = nim.strip()
    with get_connection(db_path) as conn:
        active_rows = conn.execute(
            """
            SELECT * FROM loans
            WHERE nim = ? AND status = 'BORROWED'
            ORDER BY borrowed_at ASC, id ASC
            """,
            (nim_clean,),
        ).fetchall()

        history_rows = conn.execute(
            """
            SELECT * FROM loans
            WHERE nim = ? AND status = 'RETURNED'
            ORDER BY returned_at DESC, id DESC
            LIMIT 5
            """,
            (nim_clean,),
        ).fetchall()

        active_loans = [_row_to_loan_dict(r, include_live_fine=True) for r in active_rows]
        recent_history = [_row_to_loan_dict(r, include_live_fine=False) for r in history_rows]

        return {
            "nim": nim_clean,
            "registered": len(active_loans) > 0,
            "active_loans": active_loans,
            "recent_history": recent_history,
            "server_now": now_local().isoformat(sep=" "),
            "server_date": now_local().date().isoformat(),
        }


def renew_local_loan(
    loan_id: int,
    renewed_by: str,
    fine_paid: bool = False,
    notes: str = "",
    renew_dt: datetime | None = None,
    db_path: Path | None = None,
) -> tuple[bool, str, dict | None]:
    ensure_db_initialized(db_path)
    now_dt = (renew_dt or now_local()).replace(microsecond=0)
    today = now_dt.date()
    now_str = now_dt.isoformat(sep=" ")

    with get_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM loans WHERE id = ?", (loan_id,)).fetchone()
        if not row:
            return False, "Data peminjaman tidak ditemukan.", None
        if row["status"] == "RETURNED":
            return False, "Buku ini sudah dikembalikan dan tidak dapat diperpanjang.", None

        old_due = parse_date(row["due_date"])
        fine_info = calculate_fine(old_due, today)
        accrued_fine = fine_info["fine_amount"]

        if accrued_fine > 0 and not fine_paid:
            return (
                False,
                f"Buku ini sudah terlambat dengan denda sebesar Rp {accrued_fine:,}. Harap bayar & konfirmasi pembayaran denda terlebih dahulu sebelum memperpanjang.".replace(",", "."),
                None,
            )

        base_date = max(old_due, today)
        new_due = base_date + timedelta(days=LOAN_DURATION_DAYS)
        new_due_str = new_due.isoformat()
        new_count = (row["renewal_count"] or 0) + 1

        total_cal_late = (row["calendar_late_days"] or 0) + fine_info["calendar_late_days"]
        total_chg_late = (row["chargeable_late_days"] or 0) + fine_info["chargeable_late_days"]
        total_fine = (row["fine_amount"] or 0) + accrued_fine
        paid_flag = 1 if total_fine > 0 else (row["fine_paid"] or 0)
        paid_at = now_str if accrued_fine > 0 else row["fine_paid_at"]

        fine_note = f", denda telat lunas Rp {accrued_fine:,}".replace(",", ".") if accrued_fine > 0 else ""
        renew_log = f"[Perpanjangan #{new_count} oleh {renewed_by} pada {now_str}: {old_due.isoformat()} -> {new_due_str}{fine_note}]"
        merged_notes = row["notes"] or ""
        if notes.strip():
            renew_log = f"{renew_log} ({notes.strip()})"
        merged_notes = f"{merged_notes} | {renew_log}".strip(" |")

        conn.execute(
            """
            UPDATE loans
            SET due_date = ?,
                renewal_count = ?,
                last_renewed_at = ?,
                calendar_late_days = ?,
                chargeable_late_days = ?,
                fine_amount = ?,
                fine_paid = ?,
                fine_paid_at = ?,
                notes = ?
            WHERE id = ?
            """,
            (
                new_due_str,
                new_count,
                now_str,
                total_cal_late,
                total_chg_late,
                total_fine,
                paid_flag,
                paid_at,
                merged_notes,
                loan_id,
            ),
        )
        updated = conn.execute("SELECT * FROM loans WHERE id = ?", (loan_id,)).fetchone()
        loan_dict = _row_to_loan_dict(updated, include_live_fine=True)
        loan_dict["previous_due_date"] = old_due.isoformat()
        loan_dict["renewal_fine_paid"] = accrued_fine
        return (
            True,
            f"Masa peminjaman berhasil diperpanjang {LOAN_DURATION_DAYS} hari hingga {new_due_str}.",
            loan_dict,
        )


def create_renewal_for_unregistered(
    nim: str,
    borrower_name: str,
    book_code: str,
    book_title: str,
    renewed_by: str,
    notes: str = "",
    renew_dt: datetime | None = None,
    db_path: Path | None = None,
) -> tuple[bool, str, dict | None]:
    ensure_db_initialized(db_path)
    nim_clean = nim.strip()
    name_clean = borrower_name.strip()
    code_clean = book_code.strip()
    title_clean = book_title.strip()
    notes_clean = notes.strip()

    if not all([nim_clean, name_clean, code_clean, title_clean]):
        return False, "NIM, Nama Peminjam, Kode Buku, dan Judul Buku wajib diisi.", None

    now_dt = (renew_dt or now_local()).replace(microsecond=0)
    due_d = calculate_due_date(now_dt)
    now_str = now_dt.isoformat(sep=" ")
    due_str = due_d.isoformat()

    with get_connection(db_path) as conn:
        dup = conn.execute(
            """
            SELECT id FROM loans
            WHERE nim = ? AND book_code = ? AND status = 'BORROWED'
            """,
            (nim_clean, code_clean),
        ).fetchone()
        if dup:
            return (
                False,
                f"NIM {nim_clean} sudah memiliki peminjaman aktif untuk kode buku {code_clean}. Silakan cek NIM untuk memperpanjang.",
                None,
            )

        renew_log = f"[Perpanjangan baru (belum terdaftar sebelumnya) oleh {renewed_by} pada {now_str} -> {due_str}]"
        merged_notes = f"{renew_log} ({notes_clean})" if notes_clean else renew_log

        cur = conn.execute(
            """
            INSERT INTO loans (
                source, nim, borrower_name, book_code, book_title,
                borrowed_at, due_date, status, notes, created_by, created_at,
                renewal_count, last_renewed_at
            )
            VALUES ('LOCAL_SYSTEM', ?, ?, ?, ?, ?, ?, 'BORROWED', ?, ?, ?, 1, ?)
            """,
            (
                nim_clean,
                name_clean,
                code_clean,
                title_clean,
                now_str,
                due_str,
                merged_notes,
                renewed_by,
                now_str,
                now_str,
            ),
        )
        row = conn.execute("SELECT * FROM loans WHERE id = ?", (cur.lastrowid,)).fetchone()
        return (
            True,
            f"Data peminjaman dicatat & diperpanjang {LOAN_DURATION_DAYS} hari hingga {due_str}.",
            _row_to_loan_dict(row, include_live_fine=True),
        )


def return_local_loan(
    loan_id: int,
    returned_by: str,
    fine_paid: bool = False,
    notes: str = "",
    return_dt: datetime | None = None,
    db_path: Path | None = None,
) -> tuple[bool, str, dict | None]:
    ensure_db_initialized(db_path)
    now_dt = (return_dt or now_local()).replace(microsecond=0)
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM loans WHERE id = ?", (loan_id,)).fetchone()
        if not row:
            return False, "Data peminjaman tidak ditemukan.", None
        if row["status"] == "RETURNED":
            return False, "Buku ini sudah pernah dikembalikan.", None

        due_d = parse_date(row["due_date"])
        fine_info = calculate_fine(due_d, now_dt.date())
        fine_amount = fine_info["fine_amount"]

        if fine_amount > 0 and not fine_paid:
            return (
                False,
                f"Terdapat denda sebesar Rp {fine_amount:,}. Harap bayar & konfirmasi pembayaran denda terlebih dahulu.".replace(",", "."),
                None,
            )

        now_str = now_dt.isoformat(sep=" ")
        total_cal_late = (row["calendar_late_days"] or 0) + fine_info["calendar_late_days"]
        total_chg_late = (row["chargeable_late_days"] or 0) + fine_info["chargeable_late_days"]
        total_fine = (row["fine_amount"] or 0) + fine_amount
        paid_flag = 1
        paid_at = now_str if fine_amount > 0 else row["fine_paid_at"]
        merged_notes = row["notes"]
        if notes.strip():
            merged_notes = f"{merged_notes} | {notes.strip()}".strip(" |")

        conn.execute(
            """
            UPDATE loans
            SET returned_at = ?,
                status = 'RETURNED',
                calendar_late_days = ?,
                chargeable_late_days = ?,
                fine_amount = ?,
                fine_paid = ?,
                fine_paid_at = ?,
                notes = ?,
                returned_by = ?
            WHERE id = ?
            """,
            (
                now_str,
                total_cal_late,
                total_chg_late,
                total_fine,
                paid_flag,
                paid_at,
                merged_notes,
                returned_by,
                loan_id,
            ),
        )
        updated = conn.execute("SELECT * FROM loans WHERE id = ?", (loan_id,)).fetchone()
        return True, "Pengembalian buku berhasil diproses.", _row_to_loan_dict(updated, include_live_fine=True)


def create_opac_external_return(
    nim: str,
    borrower_name: str,
    book_code: str,
    book_title: str,
    due_date_str: str,
    returned_by: str,
    fine_paid: bool = False,
    notes: str = "",
    return_dt: datetime | None = None,
    db_path: Path | None = None,
) -> tuple[bool, str, dict | None]:
    ensure_db_initialized(db_path)
    nim_clean = nim.strip()
    name_clean = borrower_name.strip()
    code_clean = book_code.strip()
    title_clean = book_title.strip()
    notes_clean = notes.strip()

    if not all([nim_clean, name_clean, code_clean, title_clean, due_date_str.strip()]):
        return False, "NIM, Nama, Kode Buku, Nama Buku, dan Tanggal Pengembalian OPAC wajib diisi.", None

    try:
        due_d = parse_date(due_date_str)
    except ValueError:
        return False, "Format tanggal pengembalian OPAC tidak valid (gunakan YYYY-MM-DD).", None

    now_dt = (return_dt or now_local()).replace(microsecond=0)
    fine_info = calculate_fine(due_d, now_dt.date())
    fine_amount = fine_info["fine_amount"]

    if fine_amount > 0 and not fine_paid:
        return (
            False,
            f"Terdapat denda keterlambatan sebesar Rp {fine_amount:,}. Harap bayar denda terlebih dahulu.".replace(",", "."),
            None,
        )

    now_str = now_dt.isoformat(sep=" ")
    paid_at = now_str if fine_amount > 0 else None

    with get_connection(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO loans (
                source, nim, borrower_name, book_code, book_title,
                borrowed_at, due_date, returned_at, status,
                calendar_late_days, chargeable_late_days, fine_amount,
                fine_paid, fine_paid_at, notes, created_by, returned_by, created_at
            )
            VALUES (
                'OPAC_EXTERNAL', ?, ?, ?, ?,
                NULL, ?, ?, 'RETURNED',
                ?, ?, ?,
                1, ?, ?, ?, ?, ?
            )
            """,
            (
                nim_clean,
                name_clean,
                code_clean,
                title_clean,
                due_d.isoformat(),
                now_str,
                fine_info["calendar_late_days"],
                fine_info["chargeable_late_days"],
                fine_amount,
                paid_at,
                notes_clean,
                returned_by,
                returned_by,
                now_str,
            ),
        )
        row = conn.execute("SELECT * FROM loans WHERE id = ?", (cur.lastrowid,)).fetchone()
        return (
            True,
            "Pengembalian buku dari OPAC resmi berhasil dicatat.",
            _row_to_loan_dict(row, include_live_fine=True),
        )


def list_loans(
    search: str = "",
    source: str = "ALL",
    status: str = "ALL",
    date_from: str = "",
    date_to: str = "",
    db_path: Path | None = None,
) -> list[dict]:
    ensure_db_initialized(db_path)
    query = "SELECT * FROM loans WHERE 1=1"
    params: list = []

    if source in ("LOCAL_SYSTEM", "OPAC_EXTERNAL"):
        query += " AND source = ?"
        params.append(source)

    if status in ("BORROWED", "RETURNED"):
        query += " AND status = ?"
        params.append(status)

    if search.strip():
        like = f"%{search.strip()}%"
        query += " AND (nim LIKE ? OR borrower_name LIKE ? OR book_code LIKE ? OR book_title LIKE ?)"
        params.extend([like, like, like, like])

    if date_from.strip():
        query += " AND substr(COALESCE(returned_at, borrowed_at, created_at), 1, 10) >= ?"
        params.append(date_from.strip()[:10])

    if date_to.strip():
        query += " AND substr(COALESCE(returned_at, borrowed_at, created_at), 1, 10) <= ?"
        params.append(date_to.strip()[:10])

    query += " ORDER BY id DESC"

    with get_connection(db_path) as conn:
        rows = conn.execute(query, params).fetchall()
        return [_row_to_loan_dict(r, include_live_fine=True) for r in rows]


def get_dashboard_stats(db_path: Path | None = None) -> dict:
    ensure_db_initialized(db_path)
    today = now_local().date()
    with get_connection(db_path) as conn:
        all_rows = conn.execute("SELECT * FROM loans ORDER BY id DESC").fetchall()

    loans = [_row_to_loan_dict(r, include_live_fine=True) for r in all_rows]

    local_loans = [l for l in loans if l["source"] == "LOCAL_SYSTEM"]
    local_active = [l for l in local_loans if l["status"] == "BORROWED"]
    local_returned = [l for l in local_loans if l["status"] == "RETURNED"]
    opac_returned = [l for l in loans if l["source"] == "OPAC_EXTERNAL" and l["status"] == "RETURNED"]

    overdue_active_list = [l for l in local_active if l.get("live_fine", {}).get("is_late")]
    active_estimated_fine = sum(l.get("live_fine", {}).get("fine_amount", 0) for l in overdue_active_list)

    local_returned_late = [l for l in local_returned if l["chargeable_late_days"] > 0 or l["calendar_late_days"] > 0]
    local_returned_ontime = [l for l in local_returned if l not in local_returned_late]

    opac_returned_late = [l for l in opac_returned if l["chargeable_late_days"] > 0 or l["calendar_late_days"] > 0]
    opac_returned_ontime = [l for l in opac_returned if l not in opac_returned_late]

    local_fine_collected = sum(l["fine_amount"] for l in local_returned)
    opac_fine_collected = sum(l["fine_amount"] for l in opac_returned)
    total_fine_collected = local_fine_collected + opac_fine_collected
    total_chargeable_late_days = sum(l["chargeable_late_days"] for l in local_returned + opac_returned)

    # 7-day daily activity series
    daily_series = []
    for offset in range(6, -1, -1):
        d = (today - timedelta(days=offset)).isoformat()
        borrowed_count = sum(
            1 for l in local_loans if l["borrowed_at"] and l["borrowed_at"][:10] == d
        )
        local_ret_count = sum(
            1 for l in local_returned if l["returned_at"] and l["returned_at"][:10] == d
        )
        opac_ret_count = sum(
            1 for l in opac_returned if l["returned_at"] and l["returned_at"][:10] == d
        )
        fines_day = sum(
            l["fine_amount"]
            for l in local_returned + opac_returned
            if l["returned_at"] and l["returned_at"][:10] == d
        )
        daily_series.append(
            {
                "date": d,
                "label": d[5:],
                "borrowed_local": borrowed_count,
                "returned_local": local_ret_count,
                "returned_opac": opac_ret_count,
                "fines": fines_day,
            }
        )

    return {
        "server_now": now_local().isoformat(sep=" "),
        "server_date": today.isoformat(),
        "local_stats": {
            "total_loans": len(local_loans),
            "active_loans": len(local_active),
            "overdue_active": len(overdue_active_list),
            "returned_total": len(local_returned),
            "returned_ontime": len(local_returned_ontime),
            "returned_late": len(local_returned_late),
        },
        "opac_stats": {
            "returned_total": len(opac_returned),
            "returned_ontime": len(opac_returned_ontime),
            "returned_late": len(opac_returned_late),
        },
        "fine_stats": {
            "total_collected": total_fine_collected,
            "local_collected": local_fine_collected,
            "opac_collected": opac_fine_collected,
            "active_estimated_fine": active_estimated_fine,
            "total_chargeable_late_days": total_chargeable_late_days,
            "fine_per_day": 500,
            "exempt_days_label": "Jumat, Sabtu, Minggu",
        },
        "overdue_active_list": overdue_active_list[:15],
        "recent_activities": loans[:10],
        "daily_series": daily_series,
    }


# --- Master Data Lookup (OPAC Members & Books) ---

def lookup_master_member(nim: str, db_path: Path | None = None) -> dict:
    ensure_db_initialized(db_path)
    nim_clean = nim.strip()
    if not nim_clean:
        return {"found": False}
    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT nim, full_name, member_type, inst_name, expire_date
            FROM opac_members
            WHERE LOWER(nim) = LOWER(?)
            LIMIT 1
            """,
            (nim_clean,),
        ).fetchone()
        if not row:
            return {"found": False, "nim": nim_clean}
        return {
            "found": True,
            "nim": row["nim"],
            "full_name": row["full_name"],
            "member_type": row["member_type"],
            "inst_name": row["inst_name"],
            "expire_date": row["expire_date"],
        }


def lookup_master_book(book_code: str, db_path: Path | None = None) -> dict:
    ensure_db_initialized(db_path)
    code_clean = book_code.strip()
    if not code_clean:
        return {"found": False}
    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT book_code, title, call_number, authors
            FROM opac_books
            WHERE LOWER(book_code) = LOWER(?)
            LIMIT 1
            """,
            (code_clean,),
        ).fetchone()
        if not row:
            return {"found": False, "book_code": code_clean}
        return {
            "found": True,
            "book_code": row["book_code"],
            "title": row["title"],
            "call_number": row["call_number"],
            "authors": row["authors"],
        }
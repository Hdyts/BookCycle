"""Lapisan basis data SQLite untuk sistem BookCycle."""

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

from fines import calculate_due_date, calculate_fine, now_local, parse_date

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "bookcycle.db"
TMP_DB_PATH = Path("/tmp/bookcycle.db")
SESSION_TTL_HOURS = 24
_INITIALIZED_PATHS: set[str] = set()


def _get_session_secret() -> bytes:
    secret = (
        os.environ.get("APP_SECRET")
        or os.environ.get("VERCEL_PROJECT_ID")
        or "bookcycle-local-dev-secret-change-in-prod"
    )
    return secret.encode("utf-8")


def get_db_path() -> Path:
    env_path = os.environ.get("BOOKCYCLE_DB_PATH")
    if env_path:
        return Path(env_path)
    if os.environ.get("VERCEL") or not os.access(DEFAULT_DB_PATH.parent, os.W_OK):
        return TMP_DB_PATH
    return DEFAULT_DB_PATH


@contextmanager
def get_connection(db_path: Path | None = None):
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
    path = db_path or get_db_path()
    key = str(path.resolve())
    if key not in _INITIALIZED_PATHS or not path.exists():
        init_db(path)
        _INITIALIZED_PATHS.add(key)


def hash_password(password: str, salt: str | None = None) -> str:
    if salt is None:
        salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        salt, expected_hex = stored_hash.split("$", 1)
    except ValueError:
        return False
    actual = hash_password(password, salt)
    return hmac.compare_digest(actual, stored_hash)


def init_db(db_path: Path | None = None) -> None:
    """Inisialisasi tabel dan sinkronisasi akun admin dari Environment Variables."""
    admin_user = os.environ.get("ADMIN_USERNAME", "admin").strip() or "admin"
    admin_pass = os.environ.get("ADMIN_PASSWORD", "admin123")
    admin_name = os.environ.get("ADMIN_FULL_NAME", "Petugas Perpustakaan").strip() or "Petugas Perpustakaan"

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
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_loans_nim_status ON loans(nim, status);
            CREATE INDEX IF NOT EXISTS idx_loans_source_status ON loans(source, status);
            CREATE INDEX IF NOT EXISTS idx_loans_created_at ON loans(created_at);
            """
        )

        now_str = now_local().isoformat(sep=" ")
        existing_admin = conn.execute(
            "SELECT id, password_hash FROM users WHERE username = ?",
            (admin_user,),
        ).fetchone()

        if existing_admin is None:
            conn.execute(
                """
                INSERT INTO users (username, full_name, role, password_hash, created_at)
                VALUES (?, ?, 'admin', ?, ?)
                """,
                (admin_user, admin_name, hash_password(admin_pass), now_str),
            )
        elif os.environ.get("ADMIN_PASSWORD") and not verify_password(admin_pass, existing_admin["password_hash"]):
            # Sinkronkan ulang jika ADMIN_PASSWORD diubah lewat Vercel Environment Variables
            conn.execute(
                "UPDATE users SET password_hash = ?, full_name = ? WHERE id = ?",
                (hash_password(admin_pass), admin_name, existing_admin["id"]),
            )

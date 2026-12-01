"""Server WSGI & REST API BookCycle (Pengganti OPAC Perpustakaan)."""

import json
import mimetypes
import os
import re
from http import HTTPStatus, cookies
from pathlib import Path
from socketserver import ThreadingMixIn
from urllib.parse import parse_qs
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from db import (
    authenticate_user,
    change_user_password,
    create_local_loan,
    create_opac_external_return,
    create_user,
    delete_session,
    ensure_db_initialized,
    get_dashboard_stats,
    get_session_user,
    init_db,
    list_loans,
    list_users,
    lookup_active_loans_by_nim,
    return_local_loan,
)
from excel_export import build_excel_workbook
from fines import calculate_fine, now_local, parse_date

STATIC_DIR = Path(__file__).resolve().parent / "public"
SESSION_COOKIE_NAME = "bookcycle_session"


def _cookie_flags(max_age: int) -> str:
    secure = "; Secure" if os.environ.get("VERCEL") else ""
    return f"HttpOnly; SameSite=Lax; Path=/; Max-Age={max_age}{secure}"


def _status_line(code: int) -> str:
    try:
        phrase = HTTPStatus(code).phrase
    except ValueError:
        phrase = "Unknown"
    return f"{code} {phrase}"


def _json_response(
    start_response, status: int, payload: dict, extra_headers: list[tuple[str, str]] | None = None
) -> list[bytes]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = [
        ("Content-Type", "application/json; charset=utf-8"),
        ("Content-Length", str(len(body))),
        ("Cache-Control", "no-store"),
    ]
    if extra_headers:
        headers.extend(extra_headers)
    start_response(_status_line(status), headers)
    return [body]


def _bytes_response(
    start_response,
    status: int,
    content_type: str,
    data: bytes,
    extra_headers: list[tuple[str, str]] | None = None,
) -> list[bytes]:
    headers = [
        ("Content-Type", content_type),
        ("Content-Length", str(len(data))),
    ]
    if extra_headers:
        headers.extend(extra_headers)
    start_response(_status_line(status), headers)
    return [data]


def _read_json_body(environ: dict) -> dict | None:
    length_str = environ.get("CONTENT_LENGTH") or "0"
    try:
        length = int(length_str)
    except ValueError:
        return None
    if length <= 0:
        return {}
    if length > 2_000_000:
        return None
    raw = environ["wsgi.input"].read(length)
    try:
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None


def _get_session_token(environ: dict) -> str | None:
    raw_cookie = environ.get("HTTP_COOKIE")
    if not raw_cookie:
        return None
    c = cookies.SimpleCookie()
    try:
        c.load(raw_cookie)
    except cookies.CookieError:
        return None
    if SESSION_COOKIE_NAME in c:
        return c[SESSION_COOKIE_NAME].value
    return None


def _serve_static(start_response, rel_path: str) -> list[bytes]:
    if rel_path in ("", "/"):
        rel_path = "index.html"
    else:
        rel_path = rel_path.lstrip("/")

    target = (STATIC_DIR / rel_path).resolve()
    if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
        return _json_response(start_response, 404, {"error": "Halaman atau file tidak ditemukan."})

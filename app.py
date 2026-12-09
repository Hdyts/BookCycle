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
    create_renewal_for_unregistered,
    create_user,
    delete_session,
    ensure_db_initialized,
    get_dashboard_stats,
    get_session_user,
    init_db,
    list_loans,
    list_users,
    lookup_active_loans_by_nim,
    lookup_master_book,
    lookup_master_member,
    renew_local_loan,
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

    mime, _ = mimetypes.guess_type(str(target))
    if mime is None:
        mime = "application/octet-stream"
    if mime.startswith("text/") or mime == "application/javascript":
        mime = f"{mime}; charset=utf-8"

    data = target.read_bytes()
    cache_ctrl = "no-store" if rel_path == "index.html" else "public, max-age=300"
    return _bytes_response(start_response, 200, mime, data, [("Cache-Control", cache_ctrl)])


def _require_auth(environ: dict, start_response) -> tuple[dict | None, list[bytes] | None]:
    user = get_session_user(_get_session_token(environ))
    if not user:
        return None, _json_response(start_response, 401, {"error": "Silakan login terlebih dahulu."})
    return user, None


def _handle_get(environ: dict, start_response, path: str, qs: dict) -> list[bytes]:
    if not path.startswith("/api/"):
        return _serve_static(start_response, path)

    ensure_db_initialized()

    if path == "/api/health":
        return _json_response(start_response, 200, {"status": "ok", "server_now": now_local().isoformat(sep=" ")})

    if path == "/api/me":
        user = get_session_user(_get_session_token(environ))
        if not user:
            return _json_response(start_response, 401, {"authenticated": False})
        return _json_response(
            start_response, 200, {"authenticated": True, "user": user, "server_now": now_local().isoformat(sep=" ")}
        )

    user, err_resp = _require_auth(environ, start_response)
    if err_resp is not None:
        return err_resp

    if path == "/api/dashboard":
        return _json_response(start_response, 200, get_dashboard_stats())

    if path == "/api/users":
        if user["role"] != "admin":
            return _json_response(start_response, 403, {"error": "Hanya admin yang dapat melihat daftar petugas."})
        return _json_response(start_response, 200, {"users": list_users()})

    if path == "/api/fine-preview":
        due_str = (qs.get("due_date") or [""])[0]
        ret_str = (qs.get("return_date") or [""])[0]
        if not due_str:
            return _json_response(start_response, 400, {"error": "Parameter due_date wajib diisi."})
        try:
            due_d = parse_date(due_str)
            ret_d = parse_date(ret_str) if ret_str else now_local().date()
        except ValueError:
            return _json_response(start_response, 400, {"error": "Format tanggal harus YYYY-MM-DD."})
        return _json_response(start_response, 200, calculate_fine(due_d, ret_d))

    if path == "/api/loans/lookup":
        nim = (qs.get("nim") or [""])[0]
        if not nim.strip():
            return _json_response(start_response, 400, {"error": "NIM wajib diisi untuk pencarian."})
        return _json_response(start_response, 200, lookup_active_loans_by_nim(nim))

    if path == "/api/master/member":
        nim = (qs.get("nim") or [""])[0]
        if not nim.strip():
            return _json_response(start_response, 400, {"error": "Parameter nim wajib diisi."})
        return _json_response(start_response, 200, lookup_master_member(nim))

    if path == "/api/master/book":
        code = (qs.get("code") or [""])[0]
        if not code.strip():
            return _json_response(start_response, 400, {"error": "Parameter code wajib diisi."})
        return _json_response(start_response, 200, lookup_master_book(code))

    if path == "/api/loans":
        search = (qs.get("search") or [""])[0]
        source = (qs.get("source") or ["ALL"])[0]
        status = (qs.get("status") or ["ALL"])[0]
        date_from = (qs.get("date_from") or [""])[0]
        date_to = (qs.get("date_to") or [""])[0]
        loans = list_loans(search=search, source=source, status=status, date_from=date_from, date_to=date_to)
        return _json_response(
            start_response, 200, {"loans": loans, "total": len(loans), "server_now": now_local().isoformat(sep=" ")}
        )

    if path == "/api/export/excel":
        search = (qs.get("search") or [""])[0]
        source = (qs.get("source") or ["ALL"])[0]
        status = (qs.get("status") or ["ALL"])[0]
        date_from = (qs.get("date_from") or [""])[0]
        date_to = (qs.get("date_to") or [""])[0]
        loans = list_loans(search=search, source=source, status=status, date_from=date_from, date_to=date_to)
        stats = get_dashboard_stats()

        parts = []
        if source != "ALL":
            parts.append(f"Sumber={source}")
        if status != "ALL":
            parts.append(f"Status={status}")
        if search.strip():
            parts.append(f"Cari={search.strip()}")
        if date_from or date_to:
            parts.append(f"Tanggal={date_from or '*'}..{date_to or '*'}")
        filter_summary = ", ".join(parts) if parts else "Semua Data"

        xlsx_bytes = build_excel_workbook(loans, stats, filter_summary=filter_summary)
        filename = f"BookCycle_Laporan_{now_local().strftime('%Y-%m-%d_%H%M')}.xlsx"
        return _bytes_response(
            start_response,
            200,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            xlsx_bytes,
            [
                ("Content-Disposition", f'attachment; filename="{filename}"'),
                ("Cache-Control", "no-store"),
            ],
        )

    return _json_response(start_response, 404, {"error": "Endpoint tidak ditemukan."})


def _handle_post(environ: dict, start_response, path: str) -> list[bytes]:
    ensure_db_initialized()
    body = _read_json_body(environ)
    if body is None:
        return _json_response(start_response, 400, {"error": "Body JSON tidak valid."})

    if path == "/api/login":
        username = str(body.get("username", ""))
        password = str(body.get("password", ""))
        auth = authenticate_user(username, password)
        if not auth:
            return _json_response(start_response, 401, {"error": "Username atau password salah."})
        cookie_header = f"{SESSION_COOKIE_NAME}={auth['token']}; {_cookie_flags(86400)}"
        return _json_response(
            start_response,
            200,
            {"authenticated": True, "user": auth["user"]},
            [("Set-Cookie", cookie_header)],
        )

    if path == "/api/register":
        password = str(body.get("password", ""))
        confirm_password = body.get("confirm_password")
        if confirm_password is not None and str(confirm_password) != password:
            return _json_response(start_response, 400, {"ok": False, "error": "Konfirmasi password tidak cocok."})
        ok, msg, new_user = create_user(
            str(body.get("username", "")),
            str(body.get("full_name", "")),
            password,
            role="petugas",
        )
        payload = {"ok": ok, "message": msg, "user": new_user}
        if not ok:
            payload["error"] = msg
        return _json_response(start_response, 201 if ok else 400, payload)

    if path == "/api/logout":
        token = _get_session_token(environ)
        delete_session(token)
        clear_cookie = f"{SESSION_COOKIE_NAME}=; {_cookie_flags(0)}"
        return _json_response(start_response, 200, {"ok": True}, [("Set-Cookie", clear_cookie)])

    user, err_resp = _require_auth(environ, start_response)
    if err_resp is not None:
        return err_resp

    if path == "/api/change-password":
        ok, msg = change_user_password(
            user["id"],
            str(body.get("old_password", "")),
            str(body.get("new_password", "")),
        )
        return _json_response(start_response, 200 if ok else 400, {"ok": ok, "message": msg})

    if path == "/api/users":
        if user["role"] != "admin":
            return _json_response(start_response, 403, {"error": "Hanya admin yang dapat menambah petugas."})
        ok, msg, new_user = create_user(
            str(body.get("username", "")),
            str(body.get("full_name", "")),
            str(body.get("password", "")),
            str(body.get("role", "petugas")),
        )
        return _json_response(start_response, 201 if ok else 400, {"ok": ok, "message": msg, "user": new_user})

    if path == "/api/loans":
        ok, msg, loan = create_local_loan(
            nim=str(body.get("nim", "")),
            borrower_name=str(body.get("borrower_name", "")),
            book_code=str(body.get("book_code", "")),
            book_title=str(body.get("book_title", "")),
            created_by=user["username"],
            notes=str(body.get("notes", "")),
        )
        return _json_response(start_response, 201 if ok else 400, {"ok": ok, "message": msg, "loan": loan})

    m = re.fullmatch(r"/api/loans/(\d+)/return", path)
    if m:
        loan_id = int(m.group(1))
        ok, msg, loan = return_local_loan(
            loan_id=loan_id,
            returned_by=user["username"],
            fine_paid=bool(body.get("fine_paid", False)),
            notes=str(body.get("notes", "")),
        )
        return _json_response(start_response, 200 if ok else 400, {"ok": ok, "message": msg, "loan": loan})

    m_renew = re.fullmatch(r"/api/loans/(\d+)/renew", path)
    if m_renew:
        loan_id = int(m_renew.group(1))
        ok, msg, loan = renew_local_loan(
            loan_id=loan_id,
            renewed_by=user["username"],
            fine_paid=bool(body.get("fine_paid", False)),
            notes=str(body.get("notes", "")),
        )
        return _json_response(start_response, 200 if ok else 400, {"ok": ok, "message": msg, "loan": loan})

    if path == "/api/loans/renew-unregistered":
        ok, msg, loan = create_renewal_for_unregistered(
            nim=str(body.get("nim", "")),
            borrower_name=str(body.get("borrower_name", "")),
            book_code=str(body.get("book_code", "")),
            book_title=str(body.get("book_title", "")),
            renewed_by=user["username"],
            notes=str(body.get("notes", "")),
        )
        return _json_response(start_response, 201 if ok else 400, {"ok": ok, "message": msg, "loan": loan})

    if path == "/api/returns/opac":
        ok, msg, loan = create_opac_external_return(
            nim=str(body.get("nim", "")),
            borrower_name=str(body.get("borrower_name", "")),
            book_code=str(body.get("book_code", "")),
            book_title=str(body.get("book_title", "")),
            due_date_str=str(body.get("due_date", "")),
            returned_by=user["username"],
            fine_paid=bool(body.get("fine_paid", False)),
            notes=str(body.get("notes", "")),
        )
        return _json_response(start_response, 201 if ok else 400, {"ok": ok, "message": msg, "loan": loan})

    return _json_response(start_response, 404, {"error": "Endpoint tidak ditemukan."})


def _resolve_request_path(environ: dict, qs: dict) -> str:
    vercel_path = (qs.pop("__vercel_path", None) or [None])[0]
    if vercel_path:
        return vercel_path if vercel_path.startswith("/") else f"/{vercel_path}"

    path = environ.get("PATH_INFO", "/") or "/"
    if path in ("/app.py", "/api/index.py"):
        orig = environ.get("HTTP_X_VERCEL_ORIGINAL_PATH") or environ.get("REQUEST_URI") or ""
        if orig:
            orig_path = orig.split("?", 1)[0]
            if orig_path:
                return orig_path
    return path


def app(environ: dict, start_response) -> list[bytes]:
    """Entrypoint WSGI utama untuk lokal dan Vercel."""
    method = environ.get("REQUEST_METHOD", "GET").upper()
    qs = parse_qs(environ.get("QUERY_STRING", ""))
    path = _resolve_request_path(environ, qs)

    if method == "GET":
        return _handle_get(environ, start_response, path, qs)
    if method == "POST":
        return _handle_post(environ, start_response, path)
    return _json_response(start_response, 405, {"error": f"Method {method} tidak didukung."})


class ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class QuietWSGIHandler(WSGIRequestHandler):
    def log_message(self, format: str, *args) -> None:
        if os.environ.get("BOOKCYCLE_QUIET") == "1":
            return
        super().log_message(format, *args)


def run_server(host: str = "127.0.0.1", port: int = 8080) -> None:
    init_db()
    server = make_server(host, port, app, server_class=ThreadingWSGIServer, handler_class=QuietWSGIHandler)
    print(f"BookCycle berjalan di http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer dihentikan.")
    finally:
        server.server_close()


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8080"))
    run_server(host, port)
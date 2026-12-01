"""Server HTTP & REST API BookCycle (Pengganti OPAC Perpustakaan)."""

import json
import mimetypes
import os
import re
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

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


class BookCycleHandler(BaseHTTPRequestHandler):
    server_version = "BookCycle/1.0"

    def log_message(self, format: str, *args) -> None:
        if os.environ.get("BOOKCYCLE_QUIET") != "1":
            super().log_message(format, *args)

    def _send_json(self, status: int, payload: dict, extra_headers: list[tuple[str, str]] | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(
        self, status: int, content_type: str, data: bytes, extra_headers: list[tuple[str, str]] | None = None
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _read_json_body(self) -> dict | None:
        length_str = self.headers.get("Content-Length", "0")
        try:
            length = int(length_str)
        except ValueError:
            return None
        if length <= 0 or length > 2_000_000:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else None
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None

    def _get_session_token(self) -> str | None:
        raw_cookie = self.headers.get("Cookie")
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

    def _require_auth(self) -> dict | None:
        token = self._get_session_token()
        user = get_session_user(token)
        if not user:
            self._send_json(401, {"error": "Sesi tidak valid atau telah berakhir. Silakan login kembali."})
            return None
        return user

    def _serve_static(self, rel_path: str) -> None:
        if rel_path in ("", "/"):
            rel_path = "index.html"
        else:
            rel_path = rel_path.lstrip("/")

        target = (STATIC_DIR / rel_path).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
            self._send_json(404, {"error": "Halaman atau file tidak ditemukan."})
            return

        mime, _ = mimetypes.guess_type(str(target))
        if target.suffix == ".js":
            mime = "application/javascript; charset=utf-8"
        elif target.suffix == ".css":
            mime = "text/css; charset=utf-8"
        elif target.suffix == ".html":
            mime = "text/html; charset=utf-8"
        elif not mime:
            mime = "application/octet-stream"

        data = target.read_bytes()
        self._send_bytes(200, mime, data, [("Cache-Control", "no-cache")])

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if not path.startswith("/api/"):
            self._serve_static(path)
            return

        ensure_db_initialized()

        if path == "/api/health":
            self._send_json(200, {"status": "ok", "server_now": now_local().isoformat(sep=" ")})
            return

        if path == "/api/me":
            user = get_session_user(self._get_session_token())
            if not user:
                self._send_json(401, {"authenticated": False})
                return
            self._send_json(200, {"authenticated": True, "user": user, "server_now": now_local().isoformat(sep=" ")})
            return

        user = self._require_auth()
        if not user:
            return

        if path == "/api/dashboard":
            self._send_json(200, get_dashboard_stats())
            return

        if path == "/api/users":
            if user["role"] != "admin":
                self._send_json(403, {"error": "Hanya admin yang dapat melihat daftar petugas."})
                return
            self._send_json(200, {"users": list_users()})
            return

        if path == "/api/fine-preview":
            due_str = (qs.get("due_date") or [""])[0]
            ret_str = (qs.get("return_date") or [""])[0]
            if not due_str:
                self._send_json(400, {"error": "Parameter due_date wajib diisi."})
                return
            try:
                due_d = parse_date(due_str)
                ret_d = parse_date(ret_str) if ret_str else now_local().date()
            except ValueError:
                self._send_json(400, {"error": "Format tanggal harus YYYY-MM-DD."})
                return
            self._send_json(200, calculate_fine(due_d, ret_d))
            return

        if path == "/api/loans/lookup":
            nim = (qs.get("nim") or [""])[0]
            if not nim.strip():
                self._send_json(400, {"error": "NIM wajib diisi untuk pencarian."})
                return
            self._send_json(200, lookup_active_loans_by_nim(nim))
            return

        if path == "/api/loans":
            search = (qs.get("search") or [""])[0]
            source = (qs.get("source") or ["ALL"])[0]
            status = (qs.get("status") or ["ALL"])[0]
            date_from = (qs.get("date_from") or [""])[0]
            date_to = (qs.get("date_to") or [""])[0]
            loans = list_loans(search=search, source=source, status=status, date_from=date_from, date_to=date_to)
            self._send_json(200, {"loans": loans, "total": len(loans), "server_now": now_local().isoformat(sep=" ")})
            return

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
            self._send_bytes(
                200,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                xlsx_bytes,
                [
                    ("Content-Disposition", f'attachment; filename="{filename}"'),
                    ("Cache-Control", "no-store"),
                ],
            )
            return

        self._send_json(404, {"error": "Endpoint tidak ditemukan."})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        ensure_db_initialized()
        body = self._read_json_body()
        if body is None:
            self._send_json(400, {"error": "Body JSON tidak valid."})
            return

        if path == "/api/login":
            username = str(body.get("username", ""))
            password = str(body.get("password", ""))
            auth = authenticate_user(username, password)
            if not auth:
                self._send_json(401, {"error": "Username atau password salah."})
                return
            cookie_header = f"{SESSION_COOKIE_NAME}={auth['token']}; {_cookie_flags(86400)}"
            self._send_json(
                200,
                {"authenticated": True, "user": auth["user"]},
                [("Set-Cookie", cookie_header)],
            )
            return

        if path == "/api/logout":
            token = self._get_session_token()
            delete_session(token)
            clear_cookie = f"{SESSION_COOKIE_NAME}=; {_cookie_flags(0)}"
            self._send_json(200, {"ok": True}, [("Set-Cookie", clear_cookie)])
            return

        user = self._require_auth()
        if not user:
            return

        if path == "/api/change-password":
            ok, msg = change_user_password(
                user["id"],
                str(body.get("old_password", "")),
                str(body.get("new_password", "")),
            )
            self._send_json(200 if ok else 400, {"ok": ok, "message": msg})
            return

        if path == "/api/users":
            if user["role"] != "admin":
                self._send_json(403, {"error": "Hanya admin yang dapat menambah petugas."})
                return
            ok, msg, new_user = create_user(
                str(body.get("username", "")),
                str(body.get("full_name", "")),
                str(body.get("password", "")),
                str(body.get("role", "petugas")),
            )
            self._send_json(201 if ok else 400, {"ok": ok, "message": msg, "user": new_user})
            return

        if path == "/api/loans":
            ok, msg, loan = create_local_loan(
                nim=str(body.get("nim", "")),
                borrower_name=str(body.get("borrower_name", "")),
                book_code=str(body.get("book_code", "")),
                book_title=str(body.get("book_title", "")),
                created_by=user["username"],
                notes=str(body.get("notes", "")),
            )
            self._send_json(201 if ok else 400, {"ok": ok, "message": msg, "loan": loan})
            return

        m = re.fullmatch(r"/api/loans/(\d+)/return", path)
        if m:
            loan_id = int(m.group(1))
            ok, msg, loan = return_local_loan(
                loan_id=loan_id,
                returned_by=user["username"],
                fine_paid=bool(body.get("fine_paid", False)),
                notes=str(body.get("notes", "")),
            )
            self._send_json(200 if ok else 400, {"ok": ok, "message": msg, "loan": loan})
            return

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
            self._send_json(201 if ok else 400, {"ok": ok, "message": msg, "loan": loan})
            return

        self._send_json(404, {"error": "Endpoint tidak ditemukan."})


def run_server(host: str = "127.0.0.1", port: int = 8080) -> None:
    init_db()
    server = ThreadingHTTPServer((host, port), BookCycleHandler)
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

"""Pengujian unit dan integrasi untuk sistem BookCycle."""

import http.cookiejar
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from wsgiref.simple_server import make_server

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

import app as app_module  # noqa: E402
import db as db_module  # noqa: E402
from fines import calculate_due_date, calculate_fine  # noqa: E402


class TestFineLogic(unittest.TestCase):
    def test_loan_duration_seven_days(self):
        borrow_dt = datetime(2026, 11, 16, 10, 30, 0)
        self.assertEqual(calculate_due_date(borrow_dt), date(2026, 11, 23))

    def test_user_example_23_nov_to_26_nov(self):
        # 23 Nov 2026 (Senin) -> 26 Nov 2026 (Kamis): Sel, Rab, Kam = 3 hari = Rp 1.500
        res = calculate_fine(date(2026, 11, 23), date(2026, 11, 26))
        self.assertTrue(res["is_late"])
        self.assertEqual(res["calendar_late_days"], 3)
        self.assertEqual(res["chargeable_late_days"], 3)
        self.assertEqual(res["exempt_days"], 0)
        self.assertEqual(res["fine_amount"], 1500)

    def test_friday_to_sunday_exempt(self):
        # Jatuh tempo Kamis 19 Nov 2026, dikembalikan Senin 23 Nov 2026
        # Jum 20, Sab 21, Min 22 = bebas denda (3 hari); Sen 23 = 1 hari -> Rp 500
        res = calculate_fine(date(2026, 11, 19), date(2026, 11, 23))
        self.assertEqual(res["calendar_late_days"], 4)
        self.assertEqual(res["exempt_days"], 3)
        self.assertEqual(res["chargeable_late_days"], 1)
        self.assertEqual(res["fine_amount"], 500)

    def test_ontime_and_early(self):
        self.assertEqual(calculate_fine(date(2026, 11, 23), date(2026, 11, 23))["fine_amount"], 0)
        self.assertEqual(calculate_fine(date(2026, 11, 23), date(2026, 11, 20))["fine_amount"], 0)


class TestBookCycleAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tmp_dir.name) / "test_bookcycle.db"
        os.environ["BOOKCYCLE_DB_PATH"] = str(cls.db_path)
        os.environ["BOOKCYCLE_QUIET"] = "1"
        db_module.init_db(cls.db_path)

        cls.server = make_server(
            "127.0.0.1",
            0,
            app_module.app,
            server_class=app_module.ThreadingWSGIServer,
            handler_class=app_module.QuietWSGIHandler,
        )
        cls.port = cls.server.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp_dir.cleanup()

    def _new_opener(self):
        cj = http.cookiejar.CookieJar()
        return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

    def _req(self, opener, method: str, path: str, body: dict | None = None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with opener.open(req) as resp:
                return resp.status, resp.read(), dict(resp.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers)

    def test_full_circulation_workflow_and_excel(self):
        opener = self._new_opener()

        # 1. Protected route before login -> 401
        status, _, _ = self._req(opener, "GET", "/api/dashboard")
        self.assertEqual(status, 401)

        # 2. Login with default admin
        status, raw, _ = self._req(opener, "POST", "/api/login", {"username": "admin", "password": "admin123"})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(raw)["authenticated"])

        # 3. Create local loan
        status, raw, _ = self._req(
            opener,
            "POST",
            "/api/loans",
            {
                "nim": "2305110001",
                "borrower_name": "Alya Putri",
                "book_code": "BK-101",
                "book_title": "Struktur Data",
            },
        )
        self.assertEqual(status, 201)
        loan1 = json.loads(raw)["loan"]
        self.assertEqual(loan1["source"], "LOCAL_SYSTEM")
        self.assertEqual(loan1["status"], "BORROWED")

        # 4. Create overdue local loan directly via db helper to test late fine enforcement
        ok, _, overdue_loan = db_module.create_local_loan(
            nim="2305110002",
            borrower_name="Bima Pratama",
            book_code="BK-202",
            book_title="Basis Data",
            created_by="admin",
            borrowed_at=datetime(2026, 11, 16, 9, 0, 0),  # due 2026-11-23
            db_path=self.db_path,
        )
        self.assertTrue(ok)

        # 5. Lookup registered NIM
        status, raw, _ = self._req(opener, "GET", "/api/loans/lookup?nim=2305110002")
        self.assertEqual(status, 200)
        lookup_data = json.loads(raw)
        self.assertTrue(lookup_data["registered"])
        self.assertEqual(len(lookup_data["active_loans"]), 1)

        # 6. Attempt returning overdue local loan WITHOUT fine_paid -> 400
        status, _, _ = self._req(opener, "POST", f"/api/loans/{overdue_loan['id']}/return", {"fine_paid": False})
        self.assertEqual(status, 400)

        # 7. Return overdue local loan WITH fine_paid -> 200
        status, raw, _ = self._req(opener, "POST", f"/api/loans/{overdue_loan['id']}/return", {"fine_paid": True})
        self.assertEqual(status, 200)
        returned_local = json.loads(raw)["loan"]
        self.assertEqual(returned_local["status"], "RETURNED")
        self.assertGreater(returned_local["fine_amount"], 0)

        # 8. Lookup unregistered NIM
        status, raw, _ = self._req(opener, "GET", "/api/loans/lookup?nim=2305119999")
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(raw)["registered"])

        # 9. Return unregistered OPAC loan with late due_date without fine_paid -> 400
        status, _, _ = self._req(
            opener,
            "POST",
            "/api/returns/opac",
            {
                "nim": "2305119999",
                "borrower_name": "Citra Lestari",
                "book_code": "OPAC-55",
                "book_title": "Jaringan Komputer",
                "due_date": "2026-11-23",
                "fine_paid": False,
            },
        )
        self.assertEqual(status, 400)

        # 10. Return unregistered OPAC loan WITH fine_paid -> 201
        status, raw, _ = self._req(
            opener,
            "POST",
            "/api/returns/opac",
            {
                "nim": "2305119999",
                "borrower_name": "Citra Lestari",
                "book_code": "OPAC-55",
                "book_title": "Jaringan Komputer",
                "due_date": "2026-11-23",
                "fine_paid": True,
            },
        )
        self.assertEqual(status, 201)
        opac_loan = json.loads(raw)["loan"]
        self.assertEqual(opac_loan["source"], "OPAC_EXTERNAL")
        self.assertEqual(opac_loan["status"], "RETURNED")
        self.assertGreater(opac_loan["fine_amount"], 0)

        # 11. Check separated dashboard stats
        status, raw, _ = self._req(opener, "GET", "/api/dashboard")
        self.assertEqual(status, 200)
        dash = json.loads(raw)
        self.assertEqual(dash["local_stats"]["total_loans"], 2)
        self.assertEqual(dash["local_stats"]["active_loans"], 1)
        self.assertEqual(dash["local_stats"]["returned_total"], 1)
        self.assertEqual(dash["opac_stats"]["returned_total"], 1)
        self.assertEqual(
            dash["fine_stats"]["total_collected"],
            dash["fine_stats"]["local_collected"] + dash["fine_stats"]["opac_collected"],
        )

        # 12. Export Excel (.xlsx) and verify valid OOXML ZIP structure
        status, xlsx_bytes, headers = self._req(opener, "GET", "/api/export/excel")
        self.assertEqual(status, 200)
        self.assertIn("spreadsheetml.sheet", headers.get("Content-Type", ""))
        with zipfile.ZipFile(BytesIO(xlsx_bytes), "r") as zf:
            names = set(zf.namelist())
            self.assertIn("xl/workbook.xml", names)
            self.assertIn("xl/styles.xml", names)
            self.assertIn("xl/worksheets/sheet1.xml", names)
            self.assertIn("xl/worksheets/sheet2.xml", names)
            self.assertIn("xl/worksheets/sheet3.xml", names)
            self.assertIn("xl/worksheets/sheet4.xml", names)
            for name in names:
                if name.endswith(".xml") or name.endswith(".rels"):
                    ET.fromstring(zf.read(name))

        # 13. Static public/ index.html served cleanly
        status, html_bytes, headers = self._req(opener, "GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertIn(b"BookCycle", html_bytes)

    def test_register_and_user_management(self):
        opener = self._new_opener()

        # 1. Password mismatch -> 400
        status, raw, _ = self._req(
            opener,
            "POST",
            "/api/register",
            {
                "username": "petugas_baru",
                "full_name": "Petugas Baru",
                "password": "password123",
                "confirm_password": "beda",
            },
        )
        self.assertEqual(status, 400)

        # 2. Register new petugas account -> 201
        status, raw, _ = self._req(
            opener,
            "POST",
            "/api/register",
            {
                "username": "petugas_baru",
                "full_name": "Petugas Baru",
                "password": "password123",
                "confirm_password": "password123",
            },
        )
        self.assertEqual(status, 201)
        reg_data = json.loads(raw)
        self.assertTrue(reg_data["ok"])
        self.assertEqual(reg_data["user"]["role"], "petugas")

        # 3. Duplicate username -> 400
        status, _, _ = self._req(
            opener,
            "POST",
            "/api/register",
            {
                "username": "petugas_baru",
                "full_name": "Duplikat",
                "password": "password123",
                "confirm_password": "password123",
            },
        )
        self.assertEqual(status, 400)

        # 4. Login with newly registered account -> 200 & non-admin cannot access /api/users
        status, raw, _ = self._req(
            opener, "POST", "/api/login", {"username": "petugas_baru", "password": "password123"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["user"]["role"], "petugas")

        status, _, _ = self._req(opener, "GET", "/api/users")
        self.assertEqual(status, 403)

    def test_vercel_entrypoint_and_tmp_db_fallback(self):
        from api.index import app as vercel_app

        self.assertIs(vercel_app, app_module.app)

        prev_db = os.environ.pop("BOOKCYCLE_DB_PATH", None)
        prev_vercel = os.environ.get("VERCEL")
        try:
            os.environ["VERCEL"] = "1"
            self.assertEqual(db_module.get_db_path(), Path("/tmp/bookcycle.db"))
        finally:
            if prev_db is not None:
                os.environ["BOOKCYCLE_DB_PATH"] = prev_db
            if prev_vercel is None:
                os.environ.pop("VERCEL", None)
            else:
                os.environ["VERCEL"] = prev_vercel

    def test_vercel_rewrite_path_resolution(self):
        captured = {}

        def start_response(status, headers):
            captured["status"] = status
            captured["headers"] = headers

        # Simulate Vercel rewrite: /api/register -> /api/index.py?__vercel_path=/api/register
        payload = json.dumps(
            {
                "username": "vercel_user",
                "full_name": "Vercel User",
                "password": "password123",
                "confirm_password": "password123",
            }
        ).encode("utf-8")
        environ = {
            "REQUEST_METHOD": "POST",
            "PATH_INFO": "/api/index.py",
            "QUERY_STRING": "__vercel_path=/api/register",
            "CONTENT_LENGTH": str(len(payload)),
            "wsgi.input": BytesIO(payload),
        }
        body = b"".join(app_module.app(environ, start_response))
        self.assertTrue(captured["status"].startswith("201"), captured["status"])
        self.assertTrue(json.loads(body)["ok"])

        # Simulate Vercel rewrite with REQUEST_URI fallback: /app.py + REQUEST_URI=/api/login
        login_payload = json.dumps({"username": "vercel_user", "password": "password123"}).encode("utf-8")
        environ_login = {
            "REQUEST_METHOD": "POST",
            "PATH_INFO": "/app.py",
            "QUERY_STRING": "",
            "REQUEST_URI": "/api/login",
            "CONTENT_LENGTH": str(len(login_payload)),
            "wsgi.input": BytesIO(login_payload),
        }
        body_login = b"".join(app_module.app(environ_login, start_response))
        self.assertTrue(captured["status"].startswith("200"), captured["status"])
        self.assertTrue(json.loads(body_login)["authenticated"])

    def test_admin_env_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            sync_db = Path(tmp) / "sync.db"
            prev_user = os.environ.get("ADMIN_USERNAME")
            prev_pass = os.environ.get("ADMIN_PASSWORD")
            try:
                os.environ["ADMIN_USERNAME"] = "admin_vercel"
                os.environ["ADMIN_PASSWORD"] = "rahasia123"
                db_module.init_db(sync_db)
                auth = db_module.authenticate_user("admin_vercel", "rahasia123", db_path=sync_db)
                self.assertIsNotNone(auth)
                self.assertEqual(auth["user"]["role"], "admin")

                # Update password via env var and re-sync
                os.environ["ADMIN_PASSWORD"] = "baru456"
                db_module.init_db(sync_db)
                self.assertIsNone(db_module.authenticate_user("admin_vercel", "rahasia123", db_path=sync_db))
                self.assertIsNotNone(db_module.authenticate_user("admin_vercel", "baru456", db_path=sync_db))
            finally:
                if prev_user is None:
                    os.environ.pop("ADMIN_USERNAME", None)
                else:
                    os.environ["ADMIN_USERNAME"] = prev_user
                if prev_pass is None:
                    os.environ.pop("ADMIN_PASSWORD", None)
                else:
                    os.environ["ADMIN_PASSWORD"] = prev_pass

    def test_loan_renewal_registered_and_unregistered(self):
        opener = self._new_opener()
        status, _, _ = self._req(opener, "POST", "/api/login", {"username": "admin", "password": "admin123"})
        self.assertEqual(status, 200)

        # 1. Create a loan for registered NIM
        status, raw, _ = self._req(
            opener,
            "POST",
            "/api/loans",
            {
                "nim": "2305110099",
                "borrower_name": "Budi Santoso",
                "book_code": "BK-201",
                "book_title": "Algoritma Pemrograman",
            },
        )
        self.assertEqual(status, 201)
        loan = json.loads(raw)["loan"]
        orig_due = date.fromisoformat(loan["due_date"])

        # 2. Lookup NIM -> registered=True
        status, raw, _ = self._req(opener, "GET", "/api/loans/lookup?nim=2305110099")
        self.assertEqual(status, 200)
        lookup_data = json.loads(raw)
        self.assertTrue(lookup_data["registered"])

        # 3. Renew registered loan (+7 days)
        status, raw, _ = self._req(
            opener,
            "POST",
            f"/api/loans/{loan['id']}/renew",
            {"notes": "Perpanjangan pertama"},
        )
        self.assertEqual(status, 200)
        renewed = json.loads(raw)["loan"]
        self.assertEqual(renewed["renewal_count"], 1)
        self.assertEqual(date.fromisoformat(renewed["due_date"]), date.fromordinal(orig_due.toordinal() + 7))

        # 4. Lookup unregistered NIM -> registered=False
        status, raw, _ = self._req(opener, "GET", "/api/loans/lookup?nim=2305118888")
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(raw)["registered"])

        # 5. Renew unregistered NIM by filling required fields -> 201, +7 days
        status, raw, _ = self._req(
            opener,
            "POST",
            "/api/loans/renew-unregistered",
            {
                "nim": "2305118888",
                "borrower_name": "Citra Lestari",
                "book_code": "BK-305",
                "book_title": "Jaringan Komputer",
            },
        )
        self.assertEqual(status, 201)
        unreg_loan = json.loads(raw)["loan"]
        self.assertEqual(unreg_loan["status"], "BORROWED")
        self.assertEqual(unreg_loan["renewal_count"], 1)

        # Now NIM 2305118888 should be registered in active loans
        status, raw, _ = self._req(opener, "GET", "/api/loans/lookup?nim=2305118888")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(raw)["registered"])

    def test_non_destructive_migration_preserves_data(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            old_db = Path(tmp) / "legacy.db"
            conn = sqlite3.connect(str(old_db))
            conn.executescript(
                """
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    full_name TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'petugas',
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE sessions (
                    token TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                CREATE TABLE loans (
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
                INSERT INTO loans (
                    source, nim, borrower_name, book_code, book_title,
                    borrowed_at, due_date, status, notes, created_by, created_at
                ) VALUES (
                    'LOCAL_SYSTEM', '2305110007', 'Dina', 'BK-007', 'Basis Data',
                    '2026-12-01 10:00:00', '2026-12-08', 'BORROWED', '', 'admin', '2026-12-01 10:00:00'
                );
                """
            )
            conn.commit()
            conn.close()

            # Run init_db on existing legacy database
            db_module.init_db(old_db)

            # Verify existing data is preserved and can be looked up & renewed
            lookup = db_module.lookup_active_loans_by_nim("2305110007", db_path=old_db)
            self.assertTrue(lookup["registered"])
            self.assertEqual(len(lookup["active_loans"]), 1)
            self.assertEqual(lookup["active_loans"][0]["book_title"], "Basis Data")
            self.assertEqual(lookup["active_loans"][0]["renewal_count"], 0)

            ok, _, renewed = db_module.renew_local_loan(
                lookup["active_loans"][0]["id"], renewed_by="admin", db_path=old_db
            )
            self.assertTrue(ok)
            self.assertEqual(renewed["due_date"], "2026-12-15")
            self.assertEqual(renewed["renewal_count"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)

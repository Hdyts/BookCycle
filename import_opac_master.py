"""Skrip impor data member & katalog buku SLiMS/OPAC ke Turso atau SQLite lokal."""

import csv
import os
import re
from pathlib import Path

from db import get_connection, init_db

MEMBER_CSV = "data member perpus - senayan_member_export.csv"
BOOK_CSV = "data katalog buku - senayan_biblio_export.csv"
BATCH_SIZE = 200


def load_env_file(env_path: str = ".env") -> None:
    path = Path(env_path)
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def import_members(conn) -> int:
    members_map: dict[str, tuple[str, str, str, str, str]] = {}
    with open(MEMBER_CSV, mode="r", encoding="utf-8-sig", errors="replace", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            nim = (row.get("member_id") or "").strip()
            name = (row.get("member_name") or "").strip()
            if not nim or not name:
                continue
            mtype = (row.get("member_type_name") or "").strip()
            inst = (row.get("inst_name") or "").strip()
            exp = (row.get("expire_date") or "").strip()
            members_map[nim] = (nim, name, mtype, inst, exp)

    records = list(members_map.values())
    for i in range(0, len(records), BATCH_SIZE):
        chunk = records[i : i + BATCH_SIZE]
        placeholders = ", ".join(["(?, ?, ?, ?, ?)"] * len(chunk))
        params = [val for rec in chunk for val in rec]
        conn.execute(
            f"""
            INSERT OR REPLACE INTO opac_members (nim, full_name, member_type, inst_name, expire_date)
            VALUES {placeholders}
            """,
            params,
        )
        print(f"Members terimpor: {min(i + BATCH_SIZE, len(records))}/{len(records)}")
    return len(records)


def import_books(conn) -> int:
    books_map: dict[str, tuple[str, str, str, str]] = {}
    with open(BOOK_CSV, mode="r", encoding="utf-8-sig", errors="replace", newline="") as f:
        reader = csv.reader(f)
        header = next(reader, [])
        idx_title = header.index("title") if "title" in header else 0
        idx_call = header.index("call_number") if "call_number" in header else 8
        idx_authors = header.index("authors") if "authors" in header else 15
        idx_item = header.index("item_code") if "item_code" in header else 17

        for row in reader:
            if len(row) <= idx_title:
                continue
            title = row[idx_title].strip()
            if not title:
                continue
            call_num = row[idx_call].strip() if len(row) > idx_call else ""
            raw_authors = row[idx_authors].strip() if len(row) > idx_authors else ""
            authors = ", ".join(re.findall(r"<([^<>]+)>", raw_authors)) or raw_authors

            raw_item = row[idx_item].strip() if len(row) > idx_item else ""
            codes = re.findall(r"<([^<>]+)>", raw_item)
            if not codes:
                for extra_cell in row[idx_item + 1 :]:
                    val = extra_cell.strip()
                    if val.startswith("<") and val.endswith(">"):
                        codes.extend(re.findall(r"<([^<>]+)>", val))

            for code in codes:
                code_clean = code.strip()
                if code_clean:
                    books_map[code_clean] = (code_clean, title, call_num, authors)

    records = list(books_map.values())
    for i in range(0, len(records), BATCH_SIZE):
        chunk = records[i : i + BATCH_SIZE]
        placeholders = ", ".join(["(?, ?, ?, ?)"] * len(chunk))
        params = [val for rec in chunk for val in rec]
        conn.execute(
            f"""
            INSERT OR REPLACE INTO opac_books (book_code, title, call_number, authors)
            VALUES {placeholders}
            """,
            params,
        )
        print(f"Eksemplar buku terimpor: {min(i + BATCH_SIZE, len(records))}/{len(records)}")
    return len(records)


if __name__ == "__main__":
    load_env_file()
    init_db()
    target = "Turso" if os.environ.get("TURSO_DATABASE_URL") else "SQLite Lokal"
    print(f"Memulai impor ke {target}...")
    with get_connection() as conn:
        total_m = import_members(conn)
        total_b = import_books(conn)
    print(f"Selesai! Total {total_m} member dan {total_b} eksemplar buku masuk ke {target}.")
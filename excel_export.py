"""Generator file Excel (.xlsx) OOXML murni menggunakan pustaka standar Python."""

import io
import zipfile
from datetime import datetime
from xml.sax.saxutils import escape


def _col_letter(idx: int) -> str:
    """Konversi indeks kolom 1-based menjadi huruf kolom Excel (1->A, 27->AA)."""
    result = []
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        result.append(chr(65 + rem))
    return "".join(reversed(result))


def _sanitize_sheet_name(name: str) -> str:
    invalid = set('[]:*?/\\')
    cleaned = "".join(c for c in name if c not in invalid).strip()
    return (cleaned or "Sheet")[:31]


def _cell_xml(col_idx: int, row_idx: int, value, style_idx: int = 0) -> str:
    ref = f"{_col_letter(col_idx)}{row_idx}"
    if value is None:
        value = ""
    if isinstance(value, bool):
        return f'<c r="{ref}" s="{style_idx}" t="inlineStr"><is><t>{escape(str(value))}</t></is></c>'
    if isinstance(value, (int, float)):
        return f'<c r="{ref}" s="{style_idx}"><v>{value}</v></c>'
    text = str(value)
    # Strip control characters disallowed in XML 1.0
    text = "".join(ch for ch in text if ch in ("\t", "\n", "\r") or ord(ch) >= 32)
    return f'<c r="{ref}" s="{style_idx}" t="inlineStr"><is><t xml:space="preserve">{escape(text)}</t></is></c>'


def _build_worksheet_xml(rows: list[list[tuple]], col_widths: list[int] | None = None) -> str:
    """Bangun XML worksheet dari daftar baris. Tiap sel berupa tuple (value, style_idx)."""
    max_cols = max((len(r) for r in rows), default=1)
    if not col_widths:
        col_widths = [14] * max_cols
        for r in rows:
            for i, (val, _) in enumerate(r):
                s_len = len(str(val or "")) + 4
                if s_len > col_widths[i]:
                    col_widths[i] = min(s_len, 48)

    cols_xml = "<cols>" + "".join(
        f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>'
        for i, w in enumerate(col_widths)
    ) + "</cols>"

    rows_xml_parts = []
    for r_idx, row in enumerate(rows, start=1):
        cells_xml = "".join(
            _cell_xml(c_idx, r_idx, val, style_idx)
            for c_idx, (val, style_idx) in enumerate(row, start=1)
        )
        rows_xml_parts.append(f'<row r="{r_idx}">{cells_xml}</row>')

    sheet_data = "<sheetData>" + "".join(rows_xml_parts) + "</sheetData>"
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"{cols_xml}{sheet_data}"
        "</worksheet>"
    )


def _styles_xml() -> str:
    return """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <numFmts count="2">
    <numFmt numFmtId="164" formatCode="&quot;Rp &quot;#,##0"/>
    <numFmt numFmtId="165" formatCode="#,##0"/>
  </numFmts>
  <fonts count="4">
    <font><sz val="11"/><name val="Calibri"/><color rgb="FF0F172A"/></font>
    <font><b/><sz val="13"/><name val="Calibri"/><color rgb="FF0F172A"/></font>
    <font><b/><sz val="11"/><name val="Calibri"/><color rgb="FFFFFFFF"/></font>
    <font><b/><sz val="11"/><name val="Calibri"/><color rgb="FF0F172A"/></font>
  </fonts>
  <fills count="4">
    <fill><patternFill patternType="none"/></fill>
    <fill><patternFill patternType="gray125"/></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF1E3A8A"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFF1F5F9"/></patternFill></fill>
  </fills>
  <borders count="2">
    <border><left/><right/><top/><bottom/><diagonal/></border>
    <border>
      <left style="thin"><color rgb="FFCBD5E1"/></left>
      <right style="thin"><color rgb="FFCBD5E1"/></right>
      <top style="thin"><color rgb="FFCBD5E1"/></top>
      <bottom style="thin"><color rgb="FFCBD5E1"/></bottom>
      <diagonal/>
    </border>
  </borders>
  <cellStyleXfs count="1">
    <xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>
  </cellStyleXfs>
  <cellXfs count="7">
    <xf numFmtId="0" fontId="0" fillId="0" borderId="1" applyBorder="1" applyAlignment="1"><alignment vertical="center"/></xf>
    <xf numFmtId="0" fontId="1" fillId="0" borderId="0" applyFont="1" applyAlignment="1"><alignment vertical="center"/></xf>
    <xf numFmtId="0" fontId="2" fillId="2" borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>
    <xf numFmtId="164" fontId="0" fillId="0" borderId="1" applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="165" fontId="0" fillId="0" borderId="1" applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
    <xf numFmtId="0" fontId="3" fillId="3" borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="center"/></xf>
    <xf numFmtId="164" fontId="3" fillId="3" borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>
  </cellXfs>
</styleSheet>"""


def _format_loan_rows(loans: list[dict], include_live_estimate: bool = True) -> list[list[tuple]]:
    headers = [
        ("No", 2),
        ("ID Transaksi", 2),
        ("Sumber Data", 2),
        ("NIM", 2),
        ("Nama Peminjam", 2),
        ("Kode Buku", 2),
        ("Nama Buku", 2),
        ("Waktu Peminjaman", 2),
        ("Batas Pengembalian", 2),
        ("Waktu Pengembalian", 2),
        ("Status", 2),
        ("Telat Kalender (Hari)", 2),
        ("Hari Kena Denda (Senin-Kamis)", 2),
        ("Total Denda (Rp)", 2),
        ("Status Denda", 2),
        ("Petugas", 2),
        ("Catatan", 2),
    ]
    rows: list[list[tuple]] = [headers]
    for idx, loan in enumerate(loans, start=1):
        source_label = "Sistem Lokal" if loan["source"] == "LOCAL_SYSTEM" else "OPAC Resmi (Luar Sistem)"
        status_label = "Dipinjam" if loan["status"] == "BORROWED" else "Dikembalikan"
        if loan["status"] == "BORROWED" and include_live_estimate:
            live = loan.get("live_fine") or {}
            cal_days = live.get("calendar_late_days", 0)
            chg_days = live.get("chargeable_late_days", 0)
            fine_amt = live.get("fine_amount", 0)
            fine_status = "Estimasi Berjalan" if fine_amt > 0 else "Belum Telat"
        else:
            cal_days = loan.get("calendar_late_days", 0)
            chg_days = loan.get("chargeable_late_days", 0)
            fine_amt = loan.get("fine_amount", 0)
            fine_status = "Lunas" if fine_amt > 0 else "Tidak Ada Denda"

        officer = loan.get("returned_by") or loan.get("created_by") or "-"
        rows.append(
            [
                (idx, 4),
                (loan["id"], 4),
                (source_label, 0),
                (loan["nim"], 0),
                (loan["borrower_name"], 0),
                (loan["book_code"], 0),
                (loan["book_title"], 0),
                (loan.get("borrowed_at") or "- (Pinjam di OPAC)", 0),
                (loan["due_date"], 0),
                (loan.get("returned_at") or "-", 0),
                (status_label, 0),
                (cal_days, 4),
                (chg_days, 4),
                (fine_amt, 3),
                (fine_status, 0),
                (officer, 0),
                (loan.get("notes") or "-", 0),
            ]
        )
    return rows


def build_excel_workbook(loans: list[dict], stats: dict, filter_summary: str = "Semua Data") -> bytes:
    """Menghasilkan bytes file .xlsx lengkap dengan 4 lembar kerja."""
    local_s = stats["local_stats"]
    opac_s = stats["opac_stats"]
    fine_s = stats["fine_stats"]

    summary_rows: list[list[tuple]] = [
        [("LAPORAN BOOKCYCLE - SISTEM PEMINJAMAN & PENGEMBALIAN BUKU", 1)],
        [(f"Diekspor pada: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | Filter: {filter_summary}", 0)],
        [("", 0)],
        [("Kategori Statistik", 2), ("Metrik", 2), ("Nilai", 2)],
        [("Sistem Lokal (Pengganti OPAC)", "Total Peminjaman Terdaftar", local_s["total_loans"]), ],
        [("Sistem Lokal (Pengganti OPAC)", "Sedang Dipinjam (Aktif)", local_s["active_loans"]), ],
        [("Sistem Lokal (Pengganti OPAC)", "Pinjaman Aktif Terlambat", local_s["overdue_active"]), ],
        [("Sistem Lokal (Pengganti OPAC)", "Total Pengembalian Terdaftar", local_s["returned_total"]), ],
        [("Sistem Lokal (Pengganti OPAC)", "Pengembalian Tepat Waktu", local_s["returned_ontime"]), ],
        [("Sistem Lokal (Pengganti OPAC)", "Pengembalian Terlambat", local_s["returned_late"]), ],
        [("OPAC Resmi (Luar Sistem)", "Total Pengembalian dari OPAC Resmi", opac_s["returned_total"]), ],
        [("OPAC Resmi (Luar Sistem)", "Pengembalian OPAC Tepat Waktu", opac_s["returned_ontime"]), ],
        [("OPAC Resmi (Luar Sistem)", "Pengembalian OPAC Terlambat", opac_s["returned_late"]), ],
        [("Denda Keterlambatan", "Denda Terkumpul (Sistem Lokal)", fine_s["local_collected"]), ],
        [("Denda Keterlambatan", "Denda Terkumpul (OPAC Resmi)", fine_s["opac_collected"]), ],
        [("Denda Keterlambatan", "Total Denda Terkumpul Keseluruhan", fine_s["total_collected"]), ],
        [("Denda Keterlambatan", "Estimasi Denda Pinjaman Aktif Terlambat", fine_s["active_estimated_fine"]), ],
        [("Aturan Denda", "Tarif Keterlambatan per Hari (Jumat-Minggu Bebas Denda)", fine_s["fine_per_day"]), ],
    ]

    # Terapkan style sel yang tepat pada summary_rows
    styled_summary: list[list[tuple]] = []
    for r_i, row in enumerate(summary_rows):
        if r_i < 4:
            styled_summary.append(row)
        else:
            cat, metric, val = row[0][0], row[0][1], row[0][2]
            is_currency = "Denda" in cat or "Tarif" in metric
            is_total = "Total Denda Terkumpul Keseluruhan" in metric
            lbl_style = 5 if is_total else 0
            val_style = (6 if is_total else 3) if is_currency else 4
            styled_summary.append([(cat, lbl_style), (metric, lbl_style), (val, val_style)])

    all_rows = _format_loan_rows(loans, include_live_estimate=True)
    active_loans = [l for l in loans if l["status"] == "BORROWED"]
    active_rows = _format_loan_rows(active_loans, include_live_estimate=True)
    opac_loans = [l for l in loans if l["source"] == "OPAC_EXTERNAL"]
    opac_rows = _format_loan_rows(opac_loans, include_live_estimate=False)

    sheets = [
        (_sanitize_sheet_name("Ringkasan Statistik"), _build_worksheet_xml(styled_summary, [34, 46, 22])),
        (_sanitize_sheet_name("Semua Transaksi"), _build_worksheet_xml(all_rows)),
        (_sanitize_sheet_name("Peminjaman Aktif"), _build_worksheet_xml(active_rows)),
        (_sanitize_sheet_name("Pengembalian OPAC"), _build_worksheet_xml(opac_rows)),
    ]

    sheet_overrides = "\n  ".join(
        f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        for i in range(1, len(sheets) + 1)
    )
    content_types = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
  <Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>
  {sheet_overrides}
</Types>"""

    root_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>"""

    sheets_xml = "\n    ".join(
        f'<sheet name="{escape(name)}" sheetId="{i}" r:id="rId{i}"/>'
        for i, (name, _) in enumerate(sheets, start=1)
    )
    workbook_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <sheets>
    {sheets_xml}
  </sheets>
</workbook>"""

    wb_rels_items = "\n  ".join(
        f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
        for i in range(1, len(sheets) + 1)
    )
    styles_rel_id = len(sheets) + 1
    workbook_rels = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  {wb_rels_items}
  <Relationship Id="rId{styles_rel_id}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"""

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        zf.writestr("xl/styles.xml", _styles_xml())
        for i, (_, sheet_xml) in enumerate(sheets, start=1):
            zf.writestr(f"xl/worksheets/sheet{i}.xml", sheet_xml)

    return buf.getvalue()

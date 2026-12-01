# BookCycle — Sistem Catatan Otomatis Peminjaman & Pengembalian Buku Perpustakaan

BookCycle adalah aplikasi web ringan berbasis Python (tanpa dependensi eksternal) dan SQLite yang berfungsi sebagai sistem sirkulasi perpustakaan pengganti OPAC ketika OPAC resmi sedang down.

## Fitur Utama

1. **Login Petugas & Manajemen Akun**
   - Autentikasi berbasis sesi aman (`PBKDF2-SHA256` + cookie `HttpOnly`).
   - Admin dapat menambahkan akun petugas tambahan.

2. **Dashboard Statistik Terpisah**
   - **Statistik Sistem Lokal (BookCycle)**: Total peminjaman terdaftar, buku sedang dipinjam (aktif), pinjaman aktif terlambat, dan total pengembalian terdaftar (tepat waktu vs terlambat).
   - **Statistik Terpisah Pengembalian OPAC Resmi**: Total pengembalian buku yang peminjamannya dilakukan di OPAC resmi (di luar sistem ini), lengkap dengan rincian tepat waktu vs terlambat.
   - **Statistik Denda Keterlambatan**: Total denda terkumpul keseluruhan, rincian denda sistem lokal vs denda OPAC resmi, serta estimasi denda pinjaman aktif yang terlambat.
   - Grafik aktivitas 7 hari terakhir dan daftar pinjaman aktif yang terlambat.

3. **Peminjaman Buku (Durasi Otomatis 7 Hari)**
   - Pengisian **NIM**, **Nama**, **Kode Buku**, dan **Nama Buku**.
   - Ketika disimpan, sistem otomatis mencatat waktu peminjaman realtime hingga tanggal batas pengembalian **+7 hari**.

4. **Pengembalian Buku (Terdaftar Lokal & OPAC Resmi)**
   - Petugas cukup memasukkan **NIM**:
     - **Jika NIM terdaftar pada peminjaman aktif di sistem ini**: Sistem langsung menampilkan data peminjaman, status pengembalian, rincian keterlambatan, dan total denda (jika ada).
     - **Jika NIM tidak terdaftar di sistem ini**: Sistem membuka form pengembalian **OPAC Resmi** (NIM, Nama, Kode Buku, Nama Buku, dan input manual Tanggal Pengembalian sesuai stempel OPAC di buku). Sistem otomatis menghitung keterlambatan terhadap waktu realtime hari ini dan total dendanya.
   - Jika terdapat denda (`> Rp 0`), petugas wajib mengonfirmasi bahwa denda telah dibayar sebelum menyelesaikan pengembalian.

5. **Aturan Denda Otomatis**
   - Keterlambatan dikenakan denda **Rp 500 per hari**.
   - Hari **Jumat, Sabtu, dan Minggu tidak dihitung dendanya**.

6. **Ekspor ke Excel (`.xlsx`)**
   - Menghasilkan file `.xlsx` asli dengan 4 sheet: `Ringkasan Statistik`, `Semua Transaksi`, `Peminjaman Aktif`, dan `Pengembalian OPAC`.
   - Mendukung ekspor seluruh data maupun berdasarkan filter pencarian/tanggal/sumber/status.

## Cara Menjalankan

```bash
python3 app.py
```

Kemudian buka browser ke `http://127.0.0.1:8080` (port dapat diubah melalui environment variable `PORT`, misalnya `PORT=9000 python3 app.py`).

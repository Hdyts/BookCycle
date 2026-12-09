(() => {
  "use strict";

  const state = {
    user: null,
    currentView: "dashboard",
    opacFineInfo: null,
    borrowAutofill: null,
    opacAutofill: null,
    renewAutofill: null,
  };

  // --- Helpers ---
  function $(id) {
    return document.getElementById(id);
  }

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatRp(amount) {
    const num = Number(amount || 0);
    return "Rp " + num.toLocaleString("id-ID");
  }

  function formatDateID(dateStr) {
    if (!dateStr) return "-";
    const d = new Date(dateStr.slice(0, 10) + "T00:00:00");
    if (Number.isNaN(d.getTime())) return dateStr;
    return d.toLocaleDateString("id-ID", {
      weekday: "short",
      day: "2-digit",
      month: "short",
      year: "numeric",
    });
  }

  function showToast(message, type = "info") {
    const box = $("toast-container");
    const el = document.createElement("div");
    el.className = `toast toast-${type}`;
    el.textContent = message;
    box.appendChild(el);
    setTimeout(() => {
      el.remove();
    }, 4200);
  }

  async function apiFetch(url, options = {}) {
    const opts = {
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    };
    const res = await fetch(url, opts);
    let data = {};
    const ct = res.headers.get("Content-Type") || "";
    if (ct.includes("application/json")) {
      data = await res.json();
    }
    if (res.status === 401 && url !== "/api/login" && url !== "/api/register" && url !== "/api/me") {
      state.user = null;
      showLogin();
      throw new Error(data.error || "Sesi berakhir, silakan login ulang.");
    }
    if (!res.ok) {
      throw new Error(data.error || data.message || `Terjadi kesalahan (${res.status})`);
    }
    return data;
  }

  function renderBreakdownPills(breakdown) {
    if (!breakdown || breakdown.length === 0) return "";
    const pills = breakdown
      .map((item) => {
        const cls = item.is_exempt ? "day-pill-exempt" : "day-pill-charge";
        const tag = item.is_exempt ? "Bebas Denda" : formatRp(item.fine);
        return `<span class="day-pill ${cls}">${escapeHtml(item.day_name)}, ${escapeHtml(item.date)} (${escapeHtml(tag)})</span>`;
      })
      .join("");
    return `<div class="breakdown-pills">${pills}</div>`;
  }

  // --- Live Clock & Borrow Preview ---
  function updateClocks() {
    const now = new Date();
    const dateFmt = now.toLocaleDateString("id-ID", {
      weekday: "long",
      day: "2-digit",
      month: "short",
      year: "numeric",
    });
    const timeFmt = now.toLocaleTimeString("id-ID", { hour12: false });
    $("live-clock").textContent = `${dateFmt} · ${timeFmt}`;

    const due = new Date(now);
    due.setDate(due.getDate() + 7);
    const startEl = $("borrow-preview-start");
    const dueEl = $("borrow-preview-due");
    const startText = `${now.toLocaleDateString("id-ID", { day: "2-digit", month: "short", year: "numeric" })} (${timeFmt})`;
    const dueText = due.toLocaleDateString("id-ID", {
      weekday: "long",
      day: "2-digit",
      month: "short",
      year: "numeric",
    });
    if (startEl && dueEl) {
      startEl.textContent = startText;
      dueEl.textContent = dueText;
    }
    const renewStartEl = $("renew-preview-start");
    const renewDueEl = $("renew-preview-due");
    if (renewStartEl && renewDueEl) {
      renewStartEl.textContent = startText;
      renewDueEl.textContent = dueText;
    }
  }

  // --- Auth & Navigation ---
  function showLogin() {
    $("app-shell").classList.add("hidden");
    $("login-view").classList.remove("hidden");
  }

  function showApp(user) {
    state.user = user;
    $("login-view").classList.add("hidden");
    $("app-shell").classList.remove("hidden");
    $("sidebar-user-name").textContent = user.full_name;
    $("sidebar-user-role").textContent = user.role;
    $("sidebar-avatar").textContent = (user.full_name || user.username || "P").charAt(0).toUpperCase();

    if ($("profile-fullname")) $("profile-fullname").textContent = user.full_name;
    if ($("profile-role")) $("profile-role").textContent = user.role;
    if ($("profile-username")) $("profile-username").textContent = user.username;
    if ($("profile-avatar")) {
      $("profile-avatar").textContent = (user.full_name || user.username || "P").charAt(0).toUpperCase();
    }

    if (user.role === "admin") {
      $("admin-users-card").classList.remove("hidden");
    } else {
      $("admin-users-card").classList.add("hidden");
    }

    switchView("dashboard");
  }

  const VIEW_META = {
    dashboard: {
      title: "Dashboard Statistik",
      subtitle: "Statistik peminjaman lokal, pengembalian lokal, pengembalian OPAC resmi, dan denda keterlambatan",
    },
    borrow: {
      title: "Peminjaman Buku",
      subtitle: "Catat peminjaman baru (otomatis mencatat waktu peminjaman hingga batas pengembalian 7 hari)",
    },
    return: {
      title: "Pengembalian Buku",
      subtitle: "Cek NIM peminjam atau catat pengembalian dari stempel OPAC resmi dengan hitung denda otomatis",
    },
    renew: {
      title: "Perpanjangan Buku",
      subtitle: "Cek NIM peminjam untuk memperpanjang durasi peminjaman buku selama 7 hari",
    },
    history: {
      title: "Riwayat Transaksi & Ekspor Excel",
      subtitle: "Telusuri seluruh catatan peminjaman/pengembalian dan unduh laporan Excel (.xlsx)",
    },
    settings: {
      title: "Pengaturan Akun & Petugas",
      subtitle: "Kelola password akun Anda dan daftar petugas perpustakaan",
    },
  };

  function switchView(viewName) {
    state.currentView = viewName;
    document.querySelectorAll(".view-section").forEach((el) => el.classList.add("hidden"));
    const target = $(`view-${viewName}`);
    if (target) target.classList.remove("hidden");

    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.view === viewName);
    });

    const meta = VIEW_META[viewName] || VIEW_META.dashboard;
    $("page-title").textContent = meta.title;
    $("page-subtitle").textContent = meta.subtitle;

    if (viewName === "dashboard") loadDashboard();
    if (viewName === "history") loadHistory();
    if (viewName === "settings" && state.user?.role === "admin") loadUsers();
  }

  // --- Dashboard ---
  async function loadDashboard() {
    try {
      const data = await apiFetch("/api/dashboard");
      const l = data.local_stats;
      const o = data.opac_stats;
      const f = data.fine_stats;

      $("stat-local-total").textContent = l.total_loans.toLocaleString("id-ID");
      $("stat-local-active").textContent = l.active_loans.toLocaleString("id-ID");
      $("stat-local-overdue-sub").textContent = `${l.overdue_active} pinjaman melewati batas kembali`;
      $("stat-local-returned").textContent = l.returned_total.toLocaleString("id-ID");
      $("stat-local-returned-sub").textContent = `${l.returned_ontime} tepat waktu · ${l.returned_late} terlambat`;
      $("stat-local-fine").textContent = formatRp(f.local_collected);

      $("stat-opac-total").textContent = o.returned_total.toLocaleString("id-ID");
      $("stat-opac-ontime").textContent = o.returned_ontime.toLocaleString("id-ID");
      $("stat-opac-late").textContent = o.returned_late.toLocaleString("id-ID");
      $("stat-opac-fine").textContent = formatRp(f.opac_collected);

      $("stat-fine-total").textContent = formatRp(f.total_collected);
      $("stat-fine-days-sub").textContent = `${f.total_chargeable_late_days} hari keterlambatan kena denda (Non Jumat–Minggu)`;
      $("stat-fine-estimated").textContent = formatRp(f.active_estimated_fine);

      renderDailyChart(data.daily_series || []);
      renderOverdueList(data.overdue_active_list || []);
      renderRecentActivities(data.recent_activities || []);
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function renderDailyChart(series) {
    const container = $("daily-chart");
    const maxVal = Math.max(
      1,
      ...series.flatMap((d) => [d.borrowed_local, d.returned_local, d.returned_opac])
    );

    container.innerHTML = series
      .map((d) => {
        const h1 = Math.max(4, Math.round((d.borrowed_local / maxVal) * 120));
        const h2 = Math.max(4, Math.round((d.returned_local / maxVal) * 120));
        const h3 = Math.max(4, Math.round((d.returned_opac / maxVal) * 120));
        return `
          <div class="chart-day" title="${escapeHtml(d.date)}: Pinjam ${d.borrowed_local}, Kembali Lokal ${d.returned_local}, Kembali OPAC ${d.returned_opac}">
            <div class="chart-bars">
              <div class="bar bar-indigo" style="height:${d.borrowed_local ? h1 : 3}px"></div>
              <div class="bar bar-green" style="height:${d.returned_local ? h2 : 3}px"></div>
              <div class="bar bar-teal" style="height:${d.returned_opac ? h3 : 3}px"></div>
            </div>
            <div class="chart-label">${escapeHtml(d.label)}</div>
          </div>
        `;
      })
      .join("");
  }

  function renderOverdueList(list) {
    $("overdue-badge").textContent = `${list.length} buku`;
    const box = $("overdue-list");
    if (list.length === 0) {
      box.innerHTML = `<div class="muted">Tidak ada pinjaman aktif yang terlambat saat ini.</div>`;
      return;
    }
    box.innerHTML = list
      .map((item) => {
        const lf = item.live_fine || {};
        return `
          <div class="mini-item">
            <div>
              <strong>${escapeHtml(item.borrower_name)}</strong> (${escapeHtml(item.nim)})<br>
              <span class="muted">${escapeHtml(item.book_code)} · ${escapeHtml(item.book_title)}</span><br>
              <span class="muted">Jatuh tempo: ${escapeHtml(item.due_date)} · Est. Denda: <strong style="color:#dc2626">${formatRp(lf.fine_amount || 0)}</strong></span>
            </div>
            <button class="btn btn-outline btn-sm quick-return-btn" data-nim="${escapeHtml(item.nim)}">Proses</button>
          </div>
        `;
      })
      .join("");

    box.querySelectorAll(".quick-return-btn").forEach((btn) => {
      btn.addEventListener("click", () => goToReturnWithNim(btn.dataset.nim));
    });
  }

  function renderRecentActivities(items) {
    const tbody = $("recent-activities-body");
    if (items.length === 0) {
      tbody.innerHTML = `<tr><td colspan="6" class="muted">Belum ada data transaksi peminjaman atau pengembalian.</td></tr>`;
      return;
    }
    tbody.innerHTML = items
      .map((item) => {
        const srcBadge =
          item.source === "LOCAL_SYSTEM"
            ? `<span class="badge badge-indigo">Sistem Lokal</span>`
            : `<span class="badge badge-teal">OPAC Resmi</span>`;
        const statusBadge =
          item.status === "BORROWED"
            ? `<span class="badge badge-blue">Dipinjam</span>`
            : `<span class="badge badge-green">Dikembalikan</span>`;
        const fineVal =
          item.status === "BORROWED"
            ? item.live_fine?.fine_amount || 0
            : item.fine_amount || 0;
        const fineLabel =
          item.status === "BORROWED" && fineVal > 0
            ? `${formatRp(fineVal)} (est)`
            : formatRp(fineVal);

        return `
          <tr>
            <td>${srcBadge}</td>
            <td><strong>${escapeHtml(item.nim)}</strong><br><span class="muted">${escapeHtml(item.borrower_name)}</span></td>
            <td><strong>${escapeHtml(item.book_code)}</strong><br><span class="muted">${escapeHtml(item.book_title)}</span></td>
            <td>${escapeHtml(formatDateID(item.due_date))}</td>
            <td>${statusBadge}</td>
            <td><strong>${escapeHtml(fineLabel)}</strong></td>
          </tr>
        `;
      })
      .join("");
  }

  // --- Borrow Flow ---
  async function handleBorrowSubmit(e) {
    e.preventDefault();
    $("borrow-error").classList.add("hidden");

    const payload = {
      nim: $("borrow-nim").value.trim(),
      borrower_name: $("borrow-name").value.trim(),
      book_code: $("borrow-book-code").value.trim(),
      book_title: $("borrow-book-title").value.trim(),
      notes: $("borrow-notes").value.trim(),
    };

    try {
      const res = await apiFetch("/api/loans", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      const loan = res.loan;
      showToast("Peminjaman berhasil dicatat (batas kembali 7 hari).", "success");
      $("borrow-form").reset();
      state.borrowAutofill?.clearHints();
      $("borrow-receipt").innerHTML = `
        <div class="alert alert-success mb-16">${escapeHtml(res.message)}</div>
        <div class="receipt-grid">
          <span class="lbl">ID Transaksi</span><span class="val">#${escapeHtml(loan.id)}</span>
          <span class="lbl">NIM</span><span class="val">${escapeHtml(loan.nim)}</span>
          <span class="lbl">Nama Peminjam</span><span class="val">${escapeHtml(loan.borrower_name)}</span>
          <span class="lbl">Kode Buku</span><span class="val">${escapeHtml(loan.book_code)}</span>
          <span class="lbl">Nama Buku</span><span class="val">${escapeHtml(loan.book_title)}</span>
          <span class="lbl">Waktu Peminjaman</span><span class="val">${escapeHtml(loan.borrowed_at)}</span>
          <span class="lbl">Batas Pengembalian</span><span class="val text-indigo">${escapeHtml(formatDateID(loan.due_date))} (${escapeHtml(loan.due_date)})</span>
          <span class="lbl">Petugas</span><span class="val">${escapeHtml(loan.created_by)}</span>
        </div>
      `;
    } catch (err) {
      $("borrow-error").textContent = err.message;
      $("borrow-error").classList.remove("hidden");
    }
  }

  // --- Return Flow ---
  function resetReturnPanels() {
    $("return-registered-panel").classList.add("hidden");
    $("return-opac-panel").classList.add("hidden");
    $("return-success-panel").classList.add("hidden");
    $("registered-loans-list").innerHTML = "";
    $("opac-return-form").reset();
    $("opac-fine-box").classList.add("hidden");
    $("opac-pay-confirm-wrap").classList.add("hidden");
    $("opac-error").classList.add("hidden");
    $("opac-breakdown-panel").innerHTML =
      '<p class="muted">Masukkan <strong>Tanggal Pengembalian di OPAC</strong> di sebelah kiri untuk melihat kalkulasi keterlambatan &amp; total denda terhadap tanggal hari ini secara otomatis.</p>';
    state.opacFineInfo = null;
    state.opacAutofill?.clearHints();
    updateOpacSubmitButton();
  }

  function goToReturnWithNim(nim) {
    switchView("return");
    $("lookup-nim-input").value = nim;
    performNimLookup(nim);
  }

  async function performNimLookup(nim) {
    resetReturnPanels();
    try {
      const data = await apiFetch(`/api/loans/lookup?nim=${encodeURIComponent(nim)}`);
      if (data.registered && data.active_loans.length > 0) {
        renderRegisteredLoans(data);
      } else {
        $("return-opac-panel").classList.remove("hidden");
        $("opac-nim").value = data.nim;
        state.opacAutofill?.fetchMemberName();
        $("opac-name").focus();
      }
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function renderRegisteredLoans(data) {
    $("return-registered-panel").classList.remove("hidden");
    const count = data.active_loans.length;
    $("registered-banner").innerHTML = `
      <strong>NIM ${escapeHtml(data.nim)} terdaftar di sistem ini!</strong>
      Ditemukan <strong>${count}</strong> peminjaman buku yang sedang aktif. Silakan cek detail pengembalian dan total denda di bawah ini.
    `;

    const listEl = $("registered-loans-list");
    listEl.innerHTML = data.active_loans
      .map((loan) => {
        const lf = loan.live_fine || {};
        const hasFine = (lf.fine_amount || 0) > 0;
        const fineClass = hasFine ? "fine-box-late" : "fine-box-ok";
        const statusSummary = hasFine
          ? `Terlambat <strong>${lf.calendar_late_days} hari kalender</strong> (${lf.chargeable_late_days} hari kena denda, ${lf.exempt_days} hari Jumat–Minggu bebas denda)`
          : "Tepat Waktu (Tidak ada keterlambatan)";

        return `
          <div class="loan-return-card" data-loan-id="${loan.id}">
            <div class="loan-return-head">
              <div>
                <span class="badge badge-indigo">Terdaftar di Sistem Lokal · ID #${loan.id}</span>
                <h4 style="margin-top:6px;">${escapeHtml(loan.book_title)} <span class="muted">(${escapeHtml(loan.book_code)})</span></h4>
              </div>
              <span class="badge ${hasFine ? "badge-red" : "badge-green"}">
                ${hasFine ? "Terlambat" : "Tepat Waktu"}
              </span>
            </div>

            <div class="loan-meta-grid">
              <div class="meta-item">
                <span>Peminjam</span>
                <strong>${escapeHtml(loan.borrower_name)} (${escapeHtml(loan.nim)})</strong>
              </div>
              <div class="meta-item">
                <span>Waktu Peminjaman</span>
                <strong>${escapeHtml(loan.borrowed_at || "-")}</strong>
              </div>
              <div class="meta-item">
                <span>Batas Pengembalian</span>
                <strong>${escapeHtml(formatDateID(loan.due_date))} (${escapeHtml(loan.due_date)})</strong>
              </div>
              <div class="meta-item">
                <span>Waktu Pengembalian (Realtime)</span>
                <strong>${escapeHtml(data.server_now)}</strong>
              </div>
            </div>

            <div class="fine-box ${fineClass}">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;">
                <div>
                  <div style="font-weight:700;">Status Pengembalian</div>
                  <div>${statusSummary}</div>
                </div>
                <div style="text-align:right;">
                  <div style="font-size:12px;">Total Denda</div>
                  <div class="fine-amount-big">${formatRp(lf.fine_amount || 0)}</div>
                </div>
              </div>
              ${renderBreakdownPills(lf.breakdown)}
            </div>

            ${
              hasFine
                ? `<div class="pay-confirm-box">
                    <label class="checkbox-label">
                      <input type="checkbox" class="reg-fine-paid-cb" data-loan-id="${loan.id}">
                      <span><strong>Denda sebesar ${formatRp(lf.fine_amount)} telah dibayar</strong> (wajib bayar dulu sebelum dikembalikan)</span>
                    </label>
                  </div>`
                : ""
            }

            <div style="display:flex;gap:10px;align-items:center;justify-content:space-between;flex-wrap:wrap;">
              <input type="text" class="reg-return-notes" data-loan-id="${loan.id}" placeholder="Catatan pengembalian (opsional)" style="max-width:420px;">
              <button type="button" class="btn btn-primary reg-return-submit-btn" data-loan-id="${loan.id}" ${hasFine ? "disabled" : ""}>
                ${hasFine ? "Bayar Denda & Kembalikan Buku" : "Proses Pengembalian Buku"}
              </button>
            </div>
          </div>
        `;
      })
      .join("");

    listEl.querySelectorAll(".reg-fine-paid-cb").forEach((cb) => {
      cb.addEventListener("change", () => {
        const lid = cb.dataset.loanId;
        const btn = listEl.querySelector(`.reg-return-submit-btn[data-loan-id="${lid}"]`);
        if (btn) btn.disabled = !cb.checked;
      });
    });

    listEl.querySelectorAll(".reg-return-submit-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const lid = btn.dataset.loanId;
        const cb = listEl.querySelector(`.reg-fine-paid-cb[data-loan-id="${lid}"]`);
        const notesInput = listEl.querySelector(`.reg-return-notes[data-loan-id="${lid}"]`);
        const finePaid = cb ? cb.checked : true;
        try {
          const res = await apiFetch(`/api/loans/${lid}/return`, {
            method: "POST",
            body: JSON.stringify({
              fine_paid: finePaid,
              notes: notesInput ? notesInput.value.trim() : "",
            }),
          });
          showToast("Pengembalian buku berhasil diproses!", "success");
          showReturnSuccess(res.loan, res.message);
          // Re-check remaining loans if any, or hide card
          const card = listEl.querySelector(`.loan-return-card[data-loan-id="${lid}"]`);
          if (card) card.remove();
          if (listEl.children.length === 0) {
            $("return-registered-panel").classList.add("hidden");
          }
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    });
  }

  function showReturnSuccess(loan, message) {
    $("return-success-panel").classList.remove("hidden");
    const srcLabel = loan.source === "LOCAL_SYSTEM" ? "Sistem Lokal (Pengganti OPAC)" : "OPAC Resmi (Luar Sistem)";
    $("return-success-body").innerHTML = `
      <div class="alert alert-success mb-16">${escapeHtml(message)}</div>
      <div class="receipt-grid">
        <span class="lbl">ID Transaksi</span><span class="val">#${escapeHtml(loan.id)}</span>
        <span class="lbl">Sumber Peminjaman</span><span class="val">${escapeHtml(srcLabel)}</span>
        <span class="lbl">NIM / Nama</span><span class="val">${escapeHtml(loan.nim)} — ${escapeHtml(loan.borrower_name)}</span>
        <span class="lbl">Buku</span><span class="val">${escapeHtml(loan.book_code)} — ${escapeHtml(loan.book_title)}</span>
        <span class="lbl">Batas Pengembalian</span><span class="val">${escapeHtml(loan.due_date)}</span>
        <span class="lbl">Waktu Dikembalikan</span><span class="val">${escapeHtml(loan.returned_at)}</span>
        <span class="lbl">Keterlambatan</span><span class="val">${loan.chargeable_late_days} hari kena denda (${loan.calendar_late_days} hari kalender)</span>
        <span class="lbl">Total Denda</span><span class="val">${formatRp(loan.fine_amount)} ${loan.fine_amount > 0 ? "(Lunas)" : ""}</span>
      </div>
    `;
  }

  async function updateOpacFinePreview() {
    const dueVal = $("opac-due-date").value;
    if (!dueVal) {
      $("opac-fine-box").classList.add("hidden");
      $("opac-pay-confirm-wrap").classList.add("hidden");
      state.opacFineInfo = null;
      updateOpacSubmitButton();
      return;
    }

    try {
      const info = await apiFetch(`/api/fine-preview?due_date=${encodeURIComponent(dueVal)}`);
      state.opacFineInfo = info;
      const box = $("opac-fine-box");
      box.classList.remove("hidden", "fine-box-ok", "fine-box-late");
      box.classList.add(info.fine_amount > 0 ? "fine-box-late" : "fine-box-ok");

      if (info.is_late) {
        box.innerHTML = `
          <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;">
            <div>
              <strong>Terdeteksi Keterlambatan</strong><br>
              <span>${info.calendar_late_days} hari kalender · <strong>${info.chargeable_late_days} hari kena denda</strong> (${info.exempt_days} hari Jumat–Minggu bebas denda)</span>
            </div>
            <div style="text-align:right;">
              <div style="font-size:12px;">Total Denda</div>
              <div class="fine-amount-big">${formatRp(info.fine_amount)}</div>
            </div>
          </div>
        `;
      } else {
        box.innerHTML = `
          <div style="display:flex;justify-content:space-between;align-items:center;">
            <div><strong>Tepat Waktu</strong> — Tidak melewati tanggal pengembalian OPAC (${escapeHtml(info.due_date)}).</div>
            <div class="fine-amount-big">Rp 0</div>
          </div>
        `;
      }

      if (info.fine_amount > 0) {
        $("opac-pay-confirm-wrap").classList.remove("hidden");
        $("opac-fine-paid-checkbox").checked = false;
      } else {
        $("opac-pay-confirm-wrap").classList.add("hidden");
      }

      $("opac-breakdown-panel").innerHTML = `
        <div class="receipt-grid mb-16">
          <span class="lbl">Batas OPAC (Stempel)</span><span class="val">${escapeHtml(formatDateID(info.due_date))} (${escapeHtml(info.due_date)})</span>
          <span class="lbl">Kembali Realtime</span><span class="val">${escapeHtml(formatDateID(info.return_date))} (${escapeHtml(info.return_date)})</span>
          <span class="lbl">Telat Kalender</span><span class="val">${info.calendar_late_days} hari</span>
          <span class="lbl">Hari Kena Denda</span><span class="val">${info.chargeable_late_days} hari × Rp 500</span>
          <span class="lbl">Total Denda</span><span class="val" style="font-size:16px;color:${info.fine_amount > 0 ? "#dc2626" : "#16a34a"}">${formatRp(info.fine_amount)}</span>
        </div>
        ${
          info.breakdown && info.breakdown.length > 0
            ? `<div style="font-size:12.5px;font-weight:600;margin-bottom:4px;">Rincian Hari Keterlambatan:</div>${renderBreakdownPills(info.breakdown)}`
            : `<p class="muted">Tidak ada hari keterlambatan.</p>`
        }
      `;

      updateOpacSubmitButton();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function updateOpacSubmitButton() {
    const info = state.opacFineInfo;
    const btn = $("opac-submit-btn");
    if (info && info.fine_amount > 0) {
      btn.disabled = !$("opac-fine-paid-checkbox").checked;
      btn.textContent = `Bayar Denda (${formatRp(info.fine_amount)}) & Kembalikan Buku`;
    } else {
      btn.disabled = false;
      btn.textContent = "Proses Pengembalian Buku (OPAC)";
    }
  }

  async function handleOpacReturnSubmit(e) {
    e.preventDefault();
    $("opac-error").classList.add("hidden");

    const fineNeeded = state.opacFineInfo && state.opacFineInfo.fine_amount > 0;
    const finePaid = fineNeeded ? $("opac-fine-paid-checkbox").checked : true;

    const payload = {
      nim: $("opac-nim").value.trim(),
      borrower_name: $("opac-name").value.trim(),
      book_code: $("opac-book-code").value.trim(),
      book_title: $("opac-book-title").value.trim(),
      due_date: $("opac-due-date").value,
      notes: $("opac-notes").value.trim(),
      fine_paid: finePaid,
    };

    try {
      const res = await apiFetch("/api/returns/opac", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      showToast("Pengembalian dari OPAC resmi berhasil disimpan!", "success");
      $("return-opac-panel").classList.add("hidden");
      showReturnSuccess(res.loan, res.message);
    } catch (err) {
      $("opac-error").textContent = err.message;
      $("opac-error").classList.remove("hidden");
    }
  }

  // --- Renew Flow ---
  function computeExtendedDueDateStr(currentDueStr, serverDateStr) {
    const baseStr = currentDueStr && serverDateStr && currentDueStr > serverDateStr ? currentDueStr : (serverDateStr || currentDueStr);
    const d = new Date(baseStr.slice(0, 10) + "T00:00:00");
    if (Number.isNaN(d.getTime())) return "-";
    d.setDate(d.getDate() + 7);
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  }

  function resetRenewPanels() {
    $("renew-registered-panel").classList.add("hidden");
    $("renew-unregistered-panel").classList.add("hidden");
    $("renew-success-panel").classList.add("hidden");
    $("renew-registered-loans-list").innerHTML = "";
    $("renew-unregistered-form").reset();
    $("renew-unregistered-error").classList.add("hidden");
    state.renewAutofill?.clearHints();
  }

  function goToRenewWithNim(nim) {
    switchView("renew");
    $("renew-lookup-nim-input").value = nim;
    performRenewLookup(nim);
  }

  async function performRenewLookup(nim) {
    resetRenewPanels();
    try {
      const data = await apiFetch(`/api/loans/lookup?nim=${encodeURIComponent(nim)}`);
      if (data.registered && data.active_loans.length > 0) {
        renderRenewRegisteredLoans(data);
      } else {
        $("renew-unregistered-panel").classList.remove("hidden");
        $("renew-nim").value = data.nim;
        state.renewAutofill?.fetchMemberName();
        $("renew-name").focus();
      }
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function renderRenewRegisteredLoans(data) {
    $("renew-registered-panel").classList.remove("hidden");
    const count = data.active_loans.length;
    $("renew-registered-banner").innerHTML = `
      <strong>NIM ${escapeHtml(data.nim)} terdaftar di sistem ini!</strong>
      Ditemukan <strong>${count}</strong> peminjaman aktif. Klik <strong>Perpanjang (7 Hari)</strong> pada buku yang ingin diperpanjang.
    `;

    const listEl = $("renew-registered-loans-list");
    listEl.innerHTML = data.active_loans
      .map((loan) => {
        const renewCount = Number(loan.renewal_count || 0);
        const newDueStr = computeExtendedDueDateStr(loan.due_date, data.server_date);
        return `
          <div class="loan-return-card" data-loan-id="${loan.id}">
            <div class="loan-return-head">
              <div>
                <span class="badge badge-indigo">Terdaftar di Sistem Lokal · ID #${loan.id}</span>
                ${renewCount > 0 ? `<span class="badge badge-teal">Diperpanjang ${renewCount}x</span>` : ""}
                <h4 style="margin-top:6px;">${escapeHtml(loan.book_title)} <span class="muted">(${escapeHtml(loan.book_code)})</span></h4>
              </div>
              <span class="badge badge-blue">Sedang Dipinjam</span>
            </div>

            <div class="loan-meta-grid">
              <div class="meta-item">
                <span>Peminjam</span>
                <strong>${escapeHtml(loan.borrower_name)} (${escapeHtml(loan.nim)})</strong>
              </div>
              <div class="meta-item">
                <span>Waktu Peminjaman</span>
                <strong>${escapeHtml(loan.borrowed_at || "-")}</strong>
              </div>
              <div class="meta-item">
                <span>Batas Kembali Saat Ini</span>
                <strong>${escapeHtml(formatDateID(loan.due_date))} (${escapeHtml(loan.due_date)})</strong>
              </div>
              <div class="meta-item">
                <span>Batas Kembali Baru (+7 Hari)</span>
                <strong class="text-indigo">${escapeHtml(formatDateID(newDueStr))} (${escapeHtml(newDueStr)})</strong>
              </div>
            </div>

            <div style="display:flex;gap:10px;align-items:center;justify-content:space-between;flex-wrap:wrap;margin-top:12px;">
              <input type="text" class="reg-renew-notes" data-loan-id="${loan.id}" placeholder="Catatan perpanjangan (opsional)" style="max-width:420px;">
              <button type="button" class="btn btn-primary reg-renew-submit-btn" data-loan-id="${loan.id}">
                Perpanjang (7 Hari)
              </button>
            </div>
          </div>
        `;
      })
      .join("");

    listEl.querySelectorAll(".reg-renew-submit-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const lid = btn.dataset.loanId;
        const notesInput = listEl.querySelector(`.reg-renew-notes[data-loan-id="${lid}"]`);
        try {
          const res = await apiFetch(`/api/loans/${lid}/renew`, {
            method: "POST",
            body: JSON.stringify({
              notes: notesInput ? notesInput.value.trim() : "",
            }),
          });
          showToast("Perpanjangan buku berhasil (+7 hari)!", "success");
          showRenewSuccess(res.loan, res.message);
          // Refresh lookup so updated due_date and renewal_count are reflected
          performRenewLookupKeepSuccess(data.nim, res.loan, res.message);
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    });
  }

  async function performRenewLookupKeepSuccess(nim, loan, message) {
    try {
      const data = await apiFetch(`/api/loans/lookup?nim=${encodeURIComponent(nim)}`);
      if (data.registered && data.active_loans.length > 0) {
        renderRenewRegisteredLoans(data);
      }
      showRenewSuccess(loan, message);
    } catch (_) {}
  }

  function showRenewSuccess(loan, message) {
    $("renew-success-panel").classList.remove("hidden");
    $("renew-success-body").innerHTML = `
      <div class="alert alert-success mb-16">${escapeHtml(message)}</div>
      <div class="receipt-grid">
        <span class="lbl">ID Transaksi</span><span class="val">#${escapeHtml(loan.id)}</span>
        <span class="lbl">NIM / Nama</span><span class="val">${escapeHtml(loan.nim)} — ${escapeHtml(loan.borrower_name)}</span>
        <span class="lbl">Buku</span><span class="val">${escapeHtml(loan.book_code)} — ${escapeHtml(loan.book_title)}</span>
        ${loan.previous_due_date ? `<span class="lbl">Batas Kembali Sebelumnya</span><span class="val">${escapeHtml(formatDateID(loan.previous_due_date))} (${escapeHtml(loan.previous_due_date)})</span>` : ""}
        <span class="lbl">Batas Kembali Baru (+7 Hari)</span><span class="val text-indigo">${escapeHtml(formatDateID(loan.due_date))} (${escapeHtml(loan.due_date)})</span>
        <span class="lbl">Total Perpanjangan</span><span class="val">${escapeHtml(loan.renewal_count || 1)} kali</span>
        <span class="lbl">Waktu Diproses</span><span class="val">${escapeHtml(loan.last_renewed_at || "-")}</span>
      </div>
    `;
  }

  async function handleRenewUnregisteredSubmit(e) {
    e.preventDefault();
    $("renew-unregistered-error").classList.add("hidden");

    const payload = {
      nim: $("renew-nim").value.trim(),
      borrower_name: $("renew-name").value.trim(),
      book_code: $("renew-book-code").value.trim(),
      book_title: $("renew-book-title").value.trim(),
      notes: $("renew-notes").value.trim(),
    };

    try {
      const res = await apiFetch("/api/loans/renew-unregistered", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      showToast("Data dicatat & masa peminjaman diperpanjang 7 hari!", "success");
      $("renew-unregistered-panel").classList.add("hidden");
      $("renew-unregistered-form").reset();
      showRenewSuccess(res.loan, res.message);
    } catch (err) {
      $("renew-unregistered-error").textContent = err.message;
      $("renew-unregistered-error").classList.remove("hidden");
    }
  }

  // --- History & Export ---
  function getHistoryFilterParams() {
    const params = new URLSearchParams();
    const search = $("filter-search").value.trim();
    const source = $("filter-source").value;
    const status = $("filter-status").value;
    const dateFrom = $("filter-date-from").value;
    const dateTo = $("filter-date-to").value;
    if (search) params.set("search", search);
    if (source && source !== "ALL") params.set("source", source);
    if (status && status !== "ALL") params.set("status", status);
    if (dateFrom) params.set("date_from", dateFrom);
    if (dateTo) params.set("date_to", dateTo);
    return params;
  }

  async function loadHistory() {
    try {
      const params = getHistoryFilterParams();
      const data = await apiFetch(`/api/loans?${params.toString()}`);
      $("history-count-label").textContent = `${data.total} transaksi ditemukan`;
      const tbody = $("history-table-body");
      if (data.loans.length === 0) {
        tbody.innerHTML = `<tr><td colspan="12" class="muted">Tidak ada transaksi yang cocok dengan filter.</td></tr>`;
        return;
      }

      tbody.innerHTML = data.loans
        .map((loan) => {
          const srcBadge =
            loan.source === "LOCAL_SYSTEM"
              ? `<span class="badge badge-indigo">Lokal</span>`
              : `<span class="badge badge-teal">OPAC Resmi</span>`;
          const statusBadge =
            loan.status === "BORROWED"
              ? `<span class="badge badge-blue">Dipinjam</span>`
              : `<span class="badge badge-green">Dikembalikan</span>`;

          const isActive = loan.status === "BORROWED";
          const chg = isActive ? loan.live_fine?.chargeable_late_days || 0 : loan.chargeable_late_days;
          const cal = isActive ? loan.live_fine?.calendar_late_days || 0 : loan.calendar_late_days;
          const fine = isActive ? loan.live_fine?.fine_amount || 0 : loan.fine_amount;
          const fineText = isActive && fine > 0 ? `${formatRp(fine)} (est)` : formatRp(fine);

          return `
            <tr>
              <td>#${loan.id}</td>
              <td>${srcBadge}</td>
              <td><strong>${escapeHtml(loan.nim)}</strong></td>
              <td>${escapeHtml(loan.borrower_name)}</td>
              <td><strong>${escapeHtml(loan.book_code)}</strong><br><span class="muted">${escapeHtml(loan.book_title)}</span></td>
              <td>${escapeHtml(loan.borrowed_at || "- (OPAC)")}</td>
              <td>${escapeHtml(loan.due_date)}</td>
              <td>${escapeHtml(loan.returned_at || "-")}</td>
              <td>${statusBadge}</td>
              <td>${chg} / ${cal} hr</td>
              <td><strong>${escapeHtml(fineText)}</strong></td>
              <td>
                ${
                  isActive
                    ? `<div style="display:flex;gap:6px;flex-wrap:wrap;">
                        <button class="btn btn-outline btn-sm hist-renew-btn" data-nim="${escapeHtml(loan.nim)}">Perpanjang</button>
                        <button class="btn btn-outline btn-sm hist-return-btn" data-nim="${escapeHtml(loan.nim)}">Kembalikan</button>
                      </div>`
                    : `<span class="muted">Selesai</span>`
                }
              </td>
            </tr>
          `;
        })
        .join("");

      tbody.querySelectorAll(".hist-renew-btn").forEach((btn) => {
        btn.addEventListener("click", () => goToRenewWithNim(btn.dataset.nim));
      });

      tbody.querySelectorAll(".hist-return-btn").forEach((btn) => {
        btn.addEventListener("click", () => goToReturnWithNim(btn.dataset.nim));
      });
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function exportExcel(withFilters = false) {
    const params = withFilters ? getHistoryFilterParams() : new URLSearchParams();
    const qs = params.toString();
    const url = qs ? `/api/export/excel?${qs}` : "/api/export/excel";
    window.location.href = url;
    showToast("Mengunduh file Excel (.xlsx)...", "success");
  }

  // --- Settings & Users ---
  async function loadUsers() {
    try {
      const data = await apiFetch("/api/users");
      $("users-table-body").innerHTML = data.users
        .map(
          (u) => `
          <tr>
            <td><strong>${escapeHtml(u.username)}</strong></td>
            <td>${escapeHtml(u.full_name)}</td>
            <td><span class="badge ${u.role === "admin" ? "badge-indigo" : "badge-blue"}">${escapeHtml(u.role)}</span></td>
          </tr>
        `
        )
        .join("");
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  // --- Auto-fill Master Member (NIM -> Nama) & Master Buku (Kode -> Judul) ---
  function getOrCreateHintEl(inputEl) {
    const parent = inputEl.closest(".flex-col") || inputEl.parentElement;
    let hint = parent.querySelector(".master-lookup-hint");
    if (!hint) {
      hint = document.createElement("small");
      hint.className = "master-lookup-hint";
      hint.style.fontSize = "12px";
      hint.style.marginTop = "2px";
      parent.appendChild(hint);
    }
    return hint;
  }

  function setupMasterAutofill({ nimId, nameId, codeId, titleId }) {
    const nimInput = $(nimId);
    const nameInput = $(nameId);
    const codeInput = $(codeId);
    const titleInput = $(titleId);
    if (!nimInput || !nameInput || !codeInput || !titleInput) return null;

    let nimTimer = null;
    let codeTimer = null;

    function clearHints() {
      getOrCreateHintEl(nimInput).textContent = "";
      getOrCreateHintEl(codeInput).textContent = "";
    }

    async function fetchMemberName() {
      const nim = nimInput.value.trim();
      const hint = getOrCreateHintEl(nimInput);
      if (!nim) {
        hint.textContent = "";
        return;
      }
      try {
        const res = await apiFetch(`/api/master/member?nim=${encodeURIComponent(nim)}`);
        if (nimInput.value.trim() !== nim) return;
        if (res.found) {
          nameInput.value = res.full_name;
          hint.style.color = "#15803D";
          hint.textContent = `✓ Member ditemukan: ${res.full_name}${res.member_type ? ` (${res.member_type})` : ""}`;
        } else {
          hint.style.color = "#B45309";
          hint.textContent = "NIM belum ada di database OPAC — silakan isi nama manual.";
        }
      } catch (_) {}
    }

    async function fetchBookTitle() {
      const code = codeInput.value.trim();
      const hint = getOrCreateHintEl(codeInput);
      if (!code) {
        hint.textContent = "";
        return;
      }
      try {
        const res = await apiFetch(`/api/master/book?code=${encodeURIComponent(code)}`);
        if (codeInput.value.trim() !== code) return;
        if (res.found) {
          titleInput.value = res.title;
          hint.style.color = "#15803D";
          hint.textContent = `✓ Buku ditemukan${res.call_number ? ` [${res.call_number}]` : ""}`;
        } else {
          hint.style.color = "#B45309";
          hint.textContent = "Kode buku belum ada di katalog OPAC — silakan isi judul manual.";
        }
      } catch (_) {}
    }

    nimInput.addEventListener("input", () => {
      clearTimeout(nimTimer);
      nimTimer = setTimeout(fetchMemberName, 350);
    });
    nimInput.addEventListener("blur", fetchMemberName);
    nimInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        fetchMemberName();
        codeInput.focus();
      }
    });

    codeInput.addEventListener("input", () => {
      clearTimeout(codeTimer);
      codeTimer = setTimeout(fetchBookTitle, 350);
    });
    codeInput.addEventListener("blur", fetchBookTitle);
    codeInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        fetchBookTitle();
      }
    });

    return { fetchMemberName, fetchBookTitle, clearHints };
  }

  // --- Event Listeners ---
  function bindEvents() {
    function setAuthTab(mode) {
      const isLogin = mode === "login";
      $("tab-login").classList.toggle("active", isLogin);
      $("tab-login").setAttribute("aria-selected", String(isLogin));
      $("tab-register").classList.toggle("active", !isLogin);
      $("tab-register").setAttribute("aria-selected", String(!isLogin));
      $("login-form").classList.toggle("hidden", !isLogin);
      $("register-form").classList.toggle("hidden", isLogin);
      $("login-error").classList.add("hidden");
      $("login-success").classList.add("hidden");
      $("register-error").classList.add("hidden");
    }

    $("tab-login").addEventListener("click", () => setAuthTab("login"));
    $("tab-register").addEventListener("click", () => setAuthTab("register"));

    $("toggle-login-pw").addEventListener("click", () => {
      const inp = $("login-password");
      const isPw = inp.type === "password";
      inp.type = isPw ? "text" : "password";
      const icon = $("toggle-login-pw").querySelector(".material-symbols-outlined");
      if (icon) {
        icon.textContent = isPw ? "visibility_off" : "visibility";
      } else {
        $("toggle-login-pw").textContent = isPw ? "Tutup" : "Lihat";
      }
    });

    $("toggle-reg-pw").addEventListener("click", () => {
      const inp = $("reg-password");
      const isPw = inp.type === "password";
      inp.type = isPw ? "text" : "password";
      const icon = $("toggle-reg-pw").querySelector(".material-symbols-outlined");
      if (icon) {
        icon.textContent = isPw ? "visibility_off" : "visibility";
      } else {
        $("toggle-reg-pw").textContent = isPw ? "Tutup" : "Lihat";
      }
    });

    $("login-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      $("login-error").classList.add("hidden");
      $("login-success").classList.add("hidden");
      try {
        const res = await apiFetch("/api/login", {
          method: "POST",
          body: JSON.stringify({
            username: $("login-username").value.trim(),
            password: $("login-password").value,
          }),
        });
        showToast(`Selamat datang, ${res.user.full_name}!`, "success");
        showApp(res.user);
      } catch (err) {
        $("login-error").textContent = err.message;
        $("login-error").classList.remove("hidden");
      }
    });

    $("register-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      $("register-error").classList.add("hidden");
      const username = $("reg-username").value.trim();
      const full_name = $("reg-fullname").value.trim();
      const password = $("reg-password").value;
      const confirm_password = $("reg-password-confirm").value;

      if (password !== confirm_password) {
        $("register-error").textContent = "Konfirmasi password tidak cocok.";
        $("register-error").classList.remove("hidden");
        return;
      }

      try {
        const res = await apiFetch("/api/register", {
          method: "POST",
          body: JSON.stringify({ username, full_name, password, confirm_password }),
        });
        showToast(res.message || "Akun berhasil dibuat!", "success");
        $("register-form").reset();
        setAuthTab("login");
        $("login-username").value = username;
        $("login-password").value = "";
        $("login-success").textContent = `Akun '${username}' berhasil dibuat. Silakan masuk.`;
        $("login-success").classList.remove("hidden");
        $("login-password").focus();
      } catch (err) {
        $("register-error").textContent = err.message;
        $("register-error").classList.remove("hidden");
      }
    });

    $("logout-btn").addEventListener("click", async () => {
      try {
        await apiFetch("/api/logout", { method: "POST", body: JSON.stringify({}) });
      } catch (_) {}
      state.user = null;
      $("login-password").value = "";
      showLogin();
    });

    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => switchView(btn.dataset.view));
    });

    document.querySelectorAll("[data-goto]").forEach((btn) => {
      btn.addEventListener("click", () => switchView(btn.dataset.goto));
    });

    state.borrowAutofill = setupMasterAutofill({
      nimId: "borrow-nim",
      nameId: "borrow-name",
      codeId: "borrow-book-code",
      titleId: "borrow-book-title",
    });
    state.opacAutofill = setupMasterAutofill({
      nimId: "opac-nim",
      nameId: "opac-name",
      codeId: "opac-book-code",
      titleId: "opac-book-title",
    });
    state.renewAutofill = setupMasterAutofill({
      nimId: "renew-nim",
      nameId: "renew-name",
      codeId: "renew-book-code",
      titleId: "renew-book-title",
    });

    $("borrow-form").addEventListener("submit", handleBorrowSubmit);
    $("borrow-form").addEventListener("reset", () => {
      setTimeout(() => state.borrowAutofill?.clearHints(), 0);
    });

    $("lookup-nim-form").addEventListener("submit", (e) => {
      e.preventDefault();
      const nim = $("lookup-nim-input").value.trim();
      if (nim) performNimLookup(nim);
    });

    $("reset-return-btn").addEventListener("click", () => {
      $("lookup-nim-input").value = "";
      resetReturnPanels();
      $("lookup-nim-input").focus();
    });

    $("opac-due-date").addEventListener("change", updateOpacFinePreview);
    $("opac-due-date").addEventListener("input", updateOpacFinePreview);
    $("opac-fine-paid-checkbox").addEventListener("change", updateOpacSubmitButton);
    $("opac-return-form").addEventListener("submit", handleOpacReturnSubmit);

    $("renew-lookup-form").addEventListener("submit", (e) => {
      e.preventDefault();
      const nim = $("renew-lookup-nim-input").value.trim();
      if (nim) performRenewLookup(nim);
    });

    $("reset-renew-btn").addEventListener("click", () => {
      $("renew-lookup-nim-input").value = "";
      resetRenewPanels();
      $("renew-lookup-nim-input").focus();
    });

    $("renew-unregistered-form").addEventListener("submit", handleRenewUnregisteredSubmit);

    $("filter-apply-btn").addEventListener("click", loadHistory);
    $("filter-search").addEventListener("keydown", (e) => {
      if (e.key === "Enter") loadHistory();
    });
    $("filter-reset-btn").addEventListener("click", () => {
      $("filter-search").value = "";
      $("filter-source").value = "ALL";
      $("filter-status").value = "ALL";
      $("filter-date-from").value = "";
      $("filter-date-to").value = "";
      loadHistory();
    });

    $("topbar-export-btn").addEventListener("click", () => exportExcel(false));
    $("history-export-btn").addEventListener("click", () => exportExcel(true));

    $("change-pw-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const msgEl = $("change-pw-msg");
      msgEl.classList.add("hidden");
      try {
        const res = await apiFetch("/api/change-password", {
          method: "POST",
          body: JSON.stringify({
            old_password: $("old-pw").value,
            new_password: $("new-pw").value,
          }),
        });
        msgEl.className = "alert alert-success";
        msgEl.textContent = res.message;
        msgEl.classList.remove("hidden");
        $("change-pw-form").reset();
      } catch (err) {
        msgEl.className = "alert alert-danger";
        msgEl.textContent = err.message;
        msgEl.classList.remove("hidden");
      }
    });

    $("add-user-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await apiFetch("/api/users", {
          method: "POST",
          body: JSON.stringify({
            username: $("new-user-username").value.trim(),
            full_name: $("new-user-fullname").value.trim(),
            password: $("new-user-password").value,
            role: $("new-user-role").value,
          }),
        });
        showToast(res.message, "success");
        $("add-user-form").reset();
        loadUsers();
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  }

  // --- Bootstrap ---
  async function init() {
    bindEvents();
    updateClocks();
    setInterval(updateClocks, 1000);

    try {
      const me = await apiFetch("/api/me");
      if (me.authenticated && me.user) {
        showApp(me.user);
      } else {
        showLogin();
      }
    } catch (_) {
      showLogin();
    }
  }

  init();
})();
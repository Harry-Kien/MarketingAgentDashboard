/* ---------------- WP-CM-08 GĐ2: Sổ biến động kho ERPNext SLE 6 cột & Modal chi tiết chỉ đọc (Mục 4.6) ---------------- */

const KHO_ICON_MAT = `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>`;

function khoBdCoLoc() {
  return Boolean(
    (khoState.bdQ || "").trim()
    || (khoState.bdItemCode || "").trim()
    || (khoState.bdWarehouse || "").trim()
    || (khoState.bdLoai && khoState.bdLoai !== "all")
    || (khoState.bdChieu && khoState.bdChieu !== "all")
    || khoState.bdTu
    || khoState.bdDen
  );
}

function khoCapNhatSelectKhoBienDong() {
  const sel = $("#khoBdWarehouse");
  if (!sel) return;
  const ds = khoState.boChon?.warehouses || [];
  const html = [
    '<option value="">Mọi kho</option>',
    ...ds.map((w) => {
      const val = String(w.name || "");
      const nhan = w.is_damaged
        ? `${w.warehouse_name || val} (hàng hỏng)`
        : (w.warehouse_name || val);
      return `<option value="${esc(val)}">${esc(nhan)}</option>`;
    }),
  ].join("");
  ganLuaChon(sel, html);
  if (khoState.bdWarehouse && [...sel.options].some((o) => o.value === khoState.bdWarehouse)) {
    sel.value = khoState.bdWarehouse;
  }
}

function khoVeChipLocSkuBienDong() {
  const chipBox = $("#khoBdSkuChip");
  if (!chipBox) return;
  const sku = (khoState.bdItemCode || "").trim();
  if (!sku) {
    chipBox.hidden = true;
    chipBox.innerHTML = "";
    return;
  }
  chipBox.hidden = false;
  chipBox.innerHTML = `
    <span>Đang lọc theo SKU: <code class="sp-code">${esc(sku)}</code></span>
    <button type="button" class="btn btn--sm btn--ghost" data-kho-bd-bo-sku="1">Bỏ lọc SKU ✕</button>`;
}

function khoVeBienDong() {
  const soEl = $("#khoSo");
  const pagerEl = $("#khoBdPager");
  const resetBtn = $("#khoBdReset");
  if (resetBtn) resetBtn.hidden = !khoBdCoLoc();
  khoVeChipLocSkuBienDong();
  if (!soEl) return;

  if (khoState.bdLoiTai) {
    soEl.innerHTML = window.spVeKhungLoiERP(khoState.bdLoiTai, "data-kho-bd-tai-lai");
    if (pagerEl) pagerEl.hidden = true;
    return;
  }

  const items = khoState.bdEntries || [];
  if (!items.length) {
    soEl.innerHTML = '<div class="dh-empty"><p class="empty">Không có biến động kho nào khớp điều kiện tìm kiếm và bộ lọc.</p></div>';
    if (pagerEl) pagerEl.hidden = true;
    return;
  }

  const rowsHtml = items.map((b, idx) => {
    const tang = Number(b.thay_doi) > 0;
    const giam = Number(b.thay_doi) < 0;
    const tdCls = tang ? "kho-delta--in" : giam ? "kho-delta--out" : "";
    const tdTxt = tang ? `+${num(b.thay_doi)}` : num(b.thay_doi);
    const thoiGian = dhFullTime(b.posting_datetime || (b.posting_date ? `${b.posting_date}T${b.posting_time || "00:00:00"}` : ""));
    const loaiNhan = b.nhan_loai_bien_dong || b.loai_bien_dong || "—";
    const khoaDong = b.sle_name || String(idx);

    return `
      <tr class="dh-tr">
        <td class="dh-col-time">${esc(thoiGian)}</td>
        <td>
          <div class="kho-sp__info">
            <div class="kho-ten">${esc(b.item_name || b.item_code)}</div>
            <div class="kho-sku"><code class="sp-code">${esc(b.item_code)}</code></div>
          </div>
        </td>
        <td>
          <div>${esc(loaiNhan)}</div>
          <div class="dh-sub">${esc(b.warehouse || "—")}</div>
        </td>
        <td class="is-num mono ${tdCls}">${esc(tdTxt)}</td>
        <td class="is-num mono"><b>${b.ton_sau != null ? num(b.ton_sau) : "—"}</b></td>
        <td class="is-act">
          <button type="button" class="btn btn--sm btn--ghost" data-kho-bd-xem="${esc(khoaDong)}"
            title="Xem chi tiết biến động" aria-label="Xem chi tiết biến động ${esc(b.item_code)}">
            ${KHO_ICON_MAT}
          </button>
        </td>
      </tr>`;
  }).join("");

  const cardsHtml = items.map((b, idx) => {
    const tang = Number(b.thay_doi) > 0;
    const giam = Number(b.thay_doi) < 0;
    const tdCls = tang ? "kho-delta--in" : giam ? "kho-delta--out" : "";
    const tdTxt = tang ? `+${num(b.thay_doi)}` : num(b.thay_doi);
    const thoiGian = dhFullTime(b.posting_datetime || b.posting_date);
    const khoaDong = b.sle_name || String(idx);
    return `
      <article class="dh-card">
        <div class="dh-card__top">
          <div class="kho-sp__info">
            <div class="kho-ten">${esc(b.item_name || b.item_code)}</div>
            <div class="kho-sku"><code class="sp-code">${esc(b.item_code)}</code> · ${esc(thoiGian)}</div>
          </div>
          <span class="mono ${tdCls}">${esc(tdTxt)}</span>
        </div>
        <div class="dh-card__mid">
          <span class="kho-card__meta">${esc(b.nhan_loai_bien_dong || b.loai_bien_dong)} · ${esc(b.warehouse || "—")}</span>
          <span class="mono">Tồn sau: <b>${b.ton_sau != null ? num(b.ton_sau) : "—"}</b></span>
        </div>
        <div class="dh-card__bot kho-card__bot">
          <button type="button" class="btn btn--sm btn--ghost" data-kho-bd-xem="${esc(khoaDong)}">${KHO_ICON_MAT} Xem chi tiết</button>
        </div>
      </article>`;
  }).join("");

  soEl.innerHTML = `
    <div class="dh-table-wrap">
      <table class="dh-table kho-bd-table">
        <thead>
          <tr>
            <th>Thời gian</th>
            <th>Sản phẩm</th>
            <th>Loại biến động</th>
            <th class="is-num">Thay đổi</th>
            <th class="is-num">Tồn sau</th>
            <th class="is-act">Thao tác</th>
          </tr>
        </thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    </div>
    <div class="dh-cards">${cardsHtml}</div>`;

  window.spVePhanTrang(pagerEl, {
    page: khoState.bdPage,
    pageSize: khoState.bdPageSize,
    total: khoState.bdTotal,
    attr: "data-kbdpage",
  });
}

async function loadKhoBienDong(tuyChon = {}) {
  const imLang = Boolean(tuyChon && tuyChon.imLang);
  const req = ++khoState.bdRequest;
  const soEl = $("#khoSo");
  if (!imLang && soEl && !khoState.bdEntries.length) {
    soEl.innerHTML = '<p class="empty">Đang tải sổ biến động kho từ ERPNext…</p>';
  }
  soEl?.setAttribute("aria-busy", "true");

  try {
    await khoDamBaoBoChon(false);
    khoCapNhatSelectKhoBienDong();

    const p = new URLSearchParams();
    if ((khoState.bdQ || "").trim()) p.set("q", khoState.bdQ.trim());
    if ((khoState.bdItemCode || "").trim()) p.set("item_code", khoState.bdItemCode.trim());
    if ((khoState.bdWarehouse || "").trim()) p.set("warehouse", khoState.bdWarehouse.trim());
    if (khoState.bdLoai && khoState.bdLoai !== "all") p.append("loai_bien_dong", khoState.bdLoai);
    if (khoState.bdChieu && khoState.bdChieu !== "all") p.set("chieu_bien_dong", khoState.bdChieu);
    if (khoState.bdTu) p.set("tu_ngay", khoState.bdTu);
    if (khoState.bdDen) p.set("den_ngay", khoState.bdDen);
    p.set("limit", String(khoState.bdPageSize));
    p.set("offset", String(Math.max(0, (khoState.bdPage - 1) * khoState.bdPageSize)));

    const data = await api(`/kho-quan-tri/bien-dong?${p.toString()}`);
    if (req !== khoState.bdRequest) return;
    khoState.bdLoiTai = null;
    khoState.bdEntries = data.entries || [];
    khoState.bdTotal = Number(data.total || 0);
    khoVeBienDong();
    khoCapNhatChieuCaoToolbar();
  } catch (err) {
    if (req !== khoState.bdRequest) return;
    khoState.bdEntries = [];
    khoState.bdTotal = 0;
    khoState.bdLoiTai = window.spPhanTichLoiERP(err);
    khoVeBienDong();
  } finally {
    if (req === khoState.bdRequest) soEl?.setAttribute("aria-busy", "false");
  }
}

/* ---------------- Modal nhỏ chỉ đọc chi tiết bút toán SLE (Mục 4.6) ---------------- */

(function () {
  let modalBdEl = null;

  function damBaoModalBienDong() {
    if (modalBdEl) return modalBdEl;
    const div = document.createElement("div");
    div.id = "khoModalBienDong";
    div.className = "cong cong--hop sp-modal-hop sp-modal-hop--kho-nho is-off";
    div.setAttribute("role", "dialog");
    div.setAttribute("aria-modal", "true");
    div.setAttribute("aria-label", "Chi tiết biến động kho");
    document.body.append(div);
    modalBdEl = div;

    div.addEventListener("click", (e) => {
      if (e.target === div || e.target.closest("[data-kho-bd-dong]")) {
        dongModalBienDong(true);
        return;
      }
      const btnDon = e.target.closest("[data-kho-bd-don]");
      if (btnDon && coQuyen("don.doc")) {
        const maDon = btnDon.dataset.khoBdDon || "";
        const orderId = btnDon.dataset.khoBdDonId || "";
        dongModalBienDong(false);
        if (typeof dhState !== "undefined") {
          dhState.q = maDon;
          dhState.status = "all";
          dhState.page = 1;
          const oTim = $("#orderSearch");
          if (oTim) oTim.value = maDon;
        }
        doiMan("donhang");
        if (orderId && typeof dhTaiChiTiet === "function") {
          dhTaiChiTiet(orderId, true);
        }
      }
    });

    return div;
  }

  function dongModalBienDong(traFocus = true) {
    if (modalBdEl && !modalBdEl.classList.contains("is-off")) {
      window.spDongModalLop(modalBdEl, traFocus);
      modalBdEl.innerHTML = "";
    }
  }

  window.khoMoModalChiTietBienDong = function khoMoModalChiTietBienDong(khoaDong, triggerEl = null) {
    const ds = khoState.bdEntries || [];
    const b = ds.find((x, i) => (x.sle_name || String(i)) === khoaDong);
    if (!b) return;

    const modal = damBaoModalBienDong();
    const tang = Number(b.thay_doi) > 0;
    const giam = Number(b.thay_doi) < 0;
    const tdCls = tang ? "kho-delta--in" : giam ? "kho-delta--out" : "";
    const tdTxt = tang ? `+${num(b.thay_doi)}` : num(b.thay_doi);
    const thoiGian = dhFullTime(b.posting_datetime || (b.posting_date ? `${b.posting_date}T${b.posting_time || "00:00:00"}` : ""));
    const nguoi = b.nguoi_thuc_hien_cskh || b.erp_owner || "—";
    const chungTu = [b.voucher_type, b.voucher_no].filter(Boolean).join(" · ") || "—";

    let dongMaDonHtml = "";
    if (b.ma_don) {
      const giaTriDon = coQuyen("don.doc")
        ? `<button type="button" class="dh-code mono" data-kho-bd-don="${esc(b.ma_don)}" data-kho-bd-don-id="${esc(b.order_id || "")}">${esc(b.ma_don)}</button>`
        : `<span class="mono">${esc(b.ma_don)}</span>`;
      dongMaDonHtml = `<dt>Mã đơn</dt><dd>${giaTriDon}</dd>`;
    }

    // Mục 4.6: trình bày thuần nhãn và giá trị từ trên xuống; KHÔNG tạo card, ô thống kê, khung ghi chú, biểu đồ hoặc tab; chỉ có nút Đóng.
    modal.innerHTML = `
      <div class="cong__form">
        <div class="sp-modal__dau">
          <h2 class="sp-modal__tieu-de">Chi tiết biến động kho</h2>
        </div>
        <div class="sp-modal__than">
          <dl class="sp-dl kho-bd-dl">
            <dt>Sản phẩm</dt><dd>${esc(b.item_name || b.item_code || "—")}</dd>
            <dt>SKU</dt><dd class="mono">${esc(b.item_code || "—")}</dd>
            <dt>Kho</dt><dd>${esc(b.warehouse || "—")}</dd>
            <dt>Loại biến động</dt><dd>${esc(b.nhan_loai_bien_dong || b.loai_bien_dong || "—")}</dd>
            <dt>Tồn trước</dt><dd class="mono">${b.ton_truoc != null ? num(b.ton_truoc) : "—"}</dd>
            <dt>Số lượng thay đổi</dt><dd class="mono ${tdCls}">${esc(tdTxt)}</dd>
            <dt>Tồn sau</dt><dd class="mono">${b.ton_sau != null ? num(b.ton_sau) : "—"}</dd>
            <dt>Thời gian</dt><dd>${esc(thoiGian)}</dd>
            <dt>Người thực hiện</dt><dd>${esc(nguoi)}</dd>
            <dt>Mã chứng từ</dt><dd class="mono">${esc(chungTu)}</dd>
            ${dongMaDonHtml}
            <dt>Ghi chú</dt><dd>${esc(b.ly_do || "—")}</dd>
          </dl>
        </div>
        <div class="sp-modal__chan">
          <button type="button" class="btn btn--sm btn--primary" data-sp-focus-dau="1" data-kho-bd-dong="1">Đóng</button>
        </div>
      </div>`;

    if (modal.classList.contains("is-off")) {
      window.spMoModalLop(modal, { triggerEl });
    }
  };

  window.khoDongModalBienDong = dongModalBienDong;
})();

window.khoLocBienDongTheoSku = function khoLocBienDongTheoSku(itemCode) {
  khoState.bdItemCode = String(itemCode || "").trim();
  khoState.bdPage = 1;
  khoChuyenTab("bien_dong", { khongTai: true });
  loadKhoBienDong();
};

function khoGanSuKienBienDong(view) {
  $("#khoBdSearch", view)?.addEventListener("input", (e) => {
    khoState.bdQ = (e.target.value || "").trim();
    khoState.bdPage = 1;
    clearTimeout(khoState.bdTimer);
    khoState.bdTimer = setTimeout(() => loadKhoBienDong(), 240);
  });

  const bindBd = (sel, key) => $(sel, view)?.addEventListener("change", (e) => {
    khoState[key] = e.target.value;
    khoState.bdPage = 1;
    loadKhoBienDong();
  });

  bindBd("#khoBdReason", "bdLoai");
  bindBd("#khoBdWarehouse", "bdWarehouse");
  bindBd("#khoBdDir", "bdChieu");
  bindBd("#khoBdFrom", "bdTu");
  bindBd("#khoBdTo", "bdDen");

  $("#khoBdReset", view)?.addEventListener("click", () => {
    khoState.bdQ = "";
    khoState.bdItemCode = "";
    khoState.bdWarehouse = "";
    khoState.bdLoai = "all";
    khoState.bdChieu = "all";
    khoState.bdTu = "";
    khoState.bdDen = "";
    khoState.bdPage = 1;
    if ($("#khoBdSearch", view)) $("#khoBdSearch", view).value = "";
    if ($("#khoBdReason", view)) $("#khoBdReason", view).value = "all";
    if ($("#khoBdWarehouse", view)) $("#khoBdWarehouse", view).value = "";
    if ($("#khoBdDir", view)) $("#khoBdDir", view).value = "all";
    if ($("#khoBdFrom", view)) $("#khoBdFrom", view).value = "";
    if ($("#khoBdTo", view)) $("#khoBdTo", view).value = "";
    loadKhoBienDong();
  });

  view.addEventListener("click", (e) => {
    if (e.target.closest("[data-kho-bd-tai-lai]")) {
      loadKhoBienDong();
      return;
    }
    if (e.target.closest("[data-kho-bd-bo-sku]")) {
      khoState.bdItemCode = "";
      khoState.bdPage = 1;
      loadKhoBienDong();
      return;
    }
    const bpg = e.target.closest("[data-kbdpage]");
    if (bpg && !bpg.disabled) {
      khoState.bdPage = Math.max(1, parseInt(bpg.dataset.kbdpage, 10) || 1);
      loadKhoBienDong();
      return;
    }
    const btnXem = e.target.closest("[data-kho-bd-xem]");
    if (btnXem) {
      window.khoMoModalChiTietBienDong(btnXem.dataset.khoBdXem, btnXem);
    }
  });
}

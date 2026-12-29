/* ---------------- WP-CM-08 GĐ2: Quản lý Kho B1-Lean — Trạng thái, Khôi phục giao dịch, 4 KPI & Danh sách tồn kho ---------------- */

const KHO_LENH_STORAGE_KEY = "cskh_kho_lenh_treo";

const KHO_NHAN_LOAI_LENH = {
  stock_receipt: "Phiếu nhập kho",
  stocktake: "Kiểm kê tồn kho",
  release_stock_hold: "Mở khóa tồn kho",
};

const KHO_QUYEN_DOI_SOAT_MAC_DINH = {
  stock_receipt: "kho.sua",
  stocktake: "kho.sua",
  release_stock_hold: "kho.mo_khoa",
};

const KHO_TUY_CHON_TINH_TRANG_TON = [
  { value: "con_hang", label: "Còn khả dụng" },
  { value: "sap_het", label: "Sắp hết (1–10)" },
  { value: "het_hang", label: "Hết khả dụng" },
  { value: "dang_giu_hang", label: "Đang giữ hàng" },
  { value: "dang_khoa_kiem_ke", label: "Đang khóa tồn" },
  { value: "chua_co_bin", label: "Chưa có Bin" },
];

const KHO_TUY_CHON_KINH_DOANH = [
  { value: "dang_ban", label: "Đang bán" },
  { value: "ngung_ban", label: "Ngừng bán" },
];

const khoState = {
  tab: "ton_kho",
  q: "",
  boLoc: {},
  page: 1,
  pageSize: 20,
  items: [],
  total: 0,
  kpis: null,
  warehouse: "",
  mainWarehouse: "",
  damagedWarehouse: "",
  boChon: { warehouses: [], item_groups: [], brands: [] },
  daTaiBoChon: false,
  dangTai: false,
  loiTai: null,
  sanSangGhi: true,
  lyDoKhoaGhi: "",
  listRequest: 0,
  timTimer: null,
  menuMoSku: "",
  popoverLoc: null,
  lenhTreo: [],
  dangDoiSoatKey: "",
  // Sổ biến động SLE (05b-kho-bien-dong.js)
  bdQ: "",
  bdItemCode: "",
  bdWarehouse: "",
  bdLoai: "all",
  bdChieu: "all",
  bdTu: "",
  bdDen: "",
  bdPage: 1,
  bdPageSize: 20,
  bdTotal: 0,
  bdEntries: [],
  bdLoiTai: null,
  bdRequest: 0,
  bdTimer: null,
};

function khoTaoKhoaChongTrung(tienTo = "kho") {
  const ngauNhien = (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function")
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2, 11)}`;
  return `${tienTo}_${ngauNhien}`;
}

function khoUrlAnh(imagePath) {
  const duong = String(imagePath || "").trim();
  if (duong.startsWith("/files/") && !duong.includes("..") && !duong.includes("\\")) {
    return `/api/san-pham-quan-tri/anh-tep?duong_dan=${encodeURIComponent(duong)}`;
  }
  return "";
}

function khoVeAnhSp(sp) {
  const url = sp?.anh_url || khoUrlAnh(sp?.image);
  if (url) {
    return `<img class="kho__anh" src="${esc(url)}" alt="${esc(sp?.item_name || sp?.item_code || "")}" loading="lazy">`;
  }
  return '<span class="kho__anh kho__anh--trong" aria-hidden="true">—</span>';
}

function khoCoLoc() {
  if ((khoState.q || "").trim()) return true;
  for (const ds of Object.values(khoState.boLoc || {})) {
    if (Array.isArray(ds) && ds.length > 0) return true;
  }
  return false;
}

/* ---------------- Lưu & khôi phục lệnh chưa rõ kết quả (Mục 5) ---------------- */

function khoDocLenhTreoStorage() {
  try {
    const raw = sessionStorage.getItem(KHO_LENH_STORAGE_KEY);
    if (!raw) return [];
    const ds = JSON.parse(raw);
    if (!Array.isArray(ds)) return [];
    return ds.filter((x) => x && typeof x.idempotency_key === "string" && x.idempotency_key.trim());
  } catch {
    return [];
  }
}

function khoGhiLenhTreoStorage(ds) {
  const gon = (Array.isArray(ds) ? ds : []).slice(-5).map((x) => ({
    idempotency_key: String(x.idempotency_key || ""),
    command_type: String(x.command_type || ""),
    item_code: String(x.item_code || ""),
    nhan: String(x.nhan || ""),
    tao_luc: String(x.tao_luc || new Date().toISOString()),
    indeterminate: Boolean(x.indeterminate),
    khong_tim_thay_404: Boolean(x.khong_tim_thay_404),
    required_reconcile_permission: String(
      x.required_reconcile_permission || KHO_QUYEN_DOI_SOAT_MAC_DINH[x.command_type] || "kho.sua"
    ),
    thong_diep: String(x.thong_diep || ""),
  }));
  khoState.lenhTreo = gon;
  try {
    if (gon.length) sessionStorage.setItem(KHO_LENH_STORAGE_KEY, JSON.stringify(gon));
    else sessionStorage.removeItem(KHO_LENH_STORAGE_KEY);
  } catch { /* bỏ qua nếu trình duyệt chặn storage */ }
  khoVeBannerDoiSoat();
}

function khoLuuThamChieuLenhTruocKhiGui({ idempotency_key, command_type, item_code = "", nhan = "" }) {
  const ds = khoDocLenhTreoStorage().filter((x) => x.idempotency_key !== idempotency_key);
  ds.push({
    idempotency_key,
    command_type,
    item_code,
    nhan: nhan || KHO_NHAN_LOAI_LENH[command_type] || command_type,
    tao_luc: new Date().toISOString(),
    indeterminate: false,
    khong_tim_thay_404: false,
    required_reconcile_permission: KHO_QUYEN_DOI_SOAT_MAC_DINH[command_type] || "kho.sua",
    thong_diep: "",
  });
  khoGhiLenhTreoStorage(ds);
}

function khoXoaThamChieuLenh(idempotencyKey) {
  const ds = khoDocLenhTreoStorage().filter((x) => x.idempotency_key !== idempotencyKey);
  khoGhiLenhTreoStorage(ds);
}

function khoDanhDauLenhChuaRoKetQua(idempotencyKey, thongDiep = "") {
  const ds = khoDocLenhTreoStorage();
  const muc = ds.find((x) => x.idempotency_key === idempotencyKey);
  if (muc) {
    muc.indeterminate = true;
    if (thongDiep) muc.thong_diep = thongDiep;
    khoGhiLenhTreoStorage(ds);
  }
}

function khoTimLenhTreoTheoLoai(commandType, itemCode = "") {
  const ds = khoDocLenhTreoStorage();
  return ds.find((x) => x.command_type === commandType && (!itemCode || !x.item_code || x.item_code === itemCode)) || null;
}

function khoVeBannerDoiSoat() {
  const box = $("#khoBannerDoiSoat");
  if (!box) return;
  const ds = khoState.lenhTreo.filter((x) => x.indeterminate || x.khong_tim_thay_404);
  if (!ds.length) {
    box.hidden = true;
    box.innerHTML = "";
    return;
  }
  box.hidden = false;
  box.innerHTML = ds.map((m) => {
    const loai = KHO_NHAN_LOAI_LENH[m.command_type] || m.nhan || "Giao dịch kho";
    const skuTxt = m.item_code ? ` · SKU <code class="sp-code">${esc(m.item_code)}</code>` : "";
    const quyenCan = m.required_reconcile_permission || KHO_QUYEN_DOI_SOAT_MAC_DINH[m.command_type] || "kho.sua";
    const duQuyenDoiSoat = coQuyen(quyenCan);
    const dangChay = khoState.dangDoiSoatKey === m.idempotency_key;

    if (m.khong_tim_thay_404) {
      return `
        <div class="kho-banner-doi-soat__noi" role="alert">
          <b>${esc(loai)} bị gián đoạn kết nối trước khi ghi nhận phản hồi${skuTxt}</b>
          <span class="dh-sub">Không tìm thấy bản ghi lệnh trên máy chủ (404 không phải bằng chứng giao dịch chưa xảy ra). Vui lòng kiểm tra tồn kho thực tế và Sổ biến động SLE trước khi thao tác lại.</span>
        </div>
        <div class="kho-banner-doi-soat__nut">
          <button type="button" class="btn btn--sm" data-kho-kiem-lenh="${esc(m.idempotency_key)}"${dangChay ? " disabled" : ""}>Kiểm tra lại</button>
          <button type="button" class="btn btn--sm btn--ghost" data-kho-bo-canh-bao-lenh="${esc(m.idempotency_key)}"${dangChay ? " disabled" : ""}>Đã kiểm tra sổ kho</button>
        </div>`;
    }

    return `
      <div class="kho-banner-doi-soat__noi" role="alert">
        <b>${esc(loai)} đang chờ đối soát kết quả từ ERPNext${skuTxt}</b>
        <span class="dh-sub">${esc(m.thong_diep || "Giao dịch quá thời gian chờ phản hồi. Tuyệt đối không tạo lệnh mới trùng lặp trước khi đối soát.")}</span>
        ${!duQuyenDoiSoat ? `<span class="dh-sub">Tài khoản hiện tại cần quyền <code>${esc(quyenCan)}</code> để thực hiện phát lại đối soát.</span>` : ""}
      </div>
      <div class="kho-banner-doi-soat__nut">
        <button type="button" class="btn btn--sm btn--ghost" data-kho-kiem-lenh="${esc(m.idempotency_key)}"${dangChay ? " disabled" : ""}>Tra cứu trạng thái</button>
        ${duQuyenDoiSoat ? `<button type="button" class="btn btn--sm btn--primary" data-kho-doi-soat-lenh="${esc(m.idempotency_key)}"${dangChay ? " disabled" : ""}>${dangChay ? "Đang đối soát…" : "Đối soát giao dịch"}</button>` : ""}
      </div>`;
  }).join("");
}

async function khoKhoiPhucLenhTreo({ thongBao = false } = {}) {
  const ds = khoDocLenhTreoStorage();
  khoState.lenhTreo = ds;
  if (!ds.length) {
    khoVeBannerDoiSoat();
    return false;
  }
  let canTaiLaiKho = false;
  const conLai = [];

  for (const m of ds) {
    try {
      const kq = await api(`/kho-quan-tri/lenh/${encodeURIComponent(m.idempotency_key)}`);
      const tt = String(kq?.outcome_state || "");
      if (tt === "committed") {
        canTaiLaiKho = true;
        toast(`${KHO_NHAN_LOAI_LENH[m.command_type] || "Giao dịch kho"}${m.item_code ? " (" + m.item_code + ")" : ""} đã xác nhận thành công trên ERPNext.`);
      } else if (tt === "committed_hold") {
        canTaiLaiKho = true;
        toast(`Kiểm kê ${m.item_code || ""} đã lưu chênh lệch và bật khóa tồn trên ERPNext.`, true);
      } else if (tt === "rolled_back") {
        if (thongBao) {
          toast(`${KHO_NHAN_LOAI_LENH[m.command_type] || "Giao dịch kho"} trước đó đã hoàn tác sạch; bạn có thể thao tác lại.`);
        }
      } else {
        conLai.push({
          ...m,
          indeterminate: true,
          khong_tim_thay_404: false,
          required_reconcile_permission: kq?.required_reconcile_permission || m.required_reconcile_permission,
          thong_diep: kq?.error_message || m.thong_diep,
        });
      }
    } catch (err) {
      if (err?.ma === 404) {
        // Không coi 404 là bằng chứng giao dịch chưa xảy ra nếu request trước từng bị đứt mạng
        if (m.indeterminate || m.khong_tim_thay_404) {
          conLai.push({ ...m, khong_tim_thay_404: true, indeterminate: true });
        }
      } else {
        conLai.push({ ...m, indeterminate: true });
      }
    }
  }

  khoGhiLenhTreoStorage(conLai);
  return canTaiLaiKho;
}

async function khoThucHienDoiSoatLenh(idempotencyKey) {
  if (!idempotencyKey || khoState.dangDoiSoatKey) return;
  const muc = khoDocLenhTreoStorage().find((x) => x.idempotency_key === idempotencyKey);
  const quyenCan = muc?.required_reconcile_permission || KHO_QUYEN_DOI_SOAT_MAC_DINH[muc?.command_type] || "kho.sua";
  if (!coQuyen(quyenCan)) {
    toast(`Tài khoản cần quyền ${quyenCan} để đối soát giao dịch này.`, true);
    return;
  }

  khoState.dangDoiSoatKey = idempotencyKey;
  khoVeBannerDoiSoat();
  try {
    const kq = await api(`/kho-quan-tri/lenh/${encodeURIComponent(idempotencyKey)}/doi-soat`, {
      method: "POST",
    });
    khoXoaThamChieuLenh(idempotencyKey);
    toast(`Đã đối soát thành công${kq?.erp_doc_name ? " (" + kq.erp_doc_name + ")" : ""}.`);
    await loadKho();
    if (typeof window.khoLamMoiChiTietNeuDangMo === "function") {
      await window.khoLamMoiChiTietNeuDangMo();
    }
  } catch (err) {
    const ct = err?.chi_tiet || {};
    if (err?.ma === 409 && (ct.tx_committed === true || ct.outcome_class === "business_error_with_committed_side_effect")) {
      khoXoaThamChieuLenh(idempotencyKey);
      toast(ct.thong_diep || "Đối soát xác nhận kiểm kê thiếu hụt đã bật khóa tồn trên ERPNext.", true);
      await loadKho();
      if (typeof window.khoLamMoiChiTietNeuDangMo === "function") {
        await window.khoLamMoiChiTietNeuDangMo();
      }
    } else if (err?.ma === 422 || ct.tx_rolled_back === true || ct.outcome_class === "rolled_back_rejection") {
      khoXoaThamChieuLenh(idempotencyKey);
      toast(err.message || "Lệnh trước đó đã hoàn tác sạch, bạn có thể thực hiện lại.", true);
      await loadKho();
    } else {
      khoDanhDauLenhChuaRoKetQua(idempotencyKey, err.message || "Chưa đối soát được với ERPNext.");
      toast(err.message || "Đối soát chưa hoàn tất, vui lòng thử lại sau.", true);
    }
  } finally {
    khoState.dangDoiSoatKey = "";
    khoVeBannerDoiSoat();
  }
}

/* ---------------- Điều hướng 2 tab & Thanh công cụ ---------------- */

function khoCapNhatChieuCaoToolbar() {
  for (const [tbSel, panelSel] of [
    ["#khoToolbar", "#khoTabTon"],
    ["#khoBdToolbar", "#khoTabBienDong"],
  ]) {
    const tb = $(tbSel);
    const panel = $(panelSel);
    if (tb && panel && !panel.hidden) {
      panel.style.setProperty("--dh-toolbar-h", tb.offsetHeight + "px");
    }
  }
}

function khoChuyenTab(tab, tuyChon = {}) {
  khoState.tab = tab === "bien_dong" ? "bien_dong" : "ton_kho";
  const view = $('.view[data-view="kho"]');
  $$("[data-ktab]", view).forEach((b) => {
    const on = b.dataset.ktab === khoState.tab;
    b.classList.toggle("is-on", on);
    b.setAttribute("aria-selected", on ? "true" : "false");
  });
  const ton = $("#khoTabTon", view);
  const bd = $("#khoTabBienDong", view);
  if (ton) ton.hidden = khoState.tab !== "ton_kho";
  if (bd) bd.hidden = khoState.tab !== "bien_dong";
  khoDongMenuBaCham();
  khoCapNhatChieuCaoToolbar();
  if ((!tuyChon || tuyChon.lichSu !== "none") && typeof _dongBoUrl === "function") {
    _dongBoUrl("push");
  }
  if (!tuyChon || !tuyChon.khongTai) {
    if (khoState.tab === "bien_dong" && typeof loadKhoBienDong === "function") {
      loadKhoBienDong();
    } else {
      loadKho();
    }
  }
}

function khoCapNhatQuyenToolbar() {
  const coSua = coQuyen("kho.sua");
  for (const sel of ["#khoNutKiemKe", "#khoNutNhapKho"]) {
    const nut = $(sel);
    if (!nut) continue;
    nut.hidden = !coSua;
    nut.disabled = !khoState.sanSangGhi;
    if (!khoState.sanSangGhi && khoState.lyDoKhoaGhi) {
      nut.title = khoState.lyDoKhoaGhi;
    } else {
      nut.removeAttribute("title");
    }
  }
}

async function khoDamBaoBoChon(batBuoc = false) {
  if (khoState.daTaiBoChon && !batBuoc) return khoState.boChon;
  const kq = await api("/kho-quan-tri/bo-chon");
  khoState.boChon = {
    warehouses: kq.warehouses || [],
    item_groups: kq.item_groups || [],
    brands: kq.brands || [],
  };
  khoState.mainWarehouse = String(kq.default_warehouse || khoState.mainWarehouse || "");
  khoState.damagedWarehouse = String(kq.damaged_warehouse || "");
  khoState.daTaiBoChon = true;
  if (typeof khoCapNhatSelectKhoBienDong === "function") {
    khoCapNhatSelectKhoBienDong();
  }
  return khoState.boChon;
}

/* ---------------- 4 thẻ KPI & Bảng tồn kho 8 cột (Mục 4.1) ---------------- */

function khoVeKpi(kpis) {
  const box = $("#khoCards");
  if (!box) return;
  if (!kpis) {
    box.innerHTML = [
      ["Tổng SKU kho", "—", "Chưa tải được dữ liệu ERPNext"],
      ["Hết khả dụng", "—", "Không hiển thị tồn giả bằng 0"],
      ["Đang khóa tồn", "—", "Chưa xác định"],
      ["Giá trị tồn ước tính", "—", "Tính theo giá bán"],
    ].map(([nhan, val, phu]) => `
      <div class="readout__cell readout__cell--tinh">
        <span class="readout__label">${esc(nhan)}</span>
        <span class="readout__value">${esc(val)}</span>
        <span class="readout__unit">${esc(phu)}</span>
      </div>`).join("");
    return;
  }

  let phuGiaTri = "theo giá bán hiện hành";
  if (Number(kpis.so_sku_co_ton_chua_co_gia || 0) > 0) {
    phuGiaTri = `theo giá bán · ${num(kpis.so_sku_co_ton_chua_co_gia)} SKU có tồn chưa có giá`;
  } else if (Number(kpis.so_sku_chua_co_gia || 0) > 0) {
    phuGiaTri = `theo giá bán · ${num(kpis.so_sku_chua_co_gia)} SKU chưa có giá`;
  }

  const locTon = khoState.boLoc?.tinh_trang_ton || [];
  const dangTatCa = locTon.length === 0;
  const dangHet = locTon.length === 1 && locTon[0] === "het_hang";
  const dangHold = locTon.length === 1 && locTon[0] === "dang_khoa_kiem_ke";

  box.innerHTML = `
    <button type="button" class="readout__cell${dangTatCa ? " is-on" : ""}" data-kkpi="all" aria-pressed="${dangTatCa}">
      <span class="readout__label">Tổng SKU kho</span>
      <span class="readout__value">${num(kpis.tong_sku_kho)}</span>
      <span class="readout__unit">${kpis.so_sku_chua_co_bin > 0 ? `${num(kpis.so_sku_chua_co_bin)} SKU chưa có Bin` : "đang quản lý tồn kho"}</span>
    </button>
    <button type="button" class="readout__cell${dangHet ? " is-on" : ""}" data-kkpi="het_hang" aria-pressed="${dangHet}">
      <span class="readout__label">Hết khả dụng</span>
      <span class="readout__value">${num(kpis.het_kha_dung)}</span>
      <span class="readout__unit">đang bán · khả dụng = 0</span>
    </button>
    <button type="button" class="readout__cell${dangHold ? " is-on" : ""}" data-kkpi="dang_khoa_kiem_ke" aria-pressed="${dangHold}">
      <span class="readout__label">Đang khóa tồn</span>
      <span class="readout__value">${num(kpis.dang_khoa_ton)}</span>
      <span class="readout__unit">cần đối chiếu &amp; mở khóa</span>
    </button>
    <div class="readout__cell readout__cell--tinh">
      <span class="readout__label">Giá trị tồn ước tính</span>
      <span class="readout__value">${vnd0(kpis.gia_tri_ton_uoc_tinh_vnd)}</span>
      <span class="readout__unit">${esc(phuGiaTri)}</span>
    </div>`;
}

function khoVeTrangThaiDong(sp) {
  const the = [];
  let rowCls = "";
  if (sp.hold_active) {
    the.push('<span class="tag tag--huy">Đang khóa tồn</span>');
    rowCls = "is-alert";
  } else if (!sp.co_bin) {
    the.push('<span class="tag tag--plain">Chưa có Bin</span>');
  } else if (Number(sp.available_for_sale) <= 0) {
    the.push('<span class="tag tag--huy">Hết khả dụng</span>');
    rowCls = "is-alert";
  } else if (Number(sp.available_for_sale) <= 10) {
    the.push('<span class="tag tag--duyet">Sắp hết</span>');
    rowCls = "is-warn";
  } else {
    the.push('<span class="tag tag--auto">Còn khả dụng</span>');
  }

  if (sp.co_bin && Number(sp.reserved_stock) > 0) {
    the.push('<span class="dh-sub">Đang giữ hàng</span>');
  }
  if (sp.trang_thai_kinh_doanh === "ngung_ban") {
    the.push('<span class="tag tag--plain">Ngừng bán</span>');
  }
  return { html: `<div class="kho-tt-stack">${the.join("")}</div>`, rowCls };
}

function khoVeGiaBan(sp) {
  if (!sp.co_gia || sp.gia_ban_vnd == null) {
    return '<span class="tag tag--duyet">Chưa có giá</span>';
  }
  return `<b>${esc(vnd0(sp.gia_ban_vnd))}</b>`;
}

function khoDongMenuBaCham() {
  khoState.menuMoSku = "";
  $$("#khoRows .kho-menu-pop").forEach((el) => { el.hidden = true; });
  $$("#khoRows [data-kho-menu]").forEach((btn) => btn.setAttribute("aria-expanded", "false"));
}

function khoVeTon() {
  khoCapNhatQuyenToolbar();
  const dsEl = $("#khoRows");
  const pagerEl = $("#khoPager");
  const resetBtn = $("#khoReset");
  if (resetBtn) resetBtn.hidden = !khoCoLoc();
  if (!dsEl) return;

  if (khoState.dangTai && !khoState.items.length && !khoState.loiTai) {
    dsEl.innerHTML = '<p class="empty">Đang tải danh sách tồn kho từ ERPNext…</p>';
    if (pagerEl) pagerEl.hidden = true;
    return;
  }

  if (khoState.loiTai) {
    dsEl.innerHTML = window.spVeKhungLoiERP(khoState.loiTai, "data-kho-tai-lai");
    if (pagerEl) pagerEl.hidden = true;
    return;
  }

  if (!khoState.items.length) {
    dsEl.innerHTML = '<div class="dh-empty"><p class="empty">Không có sản phẩm nào khớp điều kiện tìm kiếm và bộ lọc hiện tại.</p></div>';
    if (pagerEl) pagerEl.hidden = true;
    return;
  }

  const coSua = coQuyen("kho.sua") && khoState.sanSangGhi;

  const rowsHtml = khoState.items.map((sp) => {
    const tt = khoVeTrangThaiDong(sp);
    const actualHtml = sp.co_bin ? `<b class="mono">${num(sp.actual_qty)}</b>` : '<span class="kho-sku">Chưa có Bin</span>';
    const reservedHtml = sp.co_bin ? `<span class="mono">${num(sp.reserved_stock)}</span>` : "—";
    const availHtml = !sp.co_bin
      ? "—"
      : sp.hold_active
        ? '<b class="mono kho-delta--out" title="Khả dụng bằng 0 do đang khóa tồn">0</b>'
        : `<b class="mono">${num(sp.available_for_sale)}</b>`;

    const mucMenu = [];
    if (coSua) {
      mucMenu.push(`<button type="button" class="kho-menu-muc" data-kho-nhap="${esc(sp.item_code)}">Nhập kho</button>`);
      mucMenu.push(`<button type="button" class="kho-menu-muc" data-kho-kiem="${esc(sp.item_code)}">Kiểm kê</button>`);
    }
    if (sp.hold_active) {
      mucMenu.push(`<button type="button" class="kho-menu-muc kho-menu-muc--canh-bao" data-kho-xu-ly-hold="${esc(sp.item_code)}">Xử lý khóa tồn</button>`);
    }

    const menuHtml = mucMenu.length
      ? `<span class="kho-menu-boc">
          <button type="button" class="btn btn--sm btn--ghost kho-menu-nut" data-kho-menu="${esc(sp.item_code)}"
            aria-expanded="false" aria-haspopup="menu" aria-label="Thao tác khác cho ${esc(sp.item_code)}">⋯</button>
          <div class="kho-menu-pop" role="menu" hidden>${mucMenu.join("")}</div>
        </span>`
      : "";

    return `
      <tr class="dh-tr ${tt.rowCls}">
        <td>
          <div class="kho-sp">
            ${khoVeAnhSp(sp)}
            <div class="kho-sp__info">
              <div class="kho-ten">${esc(sp.item_name || sp.item_code)}</div>
              <div class="kho-sku"><code class="sp-code">${esc(sp.item_code)}</code> · ĐVT: ${esc(sp.stock_uom || "—")}</div>
            </div>
          </div>
        </td>
        <td>${esc(sp.item_group || "—")}</td>
        <td class="is-num mono">${khoVeGiaBan(sp)}</td>
        <td class="is-num">${actualHtml}</td>
        <td class="is-num">${reservedHtml}</td>
        <td class="is-num">${availHtml}</td>
        <td>${tt.html}</td>
        <td class="is-act kho-act-col">
          <div class="kho-act-wrap">
            <button type="button" class="btn btn--sm btn--ghost" data-kho-xem="${esc(sp.item_code)}">Xem chi tiết</button>
            ${menuHtml}
          </div>
        </td>
      </tr>`;
  }).join("");

  const cardsHtml = khoState.items.map((sp) => {
    const tt = khoVeTrangThaiDong(sp);
    return `
      <article class="dh-card ${tt.rowCls}">
        <div class="dh-card__top">
          <div class="kho-card__sp">
            ${khoVeAnhSp(sp)}
            <div class="kho-sp__info">
              <div class="kho-ten">${esc(sp.item_name || sp.item_code)}</div>
              <div class="kho-sku"><code class="sp-code">${esc(sp.item_code)}</code> · ${esc(sp.stock_uom || "—")}</div>
            </div>
          </div>
          ${tt.html}
        </div>
        <div class="dh-card__mid">
          <span class="kho-card__meta">${esc(sp.item_group || "—")} · ${sp.co_gia && sp.gia_ban_vnd != null ? esc(vnd0(sp.gia_ban_vnd)) : "Chưa có giá"}</span>
          <span class="mono">${sp.co_bin ? `Thực tế: <b>${num(sp.actual_qty)}</b> · Giữ: <b>${num(sp.reserved_stock)}</b> · Khả dụng: <b>${sp.hold_active ? 0 : num(sp.available_for_sale)}</b>` : "Chưa có Bin"}</span>
        </div>
        <div class="dh-card__bot kho-card__bot">
          <button type="button" class="btn btn--sm btn--ghost" data-kho-xem="${esc(sp.item_code)}">Xem chi tiết</button>
          ${coSua ? `<button type="button" class="btn btn--sm" data-kho-nhap="${esc(sp.item_code)}">Nhập kho</button>` : ""}
          ${coSua ? `<button type="button" class="btn btn--sm" data-kho-kiem="${esc(sp.item_code)}">Kiểm kê</button>` : ""}
          ${sp.hold_active ? `<button type="button" class="btn btn--sm btn--halt" data-kho-xu-ly-hold="${esc(sp.item_code)}">Xử lý khóa tồn</button>` : ""}
        </div>
      </article>`;
  }).join("");

  dsEl.innerHTML = `
    <div class="dh-table-wrap">
      <table class="dh-table kho-table">
        <thead>
          <tr>
            <th>Sản phẩm</th>
            <th>Danh mục</th>
            <th class="is-num">Giá bán</th>
            <th class="is-num">Tồn thực tế</th>
            <th class="is-num">Đang giữ</th>
            <th class="is-num">Khả dụng</th>
            <th>Trạng thái</th>
            <th class="is-act kho-act-col">Thao tác</th>
          </tr>
        </thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    </div>
    <div class="dh-cards">${cardsHtml}</div>`;

  window.spVePhanTrang(pagerEl, {
    page: khoState.page,
    pageSize: khoState.pageSize,
    total: khoState.total,
    attr: "data-kpage",
  });
}

async function loadKho(tuyChon = {}) {
  khoGanSuKien();
  loadErpCauHinh();
  await khoKhoiPhucLenhTreo();

  const imLang = Boolean(tuyChon && tuyChon.imLang);
  // Không vẽ đè bảng tồn kho trong lúc người dùng đang mở menu 3 chấm để tránh đóng nhầm thao tác
  if (imLang && khoState.menuMoSku) return;

  const seq = ++khoState.listRequest;
  if (!imLang) {
    khoState.dangTai = true;
    khoState.loiTai = null;
    khoVeTon();
  }

  const p = new URLSearchParams();
  if ((khoState.q || "").trim()) p.set("q", khoState.q.trim());
  p.set("limit", String(khoState.pageSize));
  p.set("offset", String(Math.max(0, (khoState.page - 1) * khoState.pageSize)));
  for (const [key, paramName] of [
    ["item_group", "item_group"],
    ["tinh_trang_ton", "tinh_trang_ton"],
    ["trang_thai_kinh_doanh", "trang_thai_kinh_doanh"],
  ]) {
    for (const v of (khoState.boLoc[key] || [])) {
      p.append(paramName, v);
    }
  }

  try {
    await khoDamBaoBoChon(false);
    const kq = await api(`/kho-quan-tri/ton-kho?${p.toString()}`);
    if (seq !== khoState.listRequest) return;
    khoState.dangTai = false;
    khoState.loiTai = null;
    khoState.sanSangGhi = true;
    khoState.lyDoKhoaGhi = "";
    khoState.warehouse = String(kq.warehouse || "");
    khoState.mainWarehouse = String(kq.main_warehouse || khoState.mainWarehouse || "");
    khoState.kpis = kq.kpis || null;
    khoState.items = kq.items || [];
    khoState.total = Number(kq.total || 0);

    const canhBaoNav = Number(khoState.kpis?.het_kha_dung || 0) + Number(khoState.kpis?.dang_khoa_ton || 0);
    const navBadge = $("#c-kho");
    if (navBadge) navBadge.textContent = canhBaoNav > 0 ? String(canhBaoNav) : "";

    khoVeKpi(khoState.kpis);
    if (!(imLang && khoState.menuMoSku)) {
      khoVeTon();
    }
    if (khoState.tab === "bien_dong" && typeof loadKhoBienDong === "function") {
      await loadKhoBienDong({ imLang });
    }
    khoCapNhatChieuCaoToolbar();
  } catch (err) {
    if (seq !== khoState.listRequest) return;
    const pt = window.spPhanTichLoiERP(err);
    khoState.dangTai = false;
    khoState.items = [];
    khoState.total = 0;
    khoState.kpis = null;
    khoState.loiTai = pt;
    khoState.sanSangGhi = pt.choPhepGhi;
    khoState.lyDoKhoaGhi = pt.choPhepGhi ? "" : `${pt.tieuDe}: ${pt.huongDan || pt.thongDiep}`;
    khoVeKpi(null);
    khoVeTon();
  }
}

/* ---------------- Gắn sự kiện cho màn Kho ---------------- */

function khoDamBaoPopoverLoc(view) {
  if (khoState.popoverLoc || typeof window.spTaoFilterPopover !== "function") return;
  const v = view || $('.view[data-view="kho"]');
  if (!v) return;
  khoState.popoverLoc = window.spTaoFilterPopover({
    nutEl: $("#khoNutLoc", v),
    popEl: $("#khoPopLoc", v),
    demEl: $("#khoDemLoc", v),
    accordion: true,
    layGiaTri: () => khoState.boLoc,
    layNhom: () => {
      const dsDm = (khoState.boChon.item_groups || [])
        .map((g) => ({
          value: String(g.name || ""),
          label: String(g.item_group_name || g.name || ""),
        }))
        .filter((x) => x.value);
      return [
        { key: "item_group", label: "Danh mục", options: dsDm },
        { key: "tinh_trang_ton", label: "Tình trạng tồn", options: KHO_TUY_CHON_TINH_TRANG_TON },
        { key: "trang_thai_kinh_doanh", label: "Trạng thái kinh doanh", options: KHO_TUY_CHON_KINH_DOANH },
      ];
    },
    onApply: (moi) => {
      khoState.boLoc = moi || {};
      khoState.page = 1;
      loadKho();
    },
  });
}

function khoGanSuKien() {
  const view = $('.view[data-view="kho"]');
  if (!view) return;
  khoDamBaoPopoverLoc(view);
  if (view.dataset.khoBound) return;
  view.dataset.khoBound = "1";

  if (typeof ResizeObserver !== "undefined") {
    const ro = new ResizeObserver(() => khoCapNhatChieuCaoToolbar());
    if ($("#khoToolbar", view)) ro.observe($("#khoToolbar", view));
    if ($("#khoBdToolbar", view)) ro.observe($("#khoBdToolbar", view));
  }

  document.addEventListener("mousedown", (e) => {
    if (khoState.menuMoSku && !e.target.closest(".kho-menu-boc")) {
      khoDongMenuBaCham();
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && khoState.menuMoSku) {
      khoDongMenuBaCham();
    }
  });

  $$("[data-ktab]", view).forEach((btn) =>
    btn.addEventListener("click", () => khoChuyenTab(btn.dataset.ktab))
  );

  $("#khoSearch", view)?.addEventListener("input", (e) => {
    const val = e.target.value || "";
    clearTimeout(khoState.timTimer);
    khoState.timTimer = setTimeout(() => {
      khoState.q = val;
      khoState.page = 1;
      loadKho();
    }, 260);
  });

  $("#khoReset", view)?.addEventListener("click", () => {
    khoState.q = "";
    khoState.boLoc = {};
    khoState.page = 1;
    const oTim = $("#khoSearch", view);
    if (oTim) oTim.value = "";
    khoState.popoverLoc?.capNhatHuyHieu({});
    loadKho();
  });

  $("#khoNutNhapKho", view)?.addEventListener("click", (e) => {
    if (typeof window.khoMoModalNhapKho === "function") {
      window.khoMoModalNhapKho({ triggerEl: e.currentTarget });
    }
  });

  $("#khoNutKiemKe", view)?.addEventListener("click", (e) => {
    if (typeof window.khoMoModalKiemKe === "function") {
      window.khoMoModalKiemKe({ triggerEl: e.currentTarget });
    }
  });

  if (typeof khoGanSuKienBienDong === "function") {
    khoGanSuKienBienDong(view);
  }

  view.addEventListener("click", async (e) => {
    const btnTaiLai = e.target.closest("[data-kho-tai-lai]");
    if (btnTaiLai) {
      loadKho();
      return;
    }
    const btnKiemLenh = e.target.closest("[data-kho-kiem-lenh]");
    if (btnKiemLenh) {
      const canReload = await khoKhoiPhucLenhTreo({ thongBao: true });
      if (canReload) await loadKho();
      return;
    }
    const btnDoiSoat = e.target.closest("[data-kho-doi-soat-lenh]");
    if (btnDoiSoat && !btnDoiSoat.disabled) {
      await khoThucHienDoiSoatLenh(btnDoiSoat.dataset.khoDoiSoatLenh);
      return;
    }
    const btnBoCanhBao = e.target.closest("[data-kho-bo-canh-bao-lenh]");
    if (btnBoCanhBao) {
      khoXoaThamChieuLenh(btnBoCanhBao.dataset.khoBoCanhBaoLenh);
      return;
    }
    const kpi = e.target.closest("[data-kkpi]");
    if (kpi) {
      const ma = kpi.dataset.kkpi;
      const moi = { ...khoState.boLoc };
      if (ma === "all") delete moi.tinh_trang_ton;
      else moi.tinh_trang_ton = [ma];
      khoState.boLoc = moi;
      khoState.page = 1;
      khoState.popoverLoc?.capNhatHuyHieu(moi);
      if (khoState.tab !== "ton_kho") khoChuyenTab("ton_kho");
      else loadKho();
      return;
    }
    const kpg = e.target.closest("[data-kpage]");
    if (kpg && !kpg.disabled) {
      khoState.page = Math.max(1, parseInt(kpg.dataset.kpage, 10) || 1);
      loadKho();
      return;
    }
    const btnMenu = e.target.closest("[data-kho-menu]");
    if (btnMenu) {
      e.stopPropagation();
      const sku = btnMenu.dataset.khoMenu;
      const pop = btnMenu.parentElement?.querySelector(".kho-menu-pop");
      const dangMo = khoState.menuMoSku === sku && pop && !pop.hidden;
      khoDongMenuBaCham();
      if (!dangMo && pop) {
        khoState.menuMoSku = sku;
        pop.hidden = false;
        btnMenu.setAttribute("aria-expanded", "true");
      }
      return;
    }
    const btnXem = e.target.closest("[data-kho-xem]");
    if (btnXem) {
      khoDongMenuBaCham();
      if (typeof window.khoMoChiTietSku === "function") {
        window.khoMoChiTietSku(btnXem.dataset.khoXem, { triggerEl: btnXem });
      }
      return;
    }
    const btnHold = e.target.closest("[data-kho-xu-ly-hold]");
    if (btnHold) {
      khoDongMenuBaCham();
      if (typeof window.khoMoChiTietSku === "function") {
        window.khoMoChiTietSku(btnHold.dataset.khoXuLyHold, { tab: "tong_quan", cuonHold: true, triggerEl: btnHold });
      }
      return;
    }
    const btnNhap = e.target.closest("[data-kho-nhap]");
    if (btnNhap) {
      const sku = btnNhap.dataset.khoNhap;
      const sp = khoState.items.find((x) => x.item_code === sku) || null;
      khoDongMenuBaCham();
      if (typeof window.khoMoModalNhapKho === "function") {
        window.khoMoModalNhapKho({ itemCode: sku, spGoiY: sp, triggerEl: btnNhap });
      }
      return;
    }
    const btnKiem = e.target.closest("[data-kho-kiem]");
    if (btnKiem) {
      const sku = btnKiem.dataset.khoKiem;
      const sp = khoState.items.find((x) => x.item_code === sku) || null;
      khoDongMenuBaCham();
      if (typeof window.khoMoModalKiemKe === "function") {
        window.khoMoModalKiemKe({ itemCode: sku, spGoiY: sp, triggerEl: btnKiem });
      }
    }
  });
}

window.khoXoaPhienUi = function khoXoaPhienUi() {
  khoDongMenuBaCham();
  khoState.items = [];
  khoState.total = 0;
  khoState.kpis = null;
  khoState.lenhTreo = [];
  try { sessionStorage.removeItem(KHO_LENH_STORAGE_KEY); } catch { /* bỏ qua */ }
  if (typeof window.khoDongChiTietSku === "function") window.khoDongChiTietSku(false);
  if (typeof window.khoDongTatCaModalPhu === "function") window.khoDongTatCaModalPhu();
  if (typeof window.khoDongModalBienDong === "function") window.khoDongModalBienDong(false);
};

/* ---------------- kết nối kho / ERP (bảo toàn theo Mục 3) ---------------- */

/* Mức của bộ kiểm khác mức của bộ sức khoẻ: ở đây "chan" nghĩa là CHƯA DÙNG
   ĐƯỢC, không phải "đang hỏng". Dùng chung bảng màu nhưng đổi tên cho khớp. */
const ERP_TONE = { tot: "auto", canh_bao: "assist", chan: "halt" };
const ERP_LABEL = { tot: "Đủ", canh_bao: "Cảnh báo", chan: "CHẶN" };

/* Dòng cấu hình ERP gần như không đổi, nhưng đọc nó thì CHẠM VÀO ERP THẬT.
   `loadKho()` nằm trong vòng làm mới 6 giây, nên không có phanh thì mở tab
   Kho rồi đi ăn trưa là 600 lượt gọi ERP mỗi giờ.

   `ep = true` cho lúc người vừa bấm Thử kết nối — họ cần thấy ngay. */
const ERP_CAUHINH_MOI_MS = 60000;
let erpCauHinhLuc = 0;

async function loadErpCauHinh(ep = false) {
  const box = $("#erpcauhinh");
  if (!box) return;
  if (!ep && box.innerHTML.trim()
    && Date.now() - erpCauHinhLuc < ERP_CAUHINH_MOI_MS) return;
  erpCauHinhLuc = Date.now();
  try {
    const d = await api("/erp/suc-khoe");
    const chuaNoi = d.nguon === "tep";
    box.innerHTML = `<div class="row">
      <span class="row__flag row__flag--${chuaNoi ? "assist" : d.mach_mo ? "halt" : "auto"}"></span>
      <div class="row__main">
        <b>Nguồn: ${esc(d.nguon)}</b>
        <span class="row__sub">${chuaNoi
        ? "Đang dùng sản phẩm và kho nhập ở màn Sản phẩm — CHƯA nối ERP. Muốn nối: đặt ERP_LOAI=erpnext hoặc odoo trong .env rồi khởi động lại."
        : (d.mach_mo
          ? "NGẮT MẠCH đang mở — giá và tồn kho đang trả “không biết”"
          : "đang trả lời bình thường")}</span>
      </div>
      <span class="tag tag--${chuaNoi ? "assist" : d.song ? "auto" : "halt"}">${chuaNoi ? "chưa nối" : d.song ? "sống" : "không gọi được"}</span>
    </div>`;
  } catch (e) {
    box.innerHTML = `<p class="empty">Không đọc được cấu hình: ${esc(e.message)}</p>`;
  }
}

$("#erpthu")?.addEventListener("click", async () => {
  const box = $("#erpketqua");
  const btn = $("#erpthu");
  btn.disabled = true;
  /* Nói rõ nó GỌI THẬT. Người bấm cần biết mình đang tiêu hạn mức API của
     cửa hàng, không phải đọc một con số đã lưu sẵn. */
  box.innerHTML = '<p class="empty">Đang gọi thật vào ERP…</p>';
  try {
    const d = await api("/erp/kiem-ket-noi", { method: "POST" });
    const dau = `<div class="row"><span class="row__flag row__flag--${ERP_TONE[d.trang_thai]}"></span>
      <div class="row__main"><b>${d.san_sang ? "SẴN SÀNG đọc" : "CHƯA DÙNG ĐƯỢC"}</b>
      <span class="row__sub">ERP_LOAI=${esc(d.erp_loai)} · đẩy đơn ${d.ghi_don ? "BẬT" : "tắt"}${d.ma_kho ? " · kho " + esc(d.ma_kho) : ""}</span></div></div>`;
    box.innerHTML = dau + d.muc.map((m) => `<div class="row">
        <span class="row__flag row__flag--${ERP_TONE[m.trang_thai] || "plain"}"></span>
        <div class="row__main"><b>${esc(m.ten)}</b>
          <span class="row__sub">${esc(m.ghi_chu)}</span>
          ${m.goi_y ? `<span class="row__sub">└─ ${esc(m.goi_y)}</span>` : ""}</div>
        <span class="row__side">
          ${m.ten === "Bảng giá"
        /* Mục DUY NHẤT máy không tự quyết được. Nút nằm ngay cạnh nó,
           không nằm trong một màn cài đặt nào khác: người vừa đọc dòng
           cảnh báo là người đang có đủ ngữ cảnh để bấm. */
        ? `<button type="button" class="btn btn--sm" data-bg-xacnhan="${m.trang_thai === "tot" ? "go" : "ghi"}">${m.trang_thai === "tot" ? "Gỡ xác nhận" : "Tôi đã kiểm"}</button>`
        : ""}
          <span class="tag tag--${ERP_TONE[m.trang_thai] || "plain"}">${ERP_LABEL[m.trang_thai] || m.trang_thai}</span>
        </span>
      </div>`).join("");
    loadErpCauHinh(true);
  } catch (e) {
    box.innerHTML = `<p class="empty">Không kiểm được: ${esc(e.message)}</p>`;
  } finally {
    btn.disabled = false;
  }
});

if (typeof document !== "undefined") {
  queueMicrotask(() => khoGanSuKien());
}

/* ---------------- WP-CM-05 Phase 3: Module Vận chuyển & Modal Chi tiết Vận đơn dùng chung ---------------- */

const VC_TRANG_THAI_LOC = [
  "cho_doi_soat_van_don",
  "cho_lay_hang",
  "da_ban_giao_hang",
  "dang_giao",
  "giao_thanh_cong",
  "giao_that_bai",
  "dang_hoan",
  "da_hoan",
  "da_huy_van_don",
];

const VC_SU_KIEN_LABEL = {
  waybill_creating: "Đang gửi yêu cầu tạo vận đơn",
  waybill_created: "Đã tạo vận đơn",
  waybill_create_rejected: "Hãng từ chối tạo vận đơn",
  waybill_unknown_timeout: "Quá giờ chờ — chờ đối soát vận đơn",
  waybill_reconciled: "Đã đối soát vận đơn",
  tracking_checked: "Cập nhật hành trình vận đơn",
  waybill_cancel_requested: "Gửi yêu cầu hủy vận đơn",
  waybill_cancelled: "Đã hủy vận đơn",
  waybill_cancel_rejected: "Hãng từ chối hủy vận đơn",
  waybill_cancel_indeterminate: "Chưa rõ kết quả hủy vận đơn",
};

const vcState = {
  q: "",
  kpi: "all", // all | cho_lay_hang | dang_giao_hang | can_xu_ly
  trangThai: [],
  page: 1,
  pageSize: 20,
  total: 0,
  kpis: null,
  items: [],
  dangTai: false,
  loiTai: null,
  searchTimer: null,
  listRequest: 0,
  daGanSuKien: false,
  // Modal chi tiết vận đơn dùng chung
  openOrderId: null,
  detail: null,
  tab: "tong_quan", // tong_quan | hanh_trinh | cod
  detailRequest: 0,
  dangCapNhat: false,
  dangDoiSoat: false,
  quayVe: null,
  modalDaGan: false,
};

let vcPopLocCtrl = null;

function vcCoLoc() {
  return Boolean(vcState.q || vcState.kpi !== "all" || vcState.trangThai.length);
}

function vcTenHang(ma, tenCoSan) {
  if (tenCoSan) return tenCoSan;
  const k = String(ma || "").trim().toLowerCase();
  if (k === "ghn") return "Giao Hàng Nhanh (GHN)";
  if (k === "ghtk") return "Giao Hàng Tiết Kiệm (GHTK)";
  if (k === "mock") return "Hãng vận chuyển mô phỏng (Mock)";
  return k ? k.toUpperCase() : "—";
}

function vcFormatKhoiLuong(gram) {
  const g = Number(gram || 0);
  if (!Number.isFinite(g) || g <= 0) return "Chưa ghi nhận";
  return `${num(g)} g`;
}

function vcVeOTrangThaiCod(item) {
  const yeuCau = Number(item.cod_yeu_cau_thu_ho_vnd || 0);
  const hangBao = item.cod_hang_bao_da_thu_vnd;
  const ttCod = item.trang_thai_doi_soat_cod || "khong_ap_dung";
  if (yeuCau <= 0 && (hangBao == null || Number(hangBao) <= 0)) {
    return '<span class="dh-sub">Không thu hộ</span>';
  }
  const dongPhu = hangBao != null
    ? `Hãng báo: ${esc(vnd0(hangBao))}`
    : esc(DH_DOI_SOAT_COD_LABEL[ttCod] || "Chưa xác nhận COD");
  return `
    <div class="mono"><b>${esc(vnd0(yeuCau))}</b></div>
    <div class="dh-sub">${dongPhu}</div>`;
}

function vcDamBaoPopoverLoc() {
  if (vcPopLocCtrl || typeof window.spTaoFilterPopover !== "function") return vcPopLocCtrl;
  const nut = $("#vcNutLoc");
  const khung = $("#vcPopLoc");
  const dem = $("#vcDemLoc");
  if (!nut || !khung) return null;

  vcPopLocCtrl = window.spTaoFilterPopover({
    nutEl: nut,
    popEl: khung,
    demEl: dem,
    accordion: false,
    layNhom: () => [{
      key: "trang_thai",
      label: "Trạng thái giao hàng",
      options: VC_TRANG_THAI_LOC.map((ma) => ({
        value: ma,
        label: dhNhanTruc("van_chuyen", ma),
      })),
    }],
    layGiaTri: () => ({ trang_thai: vcState.trangThai }),
    onApply: (giaTriMoi) => {
      vcState.trangThai = Array.isArray(giaTriMoi.trang_thai) ? giaTriMoi.trang_thai : [];
      vcState.page = 1;
      loadVanChuyen();
    },
    onReset: () => vcDatLaiBoLoc(),
  });
  return vcPopLocCtrl;
}

function vcDatLaiBoLoc() {
  vcState.q = "";
  vcState.kpi = "all";
  vcState.trangThai = [];
  vcState.page = 1;
  const inp = $("#vcSearch");
  if (inp) inp.value = "";
  vcDamBaoPopoverLoc()?.capNhatHuyHieu({ trang_thai: [] });
  loadVanChuyen();
}

function vcVeKpi(kpis) {
  const el = $("#vcKpi");
  if (!el) return;
  const k = kpis || { tong_van_don: 0, cho_lay_hang: 0, dang_giao_hang: 0, can_xu_ly: 0 };
  const cells = [
    { key: "all", label: "Tổng vận đơn", val: k.tong_van_don, sub: "Trong phạm vi kênh" },
    { key: "cho_lay_hang", label: "Chờ lấy hàng", val: k.cho_lay_hang, sub: "Đã tạo vận đơn" },
    { key: "dang_giao_hang", label: "Đang giao hàng", val: k.dang_giao_hang, sub: "Đã bàn giao / đang giao" },
    { key: "can_xu_ly", label: "Cần xử lý", val: k.can_xu_ly, sub: "Giao lỗi / hoàn / đối soát", warn: Number(k.can_xu_ly || 0) > 0 },
  ];
  el.innerHTML = cells.map((c) => `
    <button type="button" class="readout__cell${vcState.kpi === c.key ? " is-on" : ""}${c.warn ? " is-warn" : ""}" data-vc-kpi="${esc(c.key)}" aria-pressed="${vcState.kpi === c.key}">
      <span class="readout__label">${esc(c.label)}</span>
      <span class="readout__value mono">${num(c.val || 0)}</span>
      <span class="readout__unit">${esc(c.sub)}</span>
    </button>`).join("");
}

function vcVePager() {
  const el = $("#vcPager");
  if (!el) return;
  const totalPages = Math.max(1, Math.ceil(vcState.total / vcState.pageSize));
  if (vcState.total <= vcState.pageSize && vcState.page === 1) {
    el.hidden = true;
    el.innerHTML = "";
    return;
  }
  const from = (vcState.page - 1) * vcState.pageSize + 1;
  const to = Math.min(vcState.total, vcState.page * vcState.pageSize);
  el.hidden = false;
  el.innerHTML = `
    <span class="dh-sub">Hiển thị ${num(from)}–${num(to)} / ${num(vcState.total)} vận đơn</span>
    <div class="dh-pager__nav">
      <button type="button" class="btn btn--sm btn--ghost" data-vc-page="${vcState.page - 1}" ${vcState.page <= 1 ? "disabled" : ""}>← Trước</button>
      <span class="dh-sub mono">Trang ${num(vcState.page)} / ${num(totalPages)}</span>
      <button type="button" class="btn btn--sm btn--ghost" data-vc-page="${vcState.page + 1}" ${vcState.page >= totalPages ? "disabled" : ""}>Sau →</button>
    </div>`;
}

function vcVeDanhSach() {
  const dsEl = $("#vcList");
  const pagerEl = $("#vcPager");
  const resetBtn = $("#vcReset");
  if (resetBtn) resetBtn.hidden = !vcCoLoc();
  if (!dsEl) return;
  dsEl.setAttribute("aria-busy", vcState.dangTai ? "true" : "false");

  if (vcState.dangTai && !vcState.items.length && !vcState.loiTai) {
    dsEl.innerHTML = '<p class="empty" role="status">Đang tải danh sách vận đơn…</p>';
    if (pagerEl) pagerEl.hidden = true;
    return;
  }
  if (vcState.loiTai) {
    dsEl.innerHTML = `
      <div class="dh-empty">
        <p class="empty" role="alert">${esc(vcState.loiTai)}</p>
        <button type="button" class="btn btn--sm" data-vc-tai-lai="1">Thử lại</button>
      </div>`;
    if (pagerEl) pagerEl.hidden = true;
    return;
  }
  if (!vcState.items.length) {
    dsEl.innerHTML = vcCoLoc()
      ? `<div class="dh-empty"><p class="empty">Không có vận đơn nào khớp điều kiện tìm kiếm hoặc trạng thái đã chọn.</p><button type="button" class="btn btn--sm" data-vc-xoa-loc="1">Đặt lại bộ lọc</button></div>`
      : '<div class="dh-empty"><p class="empty">Chưa có vận đơn nào được tạo trong phạm vi kênh được phân quyền.</p></div>';
    if (pagerEl) pagerEl.hidden = true;
    return;
  }

  const coTaoVd = coQuyen("van_chuyen.tao");
  const coXemDon = coQuyen("don.doc");
  const rowsHtml = vcState.items.map((v) => {
    const canXuLy = ["cho_doi_soat_van_don", "giao_that_bai", "dang_hoan", "da_hoan"].includes(v.trang_thai_van_chuyen) || v.can_reconcile;
    const rowCls = canXuLy ? "is-warn" : "";
    const wbSt = v.waybill_request?.status;
    return `
      <tr class="dh-tr ${rowCls}${vcState.openOrderId === v.order_id ? " is-on" : ""}" data-vc-row="${esc(v.order_id)}">
        <td class="dh-ma">
          <button type="button" class="nk-act-btn mono" data-vc-xem="${esc(v.order_id)}">${esc(v.ma_van_don || "Chưa có mã")}</button>
          ${wbSt && wbSt !== "confirmed" && wbSt !== "reconciled" ? `<div class="dh-sub">${esc(VAN_DON_YEU_CAU_LABEL[wbSt] || wbSt)}</div>` : ""}
        </td>
        <td class="dh-ma">
          ${coXemDon
            ? `<button type="button" class="nk-dt nk-dt--mo mono" data-vc-mo-don="${esc(v.order_id)}">${esc(v.ma_don)}</button>`
            : `<span class="mono">${esc(v.ma_don)}</span>`}
          ${v.erp_ma_don ? `<div class="dh-sub mono">${esc(v.erp_ma_don)}</div>` : ""}
        </td>
        <td>
          <div class="dh-khach">${esc(v.khach_ten || "Khách hàng")}</div>
          <div class="dh-sub mono">${esc(v.khach_sdt || "—")}</div>
        </td>
        <td>
          <div><b>${esc(vcTenHang(v.don_vi_van_chuyen, v.ten_hang))}</b></div>
        </td>
        <td>
          ${dhTheTruc("van_chuyen", v.trang_thai_van_chuyen)}
          ${v.trang_thai_giao_hang ? `<div class="dh-sub">${esc(dhCapFirst(NHAN_GIAO[v.trang_thai_giao_hang] || v.trang_thai_giao_hang))}</div>` : ""}
        </td>
        <td class="is-num dh-money">${vcVeOTrangThaiCod(v)}</td>
        <td class="dh-time">
          <div>${esc(typeof clock === "function" ? clock(v.cap_nhat_gan_nhat) : dhFullTime(v.cap_nhat_gan_nhat))}</div>
          <div class="dh-sub">${esc(dhFullTime(v.cap_nhat_gan_nhat))}</div>
        </td>
        <td class="is-act kho-act-col">
          <div class="kho-act-wrap">
            <button type="button" class="btn btn--sm btn--ghost" data-vc-xem="${esc(v.order_id)}">Chi tiết</button>
            ${v.can_reconcile && coTaoVd ? `<button type="button" class="btn btn--sm" data-vc-doi-soat="${esc(v.order_id)}">Đối soát</button>` : ""}
          </div>
        </td>
      </tr>`;
  }).join("");

  const cardsHtml = vcState.items.map((v) => `
    <article class="dh-card${v.can_reconcile ? " is-warn" : ""}" data-vc-card="${esc(v.order_id)}">
      <div class="dh-card__top">
        <div>
          <b class="mono">${esc(v.ma_van_don || "Chưa có mã vận đơn")}</b>
          <div class="dh-sub mono">${esc(v.ma_don)} · ${esc(vcTenHang(v.don_vi_van_chuyen, v.ten_hang))}</div>
        </div>
        ${dhTheTruc("van_chuyen", v.trang_thai_van_chuyen)}
      </div>
      <div class="dh-card__mid">
        <span><b>${esc(v.khach_ten || "Khách hàng")}</b> · <span class="mono">${esc(v.khach_sdt || "—")}</span></span>
        <span class="mono">${Number(v.cod_yeu_cau_thu_ho_vnd || 0) > 0 ? `COD ${esc(vnd0(v.cod_yeu_cau_thu_ho_vnd))}` : "Không COD"}</span>
      </div>
      <div class="dh-card__meta">
        <span>Cập nhật: ${esc(dhFullTime(v.cap_nhat_gan_nhat))}</span>
      </div>
      <div class="dh-card__bot kho-card__bot">
        <button type="button" class="btn btn--sm btn--ghost" data-vc-xem="${esc(v.order_id)}">Chi tiết</button>
        ${coXemDon ? `<button type="button" class="btn btn--sm btn--ghost" data-vc-mo-don="${esc(v.order_id)}">Xem đơn hàng</button>` : ""}
        ${v.can_reconcile && coTaoVd ? `<button type="button" class="btn btn--sm" data-vc-doi-soat="${esc(v.order_id)}">Đối soát</button>` : ""}
      </div>
    </article>`).join("");

  dsEl.innerHTML = `
    <div class="dh-table-wrap">
      <table class="dh-table">
        <thead>
          <tr>
            <th>Mã vận đơn</th>
            <th>Đơn hàng</th>
            <th>Khách hàng</th>
            <th>Hãng vận chuyển</th>
            <th>Trạng thái</th>
            <th class="is-num">COD</th>
            <th>Cập nhật gần nhất</th>
            <th class="is-act">Thao tác</th>
          </tr>
        </thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    </div>
    <div class="dh-cards">${cardsHtml}</div>`;
  vcVePager();
}

async function loadVanChuyen(opts = {}) {
  if (!coQuyen("van_chuyen.doc")) return;
  vcGanSuKien();
  const seq = ++vcState.listRequest;
  if (!opts.imLang) {
    vcState.dangTai = true;
    vcVeDanhSach();
  }
  const p = new URLSearchParams();
  p.set("limit", String(vcState.pageSize));
  p.set("offset", String((vcState.page - 1) * vcState.pageSize));
  if (vcState.q) p.set("q", vcState.q);
  if (vcState.kpi && vcState.kpi !== "all") p.set("kpi", vcState.kpi);
  for (const st of vcState.trangThai) p.append("trang_thai", st);

  try {
    const data = await api(`/don-hang-thuong-mai/van-chuyen?${p.toString()}`);
    if (seq !== vcState.listRequest) return;
    vcState.dangTai = false;
    vcState.loiTai = null;
    vcState.items = data.items || [];
    vcState.total = Number(data.total || 0);
    vcState.kpis = data.kpis || null;

    const cBadge = $("#c-vanchuyen");
    if (cBadge) cBadge.textContent = (vcState.kpis && vcState.kpis.can_xu_ly) ? String(vcState.kpis.can_xu_ly) : "";
    const sum = $("#vcSummary");
    if (sum) {
      sum.textContent = vcCoLoc()
        ? `${num(vcState.total)} vận đơn khớp điều kiện lọc`
        : "Theo dõi vận đơn, hành trình giao hàng và đối soát COD";
    }
    vcDamBaoPopoverLoc()?.capNhatHuyHieu({ trang_thai: vcState.trangThai });
    vcVeKpi(vcState.kpis);
    vcVeDanhSach();
  } catch (err) {
    if (seq !== vcState.listRequest) return;
    vcState.dangTai = false;
    vcState.loiTai = err?.message || "Không tải được danh sách vận đơn.";
    vcVeKpi(vcState.kpis);
    vcVeDanhSach();
  }
}

/* ---------------- Modal Chi tiết vận đơn 3 tab (dùng chung) ---------------- */

function vcMoModalDom() {
  const modal = $("#waybillDetail");
  if (!modal) return null;
  modal.hidden = false;
  if (typeof window.spMoModalLop === "function") {
    window.spMoModalLop(modal, { triggerEl: vcState.quayVe || null });
  } else {
    modal.classList.remove("is-off");
  }
  return modal;
}

window.vcDongChiTietVanDon = function (tuyChon = {}) {
  const coMo = Boolean(vcState.openOrderId);
  vcState.openOrderId = null;
  vcState.detail = null;
  vcState.dangCapNhat = false;
  vcState.dangDoiSoat = false;
  const modal = $("#waybillDetail");
  if (modal) {
    if (typeof window.spDongModalLop === "function") {
      window.spDongModalLop(modal, !(tuyChon && tuyChon.khongFocus));
    } else {
      modal.classList.add("is-off");
    }
    modal.hidden = true;
    modal.innerHTML = "";
  }
  $$("#vcList .dh-tr.is-on").forEach((r) => r.classList.remove("is-on"));
  if (coMo && state.view === "vanchuyen" && (!tuyChon || tuyChon.lichSu !== "none") && typeof _dongBoUrl === "function") {
    _dongBoUrl("push");
  }
};

function vcVeTabTongQuan(d) {
  const rec = d.receiver_info || {};
  const ho = d.handoff || {};
  const wbRec = d.waybill_request || null;
  return `
    <div class="dh-ct-luoi">
      <div class="dh-ct-cot">
        <section class="dh-ct-khoi">
          <div class="dh-ct-khoi__dau">
            <h4 class="dh-ct-khoi__tieu-de">Thông tin vận đơn</h4>
            ${dhTheTruc("van_chuyen", d.trang_thai_van_chuyen)}
          </div>
          <div class="dh-tien-bang dh-tien-bang--kv">
            <div class="dh-tien-dong"><span>Hãng vận chuyển</span><b>${esc(vcTenHang(d.don_vi_van_chuyen, d.ten_hang))}</b></div>
            <div class="dh-tien-dong"><span>Mã vận đơn</span>${d.ma_van_don ? `<b class="mono">${esc(d.ma_van_don)}</b>` : "<span>Chưa có mã vận đơn</span>"}</div>
            <div class="dh-tien-dong"><span>Đơn hàng liên kết</span><span class="mono"><b>${esc(d.ma_don)}</b>${d.erp_ma_don ? ` · ${esc(d.erp_ma_don)}` : ""}</span></div>
            <div class="dh-tien-dong"><span>Trạng thái hãng báo</span><span>${d.trang_thai_giao_hang ? esc(dhCapFirst(NHAN_GIAO[d.trang_thai_giao_hang] || d.trang_thai_giao_hang)) : "—"}</span></div>
            <div class="dh-tien-dong"><span>Thời gian dự kiến giao</span><span>${d.ngay_du_kien_giao ? esc(dhFullTime(d.ngay_du_kien_giao)) : "Chưa có thông tin từ hãng"}</span></div>
            <div class="dh-tien-dong"><span>Cập nhật gần nhất</span><span>${esc(dhFullTime(d.cap_nhat_van_chuyen_luc))}</span></div>
            ${wbRec ? `<div class="dh-tien-dong"><span>Trạng thái yêu cầu vận đơn</span><span>${esc(VAN_DON_YEU_CAU_LABEL[wbRec.trang_thai || wbRec.status] || wbRec.trang_thai || wbRec.status)}${wbRec.loi_cuoi || wbRec.last_error ? ` · ${esc(wbRec.loi_cuoi || wbRec.last_error)}` : ""}</span></div>` : ""}
          </div>
        </section>

        <section class="dh-ct-khoi">
          <h4 class="dh-ct-khoi__tieu-de">Phí vận chuyển &amp; Khối lượng</h4>
          <div class="dh-tien-bang dh-tien-bang--kv">
            <div class="dh-tien-dong"><span>Phí vận chuyển trên đơn</span><b class="mono">${esc(vnd0(d.phi_van_chuyen_don_vnd))}</b></div>
            <div class="dh-tien-dong"><span>Giảm phí vận chuyển</span><b class="mono">${Number(d.giam_phi_van_chuyen_vnd || 0) > 0 ? `-${esc(vnd0(d.giam_phi_van_chuyen_vnd))}` : "0đ"}</b></div>
            <div class="dh-tien-dong"><span>Phí vận chuyển thực thu</span><b class="mono">${esc(vnd0(d.phi_van_chuyen_thuc_thu_vnd ?? d.phi_van_chuyen_don_vnd))}</b></div>
            <div class="dh-tien-dong"><span>Khối lượng kiện hàng</span><b class="mono">${esc(vcFormatKhoiLuong(d.khoi_luong_gram))}</b></div>
          </div>
        </section>
      </div>

      <div class="dh-ct-cot">
        <section class="dh-ct-khoi">
          <h4 class="dh-ct-khoi__tieu-de">Thông tin giao nhận</h4>
          <div class="dh-tien-bang dh-tien-bang--kv">
            <div class="dh-tien-dong"><span>Người nhận</span><b>${esc(rec.receiver_name || "—")}</b></div>
            <div class="dh-tien-dong"><span>Số điện thoại</span><span class="mono">${esc(rec.receiver_phone || "—")}</span></div>
            <div class="dh-tien-dong"><span>Địa chỉ giao hàng</span><span>${esc(rec.shipping_address || "—")}</span></div>
            <div class="dh-tien-dong"><span>Ghi chú giao hàng</span><span>${esc(rec.shipping_note || "Không có ghi chú.")}</span></div>
          </div>
        </section>

        <section class="dh-ct-khoi">
          <h4 class="dh-ct-khoi__tieu-de">Bàn giao &amp; Xuất kho</h4>
          <div class="dh-tien-bang dh-tien-bang--kv">
            <div class="dh-tien-dong"><span>Trạng thái lấy hàng</span><span>${d.van_don_da_lay_hang ? "Đã bàn giao / hãng đã lấy hàng" : "Chưa lấy hàng"}</span></div>
            <div class="dh-tien-dong"><span>Phiếu xuất kho (DN)</span>${ho.erp_delivery_note ? `<b class="mono">${esc(ho.erp_delivery_note)}</b>` : "<span>Chưa xuất kho</span>"}</div>
            <div class="dh-tien-dong"><span>Bằng chứng bàn giao</span><span>${ho.evidence_ref ? `<code>${esc(ho.evidence_ref)}</code> (${esc(ho.verified_by || "—")} · ${esc(dhFullTime(ho.verified_at))})` : "Chưa ghi nhận"}</span></div>
          </div>
        </section>
      </div>
    </div>`;
}

function vcVeTabHanhTrinh(d) {
  const timeline = Array.isArray(d.tracking_timeline) ? d.tracking_timeline : [];
  const events = Array.isArray(d.events) ? d.events : [];
  const tlHtml = timeline.length ? `
    <ol class="dh-timeline">
      ${timeline.map((b) => `
        <li>
          <b>${esc(NHAN_GIAO[b.internal_status || b.status] ? dhCapFirst(NHAN_GIAO[b.internal_status || b.status]) : (b.status || "Cập nhật"))}</b>
          <time>${esc(dhFullTime(b.time))}</time>
          ${b.location ? `<div class="dh-sub">Vị trí: ${esc(b.location)}</div>` : ""}
          ${b.description ? `<div class="dh-sub">${esc(b.description)}</div>` : ""}
        </li>`).join("")}
    </ol>` : '<p class="empty">Chưa có mốc hành trình từ hãng vận chuyển.</p>';

  const evHtml = events.length ? `
    <div class="bang-cuon">
      <table class="bang">
        <thead>
          <tr>
            <th>Thời gian</th>
            <th>Sự kiện</th>
            <th>Trạng thái hãng</th>
            <th>Mô tả</th>
            <th>Nguồn</th>
          </tr>
        </thead>
        <tbody>
          ${events.map((ev) => `
            <tr>
              <td>${esc(dhFullTime(ev.occurred_at))}</td>
              <td><b>${esc(VC_SU_KIEN_LABEL[ev.event_type] || ev.event_type)}</b></td>
              <td class="mono">${esc(ev.carrier_status || ev.internal_status || "—")}</td>
              <td>${esc(ev.description || "—")}</td>
              <td class="mono">${esc(ev.actor || "system")}</td>
            </tr>`).join("")}
        </tbody>
      </table>
    </div>` : '<p class="empty">Chưa có bản ghi sự kiện vận chuyển nội bộ.</p>';

  return `
    <div class="dh-ct-cot">
      <section class="dh-ct-khoi">
        <div class="dh-ct-khoi__dau">
          <h4 class="dh-ct-khoi__tieu-de">Hành trình vận chuyển</h4>
          <span class="dh-sub">${num(timeline.length)} mốc</span>
        </div>
        ${tlHtml}
      </section>
      <section class="dh-ct-khoi">
        <div class="dh-ct-khoi__dau">
          <h4 class="dh-ct-khoi__tieu-de">Lịch sử sự kiện hệ thống</h4>
          <span class="dh-sub">${num(events.length)} sự kiện</span>
        </div>
        ${evHtml}
      </section>
    </div>`;
}

function vcVeTabCod(d) {
  const cod = d.cod || {};
  const hangBao = cod.cod_hang_bao_da_thu_vnd;
  const ttCod = cod.trang_thai_doi_soat_cod || "khong_ap_dung";
  return `
    <div class="dh-ct-cot">
      <section class="dh-ct-khoi">
        <div class="dh-ct-khoi__dau">
          <h4 class="dh-ct-khoi__tieu-de">Đối soát thu hộ COD</h4>
          ${dhTheTruc("thanh_toan", cod.trang_thai_thanh_toan || "chua_thanh_toan")}
        </div>
        <div class="dh-tien-bang">
          <div class="dh-tien-dong"><span>1. Số tiền yêu cầu thu hộ</span><b class="mono">${esc(vnd0(cod.cod_yeu_cau_thu_ho_vnd ?? d.thu_ho_cod_vnd))}</b></div>
          <div class="dh-tien-dong"><span>2. Số tiền hãng xác nhận đã thu</span>${hangBao != null ? `<b class="mono">${esc(vnd0(hangBao))}</b>` : "<b>Chưa có xác nhận từ hãng</b>"}</div>
          <div class="dh-tien-dong dh-tien-dong--tong"><span>3. Số tiền doanh nghiệp thực nhận</span><span class="mono">${esc(vnd0(cod.actual_received_vnd || 0))}</span></div>
          <div class="dh-tien-dong"><span>4. Trạng thái đối soát COD</span><b>${esc(DH_DOI_SOAT_COD_LABEL[ttCod] || ttCod)}</b></div>
        </div>
        <p class="dh-sub">Hãng báo giao thành công hoặc xác nhận thu hộ COD không tự động đánh dấu đơn đã thanh toán; tiền doanh nghiệp thực nhận chỉ ghi nhận qua sổ thanh toán đơn hàng.</p>
      </section>
    </div>`;
}

function vcVeModalChiTiet(d) {
  const modal = vcMoModalDom();
  if (!modal || !d) return;
  const tab = ["tong_quan", "hanh_trinh", "cod"].includes(vcState.tab) ? vcState.tab : "tong_quan";
  vcState.tab = tab;
  const thanHtml = tab === "hanh_trinh"
    ? vcVeTabHanhTrinh(d)
    : (tab === "cod" ? vcVeTabCod(d) : vcVeTabTongQuan(d));
  const coXemDon = coQuyen("don.doc");
  const coDocVd = coQuyen("van_chuyen.doc");
  const coTaoVd = coQuyen("van_chuyen.tao");

  modal.innerHTML = `
    <div class="cong__form">
      <div class="sp-modal__dau">
        <div>
          <div class="dh-chan-nhom">
            <h2 class="sp-modal__tieu-de mono" id="waybillDetailTitle" tabindex="-1">${esc(d.ma_van_don || d.ma_don)}</h2>
            ${dhTheTruc("van_chuyen", d.trang_thai_van_chuyen)}
          </div>
          <p class="sp-modal__phu">
            ${esc(vcTenHang(d.don_vi_van_chuyen, d.ten_hang))} · Đơn hàng <b class="mono">${esc(d.ma_don)}</b>
            ${d.cap_nhat_van_chuyen_luc ? ` · Cập nhật ${esc(dhFullTime(d.cap_nhat_van_chuyen_luc))}` : ""}
          </p>
        </div>
        <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-vc-dong="1" aria-label="Đóng chi tiết vận đơn">✕</button>
      </div>

      <div class="kho-ct-tabs" role="tablist" aria-label="Chi tiết vận đơn">
        <button type="button" role="tab" class="kho-ct-tab dh-tab${tab === "tong_quan" ? " is-on" : ""}" data-vc-tab="tong_quan" aria-selected="${tab === "tong_quan"}">Tổng quan</button>
        <button type="button" role="tab" class="kho-ct-tab dh-tab${tab === "hanh_trinh" ? " is-on" : ""}" data-vc-tab="hanh_trinh" aria-selected="${tab === "hanh_trinh"}">Hành trình (${num((d.tracking_timeline || []).length)})</button>
        <button type="button" role="tab" class="kho-ct-tab dh-tab${tab === "cod" ? " is-on" : ""}" data-vc-tab="cod" aria-selected="${tab === "cod"}">Thu hộ COD</button>
      </div>

      <div class="sp-modal__than">${thanHtml}</div>

      <div class="sp-modal__chan">
        <div class="dh-chan-trai-phai">
          <div class="dh-chan-nhom">
            ${coXemDon ? `<button type="button" class="btn btn--sm btn--ghost" data-vc-ct-xem-don="${esc(d.order_id)}">Xem đơn hàng</button>` : ""}
          </div>
          <div class="dh-chan-nhom">
            <button type="button" class="btn btn--sm btn--ghost" data-vc-dong="1">Đóng</button>
            ${d.can_reconcile && coTaoVd ? `<button type="button" class="btn btn--sm" data-vc-ct-doi-soat="${esc(d.order_id)}" ${vcState.dangDoiSoat ? "disabled" : ""}>${vcState.dangDoiSoat ? "Đang đối soát…" : "Đối soát vận đơn"}</button>` : ""}
            ${coDocVd && d.ma_van_don ? `<button type="button" class="btn btn--sm btn--primary" data-vc-ct-cap-nhat="${esc(d.order_id)}" ${vcState.dangCapNhat ? "disabled" : ""}>${vcState.dangCapNhat ? "Đang cập nhật…" : "Cập nhật trạng thái"}</button>` : ""}
          </div>
        </div>
      </div>
    </div>`;
}

window.vcMoChiTietVanDon = async function (orderId, tuyChon = {}) {
  if (!orderId || !coQuyen("van_chuyen.doc")) {
    toast("Bạn không có quyền xem chi tiết vận đơn (van_chuyen.doc).", true);
    return;
  }
  vcGanSuKienModal();
  const truocId = vcState.openOrderId;
  vcState.openOrderId = String(orderId);
  if (tuyChon.tab && ["tong_quan", "hanh_trinh", "cod"].includes(tuyChon.tab)) {
    vcState.tab = tuyChon.tab;
  } else if (truocId !== String(orderId)) {
    vcState.tab = "tong_quan";
  }
  if (tuyChon.triggerEl) vcState.quayVe = tuyChon.triggerEl;
  $$("#vcList .dh-tr").forEach((r) => r.classList.toggle("is-on", r.dataset.vcRow === String(orderId)));

  const req = ++vcState.detailRequest;
  const modal = vcMoModalDom();
  if (modal && !tuyChon.imLang) {
    modal.innerHTML = `
      <div class="cong__form">
        <div class="sp-modal__dau">
          <div><h2 class="sp-modal__tieu-de" id="waybillDetailTitle" tabindex="-1">Đang tải chi tiết vận đơn…</h2></div>
          <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-vc-dong="1" aria-label="Đóng">✕</button>
        </div>
        <div class="sp-modal__than"><p class="empty" role="status">Đang tải thông tin vận đơn…</p></div>
        <div class="sp-modal__chan"><button type="button" class="btn btn--sm btn--ghost" data-vc-dong="1">Đóng</button></div>
      </div>`;
  }

  try {
    const qs = tuyChon.refresh ? "?refresh=true" : "";
    const data = await api(`/don-hang-thuong-mai/${encodeURIComponent(orderId)}/van-chuyen${qs}`);
    if (req !== vcState.detailRequest || vcState.openOrderId !== String(orderId)) return;
    vcState.detail = data;
    vcVeModalChiTiet(data);
    if (state.view === "vanchuyen" && tuyChon.lichSu !== "none" && truocId !== String(orderId) && typeof _dongBoUrl === "function") {
      _dongBoUrl("push");
    }
    $("#waybillDetailTitle")?.focus({ preventScroll: true });
    if (tuyChon.refresh) {
      toast("Đã cập nhật trạng thái vận đơn mới nhất.");
      if (state.view === "vanchuyen") loadVanChuyen({ imLang: true });
      if (typeof dhState !== "undefined" && dhState.openId === String(orderId) && typeof dhTaiChiTiet === "function") {
        dhTaiChiTiet(orderId, false, { lichSu: "none", imLang: true });
      }
    }
  } catch (err) {
    if (req !== vcState.detailRequest) return;
    if (modal) {
      modal.innerHTML = `
        <div class="cong__form">
          <div class="sp-modal__dau">
            <div><h2 class="sp-modal__tieu-de" id="waybillDetailTitle" tabindex="-1">Không tải được chi tiết vận đơn</h2></div>
            <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-vc-dong="1" aria-label="Đóng">✕</button>
          </div>
          <div class="sp-modal__than"><p class="empty" role="alert">${esc(err?.message || "Lỗi kết nối")}</p></div>
          <div class="sp-modal__chan">
            <button type="button" class="btn btn--sm btn--ghost" data-vc-dong="1">Đóng</button>
            <button type="button" class="btn btn--sm btn--primary" data-vc-thu-lai="${esc(orderId)}">Thử lại</button>
          </div>
        </div>`;
    }
  }
};

async function vcThucThiDoiSoat(orderId) {
  if (!orderId || !coQuyen("van_chuyen.tao") || vcState.dangDoiSoat) return;
  vcState.dangDoiSoat = true;
  if (vcState.detail) vcVeModalChiTiet(vcState.detail);
  try {
    const r = await api(`/don-hang-thuong-mai/${encodeURIComponent(orderId)}/van-chuyen/doi-soat`, { method: "POST" });
    toast(r?.thong_diep || r?.note || "Đã gửi yêu cầu đối soát vận đơn.");
    if (state.view === "vanchuyen") await loadVanChuyen({ imLang: true });
    if (vcState.openOrderId === String(orderId)) {
      await window.vcMoChiTietVanDon(orderId, { imLang: true, lichSu: "none" });
    }
    if (typeof dhState !== "undefined" && dhState.openId === String(orderId) && typeof dhTaiChiTiet === "function") {
      await dhTaiChiTiet(orderId, false, { lichSu: "none", imLang: true });
    }
  } catch (err) {
    toast(err?.message || "Không thể đối soát vận đơn.", true);
  } finally {
    vcState.dangDoiSoat = false;
    if (vcState.detail && vcState.openOrderId === String(orderId)) vcVeModalChiTiet(vcState.detail);
  }
}

function vcMoDonTuVanDon(orderId) {
  if (!orderId || !coQuyen("don.doc")) return;
  window.vcDongChiTietVanDon({ lichSu: "none", khongFocus: true });
  if (state.view !== "donhang") doiMan("donhang", undefined, false);
  if (typeof dhTaiChiTiet === "function") dhTaiChiTiet(orderId, true);
}

function vcGanSuKienModal() {
  if (vcState.modalDaGan) return;
  const modal = $("#waybillDetail");
  if (!modal) return;
  vcState.modalDaGan = true;

  modal.addEventListener("click", async (e) => {
    if (e.target === modal || e.target.closest("[data-vc-dong]")) {
      window.vcDongChiTietVanDon();
      return;
    }
    const tabBtn = e.target.closest("[data-vc-tab]");
    if (tabBtn && vcState.detail) {
      vcState.tab = tabBtn.dataset.vcTab || "tong_quan";
      vcVeModalChiTiet(vcState.detail);
      return;
    }
    const retryBtn = e.target.closest("[data-vc-thu-lai]");
    if (retryBtn) {
      window.vcMoChiTietVanDon(retryBtn.dataset.vcThuLai, { lichSu: "none" });
      return;
    }
    const btnXemDon = e.target.closest("[data-vc-ct-xem-don]");
    if (btnXemDon) {
      vcMoDonTuVanDon(btnXemDon.dataset.vcCtXemDon);
      return;
    }
    const btnCapNhat = e.target.closest("[data-vc-ct-cap-nhat]");
    if (btnCapNhat && !vcState.dangCapNhat) {
      vcState.dangCapNhat = true;
      if (vcState.detail) vcVeModalChiTiet(vcState.detail);
      try {
        await window.vcMoChiTietVanDon(btnCapNhat.dataset.vcCtCapNhat, { refresh: true, imLang: true, lichSu: "none" });
      } finally {
        vcState.dangCapNhat = false;
        if (vcState.detail) vcVeModalChiTiet(vcState.detail);
      }
      return;
    }
    const btnDoiSoat = e.target.closest("[data-vc-ct-doi-soat]");
    if (btnDoiSoat) {
      vcThucThiDoiSoat(btnDoiSoat.dataset.vcCtDoiSoat);
    }
  });

  document.addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape" || !vcState.openOrderId) return;
    if (typeof hoiDangMo !== "undefined" && hoiDangMo) return;
    ev.preventDefault();
    ev.stopImmediatePropagation();
    window.vcDongChiTietVanDon();
  });
}

function vcGanSuKien() {
  vcGanSuKienModal();
  if (vcState.daGanSuKien) {
    vcDamBaoPopoverLoc();
    return;
  }
  const view = $('.view[data-view="vanchuyen"]');
  if (!view) return;
  vcState.daGanSuKien = true;
  vcDamBaoPopoverLoc();

  $("#vcSearch", view)?.addEventListener("input", (e) => {
    clearTimeout(vcState.searchTimer);
    const val = e.target.value || "";
    vcState.searchTimer = setTimeout(() => {
      vcState.q = val.trim();
      vcState.page = 1;
      loadVanChuyen();
    }, 240);
  });

  $("#vcReset", view)?.addEventListener("click", () => vcDatLaiBoLoc());
  $("#vcRefresh", view)?.addEventListener("click", () => loadVanChuyen());

  view.addEventListener("click", (e) => {
    const kpiBtn = e.target.closest("[data-vc-kpi]");
    if (kpiBtn) {
      const ma = kpiBtn.dataset.vcKpi || "all";
      vcState.kpi = (vcState.kpi === ma && ma !== "all") ? "all" : ma;
      vcState.page = 1;
      loadVanChuyen();
      return;
    }
    if (e.target.closest("[data-vc-tai-lai]")) {
      loadVanChuyen();
      return;
    }
    if (e.target.closest("[data-vc-xoa-loc]")) {
      vcDatLaiBoLoc();
      return;
    }
    const pageBtn = e.target.closest("[data-vc-page]");
    if (pageBtn && !pageBtn.disabled) {
      const p = Number(pageBtn.dataset.vcPage);
      if (Number.isFinite(p) && p >= 1 && p !== vcState.page) {
        vcState.page = p;
        loadVanChuyen();
      }
      return;
    }
    const btnMoDon = e.target.closest("[data-vc-mo-don]");
    if (btnMoDon) {
      vcMoDonTuVanDon(btnMoDon.dataset.vcMoDon);
      return;
    }
    const btnDoiSoat = e.target.closest("[data-vc-doi-soat]");
    if (btnDoiSoat) {
      vcThucThiDoiSoat(btnDoiSoat.dataset.vcDoiSoat);
      return;
    }
    const btnXem = e.target.closest("[data-vc-xem]");
    if (btnXem) {
      window.vcMoChiTietVanDon(btnXem.dataset.vcXem, { triggerEl: btnXem });
      return;
    }
    const card = e.target.closest("[data-vc-card]");
    if (card && !e.target.closest("button, a, input")) {
      window.vcMoChiTietVanDon(card.dataset.vcCard);
      return;
    }
    const row = e.target.closest("[data-vc-row]");
    if (row && !e.target.closest("button, a, input")) {
      window.vcMoChiTietVanDon(row.dataset.vcRow);
    }
  });
}

window.vcThucThiDoiSoat = vcThucThiDoiSoat;
queueMicrotask(() => vcGanSuKien());

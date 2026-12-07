/* ---------------- WP-CM-08 GĐ2: Chi tiết tồn kho 3 tab (Mục 4.2) & Xử lý / Mở khóa tồn (Mục 4.5) ---------------- */

(function () {
  const ctState = {
    mo: false,
    itemCode: "",
    tab: "tong_quan",
    dangTai: false,
    loi: null,
    duLieu: null,
    reqSeq: 0,
    cuonHold: false,
    moKhoa: {
      mo: false,
      idempotencyKey: "",
      dangGui: false,
      loi: "",
      canKiemKeLai: false,
    },
  };

  let modalCtEl = null;
  let modalMkEl = null;

  function khoMoDonHangTuKho(orderId, maDon) {
    if (!coQuyen("don.doc")) return;
    dongModalMoKhoa(false);
    dongModalChiTiet(false);
    if (typeof dhState !== "undefined") {
      dhState.q = maDon || "";
      dhState.status = "all";
      dhState.page = 1;
      const oTimDon = $("#orderSearch");
      if (oTimDon && maDon) oTimDon.value = maDon;
    }
    doiMan("donhang");
    if (orderId && typeof dhTaiChiTiet === "function") {
      dhTaiChiTiet(orderId, true);
    }
  }

  function damBaoModalChiTiet() {
    if (modalCtEl) return modalCtEl;
    const div = document.createElement("div");
    div.id = "khoModalChiTiet";
    div.className = "cong cong--hop sp-modal-hop sp-modal-hop--kho-lon is-off";
    div.setAttribute("role", "dialog");
    div.setAttribute("aria-modal", "true");
    div.setAttribute("aria-label", "Chi tiết tồn kho sản phẩm");
    document.body.append(div);
    modalCtEl = div;

    div.addEventListener("click", (e) => {
      if (e.target === div || e.target.closest("[data-kho-ct-dong]")) {
        dongModalChiTiet(true);
        return;
      }
      const btnTab = e.target.closest("[data-kho-ct-tab]");
      if (btnTab) {
        ctState.tab = btnTab.dataset.khoCtTab || "tong_quan";
        veModalChiTiet();
        return;
      }
      if (e.target.closest("[data-kho-ct-tai-lai]")) {
        if (ctState.itemCode) taiChiTietSku(ctState.itemCode);
        return;
      }
      if (e.target.closest("[data-kho-ct-cuon-hold]")) {
        ctState.tab = "tong_quan";
        veModalChiTiet();
        setTimeout(() => div.querySelector(".kho-hold-khung")?.scrollIntoView({ behavior: "smooth", block: "nearest" }), 20);
        return;
      }
      const btnNhap = e.target.closest("[data-kho-ct-nhap]");
      if (btnNhap && ctState.duLieu) {
        const spGoiY = taoSpGoiYTuChiTiet(ctState.duLieu);
        if (typeof window.khoMoModalNhapKho === "function") {
          window.khoMoModalNhapKho({ itemCode: ctState.itemCode, spGoiY, triggerEl: btnNhap });
        }
        return;
      }
      const btnKiem = e.target.closest("[data-kho-ct-kiem]");
      if (btnKiem && ctState.duLieu) {
        const spGoiY = taoSpGoiYTuChiTiet(ctState.duLieu);
        if (typeof window.khoMoModalKiemKe === "function") {
          window.khoMoModalKiemKe({ itemCode: ctState.itemCode, spGoiY, triggerEl: btnKiem });
        }
        return;
      }
      const btnMoKhoa = e.target.closest("[data-kho-ct-mo-khoa]");
      if (btnMoKhoa && ctState.duLieu) {
        moModalMoKhoa(btnMoKhoa);
        return;
      }
      const btnXemSo = e.target.closest("[data-kho-ct-xem-so]");
      if (btnXemSo) {
        const sku = btnXemSo.dataset.khoCtXemSo || ctState.itemCode;
        dongModalChiTiet(false);
        if (typeof window.khoLocBienDongTheoSku === "function") {
          window.khoLocBienDongTheoSku(sku);
        }
        return;
      }
      const btnDon = e.target.closest("[data-kho-mo-don]");
      if (btnDon) {
        khoMoDonHangTuKho(btnDon.dataset.khoMoDonId || "", btnDon.dataset.khoMoDon || "");
      }
    });

    return div;
  }

  function taoSpGoiYTuChiTiet(d) {
    if (!d || !d.item) return null;
    const it = d.item;
    const st = d.main_warehouse_stock || {};
    const coGiaVon = st.valuation_rate != null && Number(st.valuation_rate) > 0;
    return {
      item_code: it.item_code,
      item_name: it.item_name,
      item_group: it.item_group,
      stock_uom: it.stock_uom,
      image: it.image,
      co_gia: it.co_gia,
      gia_ban_vnd: it.gia_ban_vnd,
      co_bin: Boolean(st.co_bin),
      actual_qty: Number(st.actual_qty || 0),
      reserved_stock: Number(st.reserved_stock || 0),
      available_for_sale: Number(st.available_for_sale || 0),
      hold_active: Boolean(st.hold_active),
      co_gia_von_can_cu: coGiaVon,
      gia_von_tham_chieu: coGiaVon ? Number(st.valuation_rate) : null,
    };
  }

  function dongModalChiTiet(traFocus = true) {
    if (!ctState.mo && (!modalCtEl || modalCtEl.classList.contains("is-off"))) return;
    ctState.mo = false;
    ctState.itemCode = "";
    ctState.duLieu = null;
    ctState.loi = null;
    if (modalCtEl) {
      window.spDongModalLop(modalCtEl, traFocus);
      modalCtEl.innerHTML = "";
    }
  }

  function veKhoiCanhBaoHold(d) {
    const st = d.main_warehouse_stock || {};
    if (!st.hold_active) return "";
    const hd = d.stock_hold_detail || {};
    const ev = d.latest_valid_stocktake_evidence || null;
    const coSua = coQuyen("kho.sua") && khoState.sanSangGhi;
    const coMoKhoa = coQuyen("kho.mo_khoa") && khoState.sanSangGhi;

    const kiemDemPhatHien = hd.counted_qty != null ? num(Math.round(Number(hd.counted_qty))) : "Chưa ghi nhận";
    const tonLucPhatHien = hd.system_actual_qty != null ? num(Math.round(Number(hd.system_actual_qty))) : "—";
    const thieuHut = hd.shortage != null
      ? num(Math.round(Number(hd.shortage)))
      : (hd.reserved_stock != null && hd.counted_qty != null
        ? num(Math.max(0, Math.round(Number(hd.reserved_stock) - Number(hd.counted_qty))))
        : "—");
    const thoiDiemPhatHien = hd.detected_at ? dhFullTime(hd.detected_at) : (hd.creation ? dhFullTime(hd.creation) : "—");
    const giuLucPhatHien = hd.reserved_stock != null ? num(Math.round(Number(hd.reserved_stock))) : num(st.reserved_stock);

    const duBangChung = Boolean(ev && ev.evidence_ref && Number(ev.verified_counted_qty) >= Number(st.reserved_stock));
    const dongBangChung = duBangChung
      ? `<div class="dh-sub">Đã có bằng chứng kiểm kê hợp lệ <code>${esc(ev.evidence_ref)}</code> (kiểm đếm xác nhận: <b>${num(ev.verified_counted_qty)}</b> ≥ đang giữ: <b>${num(st.reserved_stock)}</b>).</div>`
      : `<div class="dh-sub">Lưu ý: Nhập thêm hàng không tự động mở khóa. Cần thực hiện <b>Kiểm kê lại</b> xác nhận lượng thực tế ≥ lượng đang giữ trước khi mở khóa tồn.</div>`;

    return `
      <div class="kho-hold-khung" role="alert">
        <div class="kho-hold-khung__tieu-de">Cảnh báo khóa tồn kho (Stock Hold) — Tồn khả dụng bán hàng đang tạm khóa về 0</div>
        <div class="kho-hold-khung__luoi">
          <div><span class="hint">Số kiểm đếm lúc phát hiện:</span> <b>${esc(kiemDemPhatHien)}</b> (tồn hệ thống lúc đó: ${esc(tonLucPhatHien)})</div>
          <div><span class="hint">Tồn thực tế hiện tại:</span> <b>${st.co_bin ? num(st.actual_qty) : "Chưa có Bin"}</b></div>
          <div><span class="hint">Đang giữ hiện tại / lúc phát hiện:</span> <b>${num(st.reserved_stock)}</b> / ${esc(giuLucPhatHien)}</div>
          <div><span class="hint">Chênh lệch thiếu hụt:</span> <b class="kho-delta--out">${esc(thieuHut)}</b></div>
          <div><span class="hint">Thời điểm phát hiện:</span> <b>${esc(thoiDiemPhatHien)}</b></div>
          ${st.hold_event_name ? `<div><span class="hint">Mã sự kiện:</span> <code class="sp-code">${esc(st.hold_event_name)}</code></div>` : ""}
        </div>
        ${dongBangChung}
        <div class="kho-hold-khung__nut">
          <button type="button" class="btn btn--sm btn--ghost" data-kho-ct-tab="don_giu">Xem đơn giữ hàng (${num((d.active_reservations || []).length)})</button>
          ${coSua ? '<button type="button" class="btn btn--sm" data-kho-ct-nhap="1">Nhập kho bổ sung</button>' : ""}
          ${coSua ? '<button type="button" class="btn btn--sm" data-kho-ct-kiem="1">Kiểm kê lại</button>' : ""}
          ${coMoKhoa ? '<button type="button" class="btn btn--sm btn--primary" data-kho-ct-mo-khoa="1">Mở khóa tồn</button>' : ""}
        </div>
      </div>`;
  }

  function veTabTongQuan(d) {
    const it = d.item || {};
    const st = d.main_warehouse_stock || {};
    const dm = d.damaged_warehouse_stock || {};
    const ganNhat = (d.recent_movements || [])[0] || null;

    const ngungBan = Boolean(Number(it.disabled || 0) === 1 || Number(it.is_sales_item ?? 1) === 0);
    const giaBanHtml = it.co_gia && it.gia_ban_vnd != null
      ? `<b>${esc(vnd0(it.gia_ban_vnd))}</b>`
      : '<span class="tag tag--duyet">Chưa có giá</span>';
    const giaTriUocTinh = (st.co_bin && it.co_gia && it.gia_ban_vnd != null)
      ? `<b>${esc(vnd0(Math.max(0, Number(st.actual_qty || 0)) * Number(it.gia_ban_vnd)))}</b>`
      : '<span class="hint">Chưa xác định (thiếu Bin hoặc giá bán)</span>';

    let khoHongHtml = '<span class="hint">Chưa cấu hình kho hàng hỏng</span>';
    if (dm.warehouse) {
      khoHongHtml = dm.co_bin
        ? `<b>${num(dm.actual_qty)} ${esc(it.stock_uom || "")}</b> <span class="dh-sub">tại ${esc(dm.warehouse)} (chỉ đọc, không bán)</span>`
        : `<span>0 ${esc(it.stock_uom || "")}</span> <span class="dh-sub">chưa phát sinh Bin tại ${esc(dm.warehouse)}</span>`;
    }

    let bienDongGanNhatHtml = '<span class="hint">Chưa có giao dịch biến động nào trên sổ SLE.</span>';
    if (ganNhat) {
      const tang = Number(ganNhat.thay_doi) > 0;
      const giam = Number(ganNhat.thay_doi) < 0;
      const cls = tang ? "kho-delta--in" : giam ? "kho-delta--out" : "";
      const deltaTxt = tang ? `+${num(ganNhat.thay_doi)}` : num(ganNhat.thay_doi);
      const nguoi = ganNhat.nguoi_thuc_hien_cskh || ganNhat.erp_owner || "—";
      bienDongGanNhatHtml = `
        <span><b>${esc(ganNhat.nhan_loai_bien_dong || ganNhat.loai_bien_dong)}</b> · <span class="mono ${cls}">${esc(deltaTxt)}</span> → tồn sau <b class="mono">${num(ganNhat.ton_sau)}</b></span>
        <span class="dh-sub">${esc(dhFullTime(ganNhat.posting_datetime || ganNhat.posting_date))} · Chứng từ <code class="sp-code">${esc(ganNhat.voucher_no || "—")}</code> · Thực hiện: ${esc(nguoi)}</span>`;
    }

    return `
      ${veKhoiCanhBaoHold(d)}
      <div class="kho-ct-so-luoi">
        <div class="kho-ct-so-o">
          <span>Tồn thực tế (${esc(st.warehouse || "WH_MAIN")})</span>
          <b>${st.co_bin ? `${num(st.actual_qty)} ${esc(it.stock_uom || "")}` : "Chưa có Bin"}</b>
        </div>
        <div class="kho-ct-so-o">
          <span>Đang giữ (SRE)</span>
          <b>${st.co_bin ? `${num(st.reserved_stock)} ${esc(it.stock_uom || "")}` : "—"}</b>
        </div>
        <div class="kho-ct-so-o">
          <span>Khả dụng bán hàng</span>
          <b class="${st.hold_active ? "kho-delta--out" : ""}">${!st.co_bin ? "—" : st.hold_active ? "0 (đang khóa tồn)" : `${num(st.available_for_sale)} ${esc(it.stock_uom || "")}`}</b>
        </div>
        <div class="kho-ct-so-o">
          <span>Giá trị tồn ước tính</span>
          <div>${giaTriUocTinh}</div>
        </div>
      </div>

      <div class="sp-phan-nhom">
        <div class="sp-anh-tai">
          ${it.image && khoUrlAnh(it.image)
            ? `<div class="sp-anh-xem co-anh"><img src="${esc(khoUrlAnh(it.image))}" alt="${esc(it.item_name || it.item_code)}"></div>`
            : '<div class="sp-anh-xem">Chưa có ảnh</div>'}
          <div class="dh-stack">
            <div><span class="tag ${ngungBan ? "tag--plain" : "tag--auto"}">${ngungBan ? "Ngừng bán" : "Đang bán"}</span>
              ${st.hold_active ? ' <span class="tag tag--huy">Đang khóa tồn</span>' : ""}</div>
            <div class="dh-sub">Đơn vị tính chuẩn: <b>${esc(it.stock_uom || "—")}</b> · Danh mục: <b>${esc(it.item_group || "—")}</b></div>
          </div>
        </div>
        <dl class="sp-dl">
          <dt>Tên sản phẩm</dt><dd><b>${esc(it.item_name || "—")}</b></dd>
          <dt>Mã SKU</dt><dd><code class="sp-code">${esc(it.item_code)}</code></dd>
          <dt>Thương hiệu</dt><dd>${it.brand ? esc(it.brand) : '<span class="hint">Chưa gắn thương hiệu</span>'}</dd>
          <dt>Giá bán hiện hành</dt><dd>${giaBanHtml}</dd>
          <dt>Hàng hỏng (WH_DAMAGED)</dt><dd>${khoHongHtml}</dd>
          <dt>Biến động gần nhất</dt><dd class="dh-stack">${bienDongGanNhatHtml}</dd>
        </dl>
      </div>`;
  }

  function veTabDonGiuHang(d) {
    const ds = d.active_reservations || [];
    if (!ds.length) {
      return '<div class="dh-empty"><p class="empty">Hiện không có đơn hàng nào đang giữ tồn kho (SRE) cho sản phẩm này.</p></div>';
    }
    const duQuyenDon = coQuyen("don.doc");
    const rows = ds.map((r) => {
      const don = r.cskh_order || null;
      let donHtml = '<span class="hint">Chưa ánh xạ đơn CSKH</span>';
      if (don && don.ma_don) {
        donHtml = duQuyenDon
          ? `<button type="button" class="dh-code mono" data-kho-mo-don="${esc(don.ma_don)}" data-kho-mo-don-id="${esc(don.order_id || "")}">${esc(don.ma_don)}</button>`
          : `<code class="sp-code">${esc(don.ma_don)}</code>`;
      }
      const slGiu = r.active_reserved_qty != null ? r.active_reserved_qty : r.reserved_qty;
      return `
        <tr>
          <td>${donHtml}${don?.khach_ten ? `<div class="dh-sub">${esc(don.khach_ten)}</div>` : ""}</td>
          <td><code class="sp-code">${esc(r.sales_order || "—")}</code></td>
          <td class="bang__so mono"><b>${num(slGiu)}</b></td>
          <td>${esc(dhFullTime(r.creation))}</td>
        </tr>`;
    }).join("");

    return `
      <p class="hint" style="margin:0">Danh sách phiếu giữ hàng (Stock Reservation Entry) trên ERPNext chỉ đọc; hệ thống tự động giải phóng hoặc trừ tồn theo vòng đời đơn hàng.</p>
      <div class="bang-cuon">
        <table class="bang">
          <thead>
            <tr>
              <th>Mã đơn CSKH</th>
              <th>Sales Order ERPNext</th>
              <th class="bang__so">Số lượng giữ</th>
              <th>Thời điểm giữ</th>
            </tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
      </div>`;
  }

  function veTabLichSuBienDong(d) {
    const ds = (d.recent_movements || []).slice(0, 10);
    const it = d.item || {};
    const dau = `
      <div class="sp-nhan-hang">
        <span class="hint" style="margin:0">Hiển thị ${num(ds.length)} / ${num(d.recent_movements_total || ds.length)} giao dịch gần nhất trên sổ SLE ERPNext</span>
        <button type="button" class="btn btn--sm btn--ghost" data-kho-ct-xem-so="${esc(it.item_code || ctState.itemCode)}">Xem toàn bộ →</button>
      </div>`;

    if (!ds.length) {
      return `${dau}<div class="dh-empty"><p class="empty">Chưa phát sinh bút toán biến động kho nào cho SKU này.</p></div>`;
    }

    const rows = ds.map((b) => {
      const tang = Number(b.thay_doi) > 0;
      const giam = Number(b.thay_doi) < 0;
      const cls = tang ? "kho-delta--in" : giam ? "kho-delta--out" : "";
      const txt = tang ? `+${num(b.thay_doi)}` : num(b.thay_doi);
      const nguoi = b.nguoi_thuc_hien_cskh || b.erp_owner || "—";
      return `
        <tr>
          <td>${esc(dhFullTime(b.posting_datetime || b.posting_date))}</td>
          <td>
            <b>${esc(b.nhan_loai_bien_dong || b.loai_bien_dong)}</b>
            <div class="dh-sub">${esc(b.warehouse || "—")}</div>
          </td>
          <td class="bang__so mono ${cls}">${esc(txt)}</td>
          <td class="bang__so mono">${num(b.ton_sau)}</td>
          <td><code class="sp-code">${esc(b.voucher_no || "—")}</code><div class="dh-sub">${esc(nguoi)}</div></td>
        </tr>`;
    }).join("");

    return `
      ${dau}
      <div class="bang-cuon">
        <table class="bang">
          <thead>
            <tr>
              <th>Thời gian</th>
              <th>Loại biến động</th>
              <th class="bang__so">Thay đổi</th>
              <th class="bang__so">Tồn sau</th>
              <th>Chứng từ / Người thực hiện</th>
            </tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
      </div>`;
  }

  function veModalChiTiet() {
    const modal = damBaoModalChiTiet();
    if (!ctState.mo) return;

    if (ctState.dangTai && !ctState.duLieu) {
      modal.innerHTML = `
        <div class="cong__form">
          <div class="sp-modal__dau">
            <div>
              <h2 class="sp-modal__tieu-de">Chi tiết tồn kho · ${esc(ctState.itemCode)}</h2>
              <p class="sp-modal__phu">Đang đồng bộ số liệu trực tiếp từ ERPNext…</p>
            </div>
            <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-kho-ct-dong="1" aria-label="Đóng">✕</button>
          </div>
          <div class="sp-modal__than"><p class="empty">Đang tải chi tiết tồn kho…</p></div>
          <div class="sp-modal__chan"><button type="button" class="btn btn--sm btn--ghost" data-kho-ct-dong="1">Đóng</button></div>
        </div>`;
      return;
    }

    if (ctState.loi) {
      modal.innerHTML = `
        <div class="cong__form">
          <div class="sp-modal__dau">
            <div><h2 class="sp-modal__tieu-de">${esc(ctState.loi.tieuDe)}</h2></div>
            <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-kho-ct-dong="1" aria-label="Đóng">✕</button>
          </div>
          <div class="sp-modal__than">${window.spVeKhungLoiERP(ctState.loi, "data-kho-ct-tai-lai")}</div>
          <div class="sp-modal__chan"><button type="button" class="btn btn--sm btn--ghost" data-kho-ct-dong="1">Đóng</button></div>
        </div>`;
      return;
    }

    const d = ctState.duLieu;
    if (!d) return;
    const it = d.item || {};
    const st = d.main_warehouse_stock || {};
    const coSua = coQuyen("kho.sua") && khoState.sanSangGhi;
    const coMoKhoa = coQuyen("kho.mo_khoa") && khoState.sanSangGhi;

    const noiDungTab = ctState.tab === "don_giu"
      ? veTabDonGiuHang(d)
      : ctState.tab === "lich_su"
        ? veTabLichSuBienDong(d)
        : veTabTongQuan(d);

    modal.innerHTML = `
      <div class="cong__form">
        <div class="sp-modal__dau">
          <div>
            <h2 class="sp-modal__tieu-de">${esc(it.item_name || it.item_code)}</h2>
            <p class="sp-modal__phu">Mã SKU: <code class="sp-code">${esc(it.item_code)}</code> · Kho chính: ${esc(st.warehouse || "—")}</p>
          </div>
          <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-kho-ct-dong="1" aria-label="Đóng hộp thoại">✕</button>
        </div>
        <div class="kho-ct-tabs" role="tablist" aria-label="Chi tiết tồn kho SKU">
          <button type="button" role="tab" class="kho-ct-tab${ctState.tab === "tong_quan" ? " is-on" : ""}" data-kho-ct-tab="tong_quan" aria-selected="${ctState.tab === "tong_quan"}">Tổng quan</button>
          <button type="button" role="tab" class="kho-ct-tab${ctState.tab === "don_giu" ? " is-on" : ""}" data-kho-ct-tab="don_giu" aria-selected="${ctState.tab === "don_giu"}">Đơn giữ hàng (${num((d.active_reservations || []).length)})</button>
          <button type="button" role="tab" class="kho-ct-tab${ctState.tab === "lich_su" ? " is-on" : ""}" data-kho-ct-tab="lich_su" aria-selected="${ctState.tab === "lich_su"}">Lịch sử biến động</button>
        </div>
        <div class="sp-modal__than">${noiDungTab}</div>
        <div class="sp-modal__chan sp-modal__chan--hai-ben">
          <button type="button" class="btn btn--sm btn--ghost" data-kho-ct-dong="1">Đóng</button>
          <div class="sp-toolbar__phai">
            ${st.hold_active && !coMoKhoa && ctState.tab !== "tong_quan"
              ? '<button type="button" class="btn btn--sm btn--halt" data-kho-ct-cuon-hold="1">Xử lý khóa tồn</button>'
              : ""}
            ${coSua ? '<button type="button" class="btn btn--sm" data-kho-ct-kiem="1">Kiểm kê</button>' : ""}
            ${coSua ? '<button type="button" class="btn btn--sm btn--primary" data-kho-ct-nhap="1">Nhập kho</button>' : ""}
            ${st.hold_active && coMoKhoa ? '<button type="button" class="btn btn--sm btn--go" data-kho-ct-mo-khoa="1">Mở khóa tồn</button>' : ""}
          </div>
        </div>
      </div>`;
  }

  async function taiChiTietSku(itemCode) {
    const seq = ++ctState.reqSeq;
    ctState.dangTai = true;
    ctState.loi = null;
    veModalChiTiet();
    try {
      const kq = await api(`/kho-quan-tri/ton-kho/${encodeURIComponent(itemCode)}?sle_limit=10`);
      if (seq !== ctState.reqSeq) return;
      ctState.dangTai = false;
      ctState.duLieu = kq;
      veModalChiTiet();
      if (ctState.cuonHold) {
        ctState.cuonHold = false;
        setTimeout(() => modalCtEl?.querySelector(".kho-hold-khung")?.scrollIntoView({ block: "nearest" }), 20);
      }
    } catch (err) {
      if (seq !== ctState.reqSeq) return;
      ctState.dangTai = false;
      ctState.loi = window.spPhanTichLoiERP(err);
      veModalChiTiet();
    }
  }

  /* ---------------- Modal nhỏ Mở khóa tồn (Mục 4.5 — chỉ kho.mo_khoa) ---------------- */

  function damBaoModalMoKhoa() {
    if (modalMkEl) return modalMkEl;
    const div = document.createElement("div");
    div.id = "khoModalMoKhoa";
    div.className = "cong cong--hop sp-modal-hop sp-modal-hop--kho-nho is-off";
    div.setAttribute("role", "dialog");
    div.setAttribute("aria-modal", "true");
    div.setAttribute("aria-label", "Mở khóa tồn kho");
    document.body.append(div);
    modalMkEl = div;

    div.addEventListener("click", (e) => {
      if (e.target === div || e.target.closest("[data-kho-mk-dong]")) {
        if (!ctState.moKhoa.dangGui) dongModalMoKhoa(true);
        return;
      }
      const btnKiemLai = e.target.closest("[data-kho-mk-kiem-lai]");
      if (btnKiemLai && ctState.duLieu) {
        const sku = ctState.itemCode;
        const spGoiY = taoSpGoiYTuChiTiet(ctState.duLieu);
        dongModalMoKhoa(false);
        if (typeof window.khoMoModalKiemKe === "function") {
          window.khoMoModalKiemKe({ itemCode: sku, spGoiY, triggerEl: btnKiemLai });
        }
      }
    });

    div.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (ctState.moKhoa.dangGui) return;
      if (!coQuyen("kho.mo_khoa")) {
        toast("Tài khoản không có quyền mở khóa tồn kho (kho.mo_khoa).", true);
        return;
      }
      const d = ctState.duLieu;
      const ev = d?.latest_valid_stocktake_evidence;
      const st = d?.main_warehouse_stock || {};
      if (!ev || !ev.evidence_ref || Number(ev.verified_counted_qty) < Number(st.reserved_stock)) {
        ctState.moKhoa.loi = "Chưa có bằng chứng kiểm kê hợp lệ xác nhận tồn thực tế đủ bù số lượng đang giữ. Vui lòng thực hiện Kiểm kê lại trước khi mở khóa.";
        ctState.moKhoa.canKiemKeLai = true;
        veModalMoKhoa();
        return;
      }

      const form = e.target;
      const lyDo = (form.querySelector('textarea[name="ly_do"]')?.value || "").trim();
      if (lyDo.length < 5) {
        ctState.moKhoa.loi = "Vui lòng nhập lý do mở khóa tồn kho (tối thiểu 5 ký tự).";
        veModalMoKhoa(lyDo);
        return;
      }

      const lenhTreoCu = khoTimLenhTreoTheoLoai("release_stock_hold", ctState.itemCode);
      if (lenhTreoCu && lenhTreoCu.indeterminate) {
        ctState.moKhoa.loi = "Đang có giao dịch mở khóa chưa rõ kết quả cho SKU này. Vui lòng bấm Đối soát giao dịch ở thanh cảnh báo phía trên thay vì gửi lệnh mới.";
        veModalMoKhoa(lyDo);
        return;
      }

      if (!ctState.moKhoa.idempotencyKey) {
        ctState.moKhoa.idempotencyKey = khoTaoKhoaChongTrung("mokhoa");
      }
      const idemKey = ctState.moKhoa.idempotencyKey;
      ctState.moKhoa.dangGui = true;
      ctState.moKhoa.loi = "";
      veModalMoKhoa(lyDo);

      khoLuuThamChieuLenhTruocKhiGui({
        idempotency_key: idemKey,
        command_type: "release_stock_hold",
        item_code: ctState.itemCode,
        nhan: `Mở khóa tồn ${ctState.itemCode}`,
      });

      try {
        await api("/kho-quan-tri/mo-khoa", {
          method: "POST",
          body: JSON.stringify({
            idempotency_key: idemKey,
            item_code: ctState.itemCode,
            stocktake_evidence_ref: ev.evidence_ref,
            ly_do: lyDo,
          }),
        });
        khoXoaThamChieuLenh(idemKey);
        ctState.moKhoa.dangGui = false;
        dongModalMoKhoa(false);
        toast(`Đã mở khóa tồn kho cho ${ctState.itemCode}.`);
        await taiChiTietSku(ctState.itemCode);
        await loadKho({ imLang: true });
      } catch (err) {
        ctState.moKhoa.dangGui = false;
        const ct = err?.chi_tiet || {};
        const maLoi = String(ct.ma_loi || "");
        if (err?.ma === 504 || ct.trang_thai_giao_dich === "chua_ro_ket_qua" || !err?.ma) {
          khoDanhDauLenhChuaRoKetQua(idemKey, err.message || "Quá thời gian chờ phản hồi khi mở khóa tồn.");
          ctState.moKhoa.loi = "Quá thời gian chờ phản hồi từ ERPNext. Giữ nguyên giao dịch hiện tại để đối soát, không tạo lệnh mở khóa mới.";
          veModalMoKhoa(lyDo);
          return;
        }
        khoXoaThamChieuLenh(idemKey);
        ctState.moKhoa.idempotencyKey = khoTaoKhoaChongTrung("mokhoa");
        if (
          maLoi === "STALE_STOCKTAKE_EVIDENCE" ||
          maLoi === "STOCKTAKE_EVIDENCE_NOT_FOUND" ||
          maLoi === "STOCKTAKE_EVIDENCE_INVALID" ||
          maLoi === "INVARIANT_NOT_RESTORED"
        ) {
          ctState.moKhoa.canKiemKeLai = true;
          ctState.moKhoa.loi = `${err.message || "Bằng chứng kiểm kê đã hết hiệu lực do tồn kho biến động."} Vui lòng thực hiện Kiểm kê lại trước khi mở khóa.`;
          await taiChiTietSku(ctState.itemCode);
        } else {
          ctState.moKhoa.loi = err.message || "Không thể mở khóa tồn kho.";
        }
        veModalMoKhoa(lyDo);
      }
    });

    return div;
  }

  function veModalMoKhoa(lyDoGiu = "") {
    const modal = damBaoModalMoKhoa();
    if (!ctState.moKhoa.mo || !ctState.duLieu) return;
    const it = ctState.duLieu.item || {};
    const st = ctState.duLieu.main_warehouse_stock || {};
    const ev = ctState.duLieu.latest_valid_stocktake_evidence || null;
    const duDieuKien = Boolean(ev && ev.evidence_ref && Number(ev.verified_counted_qty) >= Number(st.reserved_stock)) && !ctState.moKhoa.canKiemKeLai;

    const thongBaoDieuKien = duDieuKien
      ? `<div class="sp-canh-bao sp-canh-bao--xanh">
          <span>Đủ điều kiện mở khóa tồn kho: đã có bằng chứng kiểm kê hợp lệ <code>${esc(ev.evidence_ref)}</code> xác nhận lượng thực tế <b>${num(ev.verified_counted_qty)}</b> ≥ lượng đang giữ <b>${num(st.reserved_stock)}</b>.</span>
        </div>`
      : `<div class="sp-canh-bao sp-canh-bao--vang">
          <span>Chưa đủ điều kiện mở khóa: cần bằng chứng kiểm kê mới nhất xác nhận tồn thực tế ≥ lượng đang giữ (${num(st.reserved_stock)}). Nhập kho đơn thuần không tự mở khóa.</span>
          ${coQuyen("kho.sua") ? '<div><button type="button" class="btn btn--sm" data-kho-mk-kiem-lai="1">Kiểm kê lại ngay</button></div>' : ""}
        </div>`;

    modal.innerHTML = `
      <form class="cong__form">
        <div class="sp-modal__dau">
          <div>
            <h2 class="sp-modal__tieu-de">Mở khóa tồn kho</h2>
            <p class="sp-modal__phu">${esc(it.item_name || it.item_code)} · <code class="sp-code">${esc(it.item_code)}</code></p>
          </div>
          <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-kho-mk-dong="1" aria-label="Đóng">✕</button>
        </div>
        <div class="sp-modal__than">
          ${ctState.moKhoa.loi ? `<div class="sp-canh-bao sp-canh-bao--do" role="alert">${esc(ctState.moKhoa.loi)}</div>` : ""}
          ${thongBaoDieuKien}
          <label class="field">
            <span>Lý do mở khóa *</span>
            <textarea name="ly_do" rows="3" data-sp-focus-dau="1" required minlength="5" maxlength="500"
              placeholder="Ghi rõ căn cứ đối chiếu thực tế để mở khóa bán hàng trở lại…"
              ${!duDieuKien || ctState.moKhoa.dangGui ? "disabled" : ""}>${esc(lyDoGiu)}</textarea>
          </label>
        </div>
        <div class="sp-modal__chan">
          <button type="button" class="btn btn--sm btn--ghost" data-kho-mk-dong="1"${ctState.moKhoa.dangGui ? " disabled" : ""}>Hủy</button>
          <button type="submit" class="btn btn--sm btn--primary"${!duDieuKien || ctState.moKhoa.dangGui ? " disabled" : ""}>${ctState.moKhoa.dangGui ? "Đang mở khóa…" : "Mở khóa"}</button>
        </div>
      </form>`;
  }

  function moModalMoKhoa(triggerEl = null) {
    if (!coQuyen("kho.mo_khoa")) {
      toast("Tài khoản không có quyền mở khóa tồn kho (kho.mo_khoa).", true);
      return;
    }
    const modal = damBaoModalMoKhoa();
    ctState.moKhoa = {
      mo: true,
      idempotencyKey: khoTaoKhoaChongTrung("mokhoa"),
      dangGui: false,
      loi: "",
      canKiemKeLai: false,
    };
    veModalMoKhoa("");
    if (modal.classList.contains("is-off")) {
      window.spMoModalLop(modal, {
        triggerEl,
        onClose: () => { ctState.moKhoa.mo = false; },
      });
    }
  }

  function dongModalMoKhoa(traFocus = true) {
    ctState.moKhoa.mo = false;
    if (modalMkEl && !modalMkEl.classList.contains("is-off")) {
      window.spDongModalLop(modalMkEl, traFocus);
      modalMkEl.innerHTML = "";
    }
  }

  /* ---------------- API công khai cho module Kho & deep link Sản phẩm ---------------- */

  window.khoMoChiTietSku = async function khoMoChiTietSku(itemCode, { tab = "tong_quan", cuonHold = false, triggerEl = null } = {}) {
    const sku = String(itemCode || "").trim();
    if (!sku) return;
    const modal = damBaoModalChiTiet();
    ctState.mo = true;
    ctState.itemCode = sku;
    ctState.tab = tab || "tong_quan";
    ctState.cuonHold = Boolean(cuonHold);
    ctState.duLieu = null;
    ctState.loi = null;
    veModalChiTiet();
    if (modal.classList.contains("is-off")) {
      window.spMoModalLop(modal, {
        triggerEl,
        onClose: () => {
          ctState.mo = false;
          ctState.itemCode = "";
          ctState.duLieu = null;
        },
      });
    }
    await taiChiTietSku(sku);
  };

  window.khoDongChiTietSku = dongModalChiTiet;

  window.khoLamMoiChiTietNeuDangMo = async function khoLamMoiChiTietNeuDangMo(skuCanKiem = "") {
    if (!ctState.mo || !ctState.itemCode) return;
    if (skuCanKiem && ctState.itemCode !== skuCanKiem) return;
    await taiChiTietSku(ctState.itemCode);
  };
})();

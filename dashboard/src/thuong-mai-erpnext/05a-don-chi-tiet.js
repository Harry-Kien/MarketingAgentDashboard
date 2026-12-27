/* ---------------- WP-CM-08 GĐ3: Modal Chi tiết Đơn hàng 3 tab & Chế độ Sửa tại chỗ (Mục 3.2 & 3.4) ---------------- */

let dhChiTietDaGanSuKien = false;

function dhMoModalChiTietDom() {
  const modal = $("#orderDetail");
  if (!modal) return null;
  const daMo = !modal.hidden && !modal.classList.contains("is-off");
  modal.hidden = false;
  if (!daMo) {
    // Chỉ mở lớp modal & autofocus lần đầu từ trạng thái đóng; gọi lại khi đang mở sẽ kích autofocus làm giật cuộn
    if (typeof window.spMoModalLop === "function") {
      window.spMoModalLop(modal, { triggerEl: dhState.quayVe || null });
    } else {
      modal.classList.remove("is-off");
    }
  }
  return modal;
}

function dhDongNgan(tuyChon = {}) {
  const coMo = Boolean(dhState.openId);
  dhState.openId = null;
  dhState.detail = null;
  dhState.detailFingerprint = "";
  dhState.renderedOrderId = null;
  dhState.renderedTab = null;
  dhState.shipAccOpenOrderId = null;
  dhState.erpAccOpenOrderId = null;
  dhState.techAccOpenOrderId = null;
  dhState.cheDoSua = false;
  const modal = $("#orderDetail");
  if (modal) {
    if (typeof window.spDongModalLop === "function") {
      window.spDongModalLop(modal, !(tuyChon && tuyChon.khongFocus));
    } else {
      modal.classList.add("is-off");
    }
    modal.hidden = true;
    modal.innerHTML = "";
  }
  $$("#orders .dh-tr.is-on").forEach((r) => r.classList.remove("is-on"));
  if (coMo && (!tuyChon || tuyChon.lichSu !== "none") && typeof _dongBoUrl === "function") {
    _dongBoUrl("push");
  }
}

function dhVeBannerCanhBaoChiTiet(ct) {
  const ord = ct.order || {};
  const ax = ct.axes || {};
  const act = ct.allowed_actions || {};
  const blocks = [];

  const lenhTreo = (ct.commands || []).find((c) => ["dispatched", "in_flight", "unknown_timeout", "pending_reconcile", "manual_required"].includes(c.status));
  if (lenhTreo || ["chua_ro_ket_qua", "cho_doi_soat", "can_xu_ly_thu_cong"].includes(ax.dong_bo)) {
    const laManual = (lenhTreo && lenhTreo.status === "manual_required") || ax.dong_bo === "can_xu_ly_thu_cong";
    const laTaoTrucTiep = ax.phe_duyet === "khong_can";
    const duQuyenDoiSoat = lenhTreo
      ? dhDuQuyenDoiSoatLoaiLenh(lenhTreo.command_type, laTaoTrucTiep)
      : coQuyen("don.duyet");

    blocks.push(`
      <div class="kho-hold-khung" role="alert">
        <div class="kho-hold-khung__tieu-de">${laManual ? "Cần xử lý thủ công / gỡ khóa trước khi tiếp tục" : "Giao dịch đang chờ đối soát kết quả với ERPNext"}</div>
        <div class="dh-sub">
          ${lenhTreo ? `Lệnh <b>${esc(dhMoTaLoaiLenh(lenhTreo.command_type))}</b> (<code>${esc(lenhTreo.idempotency_key)}</code>) đang ở trạng thái <b>${esc(lenhTreo.status)}</b>.` : ""}
          ${esc(ord.erp_loi || lenhTreo?.error_message || lenhTreo?.manual_reason || "Mọi thao tác sửa hoặc hủy đơn đang tạm khóa để bảo vệ tính nguyên tử chứng từ.")}
        </div>
        ${act.can_reconcile_command && duQuyenDoiSoat ? `
          <div class="kho-hold-khung__nut">
            <button type="button" class="btn btn--sm btn--primary" data-dh-ct-doi-soat="${esc(ord.id)}" data-dh-cmd-id="${esc(lenhTreo ? lenhTreo.id : "")}" ${dhState.dangDoiSoatLenh ? "disabled" : ""}>
              ${dhState.dangDoiSoatLenh ? "Đang đối soát…" : "Đối soát giao dịch ngay"}
            </button>
          </div>` : ""}
      </div>`);
  }

  if (ord.yeu_cau_huy_luc && ax.thuong_mai !== "da_huy") {
    blocks.push(`
      <div class="kho-hold-khung" role="status">
        <div class="kho-hold-khung__tieu-de">Khách hàng đã gửi yêu cầu huỷ đơn (${esc(dhFullTime(ord.yeu_cau_huy_luc))})</div>
        <div class="dh-sub">${ord.yeu_cau_huy_ly_do ? `Lý do khách nêu: <b>${esc(ord.yeu_cau_huy_ly_do)}</b>. ` : ""}Vui lòng kiểm tra trước khi xuất kho bàn giao hoặc thực hiện hủy đơn hàng nếu phù hợp.</div>
      </div>`);
  }

  if (ax.hoan_tien === "can_hoan_tien") {
    const soTienHoan = Number(ct.financial?.so_tien_can_hoan_vnd || ct.financial?.actual_received_vnd || 0);
    blocks.push(`
      <div class="kho-hold-khung" role="status">
        <div class="kho-hold-khung__tieu-de">Đơn đã hủy nhưng phát sinh nghĩa vụ hoàn tiền (${esc(vnd0(soTienHoan))})</div>
        <div class="dh-sub">Hệ thống không tự động đánh dấu đã hoàn tiền khi hủy đơn. Nghiệp vụ hoàn tiền sẽ được đối chiếu và xác nhận theo quy trình tài chính / đổi trả.</div>
      </div>`);
  }

  return blocks.join("");
}

function dhVeAccordionVanChuyen(ct) {
  const ord = ct.order || {};
  const ax = ct.axes || {};
  const sh = ct.shipping || {};
  const fin = ct.financial || {};
  const act = ct.allowed_actions || {};
  const wbRec = sh.waybill_reconciliation || null;
  const timeline = Array.isArray(sh.tracking_timeline) ? sh.tracking_timeline : [];
  const coDocVd = coQuyen("van_chuyen.doc");
  const coTaoVd = coQuyen("van_chuyen.tao");

  if (!sh.ma_van_don) {
    const dangDoiSoat = Boolean(act.can_reconcile_waybill);
    return `
      <section class="dh-ct-khoi dh-ship-khoi" aria-label="Thông tin vận chuyển">
        <div class="dh-ct-khoi__dau">
          <div>
            <h4 class="dh-ct-khoi__tieu-de">Vận chuyển</h4>
            <div class="dh-sub">Chưa tạo vận đơn${wbRec && wbRec.status && wbRec.status !== "not_sent" ? ` · ${esc(VAN_DON_YEU_CAU_LABEL[wbRec.status] || wbRec.status)}` : ""}</div>
          </div>
          <div class="dh-chan-nhom">
            ${dhTheTruc("van_chuyen", ax.van_chuyen || "chua_tao_van_don")}
            ${dangDoiSoat && coTaoVd ? `<button type="button" class="btn btn--sm" data-dh-ct-doi-soat-vd="${esc(ord.id)}">Đối soát vận đơn</button>` : ""}
            ${act.can_create_waybill && ax.thuong_mai !== "da_huy" && coTaoVd ? `<button type="button" class="btn btn--sm btn--primary" data-dh-ct-tao-vd="${esc(ord.id)}" ${dhState.dangTaoVanDon ? "disabled" : ""}>${dhState.dangTaoVanDon ? "Đang tạo vận đơn…" : "Tạo vận đơn"}</button>` : ""}
          </div>
        </div>
        ${wbRec && wbRec.last_error ? `<div class="dh-sub" style="margin-top:6px">Ghi chú gần nhất: ${esc(wbRec.last_error)}</div>` : ""}
        ${!act.can_create_waybill && !dangDoiSoat ? `<div class="dh-sub" style="margin-top:6px">${ax.thuong_mai === "da_huy" ? "Đơn hàng đã hủy." : (ax.phe_duyet === "cho_duyet" ? "Cần phê duyệt & xác nhận đơn hàng trước khi tạo vận đơn." : "Đơn hàng chưa đủ điều kiện tạo vận đơn hoặc đã bàn giao xuất kho.")}</div>` : ""}
      </section>`;
  }

  const tenHang = sh.ten_hang || (typeof vcTenHang === "function" ? vcTenHang(sh.don_vi_van_chuyen) : String(sh.don_vi_van_chuyen || "").toUpperCase());
  const moSan = dhState.shipAccOpenOrderId === String(ord.id);
  const hangBaoCod = fin.cod_hang_bao_da_thu_vnd;
  const daCoXacNhanCod = hangBaoCod != null && (
    Number(hangBaoCod) > 0
    || ["hang_bao_da_thu_cho_doi_soat", "da_doi_soat", "lech_doi_soat"].includes(fin.trang_thai_doi_soat_cod)
  );
  const tlHtml = timeline.length ? `
    <ol class="dh-timeline">
      ${timeline.slice(0, 6).map((b) => `
        <li>
          <b>${esc(NHAN_GIAO[b.internal_status || b.status] ? dhCapFirst(NHAN_GIAO[b.internal_status || b.status]) : (b.status || "Cập nhật"))}</b>
          <time>${esc(dhFullTime(b.time))}</time>
          ${b.description ? `<div class="dh-sub">${esc(b.description)}</div>` : ""}
        </li>`).join("")}
    </ol>` : '<p class="dh-sub">Chưa có mốc hành trình từ hãng vận chuyển.</p>';

  return `
    <details class="dh-ct-khoi dh-ship-acc" data-dh-ship-acc="${esc(ord.id)}"${moSan ? " open" : ""}>
      <summary class="dh-ship-acc__dau">
        <span class="dh-ship-acc__trai">
          <span class="dh-ship-acc__tieu">Vận chuyển</span>
          <b>${esc(tenHang)}</b>
          <code class="sp-code mono">${esc(sh.ma_van_don)}</code>
          ${dhTheTruc("van_chuyen", ax.van_chuyen)}
        </span>
        <svg class="dh-ship-acc__mui" width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="m6 9 6 6 6-6" />
        </svg>
      </summary>
      <div class="dh-ship-acc__than">
        <div class="dh-ct-luoi">
          <div class="dh-ct-cot">
            <section class="dh-ct-khoi">
              <h5 class="dh-ct-khoi__tieu-de">Thông tin vận đơn</h5>
              <div class="dh-tien-bang dh-tien-bang--kv">
                <div class="dh-tien-dong"><span>Hãng vận chuyển</span><b>${esc(tenHang)}</b></div>
                <div class="dh-tien-dong"><span>Mã vận đơn</span><b class="mono">${esc(sh.ma_van_don)}</b></div>
                <div class="dh-tien-dong"><span>Trạng thái hãng báo</span><span>${sh.trang_thai_giao_hang ? esc(dhCapFirst(NHAN_GIAO[sh.trang_thai_giao_hang] || sh.trang_thai_giao_hang)) : "—"}</span></div>
                <div class="dh-tien-dong"><span>Thời gian dự kiến giao</span><span>${sh.ngay_du_kien_giao ? esc(dhFullTime(sh.ngay_du_kien_giao)) : "Chưa có từ hãng"}</span></div>
                <div class="dh-tien-dong"><span>Bằng chứng bàn giao</span><span>${sh.handoff_evidence_ref ? `<code>${esc(sh.handoff_evidence_ref)}</code> (${esc(sh.handoff_verified_by || "—")})` : "Chưa ghi nhận bàn giao"}</span></div>
              </div>
            </section>
          </div>
          <div class="dh-ct-cot">
            <section class="dh-ct-khoi">
              <h5 class="dh-ct-khoi__tieu-de">Thu hộ COD</h5>
              <div class="dh-tien-bang dh-tien-bang--kv">
                <div class="dh-tien-dong"><span>COD yêu cầu thu hộ</span><b class="mono">${esc(vnd0(fin.cod_yeu_cau_thu_ho_vnd))}</b></div>
                <div class="dh-tien-dong"><span>Hãng xác nhận đã thu</span>${daCoXacNhanCod ? `<b class="mono">${esc(vnd0(hangBaoCod))}</b>` : "<b>Chưa có xác nhận</b>"}</div>
                <div class="dh-tien-dong"><span>Doanh nghiệp thực nhận</span><b class="mono">${esc(vnd0(fin.actual_received_vnd))}</b></div>
                <div class="dh-tien-dong"><span>Trạng thái đối soát COD</span><b>${esc(DH_DOI_SOAT_COD_LABEL[fin.trang_thai_doi_soat_cod] || fin.trang_thai_doi_soat_cod || "—")}</b></div>
              </div>
            </section>
          </div>
        </div>
        <section class="dh-ct-khoi dh-ship-acc__ht">
          <div class="dh-ct-khoi__dau">
            <h5 class="dh-ct-khoi__tieu-de">Hành trình vận chuyển</h5>
            <span class="dh-sub">${num(timeline.length)} mốc</span>
          </div>
          ${tlHtml}
        </section>
        <div class="dh-chan-nhom dh-ship-acc__actions">
          ${coDocVd ? `<button type="button" class="btn btn--sm btn--primary" data-dh-ct-xem-vd="${esc(ord.id)}">Xem chi tiết</button>` : ""}
          ${coDocVd ? `<button type="button" class="btn btn--sm" data-dh-ct-refresh-vd="${esc(ord.id)}" ${dhState.dangCapNhatVanDon ? "disabled" : ""}>${dhState.dangCapNhatVanDon ? "Đang cập nhật…" : "Cập nhật trạng thái"}</button>` : ""}
          ${act.can_reconcile_waybill && coTaoVd ? `<button type="button" class="btn btn--sm" data-dh-ct-doi-soat-vd="${esc(ord.id)}">Đối soát vận đơn</button>` : ""}
        </div>
      </div>
    </details>`;
}

function dhVeAccordionErpNext(ct) {
  const ord = ct.order || {};
  const ax = ct.axes || {};
  const c360 = ct.customer_360 || null;
  const moErp = dhState.erpAccOpenOrderId === String(ord.id);
  return `
    <details class="dh-ct-khoi dh-ship-acc" data-dh-erp-acc="${esc(ord.id)}"${moErp ? " open" : ""}>
      <summary class="dh-ship-acc__dau">
        <span class="dh-ship-acc__trai">
          <span class="dh-ship-acc__tieu">Thông tin ERPNext</span>
          ${ord.erp_ma_don ? `<code class="sp-code mono">${esc(ord.erp_ma_don)}</code>` : '<span class="dh-sub">Chưa đồng bộ</span>'}
          ${dhTheTruc("giu_hang", ax.giu_hang)}
          ${dhTheTruc("dong_bo", ax.dong_bo)}
        </span>
        <svg class="dh-ship-acc__mui" width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="m6 9 6 6 6-6" />
        </svg>
      </summary>
      <div class="dh-ship-acc__than">
        <div class="dh-tien-bang dh-tien-bang--kv">
          <div class="dh-tien-dong"><span>Mã đơn ERPNext</span><span class="mono">${ord.erp_ma_don ? `<b>${esc(ord.erp_ma_don)}</b>` : "Chưa tạo"}</span></div>
          <div class="dh-tien-dong"><span>Trạng thái giữ hàng</span><span>${dhTheTruc("giu_hang", ax.giu_hang)}</span></div>
          <div class="dh-tien-dong"><span>Trạng thái đồng bộ ERP</span><span>${dhTheTruc("dong_bo", ax.dong_bo)}</span></div>
          <div class="dh-tien-dong"><span>Phiếu xuất kho</span><span class="mono">${ord.erp_delivery_note ? `<b>${esc(ord.erp_delivery_note)}</b>` : "Chưa xuất kho"}</span></div>
          <div class="dh-tien-dong"><span>Mã khách hàng ERPNext</span><span class="mono">${esc(ord.erp_customer_id || c360?.erp_customer_id || "—")}</span></div>
          <div class="dh-tien-dong"><span>Người tạo đơn</span><span>${esc(ord.tao_boi || "—")} (${esc(dhFullTime(ord.created_at))})</span></div>
          ${ord.duyet_boi ? `<div class="dh-tien-dong"><span>Người duyệt đơn</span><span>${esc(ord.duyet_boi)} (${esc(dhFullTime(ord.duyet_luc))})</span></div>` : ""}
        </div>
      </div>
    </details>`;
}

function dhVeTabTongQuan(ct) {
  const ord = ct.order || {};
  const ax = ct.axes || {};
  const c360 = ct.customer_360 || null;
  const rec = ct.receiver_info || {};
  const conv = ct.conversation || null;
  const fin = ct.financial || {};
  const items = ct.items || [];
  const coKhoDoc = coQuyen("kho.doc");
  const coKhachDoc = coQuyen("khach.doc");
  const coHtDoc = coQuyen("hoi_thoai.doc");

  const dongHangHtml = items.length ? items.map((it) => `
    <tr>
      <td>
        <div><b>${esc(it.item_name || it.item_code)}</b></div>
        <div class="dh-sub">
          ${coKhoDoc
            ? `<button type="button" class="nk-dt nk-dt--mo mono" data-dh-mo-kho="${esc(it.item_code)}">${esc(it.item_code)}</button>`
            : `<code class="sp-code">${esc(it.item_code)}</code>`}
          ${it.warehouse ? ` · ${esc(it.warehouse)}` : ""}
        </div>
      </td>
      <td class="bang__so mono">${esc(vnd0(it.price_list_rate_vnd))}</td>
      <td class="bang__so mono"><b>${num(it.qty)}</b></td>
      <td class="bang__so mono">${Number(it.line_discount_vnd || 0) > 0 ? `-${esc(vnd0(it.line_discount_vnd))}` : "0đ"}</td>
      <td class="bang__so mono"><b>${esc(vnd0(it.net_line_total_vnd))}</b></td>
    </tr>`).join("") : '<tr><td colspan="5" class="empty">Chưa có dòng sản phẩm.</td></tr>';

  const kenhHtml = conv
    ? (typeof srcBadge === "function" ? srcBadge(conv.channel, conv.nen_tang) : esc(dhTenKenhChuan(conv.nen_tang || conv.channel)))
    : "";

  const coGhiChu = Boolean((rec.shipping_note && String(rec.shipping_note).trim()) || (ord.ly_do_huy && String(ord.ly_do_huy).trim()));
  const ghiChuHtml = coGhiChu ? `
    <section class="dh-ct-khoi">
      <h4 class="dh-ct-khoi__tieu-de">Ghi chú đơn hàng</h4>
      <div class="dh-tien-bang dh-tien-bang--kv">
        ${rec.shipping_note && String(rec.shipping_note).trim() ? `<div class="dh-tien-dong"><span>Ghi chú giao hàng</span><span>${esc(rec.shipping_note)}</span></div>` : ""}
        ${ord.ly_do_huy && String(ord.ly_do_huy).trim() ? `<div class="dh-tien-dong"><span>Lý do hủy đơn</span><span>${esc(ord.ly_do_huy)} (${esc(ord.huy_boi || "—")} · ${esc(dhFullTime(ord.huy_luc))})</span></div>` : ""}
      </div>
    </section>` : "";

  const coDoiTra = Boolean(ax.doi_tra && ax.doi_tra !== "khong_co");
  const coHoanTien = Boolean(ax.hoan_tien && ax.hoan_tien !== "khong_can");

  return `
    <div class="dh-ct-cot">
      <section class="dh-ct-khoi">
        <div class="dh-ct-khoi__dau">
          <h4 class="dh-ct-khoi__tieu-de">Thông tin khách hàng và giao nhận</h4>
          ${c360 && coKhachDoc ? `<button type="button" class="btn btn--sm btn--ghost" data-dh-mo-khach="${esc(c360.contact_id)}">Mở hồ sơ khách →</button>` : ""}
        </div>
        <div class="dh-tien-bang dh-tien-bang--kv">
          ${c360 ? `<div class="dh-tien-dong"><span>Khách hàng</span><span><b>${esc(c360.display_name || "Khách hàng")}</b>${c360.phone ? ` · <span class="mono">${esc(c360.phone)}</span>` : ""}</span></div>` : ""}
          <div class="dh-tien-dong"><span>Người nhận</span><b>${esc(rec.receiver_name || "—")}</b></div>
          <div class="dh-tien-dong"><span>Số điện thoại</span><span class="mono">${esc(rec.receiver_phone || "—")}</span></div>
          <div class="dh-tien-dong"><span>Địa chỉ giao hàng</span><span>${esc(rec.shipping_address || "—")}</span></div>
          ${conv ? `<div class="dh-tien-dong"><span>Hội thoại nguồn</span><span>${kenhHtml}${coHtDoc ? ` · <button type="button" class="nk-dt nk-dt--mo" data-dh-mo-conv="${esc(conv.id)}">Mở hội thoại →</button>` : ""}</span></div>` : ""}
        </div>
      </section>

      <section class="dh-ct-khoi">
        <div class="dh-ct-khoi__dau">
          <h4 class="dh-ct-khoi__tieu-de">Danh sách sản phẩm (${num(items.length)})</h4>
          ${ord.applied_policy_code ? `<span class="tag tag--auto">Khuyến mãi: ${esc(ord.applied_policy_code)}</span>` : ""}
        </div>
        <div class="bang-cuon">
          <table class="bang">
            <thead>
              <tr>
                <th>Sản phẩm / SKU</th>
                <th class="bang__so">Đơn giá</th>
                <th class="bang__so">SL</th>
                <th class="bang__so">Giảm giá</th>
                <th class="bang__so">Thành tiền</th>
              </tr>
            </thead>
            <tbody>${dongHangHtml}</tbody>
          </table>
        </div>
      </section>

      <section class="dh-ct-khoi">
        <div class="dh-ct-khoi__dau">
          <h4 class="dh-ct-khoi__tieu-de">Tổng tiền và thanh toán</h4>
          <div class="dh-chan-nhom">
            ${dhTheTruc("thanh_toan", ax.thanh_toan)}
            ${coHoanTien ? dhTheTruc("hoan_tien", ax.hoan_tien) : ""}
            ${coDoiTra ? dhTheTruc("doi_tra", ax.doi_tra) : ""}
            ${ord.applied_voucher_code ? `<span class="tag tag--chot">Voucher: ${esc(ord.applied_voucher_code)}</span>` : ""}
          </div>
        </div>
        <div class="dh-tien-bang dh-tien-bang--kv">
          <div class="dh-tien-dong"><span>Tạm tính hàng hóa</span><b class="mono">${esc(vnd0(fin.goods_subtotal_vnd))}</b></div>
          <div class="dh-tien-dong"><span>Ưu đãi khuyến mãi / voucher</span><b class="mono">${Number(fin.promo_discount_vnd || 0) > 0 ? `-${esc(vnd0(fin.promo_discount_vnd))}` : "0đ"}</b></div>
          <div class="dh-tien-dong"><span>Tiền hàng sau ưu đãi</span><b class="mono">${esc(vnd0(fin.goods_net_total_vnd))}</b></div>
          <div class="dh-tien-dong"><span>Phí vận chuyển</span><b class="mono">${esc(vnd0(fin.shipping_fee_vnd))}</b></div>
          ${Number(fin.shipping_discount_vnd || 0) > 0 ? `<div class="dh-tien-dong"><span>Giảm phí vận chuyển</span><b class="mono">-${esc(vnd0(fin.shipping_discount_vnd))}</b></div>` : ""}
          <div class="dh-tien-dong dh-tien-dong--tong"><span>Tổng khách phải thanh toán</span><span class="mono">${esc(vnd0(fin.payable_total_vnd))}</span></div>
          <div class="dh-tien-dong"><span>Doanh nghiệp đã thực nhận</span><b class="mono">${esc(vnd0(fin.actual_received_vnd))}</b></div>
          <div class="dh-tien-dong"><span>Còn phải thanh toán (COD dự kiến)</span><b class="mono">${esc(vnd0(fin.remaining_payable_vnd))}</b></div>
          ${Number(fin.so_tien_can_hoan_vnd || 0) > 0 ? `<div class="dh-tien-dong"><span>Số tiền cần hoàn cho khách</span><b class="mono nk-kq--err">${esc(vnd0(fin.so_tien_can_hoan_vnd))}</b></div>` : ""}
        </div>
      </section>

      ${ghiChuHtml}
      ${dhVeAccordionVanChuyen(ct)}
      ${dhVeAccordionErpNext(ct)}
    </div>`;
}

/* Tab Lịch sử đơn hàng (dhVeTabLichSu & _dhGopLichSuHoatDong) đã tách sang 05a-don-lich-su.js. */

function dhVeChanChiTiet(ct) {
  const ord = ct.order || {};
  const ax = ct.axes || {};
  const act = ct.allowed_actions || {};
  const coSua = coQuyen("don.sua");
  const coDuyet = coQuyen("don.duyet");
  const coBanGiao = coQuyen("van_chuyen.ban_giao");

  const lenhTreo = (ct.commands || []).find((c) => ["dispatched", "in_flight", "unknown_timeout", "pending_reconcile", "manual_required"].includes(c.status));
  const duQuyenDoiSoat = act.can_reconcile_command && (
    lenhTreo ? dhDuQuyenDoiSoatLoaiLenh(lenhTreo.command_type, ax.phe_duyet === "khong_can") : coDuyet
  );

  const nutTrai = [];
  if (act.can_cancel && coSua) {
    nutTrai.push(`<button type="button" class="btn btn--sm btn--halt" data-dh-ct-huy="${esc(ord.id)}">Hủy đơn hàng</button>`);
  }

  const nutPhai = [`<button type="button" class="btn btn--sm btn--ghost" data-odong="1">Đóng</button>`];
  if (duQuyenDoiSoat) {
    nutPhai.push(`<button type="button" class="btn btn--sm" data-dh-ct-doi-soat="${esc(ord.id)}" data-dh-cmd-id="${esc(lenhTreo ? lenhTreo.id : "")}">Đối soát giao dịch</button>`);
  }
  if (act.can_handoff_stock_out && coBanGiao) {
    nutPhai.push(`<button type="button" class="btn btn--sm" data-dh-ct-ban-giao="${esc(ord.id)}">Xuất kho bàn giao</button>`);
  }
  if (act.can_record_payment && coSua) {
    nutPhai.push(`<button type="button" class="btn btn--sm" data-dh-ct-thu-tien="${esc(ord.id)}">Ghi nhận thanh toán</button>`);
  }
  if ((act.can_amend_shipping_info || act.can_amend_items_or_promo) && coSua) {
    nutPhai.push(`<button type="button" class="btn btn--sm" data-dh-ct-sua="${esc(ord.id)}">Chỉnh sửa đơn</button>`);
  }
  if (act.can_approve && coDuyet) {
    nutPhai.push(`<button type="button" class="btn btn--sm btn--primary" data-dh-ct-duyet="${esc(ord.id)}">Phê duyệt &amp; giữ hàng</button>`);
  }

  return `
    <div class="dh-chan-trai-phai">
      <div class="dh-chan-nhom">${nutTrai.join("")}</div>
      <div class="dh-chan-nhom">${nutPhai.join("")}</div>
    </div>`;
}

/* Tab chi tiết đơn đọc từ hash (`otab=`), gọi từ nen/01b-dieu-huong.js.
   Liên kết cũ còn mang `otab=erp` (tab ERP của giao diện kho Postgres) thì
   đưa về Lịch sử — nơi gói này hiện dấu vết đồng bộ ERP. */
function dhTabTuHash(otabRaw) {
  if (otabRaw === "erp") return "lich_su";
  return ["tong_quan", "lich_su"].includes(otabRaw) ? otabRaw : "tong_quan";
}

function dhVeChiTiet(ct, tuyChon = {}) {
  const modal = dhMoModalChiTietDom();
  if (!modal || !ct) return;

  if (dhState.cheDoSua && typeof window.donTaoVeTrongChiTiet === "function") {
    window.donTaoVeTrongChiTiet(modal, ct);
    return;
  }

  const ord = ct.order || {};
  const ordId = String(ord.id || "");
  const ax = ct.axes || {};
  const tab = ["tong_quan", "lich_su"].includes(dhState.tab) ? dhState.tab : "tong_quan";
  dhState.tab = tab;

  // Đồng bộ trạng thái accordion hiện hành từ DOM trước khi vẽ lại và bảo toàn vị trí cuộn nếu cùng đơn + cùng tab
  const accShipDom = modal.querySelector("[data-dh-ship-acc]");
  if (accShipDom && String(accShipDom.dataset.dhShipAcc || "") === ordId) {
    dhState.shipAccOpenOrderId = accShipDom.open ? ordId : null;
  }
  const accErpDom = modal.querySelector("[data-dh-erp-acc]");
  if (accErpDom && String(accErpDom.dataset.dhErpAcc || "") === ordId) {
    dhState.erpAccOpenOrderId = accErpDom.open ? ordId : null;
  }
  const accTechDom = modal.querySelector("[data-dh-tech-acc]");
  if (accTechDom && String(accTechDom.dataset.dhTechAcc || "") === ordId) {
    dhState.techAccOpenOrderId = accTechDom.open ? ordId : null;
  }
  const cungDonVaTab = !tuyChon.resetCuon && dhState.renderedOrderId === ordId && dhState.renderedTab === tab;
  const thanCu = modal.querySelector(".sp-modal__than");
  const scrollCu = (cungDonVaTab && thanCu) ? thanCu.scrollTop : 0;

  const soMucLichSu = _dhGopLichSuHoatDong(ct).length + (ct.payment_ledger || []).length;
  const thanTab = tab === "lich_su" ? dhVeTabLichSu(ct) : dhVeTabTongQuan(ct);
  const coDoiTra = Boolean(ax.doi_tra && ax.doi_tra !== "khong_co");
  const coHoanTien = Boolean(ax.hoan_tien && ax.hoan_tien !== "khong_can");

  modal.innerHTML = `
    <div class="cong__form">
      <div class="sp-modal__dau">
        <div>
          <div class="dh-chan-nhom">
            <h2 class="sp-modal__tieu-de mono" id="orderDetailTitle" tabindex="-1">${esc(ord.ma_don)}</h2>
            ${dhTheTruc("thuong_mai", ax.thuong_mai)}
            ${ax.phe_duyet === "cho_duyet" ? dhTheTruc("phe_duyet", ax.phe_duyet) : ""}
            ${coDoiTra ? dhTheTruc("doi_tra", ax.doi_tra) : ""}
            ${coHoanTien ? dhTheTruc("hoan_tien", ax.hoan_tien) : ""}
          </div>
          <p class="sp-modal__phu">
            Tạo lúc ${esc(dhFullTime(ord.created_at))} bởi <b>${esc(ord.tao_boi || "—")}</b>
          </p>
        </div>
        <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-odong="1" aria-label="Đóng chi tiết đơn hàng">✕</button>
      </div>

      <div class="kho-ct-tabs" role="tablist" aria-label="Chi tiết đơn hàng">
        <button type="button" role="tab" class="kho-ct-tab dh-tab${tab === "tong_quan" ? " is-on" : ""}" data-otab="tong_quan" aria-selected="${tab === "tong_quan"}">Tổng quan</button>
        <button type="button" role="tab" class="kho-ct-tab dh-tab${tab === "lich_su" ? " is-on" : ""}" data-otab="lich_su" aria-selected="${tab === "lich_su"}">Lịch sử (${num(soMucLichSu)})</button>
      </div>

      <div class="sp-modal__than">
        ${dhVeBannerCanhBaoChiTiet(ct)}
        ${thanTab}
      </div>

      <div class="sp-modal__chan">
        ${dhVeChanChiTiet(ct)}
      </div>
    </div>`;

  dhState.renderedOrderId = ordId;
  dhState.renderedTab = tab;
  const thanMoi = modal.querySelector(".sp-modal__than");
  if (thanMoi) {
    thanMoi.scrollTop = cungDonVaTab ? scrollCu : 0;
  }
}

async function dhTaiChiTiet(orderId, cuon = false, tuyChon = {}) {
  dhGanSuKienChiTiet();
  const oidStr = String(orderId);
  const truocId = dhState.openId;
  const doiDonKhac = truocId !== oidStr;
  const giuTab = Boolean(tuyChon && tuyChon.tab);
  if (giuTab && ["tong_quan", "van_chuyen", "lich_su", "erp"].includes(tuyChon.tab)) {
    dhState.tab = tuyChon.tab === "erp" ? "lich_su" : (tuyChon.tab === "van_chuyen" ? "tong_quan" : tuyChon.tab);
  } else if (doiDonKhac) {
    dhState.tab = "tong_quan";
    dhState.shipAccOpenOrderId = null;
    dhState.erpAccOpenOrderId = null;
    dhState.techAccOpenOrderId = null;
    dhState.detailFingerprint = "";
  }
  if (!tuyChon?.moCheDoSua && doiDonKhac) {
    dhState.cheDoSua = false;
  }

  dhState.openId = oidStr;
  $$("#orders .dh-tr").forEach((r) => r.classList.toggle("is-on", r.dataset.dhRow === oidStr));

  const req = ++dhState.detailRequest;
  const modal = dhMoModalChiTietDom();
  if (modal && (!dhState.detail || String(dhState.detail?.order?.id) !== oidStr) && !tuyChon?.imLang) {
    modal.innerHTML = `
      <div class="cong__form">
        <div class="sp-modal__dau">
          <div><h2 class="sp-modal__tieu-de" id="orderDetailTitle" tabindex="-1">Đang tải chi tiết đơn hàng…</h2></div>
          <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-odong="1" aria-label="Đóng">✕</button>
        </div>
        <div class="sp-modal__than"><p class="empty" role="status">Đang đồng bộ dữ liệu đơn hàng…</p></div>
        <div class="sp-modal__chan"><button type="button" class="btn btn--sm btn--ghost" data-odong="1">Đóng</button></div>
      </div>`;
  }

  try {
    const ct = await api(`/don-hang-thuong-mai/${encodeURIComponent(orderId)}`);
    if (req !== dhState.detailRequest || dhState.openId !== oidStr) return;

    const vanTayMoi = JSON.stringify(ct);
    const duLieuKhongDoi = !doiDonKhac && Boolean(dhState.detailFingerprint) && dhState.detailFingerprint === vanTayMoi;
    dhState.detail = ct;
    dhState.detailFingerprint = vanTayMoi;

    if (tuyChon?.moCheDoSua && (ct.allowed_actions?.can_amend_shipping_info || ct.allowed_actions?.can_amend_items_or_promo) && coQuyen("don.sua")) {
      dhState.cheDoSua = true;
      if (typeof window.donTaoKhoiTaoSuaTuChiTiet === "function") {
        window.donTaoKhoiTaoSuaTuChiTiet(ct);
      }
      dhVeChiTiet(ct);
      return;
    }

    // Tự động làm mới nền: bỏ qua vẽ lại toàn bộ DOM nếu dữ liệu không đổi và modal đã hiển thị đúng đơn
    const daVeDungDon = modal && dhState.renderedOrderId === oidStr && Boolean(modal.querySelector(".sp-modal__than"));
    if (tuyChon?.imLang && duLieuKhongDoi && daVeDungDon && !tuyChon?.buocVeLai) {
      return;
    }

    dhVeChiTiet(ct, { resetCuon: doiDonKhac });
    if ((!tuyChon || tuyChon.lichSu !== "none") && doiDonKhac && typeof _dongBoUrl === "function") {
      _dongBoUrl("push");
    }
    if (cuon && doiDonKhac) {
      $("#orderDetailTitle")?.focus({ preventScroll: true });
    }
  } catch (err) {
    if (req !== dhState.detailRequest) return;
    if (modal) {
      const pt = window.spPhanTichLoiERP ? window.spPhanTichLoiERP(err) : { tieuDe: "Không tải được đơn hàng", thongDiep: err?.message || "Lỗi kết nối" };
      modal.innerHTML = `
        <div class="cong__form">
          <div class="sp-modal__dau">
            <div><h2 class="sp-modal__tieu-de" id="orderDetailTitle" tabindex="-1">${esc(pt.tieuDe)}</h2></div>
            <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-odong="1" aria-label="Đóng">✕</button>
          </div>
          <div class="sp-modal__than">
            <p class="empty" role="alert">${esc(pt.thongDiep)}</p>
          </div>
          <div class="sp-modal__chan">
            <button type="button" class="btn btn--sm btn--ghost" data-odong="1">Đóng</button>
            <button type="button" class="btn btn--sm btn--primary" data-dh-ct-thu-lai="${esc(orderId)}">Thử lại</button>
          </div>
        </div>`;
    }
  }
}

async function dhThucThiTaoVanDon(orderId, ct) {
  if (!orderId || !coQuyen("van_chuyen.tao") || dhState.dangTaoVanDon) return;
  const ord = ct?.order || {};
  const rec = ct?.receiver_info || {};
  const fin = ct?.financial || {};
  const v = await hoiHop({
    tieu_de: `Tạo vận đơn cho ${ord.ma_don || "đơn hàng"}?`,
    phu: `Người nhận: ${rec.receiver_name || "—"} (${rec.receiver_phone || "—"}) · ${rec.shipping_address || "—"} · COD: ${vnd0(fin.cod_yeu_cau_thu_ho_vnd || fin.remaining_payable_vnd || 0)}`,
    truong: [
      {
        name: "yeu_cau_giao",
        label: "Yêu cầu giao hàng",
        type: "select",
        value: "KHONGCHOXEMHANG",
        options: [
          { value: "KHONGCHOXEMHANG", label: "Không cho xem hàng" },
          { value: "CHOXEMHANGKHONGTHU", label: "Cho xem hàng không thử" },
          { value: "CHOTHUHANG", label: "Cho thử hàng" },
        ],
      },
      { name: "ghi_chu", label: "Ghi chú cho bưu tá (không bắt buộc)", value: rec.shipping_note || "", maxlength: 500 },
    ],
    nut: "Xác nhận tạo vận đơn",
  });
  if (v === null) return;

  dhState.dangTaoVanDon = true;
  if (dhState.detail) dhVeChiTiet(dhState.detail);
  try {
    const kq = await api(`/don-hang-thuong-mai/${encodeURIComponent(orderId)}/van-chuyen`, {
      method: "POST",
      body: JSON.stringify({
        yeu_cau_giao: v.yeu_cau_giao || "KHONGCHOXEMHANG",
        ghi_chu: (v.ghi_chu || "").trim() || null,
      }),
    });
    toast(kq?.ma_van_don ? `Đã tạo vận đơn ${kq.ma_van_don}.` : "Đã gửi yêu cầu tạo vận đơn.");
    await Promise.all([
      loadOrders({ imLang: true }),
      dhTaiChiTiet(orderId, false, { lichSu: "none", imLang: true }),
    ]);
    if (typeof loadVanChuyen === "function" && coQuyen("van_chuyen.doc") && state.view === "vanchuyen") {
      loadVanChuyen({ imLang: true });
    }
  } catch (err) {
    toast(err?.message || "Không thể tạo vận đơn.", true);
    await dhTaiChiTiet(orderId, false, { lichSu: "none", imLang: true });
  } finally {
    dhState.dangTaoVanDon = false;
    if (dhState.detail && dhState.openId === String(orderId)) dhVeChiTiet(dhState.detail);
  }
}

async function dhLamMoiVanDonTrongChiTiet(orderId) {
  if (!orderId || !coQuyen("van_chuyen.doc") || dhState.dangCapNhatVanDon) return;
  dhState.dangCapNhatVanDon = true;
  if (dhState.detail) dhVeChiTiet(dhState.detail);
  try {
    await api(`/don-hang-thuong-mai/${encodeURIComponent(orderId)}/van-chuyen?refresh=true`);
    toast("Đã cập nhật trạng thái vận chuyển mới nhất.");
    await Promise.all([
      loadOrders({ imLang: true }),
      dhTaiChiTiet(orderId, false, { lichSu: "none", imLang: true }),
    ]);
  } catch (err) {
    toast(err?.message || "Không cập nhật được trạng thái vận chuyển.", true);
  } finally {
    dhState.dangCapNhatVanDon = false;
    if (dhState.detail && dhState.openId === String(orderId)) dhVeChiTiet(dhState.detail);
  }
}

function dhGanSuKienChiTiet() {
  if (dhChiTietDaGanSuKien) return;
  const modal = $("#orderDetail");
  if (!modal) return;
  dhChiTietDaGanSuKien = true;

  modal.addEventListener("click", (e) => {
    // Khi đang ở chế độ sửa tại chỗ, nhường sự kiện bên trong form sửa cho 05c-don-tao.js xử lý
    if (dhState.cheDoSua) {
      if (e.target === modal) {
        if (typeof window.donTaoHuySuaTaiCho === "function") window.donTaoHuySuaTaiCho();
      }
      return;
    }

    if (e.target === modal || e.target.closest("[data-odong]")) {
      dhDongNgan();
      return;
    }

    const tabBtn = e.target.closest("[data-otab]");
    if (tabBtn && dhState.detail) {
      const nextTab = tabBtn.dataset.otab || "tong_quan";
      if (nextTab !== dhState.tab) {
        dhState.tab = nextTab;
        dhVeChiTiet(dhState.detail);
        if (typeof _dongBoUrl === "function") _dongBoUrl("push");
      }
      return;
    }

    const retryBtn = e.target.closest("[data-dh-ct-thu-lai]");
    if (retryBtn) {
      dhTaiChiTiet(retryBtn.dataset.dhCtThuLai, false, { lichSu: "none" });
      return;
    }

    const btnMoKho = e.target.closest("[data-dh-mo-kho]");
    if (btnMoKho && coQuyen("kho.doc")) {
      const sku = btnMoKho.dataset.dhMoKho;
      dhDongNgan({ lichSu: "none", khongFocus: true });
      doiMan("kho");
      if (typeof window.khoMoChiTietSku === "function") {
        setTimeout(() => window.khoMoChiTietSku(sku), 30);
      }
      return;
    }

    const btnMoKhach = e.target.closest("[data-dh-mo-khach]");
    if (btnMoKhach && coQuyen("khach.doc")) {
      const cid = btnMoKhach.dataset.dhMoKhach;
      dhDongNgan({ lichSu: "none", khongFocus: true });
      if (typeof openCustomer === "function") openCustomer(cid);
      return;
    }

    const btnMoConv = e.target.closest("[data-dh-mo-conv]");
    if (btnMoConv && coQuyen("hoi_thoai.doc")) {
      const cvId = btnMoConv.dataset.dhMoConv;
      dhDongNgan({ lichSu: "none", khongFocus: true });
      state.openConv = cvId;
      doiMan("hoithoai");
      return;
    }

    const btnSua = e.target.closest("[data-dh-ct-sua]");
    if (btnSua && dhState.detail) {
      dhState.cheDoSua = true;
      if (typeof window.donTaoKhoiTaoSuaTuChiTiet === "function") {
        window.donTaoKhoiTaoSuaTuChiTiet(dhState.detail);
      }
      dhVeChiTiet(dhState.detail);
      return;
    }

    const btnDuyet = e.target.closest("[data-dh-ct-duyet]");
    if (btnDuyet && dhState.detail && typeof window.dhMoHopDuyetDon === "function") {
      window.dhMoHopDuyetDon(btnDuyet.dataset.dhCtDuyet, dhState.detail, btnDuyet);
      return;
    }

    const btnThu = e.target.closest("[data-dh-ct-thu-tien]");
    if (btnThu && dhState.detail && typeof window.dhMoModalThanhToan === "function") {
      window.dhMoModalThanhToan(btnThu.dataset.dhCtThuTien, dhState.detail, btnThu);
      return;
    }

    const btnBanGiao = e.target.closest("[data-dh-ct-ban-giao]");
    if (btnBanGiao && dhState.detail && typeof window.dhMoModalBanGiao === "function") {
      window.dhMoModalBanGiao(btnBanGiao.dataset.dhCtBanGiao, dhState.detail, btnBanGiao);
      return;
    }

    const btnHuy = e.target.closest("[data-dh-ct-huy]");
    if (btnHuy && dhState.detail && typeof window.dhMoModalHuyDon === "function") {
      window.dhMoModalHuyDon(btnHuy.dataset.dhCtHuy, dhState.detail, btnHuy);
      return;
    }

    const btnTaoVd = e.target.closest("[data-dh-ct-tao-vd]");
    if (btnTaoVd && dhState.detail) {
      dhThucThiTaoVanDon(btnTaoVd.dataset.dhCtTaoVd, dhState.detail);
      return;
    }

    const btnXemVd = e.target.closest("[data-dh-ct-xem-vd]");
    if (btnXemVd && typeof window.vcMoChiTietVanDon === "function") {
      window.vcMoChiTietVanDon(btnXemVd.dataset.dhCtXemVd, { triggerEl: btnXemVd });
      return;
    }

    const btnRefreshVd = e.target.closest("[data-dh-ct-refresh-vd]");
    if (btnRefreshVd) {
      dhLamMoiVanDonTrongChiTiet(btnRefreshVd.dataset.dhCtRefreshVd);
      return;
    }

    const btnDoiSoatVd = e.target.closest("[data-dh-ct-doi-soat-vd]");
    if (btnDoiSoatVd && typeof window.vcThucThiDoiSoat === "function") {
      window.vcThucThiDoiSoat(btnDoiSoatVd.dataset.dhCtDoiSoatVd);
      return;
    }

    const btnDoiSoat = e.target.closest("[data-dh-ct-doi-soat]");
    if (btnDoiSoat) {
      dhThucThiDoiSoatDon(btnDoiSoat.dataset.dhCtDoiSoat, btnDoiSoat.dataset.dhCmdId || "");
    }
  });

  modal.addEventListener("toggle", (e) => {
    const acc = e.target;
    if (acc && acc.matches) {
      if (acc.matches("[data-dh-ship-acc]")) {
        dhState.shipAccOpenOrderId = acc.open ? String(acc.dataset.dhShipAcc || "") : null;
      } else if (acc.matches("[data-dh-erp-acc]")) {
        dhState.erpAccOpenOrderId = acc.open ? String(acc.dataset.dhErpAcc || "") : null;
      } else if (acc.matches("[data-dh-tech-acc]")) {
        dhState.techAccOpenOrderId = acc.open ? String(acc.dataset.dhTechAcc || "") : null;
      }
    }
  }, true);

  document.addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape" || !dhState.openId) return;
    if (typeof hoiDangMo !== "undefined" && hoiDangMo) return;
    if (typeof vcState !== "undefined" && vcState.openOrderId) return;
    // Nếu đang mở modal con (Hủy / Thanh toán / Bàn giao) thì đóng modal con trước
    if (typeof window.dhCoModalPhuDangMo === "function" && window.dhCoModalPhuDangMo()) return;
    if (dhState.cheDoSua) {
      ev.preventDefault();
      ev.stopImmediatePropagation();
      if (typeof window.donTaoHuySuaTaiCho === "function") window.donTaoHuySuaTaiCho();
      return;
    }
    ev.preventDefault();
    ev.stopImmediatePropagation();
    dhDongNgan();
  });
}

queueMicrotask(() => dhGanSuKienChiTiet());

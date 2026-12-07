/* ---------------- WP-CM-08 GĐ3: Modal Chi tiết Đơn hàng 3 tab & Chế độ Sửa tại chỗ (Mục 3.2 & 3.4) ---------------- */

let dhChiTietDaGanSuKien = false;

function dhMoModalChiTietDom() {
  const modal = $("#orderDetail");
  if (!modal) return null;
  modal.hidden = false;
  if (typeof window.spMoModalLop === "function") {
    window.spMoModalLop(modal, { triggerEl: dhState.quayVe || null });
  } else {
    modal.classList.remove("is-off");
  }
  return modal;
}

function dhDongNgan(tuyChon = {}) {
  const coMo = Boolean(dhState.openId);
  dhState.openId = null;
  dhState.detail = null;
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

  const bang8TrucHtml = Object.keys(DH_TRUC_META).map((truc) => `
    <div class="dh-truc-o">
      <span>${esc(DH_TRUC_META[truc].ten)}</span>
      ${dhTheTruc(truc, ax[truc])}
    </div>`).join("");

  const kenhHtml = conv
    ? (typeof srcBadge === "function" ? srcBadge(conv.channel, conv.nen_tang) : esc(dhTenKenhChuan(conv.nen_tang || conv.channel)))
    : '<span class="dh-sub">Không gắn hội thoại</span>';

  return `
    <div class="dh-ct-luoi">
      <div class="dh-ct-cot">
        <section class="dh-ct-khoi">
          <div class="dh-ct-khoi__dau">
            <h4 class="dh-ct-khoi__tieu-de">Danh sách sản phẩm (${num(items.length)} dòng)</h4>
            ${ord.applied_policy_code ? `<span class="tag tag--auto">Chính sách: ${esc(ord.applied_policy_code)}</span>` : ""}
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
            <h4 class="dh-ct-khoi__tieu-de">Tổng hợp giá trị &amp; Thanh toán</h4>
            ${ord.applied_voucher_code ? `<span class="tag tag--chot">Voucher: ${esc(ord.applied_voucher_code)}</span>` : ""}
          </div>
          <div class="dh-tien-bang">
            <div class="dh-tien-dong"><span>Tạm tính hàng hóa</span><b class="mono">${esc(vnd0(fin.goods_subtotal_vnd))}</b></div>
            <div class="dh-tien-dong"><span>Ưu đãi khuyến mãi / voucher</span><b class="mono">${Number(fin.promo_discount_vnd || 0) > 0 ? `-${esc(vnd0(fin.promo_discount_vnd))}` : "0đ"}</b></div>
            <div class="dh-tien-dong"><span>Tiền hàng sau ưu đãi</span><b class="mono">${esc(vnd0(fin.goods_net_total_vnd))}</b></div>
            <div class="dh-tien-dong"><span>Phí vận chuyển</span><b class="mono">${esc(vnd0(fin.shipping_fee_vnd))}</b></div>
            <div class="dh-tien-dong"><span>Giảm phí vận chuyển</span><b class="mono">${Number(fin.shipping_discount_vnd || 0) > 0 ? `-${esc(vnd0(fin.shipping_discount_vnd))}` : "0đ"}</b></div>
            <div class="dh-tien-dong dh-tien-dong--tong"><span>Tổng khách phải thanh toán</span><span class="mono">${esc(vnd0(fin.payable_total_vnd))}</span></div>
            <div class="dh-tien-dong"><span>Doanh nghiệp đã thực nhận</span><b class="mono">${esc(vnd0(fin.actual_received_vnd))}</b></div>
            <div class="dh-tien-dong"><span>Còn phải thanh toán (COD dự kiến)</span><b class="mono">${esc(vnd0(fin.remaining_payable_vnd))}</b></div>
            ${Number(fin.so_tien_can_hoan_vnd || 0) > 0 ? `<div class="dh-tien-dong"><span>Số tiền cần hoàn cho khách</span><b class="mono nk-kq--err">${esc(vnd0(fin.so_tien_can_hoan_vnd))}</b></div>` : ""}
          </div>
        </section>

        <section class="dh-ct-khoi">
          <h4 class="dh-ct-khoi__tieu-de">Ghi chú đơn hàng</h4>
          <div class="dh-sub">${rec.shipping_note ? esc(rec.shipping_note) : "Không có ghi chú giao hàng."}</div>
          ${ord.ly_do_huy ? `<div class="dh-sub"><b>Lý do hủy đơn:</b> ${esc(ord.ly_do_huy)} (${esc(ord.huy_boi || "—")} · ${esc(dhFullTime(ord.huy_luc))})</div>` : ""}
        </section>
      </div>

      <div class="dh-ct-cot">
        <section class="dh-ct-khoi">
          <div class="dh-ct-khoi__dau">
            <h4 class="dh-ct-khoi__tieu-de">8 trục trạng thái độc lập</h4>
            <span class="dh-sub">Chế độ: <code>${esc(ord.che_do_giao_dich || "b1_lean")}</code></span>
          </div>
          <div class="dh-truc-luoi">${bang8TrucHtml}</div>
        </section>

        <section class="dh-ct-khoi">
          <div class="dh-ct-khoi__dau">
            <h4 class="dh-ct-khoi__tieu-de">Hồ sơ gốc Customer 360 &amp; Người nhận</h4>
            ${c360 && coKhachDoc ? `<button type="button" class="btn btn--sm btn--ghost" data-dh-mo-khach="${esc(c360.contact_id)}">Mở hồ sơ khách →</button>` : ""}
          </div>
          <dl class="dh-dl">
            <dt>Khách hàng (C360)</dt>
            <dd>${c360 ? `<b>${esc(c360.display_name || "Khách hàng")}</b> · <span class="mono">${esc(c360.phone || "Chưa có SĐT")}</span>` : "Chưa liên kết Customer 360"}</dd>
            <dt>Người nhận trên đơn</dt>
            <dd><b>${esc(rec.receiver_name || "—")}</b> · <span class="mono">${esc(rec.receiver_phone || "—")}</span></dd>
            <dt>Địa chỉ giao hàng</dt>
            <dd>${esc(rec.shipping_address || "—")}</dd>
            <dt>Hội thoại nguồn</dt>
            <dd>
              ${kenhHtml}
              ${conv && coHtDoc ? ` · <button type="button" class="nk-dt nk-dt--mo" data-dh-mo-conv="${esc(conv.id)}">Mở hội thoại →</button>` : ""}
            </dd>
          </dl>
        </section>

        <section class="dh-ct-khoi">
          <h4 class="dh-ct-khoi__tieu-de">Chứng từ ERPNext &amp; Đồng bộ</h4>
          <dl class="dh-dl">
            <dt>Sales Order</dt>
            <dd class="mono">${ord.erp_ma_don ? `<b>${esc(ord.erp_ma_don)}</b>` : "Chưa lập (chờ xác nhận / phê duyệt)"}</dd>
            <dt>Phiên bản chứng từ</dt>
            <dd class="mono">rev ${num(ord.erp_order_revision || 0)}</dd>
            <dt>Phiếu xuất kho (DN)</dt>
            <dd class="mono">${ord.erp_delivery_note ? `<b>${esc(ord.erp_delivery_note)}</b>` : "Chưa xuất kho"}</dd>
            <dt>Mã khách ERPNext</dt>
            <dd class="mono">${esc(ord.erp_customer_id || c360?.erp_customer_id || "—")}</dd>
            <dt>Quote token gốc</dt>
            <dd class="mono">${esc(ord.quote_token_goc || "—")}</dd>
            <dt>Tạo / Duyệt bởi</dt>
            <dd>${esc(ord.tao_boi || "—")} (${esc(dhFullTime(ord.created_at))})${ord.duyet_boi ? ` · Duyệt: ${esc(ord.duyet_boi)} (${esc(dhFullTime(ord.duyet_luc))})` : ""}</dd>
          </dl>
        </section>
      </div>
    </div>`;
}

function dhVeTabVanChuyen(ct) {
  const ax = ct.axes || {};
  const sh = ct.shipping || {};
  const fin = ct.financial || {};
  const timeline = Array.isArray(sh.tracking_timeline) ? sh.tracking_timeline : [];
  const wbRec = sh.waybill_reconciliation || null;

  const tlHtml = timeline.length ? `
    <ol class="dh-tl">
      ${timeline.map((b) => `
        <li>
          <div class="dh-tl__head">
            <b>${esc(NHAN_GIAO[b.status] ? dhCapFirst(NHAN_GIAO[b.status]) : (b.status || "Cập nhật"))}</b>
            <span>${esc(dhFullTime(b.time))}</span>
          </div>
          ${b.description ? `<div class="dh-sub">${esc(b.description)}</div>` : ""}
        </li>`).join("")}
    </ol>` : '<p class="empty">Chưa có sự kiện hành trình từ hãng vận chuyển.</p>';

  return `
    <div class="dh-ct-luoi">
      <div class="dh-ct-cot">
        <section class="dh-ct-khoi">
          <div class="dh-ct-khoi__dau">
            <h4 class="dh-ct-khoi__tieu-de">Thông tin vận đơn &amp; Bàn giao kho</h4>
            ${dhTheTruc("van_chuyen", ax.van_chuyen)}
          </div>
          <dl class="dh-dl">
            <dt>Đơn vị vận chuyển</dt>
            <dd>${sh.don_vi_van_chuyen ? esc(String(sh.don_vi_van_chuyen).toUpperCase()) : "Chưa gán hãng vận chuyển"}</dd>
            <dt>Mã vận đơn</dt>
            <dd class="mono">${sh.ma_van_don ? `<b>${esc(sh.ma_van_don)}</b>` : "Chưa tạo vận đơn"}</dd>
            <dt>Trạng thái hãng báo</dt>
            <dd>${sh.trang_thai_giao_hang ? esc(dhCapFirst(NHAN_GIAO[sh.trang_thai_giao_hang] || sh.trang_thai_giao_hang)) : "—"}</dd>
            <dt>Bằng chứng bàn giao</dt>
            <dd>${sh.handoff_evidence_ref ? `<code>${esc(sh.handoff_evidence_ref)}</code> (${esc(sh.handoff_verified_by || "—")} · ${esc(dhFullTime(sh.handoff_verified_at))})` : "Chưa ghi nhận bàn giao xuất kho"}</dd>
            ${wbRec ? `<dt>Đối soát yêu cầu vận đơn</dt><dd>${esc(VAN_DON_YEU_CAU_LABEL[wbRec.status] || wbRec.status)} · mã tham chiếu <code>${esc(wbRec.client_order_code || "—")}</code>${wbRec.last_error ? ` · ${esc(wbRec.last_error)}` : ""}</dd>` : ""}
          </dl>
        </section>

        <section class="dh-ct-khoi">
          <h4 class="dh-ct-khoi__tieu-de">Hành trình giao hàng</h4>
          ${tlHtml}
        </section>
      </div>

      <div class="dh-ct-cot">
        <section class="dh-ct-khoi">
          <h4 class="dh-ct-khoi__tieu-de">Phí vận chuyển &amp; Tách bạch 4 chỉ số COD</h4>
          <div class="dh-tien-bang">
            <div class="dh-tien-dong"><span>Phí vận chuyển trên đơn</span><b class="mono">${esc(vnd0(fin.shipping_fee_vnd))}</b></div>
            <div class="dh-tien-dong"><span>Giảm phí vận chuyển</span><b class="mono">${Number(fin.shipping_discount_vnd || 0) > 0 ? `-${esc(vnd0(fin.shipping_discount_vnd))}` : "0đ"}</b></div>
            <div class="dh-tien-dong"><span>Phí vận chuyển thực thu</span><b class="mono">${esc(vnd0(fin.shipping_fee_final_vnd))}</b></div>
            <div class="dh-tien-dong dh-tien-dong--tong"><span>1. COD yêu cầu hãng thu hộ</span><span class="mono">${esc(vnd0(fin.cod_yeu_cau_thu_ho_vnd))}</span></div>
            <div class="dh-tien-dong"><span>2. Hãng vận chuyển báo đã thu</span><b class="mono">${esc(vnd0(fin.cod_hang_bao_da_thu_vnd))}</b></div>
            <div class="dh-tien-dong"><span>3. Trạng thái đối soát COD</span><b>${esc(DH_DOI_SOAT_COD_LABEL[fin.trang_thai_doi_soat_cod] || fin.trang_thai_doi_soat_cod || "—")}</b></div>
            <div class="dh-tien-dong"><span>4. Tiền doanh nghiệp thực nhận</span><b class="mono">${esc(vnd0(fin.actual_received_vnd))}</b></div>
          </div>
          <p class="dh-sub">Quy tắc tài chính B1-Lean: Trạng thái hãng báo giao thành công không tự động đánh dấu đơn đã thanh toán khi doanh nghiệp chưa ghi nhận thực nhận tiền trên sổ thanh toán.</p>
        </section>
      </div>
    </div>`;
}

function dhVeTabLichSu(ct) {
  const ledger = ct.payment_ledger || [];
  const revs = ct.erp_revisions || [];
  const cmds = ct.commands || [];
  const audits = ct.audit_history || [];

  const ledgerHtml = ledger.length ? `
    <div class="bang-cuon">
      <table class="bang">
        <thead>
          <tr>
            <th>Thời điểm nhận</th>
            <th>Phương thức</th>
            <th class="bang__so">Số tiền thực nhận</th>
            <th>Tham chiếu / Vận đơn</th>
            <th>Người ghi / Ghi chú</th>
          </tr>
        </thead>
        <tbody>
          ${ledger.map((tx) => `
            <tr>
              <td>${esc(dhFullTime(tx.paid_at || tx.created_at))}</td>
              <td>${esc(tx.payment_method_label || DH_PT_THANH_TOAN_LABEL[tx.payment_method] || tx.payment_method)}</td>
              <td class="bang__so mono"><b>+${esc(vnd0(tx.amount_vnd))}</b></td>
              <td class="mono">${esc([tx.reference_code, tx.carrier_waybill_ref].filter(Boolean).join(" · ") || "—")}</td>
              <td><b>${esc(tx.recorded_by || "—")}</b>${tx.note ? `<div class="dh-sub">${esc(tx.note)}</div>` : ""}</td>
            </tr>`).join("")}
        </tbody>
      </table>
    </div>` : '<p class="empty">Chưa có bút toán thanh toán nào được ghi nhận (sổ chỉ-thêm, không sửa/xóa).</p>';

  const revHtml = revs.length ? `
    <div class="bang-cuon">
      <table class="bang">
        <thead>
          <tr>
            <th>Rev</th>
            <th>Sales Order / DN</th>
            <th>Thao tác / Nhánh ERP</th>
            <th class="bang__so">Tổng phải thu</th>
            <th>Giữ hàng (SRE)</th>
            <th>Người thực hiện / Lý do</th>
          </tr>
        </thead>
        <tbody>
          ${revs.map((r) => `
            <tr>
              <td class="mono"><b>#${num(r.revision_no)}</b> ${r.is_active ? '<span class="tag tag--chot">Hiện hành</span>' : ""}</td>
              <td class="mono">
                <b>${esc(r.sales_order_name)}</b>
                ${r.previous_sales_order_name ? `<div class="dh-sub">Thay thế: ${esc(r.previous_sales_order_name)}</div>` : ""}
                ${r.delivery_note_name ? `<div class="dh-sub">DN: ${esc(r.delivery_note_name)}</div>` : ""}
              </td>
              <td><b>${esc(r.action_type)}</b>${r.erp_branch ? `<div class="dh-sub">${esc(r.erp_branch)}</div>` : ""}</td>
              <td class="bang__so mono">${esc(vnd0(r.payable_total_vnd))}</td>
              <td class="mono">${(r.sre_names || []).length ? esc(r.sre_names.join(", ")) : "—"}</td>
              <td><b>${esc(r.actor)}</b> · ${esc(dhFullTime(r.created_at))}${r.reason ? `<div class="dh-sub">${esc(r.reason)}</div>` : ""}</td>
            </tr>`).join("")}
        </tbody>
      </table>
    </div>` : '<p class="empty">Chưa phát sinh phiên bản chứng từ Sales Order trên ERPNext.</p>';

  const cmdHtml = cmds.length ? `
    <div class="bang-cuon">
      <table class="bang">
        <thead>
          <tr>
            <th>Thời gian</th>
            <th>Loại lệnh</th>
            <th>Trạng thái</th>
            <th>Chứng từ ERP</th>
            <th>Khóa chống trùng / Ghi chú lỗi</th>
          </tr>
        </thead>
        <tbody>
          ${cmds.map((c) => {
            const tone = c.status === "succeeded" ? "chot" : (c.status === "rejected" ? "huy" : "duyet");
            return `
              <tr>
                <td>${esc(dhFullTime(c.created_at))}</td>
                <td><b>${esc(dhMoTaLoaiLenh(c.command_type))}</b><div class="dh-sub">${esc(c.actor)}</div></td>
                <td><span class="tag tag--${tone}">${esc(c.status)}</span><div class="dh-sub">lần thử ${num(c.attempt_count)}/${num(c.max_attempts)}</div></td>
                <td class="mono">${esc(c.erp_doc_name || "—")}${c.erp_revision != null ? ` (rev ${num(c.erp_revision)})` : ""}</td>
                <td><code class="sp-code">${esc(c.idempotency_key)}</code>${c.error_message ? `<div class="dh-sub">${esc(c.error_message)}</div>` : ""}</td>
              </tr>`;
          }).join("")}
        </tbody>
      </table>
    </div>` : '<p class="empty">Chưa có lệnh giao dịch ERPNext nào trên đơn này.</p>';

  const auditHtml = audits.length ? `
    <ol class="dh-tl">
      ${audits.map((ev) => `
        <li>
          <div class="dh-tl__head">
            <b>${esc(ev.label || ev.kind)}</b>
            <span>${esc(ev.actor || "Hệ thống")} · ${esc(dhFullTime(ev.created_at))}</span>
          </div>
          <div class="dh-sub mono">${esc(ev.kind)}</div>
        </li>`).join("")}
    </ol>` : '<p class="empty">Chưa có sự kiện kiểm toán.</p>';

  return `
    <div class="dh-ct-cot">
      <section class="dh-ct-khoi">
        <div class="dh-ct-khoi__dau">
          <h4 class="dh-ct-khoi__tieu-de">Sổ giao dịch thanh toán (Append-only)</h4>
          <span class="dh-sub">${num(ledger.length)} bút toán</span>
        </div>
        ${ledgerHtml}
      </section>

      <section class="dh-ct-khoi">
        <div class="dh-ct-khoi__dau">
          <h4 class="dh-ct-khoi__tieu-de">Lịch sử phiên bản chứng từ ERPNext</h4>
          <span class="dh-sub">${num(revs.length)} phiên bản</span>
        </div>
        ${revHtml}
      </section>

      <section class="dh-ct-khoi">
        <div class="dh-ct-khoi__dau">
          <h4 class="dh-ct-khoi__tieu-de">Lệnh giao dịch bền vững &amp; Đối soát</h4>
          <span class="dh-sub">${num(cmds.length)} lệnh</span>
        </div>
        ${cmdHtml}
      </section>

      <section class="dh-ct-khoi">
        <h4 class="dh-ct-khoi__tieu-de">Nhật ký kiểm toán đơn hàng</h4>
        ${auditHtml}
      </section>
    </div>`;
}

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

function dhVeChiTiet(ct) {
  const modal = dhMoModalChiTietDom();
  if (!modal || !ct) return;

  if (dhState.cheDoSua && typeof window.donTaoVeTrongChiTiet === "function") {
    window.donTaoVeTrongChiTiet(modal, ct);
    return;
  }

  const ord = ct.order || {};
  const ax = ct.axes || {};
  const tab = ["tong_quan", "van_chuyen", "lich_su"].includes(dhState.tab) ? dhState.tab : "tong_quan";
  dhState.tab = tab;

  const thanTab = tab === "van_chuyen"
    ? dhVeTabVanChuyen(ct)
    : (tab === "lich_su" ? dhVeTabLichSu(ct) : dhVeTabTongQuan(ct));

  modal.innerHTML = `
    <div class="cong__form">
      <div class="sp-modal__dau">
        <div>
          <div class="dh-chan-nhom">
            <h2 class="sp-modal__tieu-de mono" id="orderDetailTitle" tabindex="-1">${esc(ord.ma_don)}</h2>
            ${dhTheTruc("thuong_mai", ax.thuong_mai)}
            ${ax.phe_duyet === "cho_duyet" ? dhTheTruc("phe_duyet", ax.phe_duyet) : dhTheTruc("giu_hang", ax.giu_hang)}
            ${dhTheTruc("thanh_toan", ax.thanh_toan)}
          </div>
          <p class="sp-modal__phu">
            Tạo lúc ${esc(dhFullTime(ord.created_at))} bởi <b>${esc(ord.tao_boi || "—")}</b>
            ${ord.erp_ma_don ? ` · ERPNext: <b class="mono">${esc(ord.erp_ma_don)}</b> (rev ${num(ord.erp_order_revision)})` : " · Chưa sinh Sales Order ERPNext"}
          </p>
        </div>
        <button type="button" class="btn btn--sm btn--ghost sp-modal__dong" data-odong="1" aria-label="Đóng chi tiết đơn hàng">✕</button>
      </div>

      <div class="kho-ct-tabs" role="tablist" aria-label="Chi tiết đơn hàng">
        <button type="button" role="tab" class="kho-ct-tab dh-tab${tab === "tong_quan" ? " is-on" : ""}" data-otab="tong_quan" aria-selected="${tab === "tong_quan"}">Tổng quan</button>
        <button type="button" role="tab" class="kho-ct-tab dh-tab${tab === "van_chuyen" ? " is-on" : ""}" data-otab="van_chuyen" aria-selected="${tab === "van_chuyen"}">Vận chuyển</button>
        <button type="button" role="tab" class="kho-ct-tab dh-tab${tab === "lich_su" ? " is-on" : ""}" data-otab="lich_su" aria-selected="${tab === "lich_su"}">Lịch sử (${num((ct.payment_ledger || []).length + (ct.erp_revisions || []).length)})</button>
      </div>

      <div class="sp-modal__than">
        ${dhVeBannerCanhBaoChiTiet(ct)}
        ${thanTab}
      </div>

      <div class="sp-modal__chan">
        ${dhVeChanChiTiet(ct)}
      </div>
    </div>`;
}

async function dhTaiChiTiet(orderId, cuon = false, tuyChon = {}) {
  dhGanSuKienChiTiet();
  const truocId = dhState.openId;
  const giuTab = Boolean(tuyChon && tuyChon.tab);
  if (giuTab && ["tong_quan", "van_chuyen", "lich_su", "erp"].includes(tuyChon.tab)) {
    dhState.tab = tuyChon.tab === "erp" ? "lich_su" : tuyChon.tab;
  } else if (truocId !== orderId) {
    dhState.tab = "tong_quan";
  }
  if (!tuyChon?.moCheDoSua && truocId !== orderId) {
    dhState.cheDoSua = false;
  }

  dhState.openId = String(orderId);
  $$("#orders .dh-tr").forEach((r) => r.classList.toggle("is-on", r.dataset.dhRow === String(orderId)));

  const req = ++dhState.detailRequest;
  const modal = dhMoModalChiTietDom();
  if (modal && (!dhState.detail || String(dhState.detail?.order?.id) !== String(orderId)) && !tuyChon?.imLang) {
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
    if (req !== dhState.detailRequest || dhState.openId !== String(orderId)) return;
    dhState.detail = ct;

    if (tuyChon?.moCheDoSua && (ct.allowed_actions?.can_amend_shipping_info || ct.allowed_actions?.can_amend_items_or_promo) && coQuyen("don.sua")) {
      dhState.cheDoSua = true;
      if (typeof window.donTaoKhoiTaoSuaTuChiTiet === "function") {
        window.donTaoKhoiTaoSuaTuChiTiet(ct);
      }
    }

    dhVeChiTiet(ct);
    if ((!tuyChon || tuyChon.lichSu !== "none") && truocId !== String(orderId) && typeof _dongBoUrl === "function") {
      _dongBoUrl("push");
    }
    if (cuon) {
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

    const btnDoiSoat = e.target.closest("[data-dh-ct-doi-soat]");
    if (btnDoiSoat) {
      dhThucThiDoiSoatDon(btnDoiSoat.dataset.dhCtDoiSoat, btnDoiSoat.dataset.dhCmdId || "");
    }
  });

  document.addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape" || !dhState.openId) return;
    if (typeof hoiDangMo !== "undefined" && hoiDangMo) return;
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

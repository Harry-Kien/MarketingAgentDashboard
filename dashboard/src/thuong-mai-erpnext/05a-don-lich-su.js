/* ---------------- Tab Lịch sử đơn hàng (Lịch sử hoạt động, Thanh toán & Accordion kỹ thuật ERPNext) ---------------- */

const _DH_HOAT_DONG_META = {
  "order.created": { key: "create", ten: "Tạo đơn hàng" },
  "commerce.order_request.created": { key: "request", ten: "Tạo yêu cầu đặt hàng" },
  "commerce.order.confirmed": { key: "confirm", ten: "Xác nhận đơn hàng" },
  "order.approve": { key: "confirm", ten: "Xác nhận đơn hàng" },
  confirm: { key: "confirm", ten: "Xác nhận đơn hàng" },
  confirm_order: { key: "confirm", ten: "Xác nhận đơn hàng" },
  "commerce.order.amended": { key: "amend", ten: "Cập nhật đơn hàng" },
  amend_shipping_info: { key: "amend", ten: "Cập nhật thông tin giao nhận" },
  amend_in_place: { key: "amend", ten: "Cập nhật sản phẩm / ưu đãi" },
  cancel_and_amend: { key: "amend", ten: "Cập nhật sản phẩm / ưu đãi" },
  amend_items_or_promo: { key: "amend", ten: "Cập nhật sản phẩm / ưu đãi" },
  amend_order: { key: "amend", ten: "Cập nhật đơn hàng" },
  "commerce.order.cancelled": { key: "cancel", ten: "Hủy đơn hàng" },
  "order.cancel": { key: "cancel", ten: "Hủy đơn hàng" },
  cancel: { key: "cancel", ten: "Hủy đơn hàng" },
  cancel_order: { key: "cancel", ten: "Hủy đơn hàng" },
  "commerce.order.delivered": { key: "deliver", ten: "Bàn giao và xuất kho" },
  deliver: { key: "deliver", ten: "Bàn giao và xuất kho" },
  deliver_order: { key: "deliver", ten: "Bàn giao và xuất kho" },
  "commerce.payment.recorded": { key: "payment", ten: "Ghi nhận thanh toán" },
  "shipping.created": { key: "waybill_create", ten: "Tạo vận đơn" },
  "shipping.waybill_cancelled": { key: "waybill_cancel", ten: "Hủy vận đơn" },
  "shipping.status_changed": { key: "waybill_status", ten: "Cập nhật trạng thái giao hàng" },
  "commerce.cod.carrier_reported": { key: "cod_report", ten: "Hãng vận chuyển xác nhận thu hộ COD" },
  "shipping.cod_discrepancy": { key: "cod_diff", ten: "Phát hiện lệch số tiền COD" },
  "shipping.cod_unconfirmed_pending_reconcile": { key: "cod_wait", ten: "Đã giao hàng — chờ xác nhận COD" },
  "shipping.carrier_cancelled_outside_order_cancel": { key: "waybill_ext_cancel", ten: "Hãng vận chuyển báo hủy vận đơn" },
  "shipping.returning": { key: "waybill_return", ten: "Đơn hàng đang hoàn về" },
  "shipping.returned_cho_kiem_hang": { key: "waybill_returned", ten: "Hàng hoàn về kho — chờ kiểm tra" },
  "shipping.restocked": { key: "restocked", ten: "Hoàn hàng về kho" },
  "order.xin_huy": { key: "ask_cancel", ten: "Ghi nhận yêu cầu hủy đơn" },
  "order.xin_doi_tra": { key: "ask_return", ten: "Ghi nhận yêu cầu đổi trả" },
};

const _DH_SU_KIEN_KY_THUAT_PREFIX = [
  "commerce.quote.",
  "commerce.command.",
  "commerce.reconcile.",
  "shipping.erp_sync",
  "shipping.b1_lean_",
  "shipping.reconcile_",
  "shipping.bao_khach_",
  "shipping.webhook_",
  "order.action_result.",
];

const _DH_NHAN_TRUONG_DOI = {
  receiver_name: "Người nhận",
  receiver_phone: "Số điện thoại",
  shipping_address: "Địa chỉ giao hàng",
  shipping_note: "Ghi chú giao hàng",
  khach_ten: "Người nhận",
  khach_sdt: "Số điện thoại",
  khach_dia_chi: "Địa chỉ giao hàng",
  ghi_chu: "Ghi chú giao hàng",
  items: "Sản phẩm",
  voucher_code: "Mã voucher",
  shipping_fee_vnd: "Phí vận chuyển",
};

function _dhLaSuKienKyThuat(kind) {
  const k = String(kind || "").trim().toLowerCase();
  if (!k) return true;
  if (_DH_HOAT_DONG_META[k]) return false;
  return _DH_SU_KIEN_KY_THUAT_PREFIX.some((p) => k.startsWith(p));
}

function _dhTrichChiTietThayDoi(detail) {
  if (!detail || typeof detail !== "object") return { lyDo: "", thayDoi: [] };
  const lyDo = String(
    detail.amend_reason || detail.cancel_reason || detail.reason || detail.ly_do || detail.ly_do_huy || ""
  ).trim();
  const thayDoi = [];
  if (detail.amount_vnd != null && Number.isFinite(Number(detail.amount_vnd))) {
    const pt = detail.payment_method ? (DH_PT_THANH_TOAN_LABEL[detail.payment_method] || "") : "";
    thayDoi.push(`Số tiền: +${vnd0(detail.amount_vnd)}${pt ? ` (${pt})` : ""}`);
  }
  const cu = detail.old_payable_total_vnd ?? detail.previous_payable_total_vnd ?? detail.tong_truoc_vnd;
  const moi = detail.new_payable_total_vnd ?? detail.payable_total_vnd ?? detail.tong_phai_thu;
  if (cu != null && moi != null && Number(cu) !== Number(moi)) {
    thayDoi.push(`Tổng thanh toán: ${vnd0(cu)} → ${vnd0(moi)}`);
  } else if (moi != null && Number.isFinite(Number(moi)) && Number(moi) > 0 && !detail.amount_vnd) {
    thayDoi.push(`Tổng thanh toán: ${vnd0(moi)}`);
  }
  if (detail.ma_van_don) thayDoi.push(`Mã vận đơn: ${detail.ma_van_don}`);
  const dsTruong = Array.isArray(detail.changed_fields) ? detail.changed_fields
    : (Array.isArray(detail.truong_thay_doi) ? detail.truong_thay_doi : []);
  if (dsTruong.length) {
    const tenTruong = dsTruong.map((f) => _DH_NHAN_TRUONG_DOI[String(f)] || String(f)).filter(Boolean);
    if (tenTruong.length) thayDoi.push(`Đã đổi: ${tenTruong.join(", ")}`);
  }
  if (detail.note && !lyDo) thayDoi.push(`Ghi chú: ${detail.note}`);
  return { lyDo, thayDoi };
}

function _dhGopLichSuHoatDong(ct) {
  const ord = ct.order || {};
  const audits = Array.isArray(ct.audit_history) ? ct.audit_history : [];
  const revs = Array.isArray(ct.erp_revisions) ? ct.erp_revisions : [];
  const danhSach = [];

  const timMucTrung = (key, tsMs, actor) => danhSach.find((m) => {
    if (m.key !== key) return false;
    if (m.tsMs && tsMs && Math.abs(m.tsMs - tsMs) <= 90000) return true;
    return !m.tsMs && !tsMs && m.actor === actor;
  });

  // 1. Lấy các hoạt động nghiệp vụ từ nhật ký sự kiện (bỏ qua sự kiện kỹ thuật thuần)
  for (const ev of audits) {
    const kind = String(ev.kind || "").trim();
    if (_dhLaSuKienKyThuat(kind)) continue;
    const meta = _DH_HOAT_DONG_META[kind] || { key: kind, ten: ev.label || "Cập nhật đơn hàng" };
    const tsMs = ev.created_at ? new Date(ev.created_at).getTime() : 0;
    const actor = String(ev.actor || "Hệ thống").trim();
    const { lyDo, thayDoi } = _dhTrichChiTietThayDoi(ev.detail);
    const trung = timMucTrung(meta.key, tsMs, actor);
    if (trung) {
      if (!trung.lyDo && lyDo) trung.lyDo = lyDo;
      for (const d of thayDoi) if (!trung.thayDoi.includes(d)) trung.thayDoi.push(d);
      continue;
    }
    danhSach.push({ key: meta.key, ten: meta.ten, time: ev.created_at, tsMs, actor, lyDo, thayDoi });
  }

  // 2. Bổ sung hoặc ghép lý do / tổng tiền thật từ phiên bản đơn (tránh nhân đôi cùng hoạt động)
  for (const r of revs) {
    const act = String(r.action_type || "").trim();
    const meta = _DH_HOAT_DONG_META[act] || { key: act || "update", ten: "Cập nhật đơn hàng" };
    const tsMs = r.created_at ? new Date(r.created_at).getTime() : 0;
    const actor = String(r.actor || "Hệ thống").trim();
    const lyDo = String(r.reason || "").trim();
    const thayDoi = [];
    if (r.payable_total_vnd != null && Number(r.payable_total_vnd) > 0) {
      thayDoi.push(`Tổng thanh toán: ${vnd0(r.payable_total_vnd)}`);
    }
    const trung = timMucTrung(meta.key, tsMs, actor);
    if (trung) {
      if (meta.ten !== "Cập nhật đơn hàng" && trung.ten === "Cập nhật đơn hàng") trung.ten = meta.ten;
      if (!trung.lyDo && lyDo) trung.lyDo = lyDo;
      for (const d of thayDoi) if (!trung.thayDoi.some((x) => x.startsWith("Tổng thanh toán:"))) trung.thayDoi.push(d);
      continue;
    }
    danhSach.push({ key: meta.key, ten: meta.ten, time: r.created_at, tsMs, actor, lyDo, thayDoi });
  }

  // 3. Nếu đơn cũ chưa có nhật ký sự kiện hay phiên bản nào, chỉ dùng mốc thời gian thật trên bản ghi đơn
  if (!danhSach.length) {
    if (ord.created_at) {
      danhSach.push({
        key: "create", ten: "Tạo đơn hàng", time: ord.created_at,
        tsMs: new Date(ord.created_at).getTime(), actor: ord.tao_boi || "Hệ thống", lyDo: "", thayDoi: [],
      });
    }
    if (ord.duyet_luc) {
      danhSach.push({
        key: "confirm", ten: "Xác nhận đơn hàng", time: ord.duyet_luc,
        tsMs: new Date(ord.duyet_luc).getTime(), actor: ord.duyet_boi || "Hệ thống", lyDo: "", thayDoi: [],
      });
    }
    if (ord.huy_luc) {
      danhSach.push({
        key: "cancel", ten: "Hủy đơn hàng", time: ord.huy_luc,
        tsMs: new Date(ord.huy_luc).getTime(), actor: ord.huy_boi || "Hệ thống",
        lyDo: String(ord.ly_do_huy || "").trim(), thayDoi: [],
      });
    }
  }

  return danhSach.sort((a, b) => (b.tsMs || 0) - (a.tsMs || 0));
}

function dhVeTabLichSu(ct) {
  const ord = ct.order || {};
  const ledger = ct.payment_ledger || [];
  const revs = ct.erp_revisions || [];
  const cmds = ct.commands || [];
  const audits = ct.audit_history || [];
  const hoatDong = _dhGopLichSuHoatDong(ct);
  const moTech = dhState.techAccOpenOrderId === String(ord.id);

  const hoatDongHtml = hoatDong.length ? `
    <ol class="dh-timeline">
      ${hoatDong.map((m) => `
        <li>
          <b>${esc(m.ten)}</b>
          <time>${esc(dhFullTime(m.time))} · ${esc(m.actor)}</time>
          ${m.lyDo ? `<div class="dh-sub">Lý do: ${esc(m.lyDo)}</div>` : ""}
          ${m.thayDoi.length ? `<div class="dh-sub">${esc(m.thayDoi.join(" · "))}</div>` : ""}
        </li>`).join("")}
    </ol>` : '<p class="empty">Chưa có lịch sử hoạt động trên đơn hàng này.</p>';

  const ledgerHtml = ledger.length ? `
    <div class="bang-cuon">
      <table class="bang dh-ls-tt-bang">
        <thead>
          <tr>
            <th>Thời điểm</th>
            <th>Phương thức</th>
            <th class="bang__so">Số tiền</th>
            <th>Mã tham chiếu</th>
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
    </div>` : '<p class="empty">Chưa có giao dịch thanh toán nào.</p>';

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
    </div>` : '<p class="empty">Chưa có phiên bản chứng từ ERPNext.</p>';

  const cmdHtml = cmds.length ? `
    <div class="bang-cuon">
      <table class="bang">
        <thead>
          <tr>
            <th>Thời gian</th>
            <th>Loại lệnh</th>
            <th>Trạng thái</th>
            <th>Chứng từ ERP</th>
            <th>Khóa chống trùng / Lỗi</th>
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
    </div>` : '<p class="empty">Chưa có lệnh xử lý ERPNext.</p>';

  const auditTechHtml = audits.length ? `
    <ol class="dh-timeline">
      ${audits.map((ev) => `
        <li>
          <b>${esc(ev.label || ev.kind)}</b>
          <time>${esc(dhFullTime(ev.created_at))} · ${esc(ev.actor || "Hệ thống")}</time>
          <div class="dh-sub mono">${esc(ev.kind)}</div>
        </li>`).join("")}
    </ol>` : '<p class="empty">Chưa có bản ghi kiểm toán kỹ thuật.</p>';

  return `
    <div class="dh-ct-cot">
      <section class="dh-ct-khoi">
        <div class="dh-ct-khoi__dau">
          <h4 class="dh-ct-khoi__tieu-de">Lịch sử hoạt động</h4>
          <span class="dh-sub">${num(hoatDong.length)} hoạt động</span>
        </div>
        ${hoatDongHtml}
      </section>

      <section class="dh-ct-khoi">
        <div class="dh-ct-khoi__dau">
          <h4 class="dh-ct-khoi__tieu-de">Lịch sử thanh toán</h4>
          <span class="dh-sub">${num(ledger.length)} giao dịch</span>
        </div>
        ${ledgerHtml}
      </section>

      <details class="dh-ct-khoi dh-ship-acc" data-dh-tech-acc="${esc(ord.id)}"${moTech ? " open" : ""}>
        <summary class="dh-ship-acc__dau">
          <span class="dh-ship-acc__trai">
            <span class="dh-ship-acc__tieu">Chi tiết kỹ thuật và đồng bộ ERPNext</span>
            <span class="dh-sub">${num(revs.length)} phiên bản · ${num(cmds.length)} lệnh · ${num(audits.length)} kiểm toán</span>
          </span>
          <svg class="dh-ship-acc__mui" width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="m6 9 6 6 6-6" />
          </svg>
        </summary>
        <div class="dh-ship-acc__than">
          <div class="dh-ct-cot">
            <section class="dh-ct-khoi">
              <div class="dh-ct-khoi__dau">
                <h5 class="dh-ct-khoi__tieu-de">Phiên bản chứng từ ERPNext</h5>
                <span class="dh-sub">${num(revs.length)} phiên bản</span>
              </div>
              ${revHtml}
            </section>
            <section class="dh-ct-khoi">
              <div class="dh-ct-khoi__dau">
                <h5 class="dh-ct-khoi__tieu-de">Lệnh xử lý &amp; đối soát</h5>
                <span class="dh-sub">${num(cmds.length)} lệnh</span>
              </div>
              ${cmdHtml}
            </section>
            <section class="dh-ct-khoi">
              <div class="dh-ct-khoi__dau">
                <h5 class="dh-ct-khoi__tieu-de">Nhật ký kiểm toán kỹ thuật</h5>
                <span class="dh-sub">${num(audits.length)} sự kiện</span>
              </div>
              ${auditTechHtml}
            </section>
          </div>
        </div>
      </details>
    </div>`;
}

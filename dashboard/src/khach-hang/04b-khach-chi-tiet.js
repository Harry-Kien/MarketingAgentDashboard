/* Customer 360 — modal bốn tab, dùng lại ngăn xếp modal CM-08. */
const KH_TABS = [{id:"tong_quan",nhan:"Tổng quan"},{id:"hoi_thoai",nhan:"Tương tác"},{id:"don_hang",nhan:"Đơn hàng"},{id:"lich_su",nhan:"Lịch sử & quyền riêng tư"}];
const KH_TRANG_THAI = {active:"Đang hoạt động",merged:"Đã hợp nhất",deleted:"Đã xóa"};
const KH_AI_NGUON = {hanh_dong:"Từ hành động AI",don_hang:"Từ đơn hàng",khach_noi:"Khách cung cấp",agent_ghi:"AI ghi nhận"};
const KH_CONSENT_NHAN = {granted:"Đồng ý",denied:"Từ chối",withdrawn:"Rút lại"};
const KH_RT_TRANG_THAI = {pending_approval:"Chờ người khác duyệt",approved:"Đã duyệt",running:"Đang chờ xử lý tiếp",completed:"Hoàn tất",cancelled:"Đã hủy",failed:"Lỗi thực hiện"};
const KH_RT_LOAI = {delete:"Xóa dữ liệu",export:"Xuất dữ liệu",retention:"Hết hạn lưu giữ"};
const KH_ERP_TRANG_THAI = {active:"Đang dùng",inactive:"Ngừng dùng"};
const KH_ERP_NGUON = {jit_order_confirm:"Tạo khi xác nhận đơn",customer_override:"Chọn khi lên đơn",historical_backfill:"Đối chiếu dữ liệu cũ",contact_merge:"Chuyển từ lần gộp",manual_reconcile:"Đối soát thủ công"};
const KH_CONSENT_MUC_DICH = {cham_soc:"Chăm sóc khách hàng",cskh:"Chăm sóc khách hàng",ai_memory:"Ghi nhớ thông tin phục vụ AI tư vấn",tu_van:"Tư vấn sản phẩm",khuyen_mai:"Gửi ưu đãi & khuyến mãi",marketing:"Thông tin tiếp thị"};
const KH_TEN_TRUONG_NHAT_KY = {
  display_name:"Tên khách hàng",
  phone:"Số điện thoại",
  email:"Email",
  status:"Trạng thái",
  label:"Nhãn địa chỉ",
  receiver_name:"Tên người nhận",
  receiver_phone:"Số điện thoại người nhận",
  full_address:"Địa chỉ đầy đủ",
  province_name:"Tỉnh / Thành phố",
  ward_name:"Phường / Xã",
  street_address:"Số nhà, tên đường",
  is_default:"Địa chỉ mặc định",
  notes:"Ghi chú",
  visibility:"Phạm vi hiển thị",
};
function khDuocSua(c) { return coQuyen("khach.sua") && !c.an_noi_dung && c.status === "active"; }
function khCoPii(c) { return !c.pii_masked && !c.an_noi_dung; }
function khLaQuanTri() { return typeof coQuyen === "function" && coQuyen("nguoi_dung.sua") && coQuyen("cau_hinh.sua"); }
function khNgayGioCuThe(iso) {
  if (!iso) return "—";
  if (typeof dhFullTime === "function") return dhFullTime(iso);
  try {
    return new Date(iso).toLocaleString("vi-VN", {
      timeZone:"Asia/Ho_Chi_Minh",
      day:"2-digit", month:"2-digit", year:"numeric",
      hour:"2-digit", minute:"2-digit",
    });
  } catch { return String(iso); }
}
function _vietHoaMoTaLichSu(moTa) {
  if (!moTa) return "";
  const dm = {...KH_TEN_TRUONG_NHAT_KY};
  (typeof truongKhach !== "undefined" && Array.isArray(truongKhach.ds) ? truongKhach.ds : [])
    .forEach((t) => { if (t?.ma && t?.nhan) dm[t.ma] = t.nhan; });
  return String(moTa).replace(/\b[a-z][a-z0-9_]*\b/g, (tu) => (Object.hasOwn(dm, tu) ? dm[tu] : tu));
}
function khDongChiTiet() { window.spDongModalLop($("#khachModal"), true); }
function khMoChiTiet() {
  const m = $("#khachModal");
  if (!m.classList.contains("is-off")) return;
  m.hidden = false;
  window.spMoModalLop(m, { onClose: () => {
    if (typeof _plDong === "function") _plDong(false);
    m.hidden = true; state.openContact = null; state.contactData = null; state.khachNhapTam = {};
    state.contactDetailSeq = (state.contactDetailSeq || 0) + 1;
    _dongBoUrl("replace");
  }});
}
function khDongGiaTri(nhan, gia) { return `<div class="kh-gia-tri"><span>${esc(nhan)}</span><div>${gia || "—"}</div></div>`; }
function _veTabTongQuan(c) {
  const points = (c.contact_points || []).map(p => `<div class="kh-dong-phang"><b>${esc(p.platform_name || p.handle || p.external_user_id || "Định danh")}</b>
    <span>${esc(tenKenhTiepNhan(p.channel,p.nen_tang_chuan || p.nen_tang,p.conv_channel))} · ${esc(p.account_name || "Chưa có tên tài khoản")}</span><small>${khLucTruoc(p.last_seen)}</small></div>`).join("");
  return `<section class="kh-sec">
    <div class="kh-sec__head"><h3 class="subhead">Thông tin hồ sơ</h3>${khDuocSua(c) ? '<button class="btn btn--sm" data-kh-sua> Sửa hồ sơ</button>' : ""}</div>
    ${khDongGiaTri("Tên khách hàng",esc(c.display_name))}
    ${khDongGiaTri("Số điện thoại",esc(c.phone || "Chưa có"))}${khDongGiaTri("Email",esc(c.email || "Chưa có"))}
    ${khDongGiaTri("Trạng thái",esc(KH_TRANG_THAI[c.status] || c.status))}
    ${khDongGiaTri("Tương tác đầu tiên",khLucTruoc(c.first_seen))}${khDongGiaTri("Tương tác gần nhất",khLucTruoc(c.last_seen))}
    ${c.pii_masked ? '<p class="panel__note">Dữ liệu cá nhân đang được che theo quyền.</p>' : ""}
    </section><section class="kh-sec">${nhanKhachHtml(c)}</section>
    <section class="kh-sec"><h3 class="subhead">Các định danh kênh liên kết</h3>${points || '<p class="kh-empty">Chưa có định danh kênh.</p>'}</section>
    ${khVeDiaChi(c)}${oTruongKhach(c)}`;
}
function khVeDiaChi(c) {
  return `<section class="kh-sec"><div class="kh-sec__head"><h3 class="subhead">Sổ địa chỉ</h3>
    ${khDuocSua(c) && khCoPii(c) ? '<button class="btn btn--sm" data-kh-address="them">Thêm địa chỉ</button>' : ""}</div>
    ${(c.addresses || []).map(a => `<div class="kh-dong-phang">
      <div><b>${esc(a.label)}</b> ${a.is_default ? '<span class="pill pill--toi">Mặc định</span>' : ""}</div>
      <span>${esc(a.receiver_name)} · ${esc(a.receiver_phone)}</span><span>${esc(a.full_address)}</span>
      ${khDuocSua(c) && !a.pii_masked ? `<div class="row__nut">
        <button class="btn btn--sm btn--ghost" data-kh-address="${esc(a.id)}">Sửa</button>
        ${!a.is_default ? `<button class="btn btn--sm btn--ghost" data-kh-default="${esc(a.id)}">Đặt mặc định</button>` : ""}
        <button class="btn btn--sm btn--ghost" data-kh-del-address="${esc(a.id)}">Xóa</button></div>` : ""}
    </div>`).join("") || '<p class="kh-empty">Chưa có địa chỉ đã lưu.</p>'}</section>`;
}
function khVeTuongTac(c) {
  const mem = c._memory;
  const sua = khDuocSua(c);
  const basis = {
    explicit_consent:"Khách đã đồng ý cho phép AI ghi nhớ",
    cskh_operational_minimization:"Lưu thông tin cơ bản phục vụ CSKH (không lưu thông tin nhạy cảm)",
    scope_restricted:"Khách nằm ngoài phạm vi kênh phụ trách",
    blocked_by_withdrawal:"Khách đã yêu cầu ngừng ghi nhớ thông tin",
  };
  const trangThaiGhiNho = mem?.ai_memory_enabled
    ? "AI được dùng thông tin dưới đây để hỗ trợ tư vấn"
    : "AI tạm ngừng sử dụng thông tin ghi nhớ";
  return `<section class="kh-sec"><h3 class="subhead">Lịch sử hội thoại</h3>${_veTabHoiThoai(c)}</section>
    <section class="kh-sec"><h3 class="subhead">Thông tin AI ghi nhớ</h3>
    ${mem?.loi ? `<p class="kh-err" role="alert">${esc(mem.loi)}</p>` : mem ? `
      <p class="panel__note">${esc(trangThaiGhiNho)} · Căn cứ: ${esc(basis[mem.processing_basis] || "Theo chính sách bảo vệ dữ liệu")}</p>
      ${mem.items.map(m => `<div class="kh-dong-phang"><p>${esc(m.noi_dung)}</p>
        <small>${esc(KH_AI_NGUON[m.nguon] || m.nguon)} · ${khLucTruoc(m.luc)} · ${m.nhan_vien_xac_nhan ? "Nhân viên đã xác nhận" : "Chưa được nhân viên xác nhận"}</small>
        ${sua && !m.pii_redacted ? `<div class="row__nut"><button class="btn btn--sm" data-kh-memory="${esc(m.id)}">Sửa</button>
          ${!m.nhan_vien_xac_nhan ? `<button class="btn btn--sm" data-kh-confirm-memory="${esc(m.id)}">Xác nhận</button>` : ""}
          <button class="btn btn--sm btn--ghost" data-kh-del-memory="${esc(m.id)}">Xóa</button></div>` : ""}</div>`).join("") || '<p class="kh-empty">Chưa có thông tin ghi nhớ.</p>'}` : '<p class="kh-empty">Đang tải thông tin AI ghi nhớ…</p>'}</section>
    <section class="kh-sec"><div class="kh-sec__head"><h3 class="subhead">Ghi chú khách hàng</h3>
      ${sua ? '<button class="btn btn--sm" data-kh-note="them">Thêm ghi chú</button>' : ""}</div>
      <p class="panel__note">Ghi chú nội bộ để nhân viên bàn giao chăm sóc; không đưa vào thông tin AI ghi nhớ.</p>
      ${(c.notes || []).map(n => `<article class="kh-dong-phang"><p>${esc(n.body)}</p>
        <small>${esc(n.author_name || n.author_username || "Hệ thống")} · ${khLucTruoc(n.created_at)} · ${n.visibility === "manager" ? "Chỉ quản lý" : "Cả đội"}</small>
        ${sua && !n.pii_redacted && (khCoPii(c) || n.created_by === state.toiId) ? `<div class="row__nut">
          <button class="btn btn--sm" data-kh-note="${esc(n.id)}">Sửa</button><button class="btn btn--sm btn--ghost" data-kh-del-note="${esc(n.id)}">Xóa</button></div>` : ""}
      </article>`).join("") || '<p class="kh-empty">Chưa có ghi chú khách hàng.</p>'}</section>`;
}
/* Thẻ trạng thái của một đơn trong hồ sơ khách, theo trục
 * thuong_mai / thanh_toan / van_chuyen.
 *
 * Gói ERPNext có bảng nhãn theo trục (`dhTheTruc`). Gói mặc định (kho
 * Postgres) KHÔNG có hàm ấy, và ở đó cột `trang_thai_van_chuyen` của đơn
 * không ai ghi — trục vận chuyển máy chủ trả về luôn là "chưa tạo vận đơn"
 * kể cả khi đơn đã có mã vận đơn. Nên ở gói mặc định ba thẻ nói bằng đúng
 * nhãn và đúng trường mà màn Đơn đang dùng (`ORDER_LABEL`, `NHAN_GIAO`,
 * `ma_van_don`): một đơn không mang hai tên ở hai màn, và không báo sai
 * rằng đơn chưa có vận đơn. */
function khTheDon(truc, o) {
  if (typeof dhTheTruc === "function") {
    return dhTheTruc(truc, truc === "thuong_mai" ? (o.axes?.thuong_mai || o.trang_thai) : o.axes?.[truc]);
  }
  const the = (nhan, tone = "plain") => `<span class="tag tag--${esc(tone)}">${esc(nhan)}</span>`;
  if (truc === "thuong_mai") {
    const tt = o.trang_thai || "";
    return the((typeof ORDER_LABEL !== "undefined" && ORDER_LABEL[tt]) || tt || "—",
      (typeof ORDER_TONE !== "undefined" && ORDER_TONE[tt]) || "plain");
  }
  if (truc === "thanh_toan") {
    const tt = o.axes?.thanh_toan || "";
    const bang = {
      chua_thanh_toan: ["Chưa thu", "plain"],
      thanh_toan_mot_phan: ["Thu một phần", "duyet"],
      da_thanh_toan: ["Đã thu đủ", "chot"],
    };
    return the(...(bang[tt] || [tt || "—"]));
  }
  if (!o.ma_van_don) return the("Chưa tạo vận đơn");
  const g = o.trang_thai_giao_hang || "";
  const nhan = (typeof NHAN_GIAO !== "undefined" && NHAN_GIAO[g]) || g || "chưa rõ trạng thái";
  const tone = g === "delivered" ? "chot"
    : (g === "delivery_failed" || g === "cancelled") ? "huy"
      : (g === "returning" || g === "returned" || g === "ready_to_pick") ? "duyet" : "plain";
  return the(nhan.charAt(0).toUpperCase() + nhan.slice(1), tone);
}
/* Mở chi tiết một đơn từ hồ sơ khách. Gói ERPNext: chi tiết đơn là hộp thoại
 * nổi, mở đè lên hồ sơ. Gói mặc định: chi tiết đơn là ngăn bên của màn Đơn,
 * và `dhTaiChiTiet` ở đó BỎ kết quả khi không đứng ở màn Đơn — không sang màn
 * trước thì bấm "Xem" không có gì xảy ra, không lỗi nào báo. */
async function khMoDon(id) {
  if (typeof dhMoModalChiTietDom === "function") { await dhTaiChiTiet(id, true); return; }
  khDongChiTiet();
  doiMan("donhang");
  if (typeof dhTaiChiTiet === "function") await dhTaiChiTiet(id, true);
}
function _veTabDonHang(c) {
  let don;
  if (c.an_noi_dung || !c.can_view_orders) don = '<p class="empty">Bạn không có quyền xem đơn hàng trong hồ sơ này.</p>';
  else if (c._orders?.loi) don = `<p class="kh-err" role="alert">${esc(c._orders.loi)}</p>`;
  else {
    const r = c._orders || {items:c.orders || [],total:c.orders_total,offset:0,has_more:(c.orders_total || 0)>50};
    don = r.items.length ? `<div class="bang-cuon"><table class="bang"><thead><tr><th>Mã đơn</th><th>Ngày</th><th>Tổng tiền</th><th>Đơn hàng</th><th>Thanh toán</th><th>Vận chuyển</th><th></th></tr></thead>
      <tbody>${r.items.map(o => `<tr><td>${esc(o.ma_don)}</td><td>${esc(khNgayGioCuThe(o.created_at))}</td><td>${vnd(o.payable_total_vnd ?? o.tong_tien)}</td>
      <td>${khTheDon("thuong_mai",o)}</td><td>${khTheDon("thanh_toan",o)}</td>
      <td>${khTheDon("van_chuyen",o)}</td><td><button class="btn btn--sm" data-open-order="${esc(o.id)}">Xem</button></td></tr>`).join("")}</tbody></table></div>
      <div class="kh-phan-trang"><span>${r.offset+1}–${r.offset+r.items.length} / ${r.total} đơn</span>
      <button class="btn btn--sm" data-kh-orders="${Math.max(0,r.offset-50)}" ${!r.offset ? "disabled" : ""}>Trước</button>
      <button class="btn btn--sm" data-kh-orders="${r.offset+50}" ${!r.has_more ? "disabled" : ""}>Sau</button></div>` : '<p class="kh-empty">Chưa có đơn hàng trong phạm vi quyền.</p>';
  }
  // Liên kết hồ sơ ERPNext chỉ có nghĩa ở cửa hàng dùng ERPNext; ở gói mặc
  // định mục này luôn là "Chưa có liên kết" và gọi tên một hệ thống cửa hàng không dùng.
  const erpSection = khLaQuanTri() && dangChayGoiErpnext() ? `<section class="kh-sec"><h3 class="subhead">Hồ sơ khách hàng trên ERPNext</h3>
    ${khDongGiaTri("Hồ sơ chính trên ERPNext",esc(c.primary_erp_customer_id || "Chưa có liên kết"))}
    ${(c.erp_links || []).map(l => `<div class="kh-dong-phang"><b>${esc(l.erp_customer_id)} ${l.is_primary ? "· Chính" : ""}</b>
    <small>${esc(KH_ERP_TRANG_THAI[l.status] || l.status)} · ${esc(KH_ERP_NGUON[l.link_source] || l.link_source)} · ${khNgayGioCuThe(l.created_at)}</small></div>`).join("")}</section>` : "";
  return `<section class="kh-sec"><h3 class="subhead">Lịch sử đơn hàng</h3>${don}</section>${erpSection}`;
}
function _veTabRiengTu(c) {
  const sua = khDuocSua(c);
  return `<section class="kh-sec"><div class="kh-sec__head"><h3 class="subhead">Sự đồng ý sử dụng dữ liệu</h3>
    ${sua ? '<button class="btn btn--sm" data-kh-consent>Ghi nhận sự đồng ý</button>' : ""}</div>
    ${(c.consents || []).map(s => `<div class="kh-dong-phang"><b>${esc(KH_CONSENT_MUC_DICH[s.purpose] || s.purpose)} · ${esc(KH_CONSENT_NHAN[s.status] || s.status)}</b>
      <span>Phạm vi: ${esc(s.account_id ? ((c.contact_points || []).find(p => p.channel_account_id === s.account_id)?.account_name || s.account_id) : "Toàn hồ sơ")}</span>
      <span>Nguồn ghi nhận: ${esc(s.source || "Chưa có")}</span><small>Bằng chứng: ${esc(s.evidence?.description || (khCoPii(c) ? "Không có mô tả" : "Đã che theo quyền"))} · ${khLucTruoc(s.updated_at || s.captured_at)}</small></div>`).join("") || '<p class="kh-empty">Chưa ghi nhận sự đồng ý.</p>'}</section>
    <section class="kh-sec"><h3 class="subhead">Yêu cầu xử lý dữ liệu cá nhân</h3>
    ${coQuyen("khach.xoa") ? `<div class="row__nut"><button class="btn btn--sm" data-contact-rt="${esc(c.id)}">Kiểm đếm dữ liệu sẽ xóa</button>
      <button class="btn btn--sm" data-kh-pdpl>Quy trình xóa theo SĐT</button></div>
      <p class="panel__note">Yêu cầu xóa cần người thứ hai phê duyệt. Hệ thống kiểm tra các đơn hàng liên quan trước khi xử lý yêu cầu xóa.</p>` : '<p class="kh-empty">Bạn không có quyền xử lý yêu cầu xóa dữ liệu.</p>'}
    ${(c.retention_jobs || []).map(j => `<div class="kh-dong-phang"><b>${esc(KH_RT_LOAI[j.kind] || j.kind)} · ${esc(KH_RT_TRANG_THAI[j.status] || j.status)}${j.dry_run ? " · Kiểm đếm" : ""}</b>
      <span>${esc(j.reason)} · ${khLucTruoc(j.requested_at)}</span>
      ${coQuyen("khach.xoa") && j.status === "running" && !j.dry_run ? `<button class="btn btn--sm" data-kh-continue="${esc(j.id)}">Chạy tiếp phiếu đang treo</button>` : ""}
    </div>`).join("")}</section>
    <section class="kh-sec"><h3 class="subhead">Nhật ký thay đổi & lịch sử gộp</h3>${_veTabLichSu(c.id)}</section>`;
}
function _htmlChiTietKhach(c, tab) {
  const nd = tab === "hoi_thoai" ? khVeTuongTac(c) : tab === "don_hang" ? _veTabDonHang(c) : tab === "lich_su" ? _veTabRiengTu(c) : _veTabTongQuan(c);
  return `<div class="sp-modal__dau"><div class="kh-head"><span class="avatar">${esc(_chuVietTat(c.display_name))}</span>
    <div><h2 class="sp-modal__tieu-de">${esc(c.display_name || "Khách hàng")}</h2><p class="sp-modal__phu">${esc(c.phone || "Chưa có SĐT")}</p></div></div>
    <button class="btn btn--sm btn--ghost" data-kh-close aria-label="Đóng hồ sơ">✕</button></div>
    <div class="tabbar kh-tabs" role="tablist">${KH_TABS.map(t => `<button class="tabbar__nut${t.id===tab ? " is-on" : ""}" role="tab" aria-selected="${t.id===tab}" data-khtab="${t.id}">${esc(t.nhan)}</button>`).join("")}</div>
    <div class="sp-modal__than kh-tab-body" role="tabpanel">${nd}</div>
    <div class="sp-modal__chan"><button class="btn btn--sm" data-kh-close>Đóng</button>
      ${khCoTaoDon() && !c.an_noi_dung && c.status==="active" ? '<button class="btn btn--sm btn--primary" data-kh-don>Tạo đơn hàng</button>' : ""}</div>`;
}
function _veChiTietKhach(c, epVe=false) {
  if (!c || state.openContact !== c.id) return;
  const oGoc = $("#contactdetail"), tab = state.contactTab || "tong_quan";
  const sig = JSON.stringify([c,tab,truongKhach.ds,state.khachLichSu?.[c.id], [...state.toiQuyen]]);
  if (!epVe && oGoc.dataset.contactSig === sig) return;
  const cungKhach = oGoc.dataset.contactId === c.id;
  const nhap = cungKhach ? _luuDangGo(oGoc) : null;
  const cuon = cungKhach ? oGoc.querySelector(".kh-tab-body")?.scrollTop || 0 : 0;
  oGoc.innerHTML = _htmlChiTietKhach(c,tab); oGoc.dataset.contactId=c.id; oGoc.dataset.contactSig=sig;
  if (nhap) _traDangGo(oGoc,nhap);
  oGoc.querySelector(".kh-tab-body").scrollTop=cuon;
  _ganFormChiTietKhach(c.id);
}
async function loadContactDetail(id) {
  khMoChiTiet();
  const seq = state.contactDetailSeq = (state.contactDetailSeq || 0) + 1;
  if ($("#contactdetail").dataset.contactId !== id) {
    $("#contactdetail").innerHTML='<p class="empty">Đang tải hồ sơ…</p><button class="btn" data-kh-close>Đóng</button>';
  }
  try {
    const c = await api("/contacts/"+id);
    if (seq !== state.contactDetailSeq || state.openContact !== id || state.view !== "khachhang") return;
    // Dữ liệu phụ chỉ thuộc đúng hồ sơ; không mang bản nháp hoặc PII sang khách khác.
    const cu = state.contactData?.id === id ? state.contactData : {};
    if (!c.an_noi_dung && c.pii_masked === cu.pii_masked) c._memory=cu._memory;
    state.contactData=c;
    _veChiTietKhach(c);
    if (state.contactTab === "lich_su") await _taiLichSuKhach(id);
    if (state.contactTab === "hoi_thoai") await khTaiMemory(id);
  } catch(e) {
    if (seq !== state.contactDetailSeq || state.openContact !== id) return;
    state.contactData=null;
    $("#contactdetail").innerHTML=`<p class="kh-err" role="alert">${esc(e.message)}</p><button class="btn" data-kh-retry>Thử lại</button><button class="btn" data-kh-close>Đóng</button>`;
    $("#contactdetail").dataset.contactId=""; $("#contactdetail").dataset.contactSig="";
  }
}
async function _taiLichSuKhach(id, batBuoc=false) {
  state.khachLichSu ||= {};
  if (state.khachLichSu[id] && !batBuoc) return;
  try { state.khachLichSu[id]=await api("/contacts/"+id+"/lich-su"); }
  catch(e) { state.khachLichSu[id]={loi:e.message}; }
  if (state.openContact===id) _veChiTietKhach(state.contactData);
}
async function khTaiMemory(id) {
  try {
    const r = await api("/contacts/"+id+"/ai-memory");
    if (state.contactData?.id===id) state.contactData._memory=r;
  } catch(e) { if (state.contactData?.id===id) state.contactData._memory={loi:e.message}; }
  if (state.openContact===id) _veChiTietKhach(state.contactData);
}
async function khTaiDon(offset) {
  const c=state.contactData, id=c.id;
  try { const r=await api(`/contacts/${id}/orders?offset=${offset}&limit=50`); if (state.contactData?.id===id) state.contactData._orders=r; }
  catch(e) { if (state.contactData?.id===id) state.contactData._orders={loi:e.message}; }
  if (state.openContact===id) _veChiTietKhach(state.contactData);
}
async function khSauGhi(id) {
  state.khachLichSu={}; khachBang.sig="";
  if (state.contactData?.id===id) { delete state.contactData._memory; delete state.contactData._orders; }
  if (state.view==="khachhang") await loadContacts();
}
async function khGhi(id, path, method, body) {
  const r=await api(path,{method,...(body === undefined ? {} : {body:JSON.stringify(body)})});
  await khSauGhi(id); return r;
}
function _ganFormChiTietKhach(id) {
  $("#contact-truong-form")?.addEventListener("reset", () => {
    delete state.khachNhapTam?.[id+":tong_quan"];
  });
  $("#contact-truong-form")?.addEventListener("submit", async e => {
    e.preventDefault(); const gia_tri={}, form=e.currentTarget, nut=form.querySelector('[type="submit"]');
    $$("[data-tk]:not(:disabled)",form).forEach(o => { gia_tri[o.dataset.tk]=o.type==="checkbox" ? o.checked : o.value; });
    $$("[data-tk-nhieu]:not(:disabled)",form).forEach(o => { gia_tri[o.dataset.tkNhieu] ||= []; if(o.checked) gia_tri[o.dataset.tkNhieu].push(o.value); });
    nut.disabled=true;
    try {
      await api("/contacts/"+id+"/truong",{method:"PUT",body:JSON.stringify({gia_tri})});
      form.reset(); delete state.khachNhapTam?.[id+":tong_quan"];
      await khSauGhi(id); toast("Đã lưu trường thông tin.");
    } catch(err) { toast(err.message,true); }
    finally { nut.disabled=false; }
  });
}

function _veTabHoiThoai(contact) {
  const ds = contact.conversations || [];
  if (!ds.length) return '<p class="empty">Khách hàng chưa có hội thoại nào trong phạm vi kênh của bạn.</p>';
  return `<div class="timeline">${ds.map((conv) => {
    const kenh = typeof tenKenhTiepNhan === "function"
      ? tenKenhTiepNhan(conv.channel, conv.nen_tang_chuan || conv.nen_tang, conv.conv_channel)
      : conv.channel;
    const convTt = conv.co_ban_nhap_cho_duyet
      ? { ...conv, last_role: "agent", last_delivery_status: "draft" }
      : conv;
    const tt = typeof trangThaiChamHT === "function"
      ? trangThaiChamHT(convTt, state && state.toiId)
      : { lop: "ai", ten: conv.status || "Mở" };
    return `<button class="timeline-item kh-conv-item" type="button" data-open-conv="${esc(conv.id)}">
      <span class="kh-conv-item__main">
        <span class="kh-conv-item__kenh">${esc(kenh)}${conv.account_name ? ` · <small>${esc(conv.account_name)}</small>` : ""}</span>
        <span class="convo__tt" title="${esc(tt.ten)}"><span class="conv-dot conv-dot--${esc(tt.lop)}" aria-hidden="true"></span><span>${esc(tt.ten)}</span></span>
      </span>
      <span class="kh-conv-item__right">
        <time>${khLucTruoc(conv.updated_at)}</time>
        <span class="kh-link">Mở hội thoại →</span>
      </span>
    </button>`;
  }).join("")}</div>`;
}


function _veTabLichSu(id) {
  const st = (state.khachLichSu || {})[id];
  if (!st || st.dangTai) return '<p class="kh-empty">Đang tải lịch sử khách hàng…</p>';
  if (st.loi) return `<p class="kh-err" role="alert">Không tải được lịch sử: ${esc(st.loi)}</p>`;
  const ds = st.su_kien || [];
  if (!ds.length) return '<p class="kh-empty">Chưa có lịch sử cập nhật hoặc hợp nhất nào.</p>';
  const loaiNhan = { phan_cong: "Phân công", hop_nhat: "Hợp nhất", cap_nhat: "Cập nhật" };
  return `<div class="kh-timeline">${ds.map((ev) => {
    const moTa = _vietHoaMoTaLichSu(ev.mo_ta);
    const nguoiLam = ev.nguoi_thuc_hien === "system" ? "Hệ thống" : (ev.nguoi_thuc_hien || "Hệ thống");
    return `<article class="contact-note">
      <div class="kh-tl-item__head">
        <span class="pill">${esc(loaiNhan[ev.loai] || ev.loai)}</span>
        <b>${esc(ev.tieu_de)}</b>
        <time>${khLucTruoc(ev.luc)}</time>
      </div>
      ${moTa ? `<p>${esc(moTa)}</p>` : ""}
      <div class="kh-tl-item__foot">
        <small>${esc(nguoiLam)}</small>
        ${ev.can_undo && ev.merge_id
          ? `<button type="button" class="btn btn--sm btn--ghost" data-merge-undo="${esc(ev.merge_id)}">Hoàn tác gộp</button>`
          : ""}
      </div>
    </article>`;
  }).join("")}</div>`;
}

/* Hộp nhập dùng lại hoiHop; giữ giá trị người dùng khi API từ chối. */
async function khNhapVaLuu(cauHinh, luu) {
  let gia = {}, loi = "";
  for (;;) {
    const d = await hoiHop({...cauHinh, phu: loi || cauHinh.phu || "",
      truong: cauHinh.truong.map(t => ({...t,value:gia[t.name] ?? t.value}))});
    if (!d) return null;
    try { return await luu(d); }
    catch(e) { gia=d; loi=(e.ma === 409 ? "Xung đột 409: " : "")+e.message; }
  }
}
async function khSuaHoSo(id) {
  try {
    const c = await api("/contacts/"+id);
    if (!khDuocSua(c)) return;
    const truong=[{name:"display_name",label:"Tên khách hàng",value:c.display_name,required:true,maxlength:160}];
    if (khCoPii(c)) truong.push(
      {name:"phone",label:"Số điện thoại",value:c.phone || "",maxlength:40},
      {name:"email",label:"Email",type:"email",value:c.email || "",maxlength:254});
    const r = await khNhapVaLuu({tieu_de:"Sửa hồ sơ",phu:khCoPii(c) ? "Số điện thoại và email không bắt buộc." : "Dữ liệu cá nhân bị che không được dùng làm giá trị chỉnh sửa.",truong,nut:"Lưu"}, async d => {
      const kq=await api("/contacts/"+id,{method:"PATCH",body:JSON.stringify({...d,expected_version:c.version})});
      await khSauGhi(id); return kq;
    });
    if (!r) return;
    toast("Đã lưu hồ sơ.");
    if (r.warnings?.length) await hoiHop({tieu_de:"Đã lưu — cần kiểm tra nghi trùng",
      phu:r.warnings.map(w=>w.message).join("\n"),nut:"Đã hiểu",truong:[]});
  } catch(e) { toast(e.message,true); }
}
function khTruongDiaChi(a={}) {
  return [
    {name:"label",label:"Nhãn",type:"select",value:a.label || "Nhà riêng",options:["Nhà riêng","Cơ quan","Khác"].map(v=>({value:v,label:v}))},
    ...[["receiver_name","Tên người nhận",160],["receiver_phone","SĐT người nhận",40],["province_name","Tỉnh/thành phố",120],
      ["ward_name","Phường/xã",120],["district_name","Quận/huyện (tùy chọn)",120],["street_address","Địa chỉ chi tiết",300]]
      .map(([name,label,maxlength])=>({name,label,maxlength,required:name!=="district_name",value:a[name] || ""})),
    {name:"is_default",label:"Địa chỉ mặc định",type:"select",value:a.is_default ? "true" : "false",options:[{value:"false",label:"Không"},{value:"true",label:"Đặt làm mặc định"}]}
  ];
}
async function khSuaDiaChi(id, a=null, giaTriMoi=null) {
  const r = await khNhapVaLuu({tieu_de:a ? "Sửa địa chỉ" : "Thêm địa chỉ",phu:"Thông tin người nhận độc lập với tên và SĐT trong hồ sơ khách hàng.",
    truong:khTruongDiaChi(a || giaTriMoi || {}),nut:"Lưu địa chỉ",modal_kho:true}, async d => {
    const body={...d,is_default:d.is_default==="true"};
    if (a) body.expected_version=a.version;
    return khGhi(id,"/contacts/"+id+"/addresses"+(a ? "/"+a.id : ""),a ? "PATCH" : "POST",body);
  });
  if (r) toast("Đã lưu địa chỉ."); return r;
}
async function khSuaGhiChu(c,n=null) {
  if (n?.pii_redacted) return;
  const opts=[{value:"team",label:"Cả đội"}];
  if (khCoPii(c)) opts.push({value:"manager",label:"Chỉ quản lý"});
  const r=await khNhapVaLuu({tieu_de:n ? "Sửa ghi chú khách hàng" : "Thêm ghi chú khách hàng",
    phu:"Ghi chú không được đưa vào ngữ cảnh AI.",nut:"Lưu ghi chú",truong:[
      {name:"body",label:"Nội dung",type:"textarea",value:n?.body || "",required:true,maxlength:5000},
      {name:"visibility",label:"Phạm vi hiển thị",type:"select",value:n?.visibility || "team",options:opts}
    ]}, d=>khGhi(c.id,"/contacts/"+c.id+"/notes"+(n ? "/"+n.id : ""),n ? "PATCH" : "POST",d));
  if (r) toast("Đã lưu ghi chú khách hàng.");
}
async function khSuaMemory(c,m,xacNhan=false) {
  if (!m || m.pii_redacted) return;
  const r=await khNhapVaLuu({tieu_de:xacNhan ? "Xác nhận thông tin AI ghi nhớ" : "Sửa thông tin AI ghi nhớ",
    phu:"Nội dung sau khi lưu được đánh dấu nhân viên đã xác nhận.",nut:"Lưu và xác nhận",
    truong:[{name:"noi_dung",label:"Nội dung",type:"textarea",required:true,maxlength:500,value:m.noi_dung}]
  },d=>khGhi(c.id,"/contacts/"+c.id+"/ai-memory/"+encodeURIComponent(m.id),"PATCH",d));
  if (r) toast("Đã xác nhận thông tin AI ghi nhớ.");
}
async function khXoaMuc(c,duong,ten) {
  if (!await hoiHop({tieu_de:"Xóa "+ten+"?",phu:"Thao tác được ghi vào nhật ký.",nut:"Xóa",nguy_hiem:true,truong:[]})) return;
  await khGhi(c.id,"/contacts/"+c.id+"/"+duong,"DELETE"); toast("Đã xóa "+ten+".");
}
async function khConsent(c) {
  const accounts=[...new Map((c.contact_points || []).filter(p=>p.channel_account_id).map(p=>[p.channel_account_id,p])).values()];
  await khNhapVaLuu({tieu_de:"Ghi nhận sự đồng ý sử dụng dữ liệu",nut:"Lưu",truong:[
    {name:"purpose",label:"Mục đích",required:true,maxlength:80},
    {name:"account_id",label:"Phạm vi",type:"select",options:[{value:"",label:"Toàn hồ sơ"},...accounts.map(p=>({value:p.channel_account_id,label:p.account_name || tenKenhTiepNhan(p.channel)}))]},
    {name:"status",label:"Trạng thái",type:"select",options:Object.entries(KH_CONSENT_NHAN).map(([value,label])=>({value,label}))},
    {name:"source",label:"Nguồn bằng chứng",required:true,minlength:2,maxlength:300},
    {name:"evidence",label:"Mô tả bằng chứng",type:"textarea",required:true,maxlength:2000}
  ]},d=>khGhi(c.id,"/contacts/"+c.id+"/consents/"+encodeURIComponent(d.purpose),"PUT",{
    status:d.status,source:d.source,account_id:d.account_id || null,evidence:{captured_via:"dashboard",description:d.evidence}
  }));
}
async function khTaoDon(id,trigger=null) {
  if (!khCoTaoDon()) return;   // gồm cả "gói này có form tạo đơn độc lập không"
  window.donTaoMoTuDanhSach(trigger);
  donForm.contactId=id;
  await _donTaiChiTietKhach(id,true);
}
$("#contactdetail")?.addEventListener("click", async e => {
  const b=e.target.closest("button"); if(!b) return;
  if(b.hasAttribute("data-kh-close")) { khDongChiTiet(); return; }
  if(b.hasAttribute("data-kh-retry")) { loadContactDetail(state.openContact); return; }
  const c=state.contactData; if(!c) return;
  try {
    if(b.dataset.khtab) {
      if (typeof _plDong === "function") _plDong(false);
      state.khachNhapTam ||= {};
      state.khachNhapTam[c.id+":"+state.contactTab]=_luuDangGo($("#contactdetail"));
      state.contactTab=b.dataset.khtab; _veChiTietKhach(c,true);
      const nhap=state.khachNhapTam[c.id+":"+state.contactTab]; if(nhap) _traDangGo($("#contactdetail"),nhap);
      if(state.contactTab==="lich_su") await _taiLichSuKhach(c.id,true);
      if(state.contactTab==="hoi_thoai") await khTaiMemory(c.id);
    } else if(b.hasAttribute("data-kh-sua")) await khSuaHoSo(c.id);
    else if(b.hasAttribute("data-kh-don")) await khTaoDon(c.id,b);
    else if(b.dataset.khAddress) await khSuaDiaChi(c.id,(c.addresses || []).find(a=>a.id===b.dataset.khAddress));
    else if(b.dataset.khDefault) await khGhi(c.id,"/contacts/"+c.id+"/addresses/"+b.dataset.khDefault+"/default","POST");
    else if(b.dataset.khDelAddress) await khXoaMuc(c,"addresses/"+b.dataset.khDelAddress,"địa chỉ");
    else if(b.dataset.khNote) await khSuaGhiChu(c,(c.notes || []).find(n=>n.id===b.dataset.khNote));
    else if(b.dataset.khDelNote) await khXoaMuc(c,"notes/"+b.dataset.khDelNote,"ghi chú");
    else if(b.dataset.khMemory || b.dataset.khConfirmMemory) await khSuaMemory(c,c._memory?.items.find(m=>m.id===(b.dataset.khMemory || b.dataset.khConfirmMemory)),!!b.dataset.khConfirmMemory);
    else if(b.dataset.khDelMemory) await khXoaMuc(c,"ai-memory/"+encodeURIComponent(b.dataset.khDelMemory),"thông tin ghi nhớ");
    else if(b.hasAttribute("data-kh-consent")) await khConsent(c);
    else if(b.dataset.khContinue) {
      if(await hoiHop({tieu_de:"Chạy tiếp phiếu xóa dữ liệu?",phu:"Tiếp tục phiếu đã qua quy trình hai người phê duyệt. Hệ thống kiểm tra lại phạm vi" + (dangChayGoiErpnext() ? ", các đơn hàng liên quan và trạng thái trên ERPNext." : " và các đơn hàng liên quan."),nut:"Chạy tiếp",nguy_hiem:true,truong:[]})) {
        const r=await khGhi(c.id,"/data-retention/jobs/"+b.dataset.khContinue+"/continue-pending","POST");
        toast(r.da_xoa ? "Đã hoàn tất phiếu xóa." : "Đã xử lý lượt tiếp theo. Kiểm tra trạng thái phiếu.");
      }
    } else if(b.hasAttribute("data-kh-pdpl")) {
      const sdt = khCoPii(c) && !String(c.phone || "").includes("*") ? c.phone : "";
      khDongChiTiet(); doiMan("hethong","ht-sao-luu");
      if (sdt && $("#pdpdform [name=sdt]")) $("#pdpdform [name=sdt]").value = sdt;
    }
    else if(b.dataset.mergeUndo) await _hoanTacGopNut(b);
    else if(b.dataset.openConv) { khDongChiTiet(); state.openConv=b.dataset.openConv; doiMan("hoithoai"); }
    else if(b.dataset.openOrder) await khMoDon(b.dataset.openOrder);
    else if(b.hasAttribute("data-kh-orders")) await khTaiDon(Number(b.dataset.khOrders));
  } catch(err) { toast((err.ma===409 ? "Xung đột 409: " : "")+err.message,true); }
});

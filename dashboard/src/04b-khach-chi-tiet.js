/* ---------------- Customer 360: Chi tiết 5 tab & Chống giật polling (BA-KH-01) ---------------- */

const KH_TABS = [
  { id: "tong_quan", nhan: "Tổng quan" },
  { id: "hoi_thoai", nhan: "Hội thoại" },
  { id: "don_hang", nhan: "Đơn hàng" },
  { id: "lich_su", nhan: "Lịch sử" },
  { id: "rieng_tu", nhan: "Quyền riêng tư" },
];

const KH_TRANG_THAI = {
  active: "Đang hoạt động",
  merged: "Đã hợp nhất",
  deleted: "Đã xóa",
};

const KH_AI_NGUON = {
  hanh_dong: "Từ hành động AI",
  don_hang: "Từ đơn hàng",
  khach_noi: "Khách cung cấp",
  agent_ghi: "AI ghi nhận",
};

const KH_CONSENT_NHAN = {
  granted: "Đồng ý",
  denied: "Từ chối",
  withdrawn: "Rút lại",
};

const KH_RT_TRANG_THAI = {
  pending_approval: "Chờ phê duyệt",
  approved: "Đã duyệt",
  completed: "Đã thực hiện",
  rejected: "Từ chối",
  failed: "Lỗi thực hiện",
};

function _veTabTongQuan(contact) {
  const coGiao = state.toiQuyen.has("khach.giao");
  const coSua = state.toiQuyen.has("khach.sua");
  const points = (contact.contact_points || []).map((point) => {
    const tenNenTang = typeof tenKenhTiepNhan === "function"
      ? tenKenhTiepNhan(point.channel, point.nen_tang_chuan || point.nen_tang, point.conv_channel)
      : point.channel;
    const tenKhachKenh = point.platform_name || point.handle || point.external_user_id || contact.display_name || "Khách";
    const phu = [tenNenTang, point.account_name, point.handle && point.handle !== tenKhachKenh ? point.handle : ""]
      .filter(Boolean).join(" · ");
    return `<div class="identity-card kh-id-card">
      <div class="kh-id-card__main">
        <b>${esc(tenKhachKenh)}</b>
        <small>${esc(phu)}</small>
      </div>
      <span>${clock(point.last_seen)}</span>
    </div>`;
  }).join("");

  const aiMem = contact.an_noi_dung
    ? '<p class="kh-empty">Thông tin AI ghi nhớ đang ẩn theo mức tầm nhìn khách hàng.</p>'
    : (contact.ai_memory || []).length
      ? `<div class="kh-mem-list">${contact.ai_memory.map((m) => `
          <div class="kh-mem-item">
            <p>${esc(m.noi_dung)}</p>
            <small>${esc(KH_AI_NGUON[m.nguon] || m.nguon)} · ${esc(typeof tenKenhTiepNhan === "function" ? tenKenhTiepNhan(m.channel, m.nen_tang_chuan) : (m.channel || ""))}${m.luc ? ` · ${clock(m.luc)}` : ""}</small>
          </div>`).join("")}</div>`
      : '<p class="kh-empty">AI chưa ghi nhớ thông tin nào về khách hàng này.</p>';

  const notes = contact.an_noi_dung
    ? '<p class="kh-empty">Ghi chú nội bộ đang ẩn theo mức tầm nhìn khách hàng.</p>'
    : (contact.notes || []).length
      ? `<div class="contact-notes">${contact.notes.map((note) => `
          <article class="contact-note"><p>${esc(note.body)}</p>
          <small>${note.visibility === "manager" ? "Quản lý" : "Cả đội"} · ${clock(note.created_at)}</small></article>`).join("")}</div>`
      : '<p class="kh-empty">Chưa có ghi chú nội bộ.</p>';

  return `
    <div class="profile-grid kh-grid">
      <div><span>Người phụ trách</span>
        <div class="kh-owner-box">${chuKhach(contact)}${coGiao
          ? ` <button type="button" class="btn btn--sm btn--ghost" data-contact-giao="${esc(contact.id)}" data-chu="${esc(contact.owner_ten_dang_nhap || "")}">Phân công</button>`
          : ""}</div>
      </div>
      <div><span>Lần đầu tương tác</span><b>${clock(contact.first_seen)}</b></div>
      <div><span>Tương tác gần nhất</span><b>${clock(contact.last_seen)}</b></div>
      <div><span>Trạng thái</span><b>${esc(KH_TRANG_THAI[contact.status] || contact.status)}</b></div>
    </div>
    <section class="kh-sec">${nhanKhachHtml(contact)}</section>
    ${oTruongKhach(contact)}
    <section class="kh-sec"><h3 class="subhead">Kênh liên hệ</h3>
      ${points ? `<div class="identity-grid">${points}</div>` : '<p class="kh-empty">Chưa có kênh liên hệ.</p>'}</section>
    <section class="kh-sec"><h3 class="subhead">Thông tin AI ghi nhớ</h3>${aiMem}</section>
    <section class="kh-sec"><h3 class="subhead">Ghi chú nội bộ</h3>
      ${notes}
      ${coSua && !contact.an_noi_dung ? `<form id="contact-note-form" class="note-form">
        <textarea name="body" maxlength="5000" required placeholder="Thông tin cần bàn giao cho đội chăm sóc…"></textarea>
        <div class="kh-note-act">
          <select name="visibility" aria-label="Ai đọc được ghi chú này"><option value="team">Cả đội</option><option value="manager">Quản lý</option></select>
          <button class="btn btn--sm" type="submit">Lưu ghi chú</button>
        </div></form>` : ""}
    </section>`;
}

function _veTabHoiThoai(contact) {
  const ds = contact.conversations || [];
  if (!ds.length) return '<p class="empty">Khách hàng chưa có hội thoại nào trong phạm vi kênh của bạn.</p>';
  return `<div class="timeline kh-conv-list">${ds.map((conv) => {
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
        <time>${clock(conv.updated_at)}</time>
        <span class="kh-link">Mở hội thoại →</span>
      </span>
    </button>`;
  }).join("")}</div>`;
}

function _veTabDonHang(contact) {
  if (contact.an_noi_dung) {
    return '<p class="empty">Đơn hàng đang ẩn theo mức tầm nhìn khách hàng.</p>';
  }
  if (contact.can_view_orders === false) {
    return '<p class="empty">Bạn không có quyền xem đơn hàng (cần quyền <code>don.doc</code>).</p>';
  }
  const ds = contact.orders || [];
  if (!ds.length) return '<p class="empty">Chưa có đơn hàng nào liên kết từ hội thoại của khách hàng này.</p>';
  return `<div class="bang-cuon"><table class="bang kh-don-bang">
    <thead><tr><th>Mã đơn</th><th>Ngày đặt</th><th>Giá trị</th><th>Trạng thái đơn</th><th>Vận chuyển</th><th></th></tr></thead>
    <tbody>${ds.map((o) => {
      const ttDon = (typeof ORDER_LABEL !== "undefined" && ORDER_LABEL[o.trang_thai]) || o.trang_thai || "—";
      const ttVc = (o.trang_thai_giao_hang && typeof NHAN_GIAO !== "undefined" && NHAN_GIAO[o.trang_thai_giao_hang])
        || (o.van_don_trang_thai_yeucau && typeof VAN_DON_YEU_CAU_LABEL !== "undefined" && VAN_DON_YEU_CAU_LABEL[o.van_don_trang_thai_yeucau])
        || "Chưa tạo vận đơn";
      const tien = typeof vnd === "function" ? vnd(o.tong_tien) : `${Number(o.tong_tien || 0).toLocaleString("vi-VN")}đ`;
      return `<tr>
        <td><b>${esc(o.ma_don)}</b></td>
        <td>${clock(o.created_at)}</td>
        <td>${esc(tien)}</td>
        <td><span class="pill">${esc(ttDon)}</span></td>
        <td>${esc(ttVc)}</td>
        <td><button type="button" class="btn btn--sm btn--ghost" data-open-order="${esc(o.id)}">Chi tiết</button></td>
      </tr>`;
    }).join("")}</tbody></table></div>`;
}

function _veTabLichSu(id) {
  const st = (state.khachLichSu || {})[id];
  if (!st || st.dangTai) return '<p class="kh-empty">Đang tải lịch sử khách hàng…</p>';
  if (st.loi) return `<p class="kh-err" role="alert">Không tải được lịch sử: ${esc(st.loi)}</p>`;
  const ds = st.su_kien || [];
  if (!ds.length) return '<p class="kh-empty">Chưa có sự kiện phân công, hợp nhất hoặc cập nhật nào.</p>';
  const loaiNhan = { phan_cong: "Phân công", hop_nhat: "Hợp nhất", cap_nhat: "Cập nhật" };
  return `<div class="kh-timeline">${ds.map((ev) => `
    <article class="contact-note kh-tl-item">
      <div class="kh-tl-item__head">
        <span class="pill">${esc(loaiNhan[ev.loai] || ev.loai)}</span>
        <b>${esc(ev.tieu_de)}</b>
        <time>${clock(ev.luc)}</time>
      </div>
      ${ev.mo_ta ? `<p>${esc(ev.mo_ta)}</p>` : ""}
      <div class="kh-tl-item__foot">
        <small>${esc(ev.nguoi_thuc_hien || "Hệ thống")}</small>
        ${ev.can_undo && ev.merge_id
          ? `<button type="button" class="btn btn--sm btn--ghost" data-merge-undo="${esc(ev.merge_id)}">Hoàn tác gộp</button>`
          : ""}
      </div>
    </article>`).join("")}</div>`;
}

function _veTabRiengTu(contact) {
  const coSua = state.toiQuyen.has("khach.sua");
  const coXoa = state.toiQuyen.has("khach.xoa");
  const consents = (contact.consents || []).map((consent) => `
    <span class="consent consent--${esc(consent.status)}">${esc(consent.purpose)} · ${esc(KH_CONSENT_NHAN[consent.status] || consent.status)}${consent.source ? ` (${esc(consent.source)})` : ""}</span>`).join("");
  const jobs = (contact.retention_jobs || []).map((j) => `
    <article class="contact-note">
      <p><b>${esc(j.kind)}</b> · ${esc(KH_RT_TRANG_THAI[j.status] || j.status)}${j.dry_run ? " (kiểm đếm)" : ""}</p>
      <small>${esc(j.reason || "")} · ${clock(j.requested_at)}</small>
    </article>`).join("");
  return `
    <div class="profile-grid kh-grid">
      <div><span>Quyền xem dữ liệu cá nhân</span><b>${contact.pii_masked ? "Đang ẩn theo quyền" : "Được phép xem dữ liệu cá nhân"}</b></div>
      <div><span>Phiên bản hồ sơ</span><b>v${esc(String(contact.version || 1))}</b></div>
      <div><span>Trạng thái hồ sơ</span><b>${esc(KH_TRANG_THAI[contact.status] || contact.status)}</b></div>
      <div><span>Lần cập nhật đầu</span><b>${clock(contact.first_seen)}</b></div>
    </div>
    <section class="kh-sec">
      <h3 class="subhead">Sự đồng ý sử dụng dữ liệu</h3>
      ${consents ? `<div class="consent-row">${consents}</div>` : '<p class="kh-empty">Chưa ghi nhận sự đồng ý nào.</p>'}
      ${coSua ? `<form id="contact-consent-form" class="consent-form">
        <input name="purpose" maxlength="80" required placeholder="Mục đích, ví dụ: chăm sóc đơn hàng">
        <select name="status" aria-label="Trạng thái đồng ý"><option value="granted">Đồng ý</option><option value="denied">Từ chối</option><option value="withdrawn">Rút lại</option></select>
        <input name="source" maxlength="300" required placeholder="Nguồn bằng chứng">
        <button class="btn btn--sm" type="submit">Ghi nhận</button>
      </form>` : ""}
    </section>
    <section class="kh-sec">
      <h3 class="subhead">Kiểm đếm & yêu cầu xử lý dữ liệu cá nhân</h3>
      ${coXoa
        ? `<div class="inline-action"><button type="button" class="btn btn--sm" data-contact-rt="${esc(contact.id)}">Kiểm đếm dữ liệu sẽ xóa</button>
           <span class="panel__note">Thực hiện theo quy trình phê duyệt hai người (Luật Bảo vệ dữ liệu cá nhân).</span></div>`
        : '<p class="kh-empty">Bạn không có quyền gửi yêu cầu xử lý xóa dữ liệu cá nhân (cần quyền <code>khach.xoa</code>).</p>'}
      ${jobs ? `<div class="contact-notes kh-rt-list">${jobs}</div>` : ""}
    </section>`;
}

function _htmlChiTietKhach(contact, tab) {
  const id = String(contact.id);
  const coGiao = state.toiQuyen.has("khach.giao");
  const coGop = state.toiQuyen.has("khach.gop");
  const coXoa = state.toiQuyen.has("khach.xoa");
  const menuItems = [
    coGiao ? `<button type="button" class="kh-menu__item" id="contact-giao" data-contact-giao="${esc(id)}" data-chu="${esc(contact.owner_ten_dang_nhap || "")}">Phân công / Thu hồi</button>` : "",
    coGop ? `<button type="button" class="kh-menu__item" data-contact-gop="${esc(id)}">Gộp với khách khác</button>` : "",
    coXoa ? `<button type="button" class="kh-menu__item" data-contact-rt="${esc(id)}">Kiểm đếm dữ liệu sẽ xóa</button>` : "",
  ].filter(Boolean).join("");

  const soHoiThoai = (contact.conversations || []).length;
  const soDon = contact.can_view_orders ? (contact.orders || []).length : 0;
  const tabBar = `<div class="tabbar kh-tabs" role="tablist" aria-label="Chi tiết khách hàng">${KH_TABS.map((t) => {
    const dem = t.id === "hoi_thoai" && soHoiThoai ? ` (${soHoiThoai})`
      : t.id === "don_hang" && soDon ? ` (${soDon})` : "";
    const on = tab === t.id;
    return `<button type="button" class="tabbar__nut${on ? " is-on" : ""}" role="tab" aria-selected="${on ? "true" : "false"}" data-khtab="${t.id}">${esc(t.nhan)}${dem}</button>`;
  }).join("")}</div>`;

  const noiDung = tab === "hoi_thoai" ? _veTabHoiThoai(contact)
    : tab === "don_hang" ? _veTabDonHang(contact)
    : tab === "lich_su" ? _veTabLichSu(id)
    : tab === "rieng_tu" ? _veTabRiengTu(contact)
    : _veTabTongQuan(contact);

  return `
    <div class="kh-sticky-top">
      <div class="profile-head kh-head">
        <span class="avatar avatar--lg">${esc(_chuVietTat(contact.display_name))}</span>
        <div class="kh-head__info">
          <h2>${esc(contact.display_name || "Khách")}</h2>
          <p>${esc(contact.phone || "Chưa có số điện thoại")} · ${esc(contact.email || "Chưa có email")}</p>
        </div>
        ${menuItems ? `<div class="kh-head__right"><details class="kh-menu"><summary class="btn btn--sm">Thao tác ▾</summary><div class="kh-menu__box">${menuItems}</div></details></div>` : ""}
      </div>
      ${tabBar}
    </div>
    <div class="kh-tab-body" role="tabpanel">${noiDung}</div>`;
}

async function _taiLichSuKhach(id, batBuoc = false) {
  state.khachLichSu = state.khachLichSu || {};
  const cu = state.khachLichSu[id];
  if (cu && !cu.loi && !batBuoc) return;
  state.khachLichSu[id] = { dangTai: true, su_kien: cu ? cu.su_kien : [], loi: "" };
  try {
    const r = await api(`/contacts/${id}/lich-su`);
    state.khachLichSu[id] = { dangTai: false, su_kien: r.su_kien || [], loi: "" };
  } catch (e) {
    state.khachLichSu[id] = { dangTai: false, su_kien: [], loi: e.message || "Lỗi tải lịch sử" };
  }
  if (state.openContact === id && state.contactTab === "lich_su" && state.contactData?.id === id) {
    _veChiTietKhach(state.contactData, true);
  }
}

function _veChiTietKhach(contact, epVe = false) {
  const oGoc = $("#contactdetail");
  if (!oGoc || !contact) return;
  const id = String(contact.id);
  const tab = KH_TABS.some((t) => t.id === state.contactTab) ? state.contactTab : "tong_quan";
  state.contactTab = tab;
  const lsData = tab === "lich_su" ? (state.khachLichSu || {})[id] : null;
  const sig = JSON.stringify({
    c: contact, tab, tr: truongKhach.ds,
    q: [...(state.toiQuyen || [])].sort(), ls: lsData,
  });
  if (!epVe && oGoc.dataset.contactId === id && oGoc.dataset.contactSig === sig) return;
  const bodyCu = oGoc.querySelector(".kh-tab-body");
  const cuonCu = bodyCu ? bodyCu.scrollTop : oGoc.scrollTop;
  const dangGo = _luuDangGo(oGoc);
  oGoc.innerHTML = _htmlChiTietKhach(contact, tab);
  oGoc.dataset.contactId = id;
  oGoc.dataset.contactSig = sig;
  _traDangGo(oGoc, dangGo);
  const bodyMoi = oGoc.querySelector(".kh-tab-body");
  if (bodyMoi) bodyMoi.scrollTop = cuonCu;
  else oGoc.scrollTop = cuonCu;
  _ganFormChiTietKhach(id);
}

function _ganFormChiTietKhach(id) {
  $("#contact-truong-form")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const gia_tri = {};
    $$("[data-tk]", ev.currentTarget).forEach((o) => {
      gia_tri[o.dataset.tk] = o.type === "checkbox" ? o.checked : o.value;
    });
    const daGom = new Set();
    $$("[data-tk-nhieu]", ev.currentTarget).forEach((o) => {
      const ma = o.dataset.tkNhieu;
      if (!daGom.has(ma)) { gia_tri[ma] = []; daGom.add(ma); }
      if (o.checked) gia_tri[ma].push(o.value);
    });
    try {
      await api(`/contacts/${id}/truong`, { method: "PUT", body: JSON.stringify({ gia_tri }) });
      toast("Đã lưu thông tin thêm.");
      state.khachLichSu = {};
      await loadContactDetail(id);
    } catch (e) { toast(e.message, true); }
  });
  $("#contact-note-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const values = Object.fromEntries(new FormData(form));
    values.body = String(values.body || "").trim();
    if (!values.body) return;
    try {
      await api(`/contacts/${id}/notes`, { method: "POST", body: JSON.stringify(values) });
      toast("Đã lưu ghi chú nội bộ.");
      form.reset();
      state.khachLichSu = {};
      await loadContactDetail(id);
    } catch (error) { toast(error.message, true); }
  });
  $("#contact-consent-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const values = Object.fromEntries(new FormData(form));
    const purpose = String(values.purpose || "").trim();
    if (!purpose) return;
    try {
      await api(`/contacts/${id}/consents/${encodeURIComponent(purpose)}`, {
        method: "PUT",
        body: JSON.stringify({
          status: values.status,
          source: String(values.source || "").trim(),
          evidence: { captured_via: "dashboard" },
        }),
      });
      toast("Đã cập nhật consent và nhật ký kiểm toán.");
      form.reset();
      state.khachLichSu = {};
      await loadContactDetail(id);
    } catch (error) { toast(error.message, true); }
  });
}

async function loadContactDetail(id) {
  const detailSeq = (state.contactDetailSeq = (state.contactDetailSeq || 0) + 1);
  let contact;
  try { contact = await api(`/contacts/${id}`); }
  catch (e) {
    if (detailSeq !== state.contactDetailSeq || state.view !== "khachhang") return;
    const oLoi = $("#contactdetail");
    if (oLoi) {
      oLoi.dataset.contactId = "";
      oLoi.dataset.contactSig = "";
      oLoi.innerHTML = `<p class="empty">${esc(e.message)}</p>`;
    }
    if (state.openContact === id && (e.ma === 404 || e.ma === 403 || e.ma === 422)) {
      state.openContact = null;
      toast(e.message, true);
      if (typeof _dongBoUrl === "function") _dongBoUrl("replace");
    }
    return;
  }
  if (detailSeq !== state.contactDetailSeq || state.openContact !== id || state.view !== "khachhang") return;
  state.contactData = contact;
  const oGoc = $("#contactdetail");
  if (!oGoc) return;
  const tab = KH_TABS.some((t) => t.id === state.contactTab) ? state.contactTab : "tong_quan";
  state.contactTab = tab;
  const lsData = tab === "lich_su" ? (state.khachLichSu || {})[String(id)] : null;
  const sig = JSON.stringify({
    c: contact, tab, tr: truongKhach.ds,
    q: [...(state.toiQuyen || [])].sort(), ls: lsData,
  });
  // Chống giật qua polling 6s: không đụng DOM khi dữ liệu và tab không thay đổi.
  if (oGoc.dataset.contactId === String(id) && oGoc.dataset.contactSig === sig) {
    if (tab === "lich_su" && !lsData) _taiLichSuKhach(String(id));
    return;
  }
  const cuonCu = oGoc.scrollTop;
  const dangGo = _luuDangGo(oGoc);
  oGoc.innerHTML = _htmlChiTietKhach(contact, tab);
  oGoc.dataset.contactId = String(id);
  oGoc.dataset.contactSig = sig;
  _traDangGo(oGoc, dangGo);
  oGoc.scrollTop = cuonCu;
  _ganFormChiTietKhach(id);
  $("#contact-note-form")?.addEventListener("reset", () => {});
  $("#contact-consent-form")?.addEventListener("reset", () => {});
  if (tab === "lich_su") _taiLichSuKhach(String(id));
}

/* Ủy quyền sự kiện click 1 lần trên #contactdetail (chuyển tab, thao tác, mở hội thoại/đơn). */
$("#contactdetail")?.addEventListener("click", (ev) => {
  const tabNut = ev.target.closest("[data-khtab]");
  if (tabNut && state.contactData) {
    const moi = tabNut.dataset.khtab;
    if (moi !== state.contactTab) {
      state.khachNhapTam = state.khachNhapTam || {};
      const oGoc = $("#contactdetail");
      const key = `${state.contactData.id}:${state.contactTab}`;
      state.khachNhapTam[key] = _luuDangGo(oGoc);
      state.contactTab = moi;
      _veChiTietKhach(state.contactData, true);
      const nhapCu = state.khachNhapTam[`${state.contactData.id}:${moi}`];
      if (nhapCu) _traDangGo(oGoc, nhapCu);
      if (moi === "lich_su") _taiLichSuKhach(String(state.contactData.id), true);
    }
    return;
  }
  const nutGiao = ev.target.closest("[data-contact-giao]");
  if (nutGiao) {
    nutGiao.closest("details")?.removeAttribute("open");
    giaoKhach(nutGiao.dataset.contactGiao, nutGiao.dataset.chu);
    return;
  }
  const nutGop = ev.target.closest("[data-contact-gop]");
  if (nutGop) {
    nutGop.closest("details")?.removeAttribute("open");
    _datCheDoKhach("gop", nutGop.dataset.contactGop);
    return;
  }
  const nutUndo = ev.target.closest("[data-merge-undo]");
  if (nutUndo) {
    _hoanTacGopNut(nutUndo);
    return;
  }
  const nutConv = ev.target.closest("[data-open-conv]");
  if (nutConv) {
    state.openConv = nutConv.dataset.openConv;
    doiMan("hoithoai");
    return;
  }
  const nutDon = ev.target.closest("[data-open-order]");
  if (nutDon) {
    const oid = nutDon.dataset.openOrder;
    doiMan("donhang");
    if (typeof dhTaiChiTiet === "function") dhTaiChiTiet(oid, true);
  }
});

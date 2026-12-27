/* Customer 360 — danh sách phân trang và bộ lọc do Backend quyết định.
   Khách hàng quản lý chung theo quyền chức năng và phạm vi kênh (KH-10 đã bỏ phân công
   người phụ trách khách lâu dài); phân công HỘI THOẠI vẫn nằm ở Inbox. */
const khachBang = { offset: 0, limit: 25, loc: { channels: [], nhan_ids: [] }, kenh: [], nhan: [], pop: null, sig: "" };

function _chuVietTat(ten) {
  const tu = String(ten || "").trim().split(/\s+/).filter(Boolean);
  return tu.length ? (tu[0][0] + (tu.length > 1 ? tu[tu.length - 1][0] : tu[0].slice(1, 2))).toUpperCase() : "K";
}
function _kenhKhachTomTat(c) {
  return [...new Set((c.channels || []).filter(ch => String(ch || "").trim()).map(ch => tenKenhTiepNhan(ch)))].join(" · ");
}
function openCustomer(id) {
  if (state.openContact !== id) { state.contactData = null; state.khachNhapTam = {}; state.contactTab = "tong_quan"; }
  state.openContact = id;
  if (state.view !== "khachhang") doiMan("khachhang");
  else { _dongBoUrl("push"); loadContactDetail(id); }
}
function khLucTruoc(iso) {
  if (!iso) return "—";
  const s = clock(iso);
  return /^\d+\s+(phút|giờ)$/.test(s) ? `${s} trước` : s;
}
/* Tạo đơn thẳng từ hồ sơ khách cần form tạo đơn độc lập của gói ERPNext
   (`donTaoMoTuDanhSach`, thuong-mai-erpnext/05c-don-tao-khung.js). Gói mặc định
   (kho Postgres) chỉ tạo đơn từ một hội thoại — ở đó không vẽ nút này, thay vì
   vẽ một nút bấm vào là lỗi. */
function khCoTaoDon() {
  return typeof window.donTaoMoTuDanhSach === "function" && coQuyen("don.tao") && coQuyen("kho.doc");
}
function khTimLai() {
  khachBang.offset = 0; state.khachDaChon = new Set(); khachBang.sig = ""; loadContacts();
}
$("#contactsearch")?.addEventListener("submit", e => {
  e.preventDefault(); clearTimeout(state.henTimKhach);
  state.contactQuery = String(new FormData(e.target).get("q") || "").trim(); khTimLai();
});
$("#contactsearch input")?.addEventListener("input", e => {
  clearTimeout(state.henTimKhach);
  state.henTimKhach = setTimeout(() => { state.contactQuery = e.target.value.trim(); khTimLai(); }, 260);
});
$("#khachLamMoi")?.addEventListener("click", () => { state.khachLichSu = {}; khachBang.sig = ""; loadContacts(); });
function khDamBaoLoc() {
  if (khachBang.pop) return;
  khachBang.pop = window.spTaoFilterPopover({
    nutEl: $("#btn-loc-khach"), popEl: $("#khachLocKhung"), demEl: $("#khach-loc-dem"), accordion: true,
    layNhom: () => [
      { key: "channels", label: "Kênh liên kết", options: khachBang.kenh.map(k => ({ value: k, label: tenKenhTiepNhan(k) })) },
      { key: "nhan_ids", label: "Nhãn", options: khachBang.nhan.map(n => ({ value: n.id, label: n.ten })) }
    ],
    layGiaTri: () => khachBang.loc,
    onApply: loc => { khachBang.loc = loc; khTimLai(); }
  });
}
// Thẻ KPI tĩnh như Đơn hàng: không có tỷ lệ để vẽ thanh, nên không dùng `cell()`.
function khVeKpi(kpi) {
  $("#khachKpi").innerHTML = [["Tổng khách hàng","tong_khach_hang"],["Khách hàng đa kênh","da_kenh"]]
    .map(([ten,k]) => `<div class="readout__cell readout__cell--tinh"><span class="readout__label">${esc(ten)}</span>
      <span class="readout__value">${kpi ? esc(num(kpi[k])) : "—"}</span></div>`).join("");
}
function khCoLoc() { return !!state.contactQuery || Object.values(khachBang.loc).some(ds => ds?.length); }
async function loadContacts() {
  const seq = state.contactListSeq = (state.contactListSeq || 0) + 1;
  state.khachDaChon ||= new Set();
  khDamBaoLoc();
  if (!$("#khachKpi").innerHTML) khVeKpi(null);
  const qs = new URLSearchParams({ q: state.contactQuery || "", limit: khachBang.limit, offset: khachBang.offset });
  for (const [k, ds] of Object.entries(khachBang.loc)) for (const v of ds) qs.append(k, v);
  try {
    const r = await api("/contacts/bang?" + qs);
    if (seq !== state.contactListSeq || state.view !== "khachhang") return;
    state.danhSachKhach = r.items; khachBang.kenh = r.kenh_co;
    // Thanh bên là TỔNG số khách; đang tìm hay lọc thì giữ số cũ (r.total lúc ấy là số ĐÃ LỌC).
    if (!khCoLoc()) $("#c-khachhang").textContent = r.total || "";
    khVeKpi(r.kpi);
    for (const id of state.khachDaChon) if (!r.items.some(c => c.id === id)) state.khachDaChon.delete(id);
    const sig = JSON.stringify([r.items, [...state.khachDaChon], [...state.toiQuyen]]);
    // Ô chọn chỉ phục vụ gộp hai hồ sơ: không có quyền gộp thì không hiện ô vô tác dụng.
    const coGop = coQuyen("khach.gop");
    if (khachBang.sig !== sig) {
      khachBang.sig = sig;
      $("#contactlist").innerHTML = r.items.length ? `<table class="dh-table kh-bang">
        <thead><tr>${coGop ? '<th aria-label="Chọn để gộp"></th>' : ""}<th>Khách hàng</th>
        <th>Các kênh liên kết</th><th>Nhãn</th><th>Tương tác gần nhất</th><th class="is-act">Thao tác</th></tr></thead>
        <tbody>${r.items.map(c => `<tr>
          ${coGop ? `<td><input type="checkbox" data-chon="${esc(c.id)}" aria-label="Chọn ${esc(c.display_name)} để gộp"${state.khachDaChon.has(c.id) ? " checked" : ""}></td>` : ""}
          <td><button type="button" class="kh-khach-nut" data-contact="${esc(c.id)}"><span class="avatar">${esc(_chuVietTat(c.display_name))}</span>
            <span><b>${esc(c.display_name || "Khách")}</b><small>${esc(c.phone || "Chưa có SĐT")}</small></span></button></td>
          <td>${esc(_kenhKhachTomTat(c) || "Chưa xác định")}</td>
          <td>${(c.nhan || []).map(n => chipNhan(n)).join("") || "—"}</td>
          <td class="dh-col-time">${khLucTruoc(c.last_seen)}</td>
          <td class="is-act"><details class="kh-menu"><summary class="btn btn--sm btn--ghost" aria-label="Thao tác với ${esc(c.display_name)}">⋯</summary><div class="kh-menu__box">
            <button class="kh-menu__item" data-kh-xem="${esc(c.id)}">Xem</button>
            ${coQuyen("khach.sua") && !c.an_noi_dung ? `<button class="kh-menu__item" data-kh-sua="${esc(c.id)}">Sửa hồ sơ</button>` : ""}
            ${khCoTaoDon() && !c.an_noi_dung ? `<button class="kh-menu__item" data-kh-don="${esc(c.id)}">Tạo đơn hàng</button>` : ""}
            ${coQuyen("khach.gop") ? `<button class="kh-menu__item" data-kh-gop="${esc(c.id)}">Gộp khách</button>` : ""}
          </div></details></td></tr>`).join("")}</tbody></table>`
        : khCoLoc()
          ? '<div class="dh-empty"><p class="empty">Không có khách hàng khớp từ khóa hoặc bộ lọc hiện tại.</p><button type="button" class="btn btn--sm" data-kh-xoa-loc>Đặt lại tìm kiếm và bộ lọc</button></div>'
          : '<p class="empty">Chưa có khách hàng trong phạm vi kênh được phân quyền.</p>';
    }
    $("#khachTrang").textContent = r.total ? `${r.offset + 1}–${r.offset + r.items.length} / ${r.total} khách` : "0 khách";
    $("#khachTruoc").disabled = !r.offset; $("#khachSau").disabled = !r.has_more;
    $("#gopMo").hidden = !coGop;
    veChonBar();
    if (state.openContact) await loadContactDetail(state.openContact);
    if (!khachBang.daTaiDm) {
      khachBang.daTaiDm = true;
      try { khachBang.nhan = (await api("/nhan/khach")).nhan || []; }
      catch { khachBang.daTaiDm = false; /* thử lại ở lần nạp sau; bộ lọc kênh vẫn dùng được */ }
    }
  } catch (e) {
    if (seq !== state.contactListSeq) return;
    khachBang.sig = "";
    $("#contactlist").innerHTML = `<p class="kh-err" role="alert">${esc(e.message)} — bấm Làm mới để thử lại.</p>`;
    khVeKpi(null); $("#khachTrang").textContent = "Không tải được danh sách";
    $("#khachTruoc").disabled = true; $("#khachSau").disabled = true;
  }
}
$("#khachTruoc")?.addEventListener("click", () => { khachBang.offset = Math.max(0, khachBang.offset - khachBang.limit); loadContacts(); });
$("#khachSau")?.addEventListener("click", () => { khachBang.offset += khachBang.limit; loadContacts(); });
$("#contactlist")?.addEventListener("change", e => {
  if (!e.target.dataset.chon) return;
  if (e.target.checked) state.khachDaChon.add(e.target.dataset.chon);
  else state.khachDaChon.delete(e.target.dataset.chon);
  veChonBar();
});
$("#contactlist")?.addEventListener("click", e => {
  const b = e.target.closest("button");
  if (!b) return;
  b.closest("details")?.removeAttribute("open");
  if (b.hasAttribute("data-kh-xoa-loc")) {
    state.contactQuery = ""; khachBang.loc = { channels: [], nhan_ids: [] };
    const o = $("#contactsearch input"); if (o) o.value = "";
    khachBang.pop?.capNhatHuyHieu(khachBang.loc); khTimLai(); return;
  }
  if (b.dataset.contact || b.dataset.khXem) openCustomer(b.dataset.contact || b.dataset.khXem);
  if (b.dataset.khSua) khSuaHoSo(b.dataset.khSua);
  if (b.dataset.khDon) khTaoDon(b.dataset.khDon, b);
  if (b.dataset.khGop) khMoGop([b.dataset.khGop]);
});
function veChonBar() {
  const n = (state.khachDaChon || new Set()).size;
  $("#chonbar").classList.toggle("is-hidden", !n);
  $("#chonDem").textContent = n === 2 ? "Đã chọn 2 hồ sơ để gộp" : `Đã chọn ${n} hồ sơ — chọn đúng hai hồ sơ để gộp`;
  $("#chonGop").disabled = n !== 2;
}
$("#chonHuy")?.addEventListener("click", () => { state.khachDaChon = new Set(); khachBang.sig = ""; loadContacts(); });
$("#chonGop")?.addEventListener("click", () => khMoGop([...(state.khachDaChon || [])]));
$("#gopMo")?.addEventListener("click", () => {
  const ids = [...(state.khachDaChon || [])];
  if (ids.length && ids.length !== 2) { toast("Chọn đúng hai hồ sơ để gộp, hoặc hủy chọn để tìm kiếm.", true); return; }
  khMoGop(ids);
});

/* ==================== Trường tùy chỉnh & Giữ dữ liệu đang gõ ==================== */

function oTruongKhach(contact) {
  if (!truongKhach.ds.length) return "";
  const co = contact.profile || {};
  const o = truongKhach.ds.map((t) => {
    const v = co[t.ma];
    if (!khDuocSua(contact) || (contact.pii_masked && (t.la_du_lieu_ca_nhan || !t.da_phan_loai_pii)) || String(v || "").includes("***")) {
      return khDongGiaTri(t.nhan, esc(Array.isArray(v) ? v.join(", ") : String(v ?? "Chưa có")));
    }
    const id = `tk-${t.ma}`;
    let nhap;
    if (t.kieu === "chon") {
      nhap = `<select id="${id}" data-tk="${esc(t.ma)}">
        <option value="">— chưa chọn —</option>
        ${(t.lua_chon || []).map((c) =>
          `<option${c === v ? " selected" : ""}>${esc(c)}</option>`).join("")}
      </select>`;
    } else if (t.kieu === "nhieu_chon") {
      nhap = `<span class="tk__nhieu">${(t.lua_chon || []).map((c) => `
        <label><input type="checkbox" data-tk-nhieu="${esc(t.ma)}" value="${esc(c)}"${
          Array.isArray(v) && v.includes(c) ? " checked" : ""}> ${esc(c)}</label>`).join("")}</span>`;
    } else if (t.kieu === "dung_sai") {
      nhap = `<input type="checkbox" id="${id}" data-tk="${esc(t.ma)}"${v ? " checked" : ""}>`;
    } else {
      const loai = t.kieu === "so" ? "number" : t.kieu === "ngay" ? "date" : "text";
      nhap = `<input type="${loai}" id="${id}" data-tk="${esc(t.ma)}"
                     value="${v === undefined || v === null ? "" : esc(String(v))}"
                     placeholder="${esc(t.goi_y || "")}">`;
    }
    return `<label class="field tk__o" for="${id}">
      <span>${esc(t.nhan)}${t.bat_buoc ? " *" : ""}</span>${nhap}</label>`;
  }).join("");
  return `<section class="kh-sec"><h3 class="subhead">Trường thông tin tùy chỉnh</h3>
    <form id="contact-truong-form" class="form">${o}
      ${khDuocSua(contact) ? '<div class="row__nut"><button class="btn btn--sm" type="submit">Lưu thông tin thêm</button><button class="btn btn--sm btn--ghost" type="reset">Hủy chỉnh sửa</button></div>' : ""}</form></section>`;
}

function _khoaO(o) {
  if (o.dataset.tkNhieu) return `tkn:${o.dataset.tkNhieu}:${o.value}`;
  if (o.dataset.tk) return `tk:${o.dataset.tk}`;
  if (o.dataset.ch) return `ch:${o.dataset.ch}`;
  if (o.dataset.apiKhoa) return `api:${o.dataset.apiKhoa}`;
  const f = o.closest("form");
  if (!f && !o.name && o.id) return `id:${o.id}`;
  return `${f ? f.id : "khong-form"}:${o.name || ""}`;
}

function _oDaSua(o) {
  if (o.type === "checkbox" || o.type === "radio") return o.checked !== o.defaultChecked;
  if (o.tagName === "SELECT") {
    const mac = o.querySelector("option[selected]");
    return o.value !== (mac ? mac.value : (o.options[0] || {}).value);
  }
  return o.value !== o.defaultValue;
}

function _luuDangGo(goc) {
  const giu = { gia: new Map(), oFocus: null, dau: null, cuoi: null };
  if (!goc) return giu;
  $$("input, textarea, select", goc).forEach((o) => {
    const k = _khoaO(o);
    if (_oDaSua(o)) {
      giu.gia.set(k, o.type === "checkbox" || o.type === "radio" ? o.checked : o.value);
    }
    if (document.activeElement === o) {
      giu.oFocus = k;
      try { giu.dau = o.selectionStart; giu.cuoi = o.selectionEnd; } catch { /* không có con trỏ */ }
    }
  });
  return giu;
}

function _traDangGo(goc, giu) {
  if (!goc) return;
  $$("input, textarea, select", goc).forEach((o) => {
    const k = _khoaO(o);
    if (giu.gia.has(k)) {
      const v = giu.gia.get(k);
      if (o.type === "checkbox" || o.type === "radio") o.checked = v;
      else o.value = v;
    }
    if (giu.oFocus === k) {
      o.focus();
      if (giu.dau != null && o.setSelectionRange) {
        try { o.setSelectionRange(giu.dau, giu.cuoi); } catch { /* ô không nhận con trỏ */ }
      }
    }
  });
}

const khGop={chon:[],preview:null,seq:0,busy:false};
async function khMoGop(ids=[]) {
  if(!coQuyen("khach.gop")) return;
  if(ids.length && ids.length!==1 && ids.length!==2) { toast("Chọn đúng hai khách để gộp, hoặc hủy chọn để tìm kiếm.",true); return; }
  khGop.seq++; khGop.preview=null; khGop.chon=[]; khGop.busy=false;
  const modal=$("#khachGopModal");
  $("#pnGop").innerHTML=`<div class="sp-modal__dau"><h2 class="sp-modal__tieu-de">Gộp khách hàng</h2><button class="btn btn--sm" data-gop-dong aria-label="Đóng gộp">✕</button></div>
    <div class="sp-modal__than">
      <p class="panel__note">Chọn hai hồ sơ của cùng một người. Hồ sơ giữ lại nhận dữ liệu liên kết; Backend kiểm tra phạm vi và xung đột trước khi gộp.</p>
      <form id="gopTim" class="searchline"><input name="q" maxlength="120" aria-label="Tìm khách để gộp" placeholder="Tìm tên, SĐT, email…"><button class="btn btn--sm">Tìm</button></form>
      <div id="gopTimKetQua"></div><div id="gopLuaChon"></div><div id="gopKetQua"></div>
    </div><div class="sp-modal__chan"><button class="btn btn--sm" data-gop-dong>Đóng</button><button class="btn btn--sm btn--primary" id="gopXem" disabled>Xem trước</button></div>`;
  modal.hidden=false;
  window.spMoModalLop(modal,{onClose:()=>{modal.hidden=true;khGop.seq++;},truocKhiEscape:()=>khGop.busy});
  $("#gopTim").onsubmit=e=>{e.preventDefault();khTimGop(new FormData(e.target).get("q"));};
  try {
    const ds=await Promise.all(ids.map(id=>api("/contacts/"+id)));
    if(modal.hidden) return;
    khGop.chon=ds; khVeChonGop();
    if(!ids.length) await khTimGop("");
    if(ids.length===2) await khXemGop();
  } catch(e) { $("#gopKetQua").innerHTML=`<p class="kh-err">${esc(e.message)}</p>`; }
}
async function khTimGop(q) {
  const seq=++khGop.seq;
  $("#gopTimKetQua").innerHTML='<p class="kh-empty">Đang tìm…</p>';
  try {
    const r=await api("/contacts/bang?limit=20&q="+encodeURIComponent(q || ""));
    if(seq!==khGop.seq) return;
    $("#gopTimKetQua").innerHTML=r.items.map(c=>`<button class="btn btn--sm" data-gop-chon="${esc(c.id)}">${esc(c.display_name)} · ${esc(c.phone || "Chưa có SĐT")}</button>`).join("")
      + `<p class="panel__note">${r.total} kết quả${r.has_more ? " — nhập tên/SĐT cụ thể hơn để thu hẹp" : ""}.</p>`;
  } catch(e) { if(seq===khGop.seq) $("#gopTimKetQua").innerHTML=`<p class="kh-err">${esc(e.message)}</p>`; }
}
function khVeChonGop() {
  khGop.preview=null; $("#gopKetQua").innerHTML="";
  $("#gopLuaChon").innerHTML=khGop.chon.map((c,i)=>`<div class="kh-dong-phang"><b>${i===1 ? "GIỮ LẠI" : "Gộp từ"}: ${esc(c.display_name)}</b>
    <span>${esc(c.phone || "Chưa có SĐT")} · ${esc(c.email || "Chưa có email")}</span>
    <button class="btn btn--sm btn--ghost" data-gop-bo="${i}">Bỏ chọn</button></div>`).join("")
    +(khGop.chon.length===2 ? '<button class="btn btn--sm" data-gop-doi>Đổi hồ sơ giữ lại</button>' : "");
  $("#gopXem").disabled=khGop.chon.length!==2;
}
async function khXemGop() {
  if(khGop.chon.length!==2 || khGop.busy) return;
  const seq=++khGop.seq;
  const [s,t]=khGop.chon;
  $("#gopKetQua").innerHTML='<p class="kh-empty">Đang kiểm tra dữ liệu ảnh hưởng…</p>';
  try {
    const r=await api(`/contacts/merge/preview?source_id=${encodeURIComponent(s.id)}&target_id=${encodeURIComponent(t.id)}`);
    if(seq!==khGop.seq) return;
    khGop.preview=r;
    const rows=[["display_name","Tên"],["conversation_count","Hội thoại"],["point_count","Định danh"],["address_count","Địa chỉ"],
      ["note_count","Ghi chú"],["order_count","Đơn hàng"],["erp_link_count","Liên kết ERP"],["ai_memory_count","AI Memory"]];
    $("#gopKetQua").innerHTML=`<div class="bang-cuon"><table class="bang"><thead><tr><th>Thông tin</th><th>Gộp từ</th><th>Giữ lại</th></tr></thead><tbody>
      ${rows.map(([k,n])=>`<tr><td>${n}</td><td>${esc(r.source[k] ?? "Chưa có dữ liệu")}</td><td>${esc(r.target[k] ?? "Chưa có dữ liệu")}</td></tr>`).join("")}</tbody></table></div>
      ${r.can_manage ? `<form id="gopXacNhan" class="form">
        <label class="field"><span>Lý do gộp</span><textarea name="reason" required minlength="3" maxlength="500"></textarea></label>
        <label><input type="checkbox" name="same_person" required> Tôi xác nhận hai hồ sơ thuộc cùng một người</label>
        <p class="panel__note">Giao dịch phát sinh sau gộp có thể khiến Backend từ chối hoàn tác tự động.</p>
        <p id="gopLoi" class="kh-err" role="alert"></p><button class="btn btn--halt" type="submit">Xác nhận gộp</button></form>`
      : '<p class="kh-err">Bạn không có quyền quản lý mọi kênh của cả hai hồ sơ.</p>'}`;
    $("#gopXacNhan")?.addEventListener("submit",khThucHienGop);
  } catch(e) { if(seq===khGop.seq) $("#gopKetQua").innerHTML=`<p class="kh-err">${esc(e.message)}</p>`; }
}
async function khThucHienGop(e) {
  e.preventDefault(); if(khGop.busy || !khGop.preview) return;
  const r=khGop.preview, form=e.currentTarget, d=new FormData(form);
  if(!d.get("same_person")) return;
  khGop.busy=true; $$("button,input,textarea",$("#pnGop")).forEach(b=>b.disabled=true);
  try {
    await api("/contacts/merge",{method:"POST",body:JSON.stringify({source_id:r.source.id,target_id:r.target.id,
      expected_source_version:r.source.version,expected_target_version:r.target.version,reason:d.get("reason")})});
    window.spDongModalLop($("#khachGopModal"),true);
    state.khachDaChon=new Set(); state.khachLichSu={}; state.openContact=r.target.id; state.contactData=null;
    await loadContacts(); toast("Đã gộp. Có thể xem và hoàn tác trong Lịch sử & quyền riêng tư.");
  } catch(err) {
    $("#gopLoi").textContent=(err.ma===409 ? "Xung đột 409: " : "")+err.message;
    if(err.ma===409) { khGop.preview=null; form.querySelector('[type="submit"]').dataset.hetHan="1"; }
  } finally {
    khGop.busy=false; $$("button,input,textarea",$("#pnGop")).forEach(b=>b.disabled=b.dataset.hetHan==="1");
  }
}
$("#pnGop")?.addEventListener("click",async e=>{
  const b=e.target.closest("button");if(!b || khGop.busy) return;
  try {
    if(b.hasAttribute("data-gop-dong")) window.spDongModalLop($("#khachGopModal"),true);
    else if(b.dataset.gopChon) {
      if(khGop.chon.some(c=>c.id===b.dataset.gopChon)) return;
      if(khGop.chon.length>=2) { toast("Đã chọn hai khách. Bỏ một hồ sơ trước khi chọn lại."); return; }
      const c=await api("/contacts/"+b.dataset.gopChon);
      if(khGop.chon.length<2 && !khGop.chon.some(x=>x.id===c.id)) { khGop.chon.push(c); khGop.seq++; khVeChonGop(); }
    } else if(b.hasAttribute("data-gop-bo")) {khGop.chon.splice(Number(b.dataset.gopBo),1);khGop.seq++;khVeChonGop();}
    else if(b.hasAttribute("data-gop-doi")) {khGop.chon.reverse();khGop.seq++;khVeChonGop();}
    else if(b.id==="gopXem") await khXemGop();
  } catch(err) {toast(err.message,true);}
});
async function _hoanTacGopNut(nut) {
  const ev=state.khachLichSu?.[state.openContact]?.su_kien?.find(e=>e.merge_id===nut.dataset.mergeUndo);
  const d=await hoiHop({tieu_de:"Hoàn tác gộp khách hàng",
    phu:(ev?.mo_ta || "")+"\nBackend sẽ trả dữ liệu theo lần gộp này. Giao dịch phát sinh sau gộp có thể chặn hoàn tác (409).",
    truong:[{name:"reason",label:"Lý do hoàn tác",required:true,minlength:3,maxlength:500}],nut:"Xác nhận hoàn tác",nguy_hiem:true});
  if(!d) return; nut.disabled=true;
  try {
    await api(`/contacts/merges/${encodeURIComponent(nut.dataset.mergeUndo)}/undo`,{method:"POST",body:JSON.stringify(d)});
    await khSauGhi(state.openContact);
    toast("Đã hoàn tác gộp. Hồ sơ nguồn đã được tách lại và xuất hiện trong danh sách khách hàng.");
  } catch(e) {
    await hoiHop({tieu_de:e.ma===409 ? "Không thể hoàn tác — xung đột 409" : "Không thể hoàn tác",phu:e.message,truong:[],nut:"Đóng"});
  } finally {nut.disabled=false;}
}

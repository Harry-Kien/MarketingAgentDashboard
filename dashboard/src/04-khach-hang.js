/* ---------------- Customer 360: Danh sách, Bộ lọc, Phân công & Gộp (BA-KH-01) ---------------- */

const khachLocUi = { mo: false, dm: [], daTai: false, nhap: [] };

function _chuVietTat(ten) {
  const tu = String(ten || "").trim().split(/\s+/).filter(Boolean);
  if (!tu.length) return "K";
  if (tu.length === 1) return tu[0].slice(0, 2).toUpperCase();
  return (tu[0][0] + tu[tu.length - 1][0]).toUpperCase();
}

function _kenhKhachTomTat(contact) {
  const ds = (contact.channels || [])
    .filter((ch) => String(ch || "").trim())
    .map((ch) => (typeof tenKenhTiepNhan === "function" ? tenKenhTiepNhan(ch) : ch));
  return [...new Set(ds.filter(Boolean))].join(" · ");
}

function openCustomer(id) {
  state.openContact = id;
  state.contactTab = "tong_quan";
  /* Đi qua `doiMan` chứ KHÔNG gọi thẳng `loadContacts()`.
   * Bản cũ gọi thẳng nên thiếu `loadTruongKhach()` khiến trường tùy biến mất. */
  doiMan("khachhang");
}

/* ==================== Tìm kiếm & Popover Bộ lọc nhãn khách ==================== */

$("#contactsearch")?.addEventListener("submit", (ev) => {
  ev.preventDefault();
  clearTimeout(state.henTimKhach);
  state.contactQuery = String(new FormData(ev.target).get("q") || "").trim();
  loadContacts();
});

$("#contactsearch input[name='q']")?.addEventListener("input", (ev) => {
  clearTimeout(state.henTimKhach);
  const v = String(ev.target.value || "").trim();
  state.henTimKhach = setTimeout(() => {
    if (state.contactQuery === v) return;
    state.contactQuery = v;
    loadContacts();
  }, 260);
});

function _khachNhanDangLoc() {
  if (!Array.isArray(state.khachNhanIds)) {
    state.khachNhanIds = state.khachNhan ? [String(state.khachNhan)] : [];
  }
  return state.khachNhanIds;
}

function _veChipLocKhach() {
  const ids = _khachNhanDangLoc();
  const dem = $("#khach-loc-dem");
  if (dem) {
    dem.textContent = ids.length ? String(ids.length) : "";
    dem.hidden = !ids.length;
  }
  const btnXoa = $("#btn-xoa-loc-khach");
  if (btnXoa) btnXoa.hidden = !ids.length;
  $("#btn-loc-khach")?.classList.toggle("is-on", ids.length > 0 || khachLocUi.mo);

  const hop = $("#khachLocChips");
  if (!hop) return;
  if (!ids.length) {
    hop.innerHTML = "";
    hop.hidden = true;
    return;
  }
  const map = new Map(khachLocUi.dm.map((n) => [String(n.id), n]));
  hop.hidden = false;
  hop.innerHTML = ids.map((id) => {
    const n = map.get(String(id));
    const ten = n ? n.ten : "Nhãn";
    const mau = n ? n.mau : "#64748b";
    return `<span class="nhanfilter__chip"><span class="nhan-loc__cham" style="background:${esc(mau)}"></span>`
      + `${esc(ten)}<button type="button" class="nhanfilter__go" data-khl-bo="${esc(id)}" aria-label="Bỏ lọc ${esc(ten)}">×</button></span>`;
  }).join("");
}

function _veKhungLocKhach() {
  const khung = $("#khachLocKhung");
  const nut = $("#btn-loc-khach");
  if (nut) {
    nut.setAttribute("aria-expanded", khachLocUi.mo ? "true" : "false");
    nut.classList.toggle("is-on", khachLocUi.mo || _khachNhanDangLoc().length > 0);
  }
  if (!khung) return;
  khung.hidden = !khachLocUi.mo;
  if (!khachLocUi.mo) return;
  const chon = new Set(khachLocUi.nhap.map(String));
  const ds = khachLocUi.dm || [];
  khung.innerHTML = `
    <div class="nhan-loc__cot">
      <div class="nhan-loc__tieu">Nhãn khách hàng</div>
      <div class="nhan-loc__ds">${ds.length ? ds.map((n) => `
        <label class="nhan-loc__muc">
          <input type="checkbox" data-khl-chon="${esc(n.id)}"${chon.has(String(n.id)) ? " checked" : ""}>
          <span class="nhan-loc__cham" style="background:${esc(n.mau || "#64748b")}"></span>
          <span>${esc(n.ten)}</span>
        </label>`).join("") : '<p class="empty">Chưa có nhãn khách hàng.</p>'}</div>
    </div>
    <div class="nhan-loc__chan">
      <button type="button" class="btn btn--sm btn--ghost" data-khl-xoa="1">Xóa lọc</button>
      <button type="button" class="btn btn--sm btn--primary" data-khl-ap-dung="1">Áp dụng</button>
    </div>`;
}

async function _taiDanhMucNhanKhach(batBuoc = false) {
  if (khachLocUi.daTai && !batBuoc) return;
  try {
    const r = await api("/nhan/khach");
    khachLocUi.dm = r.nhan || [];
    khachLocUi.daTai = true;
    const hopLe = new Set(khachLocUi.dm.map((n) => String(n.id)));
    state.khachNhanIds = _khachNhanDangLoc().filter((id) => hopLe.has(String(id)));
  } catch { /* giữ danh mục gần nhất nếu lỗi mạng tạm thời */ }
}

async function _moHoacDongLocKhach(mo) {
  khachLocUi.mo = Boolean(mo);
  if (khachLocUi.mo) {
    khachLocUi.nhap = [..._khachNhanDangLoc()];
    _veKhungLocKhach();
    await _taiDanhMucNhanKhach(true);
  }
  _veKhungLocKhach();
  _veChipLocKhach();
}

function _xoaLocNhanKhach() {
  state.khachNhanIds = [];
  state.khachNhan = "";
  khachLocUi.nhap = [];
  khachLocUi.mo = false;
  _veKhungLocKhach();
  _veChipLocKhach();
  loadContacts();
}

$("#btn-loc-khach")?.addEventListener("click", (ev) => {
  ev.stopPropagation();
  _moHoacDongLocKhach(!khachLocUi.mo);
});

$("#btn-xoa-loc-khach")?.addEventListener("click", () => _xoaLocNhanKhach());

$("#khachLocKhung")?.addEventListener("change", (ev) => {
  const cb = ev.target.closest("[data-khl-chon]");
  if (!cb) return;
  const id = String(cb.dataset.khlChon);
  const s = new Set(khachLocUi.nhap.map(String));
  if (cb.checked) s.add(id);
  else s.delete(id);
  khachLocUi.nhap = [...s];
});

$("#khachLocKhung")?.addEventListener("click", (ev) => {
  if (ev.target.closest("[data-khl-ap-dung]")) {
    state.khachNhanIds = [...khachLocUi.nhap];
    state.khachNhan = state.khachNhanIds[0] || "";
    khachLocUi.mo = false;
    _veKhungLocKhach();
    _veChipLocKhach();
    loadContacts();
    return;
  }
  if (ev.target.closest("[data-khl-xoa]")) _xoaLocNhanKhach();
});

$("#khachLocChips")?.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-khl-bo]");
  if (!b) return;
  const id = String(b.dataset.khlBo);
  state.khachNhanIds = _khachNhanDangLoc().filter((x) => String(x) !== id);
  khachLocUi.nhap = [...state.khachNhanIds];
  _veChipLocKhach();
  loadContacts();
});

document.addEventListener("click", (ev) => {
  if (!khachLocUi.mo) return;
  const wrap = $("#khachLocWrap");
  if (wrap && !wrap.contains(ev.target)) _moHoacDongLocKhach(false);
});

document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape" && khachLocUi.mo) {
    _moHoacDongLocKhach(false);
    $("#btn-loc-khach")?.focus();
  }
});

/* ==================== Nhãn người phụ trách ==================== */

function chuKhach(contact) {
  if (contact.owner_user_id && contact.owner_user_id === state.toiId) {
    return '<span class="pill pill--toi">Bạn phụ trách</span>';
  }
  if (contact.owner_ho_ten || contact.owner_ten_dang_nhap) {
    return `<span class="pill">${esc(contact.owner_ho_ten || contact.owner_ten_dang_nhap)}</span>`;
  }
  return '<span class="pill pill--warn">Chưa phân công</span>';
}

/* ==================== Gộp khách trùng & Chọn hàng loạt ==================== */

function gopDoO(ds) {
  const o = $("#gopNguon");
  if (!o) return;
  const html = (ds || []).map((c) =>
    `<option value="${esc(c.id)}">${esc(c.display_name || "Khách")}`
    + ` · ${c.contact_point_count || 0} danh tính</option>`).join("");
  ganLuaChon(o, html);
  ganLuaChon($("#gopDich"), html);
}

function _datCheDoKhach(cheDo, nguonMacDinh = null) {
  state.khachCheDo = cheDo || "";
  state.khachDaChon = new Set();
  const pn = $("#pnGop");
  if (cheDo === "gop") {
    pn?.classList.remove("is-hidden");
    gopDoO(state.danhSachKhach);
    if (nguonMacDinh) {
      state.khachDaChon.add(String(nguonMacDinh));
      const oN = $("#gopNguon");
      if (oN) oN.value = String(nguonMacDinh);
    }
  } else {
    pn?.classList.add("is-hidden");
    const kq = $("#gopKetQua");
    if (kq) kq.innerHTML = "";
  }
  $("#gopMo")?.classList.toggle("is-on", state.khachCheDo === "gop");
  $("#khachChonMo")?.classList.toggle("is-on", state.khachCheDo === "giao");
  veChonBar();
  const box = $("#contactlist");
  if (box) box._contactListSig = "";
  loadContacts();
}

$("#gopMo")?.addEventListener("click", () => {
  _datCheDoKhach(state.khachCheDo === "gop" ? "" : "gop");
});

$("#khachChonMo")?.addEventListener("click", () => {
  _datCheDoKhach(state.khachCheDo === "giao" ? "" : "giao");
});

$("#gopDong")?.addEventListener("click", () => {
  _datCheDoKhach("");
});

$("#gopXem")?.addEventListener("click", async () => {
  const nguon = $("#gopNguon").value;
  const dich = $("#gopDich").value;
  if (!nguon || !dich) return;
  if (nguon === dich) {
    toast("Hai ô đang chọn cùng một khách.", true);
    return;
  }
  try {
    const d = await api(`/contacts/merge/preview?source_id=${encodeURIComponent(nguon)}`
                        + `&target_id=${encodeURIComponent(dich)}`);
    const ben = (t, x) => `<div class="row">
      <span class="row__flag row__flag--${t === "nguon" ? "halt" : "auto"}"></span>
      <div class="row__main">
        <b>${esc(x.display_name || "Khách")}</b>
        <span class="row__sub">${t === "nguon" ? "SẼ BIẾN MẤT khỏi danh sách" : "GIỮ LẠI, nhận hết về đây"}</span>
        <span class="row__sub">${x.conversation_count} hội thoại · ${x.point_count} danh tính</span>
      </div>
    </div>`;
    $("#gopKetQua").innerHTML = ben("nguon", d.source) + ben("dich", d.target)
      + (d.can_manage
        ? `<p class="panel__note">Hoàn tác được sau khi gộp, nhưng chỉ khi bạn
             nhận ra mình gộp nhầm — nên xem kỹ hai dòng trên.</p>
           <div class="row__nut">
             <button type="button" class="btn btn--sm btn--halt" id="gopLam">Gộp</button>
           </div>`
        : `<p class="empty">Bạn không quản lý mọi kênh của hai khách này, nên
             không gộp được. Nhờ quản trị làm.</p>`);

    $("#gopLam")?.addEventListener("click", async () => {
      const hoi = await hoiHop({
        tieu_de: "Gộp hai khách làm một",
        phu: "Hội thoại và danh tính dồn về bên giữ lại. Lý do ghi vào lịch sử, để hoàn tác còn hiểu được.",
        truong: [{ name: "ly_do", label: "Vì sao gộp", value: "Cùng một người, hai kênh",
                   required: true, maxlength: 500 }],
        nut: "Gộp", nguy_hiem: true,
      });
      if (!hoi || !hoi.ly_do) return;
      const ly_do = hoi.ly_do;
      const nut = $("#gopLam");
      nut.disabled = true;
      try {
        const r = await api("/contacts/merge", {
          method: "POST",
          body: JSON.stringify({
            source_id: d.source.id, target_id: d.target.id, reason: ly_do,
            expected_source_version: d.source.version,
            expected_target_version: d.target.version,
          }),
        });
        toast("Đã gộp hai khách.");
        $("#gopKetQua").innerHTML = `<p class="panel__note">Đã gộp. Gộp nhầm thì
             hoàn tác ngay ở đây — hội thoại và danh tính trả về khách cũ.</p>
           <div class="row__nut">
             <button type="button" class="btn btn--sm" data-merge-undo="${esc(r.merge_id)}">Hoàn tác</button>
           </div>`;
        state.khachLichSu = {};
        if (state.openContact === d.source.id) state.openContact = d.target.id;
        await loadContacts();
      } catch (e) {
        toast(e.ma === 409
          ? "Một trong hai khách vừa bị người khác sửa. Xem trước lại."
          : e.message, true);
        nut.disabled = false;
      }
    });
  } catch (e) { toast(e.message, true); }
});

async function _hoanTacGopNut(nut) {
  const hoi = await hoiHop({
    tieu_de: "Hoàn tác lần gộp này?",
    phu: "Hai khách tách lại như trước khi gộp. Lý do ghi vào lịch sử.",
    truong: [{ name: "ly_do", label: "Vì sao hoàn tác", value: "Gộp nhầm",
               required: true, maxlength: 500 }],
    nut: "Hoàn tác", nguy_hiem: true,
  });
  if (!hoi || !hoi.ly_do) return;
  nut.disabled = true;
  try {
    await api(`/contacts/merges/${encodeURIComponent(nut.dataset.mergeUndo)}/undo`, {
      method: "POST", body: JSON.stringify({ reason: hoi.ly_do }),
    });
    toast("Đã hoàn tác — hai khách đã tách lại.");
    state.khachLichSu = {};
    _datCheDoKhach("");
    await loadContacts();
  } catch (err) {
    toast(err.message, true);
    nut.disabled = false;
  }
}

$("#gopKetQua")?.addEventListener("click", async (e) => {
  const nut = e.target.closest("[data-merge-undo]");
  if (!nut) return;
  const hoi = await hoiHop({
    tieu_de: "Hoàn tác lần gộp này?",
    phu: "Hai khách tách lại như trước khi gộp. Lý do ghi vào lịch sử.",
    truong: [{ name: "ly_do", label: "Vì sao hoàn tác", value: "Gộp nhầm",
               required: true, maxlength: 500 }],
    nut: "Hoàn tác", nguy_hiem: true,
  });
  if (!hoi || !hoi.ly_do) return;
  nut.disabled = true;
  try {
    await api(`/contacts/merges/${encodeURIComponent(nut.dataset.mergeUndo)}/undo`, {
      method: "POST", body: JSON.stringify({ reason: hoi.ly_do }),
    });
    toast("Đã hoàn tác — hai khách đã tách lại.");
    state.khachLichSu = {};
    _datCheDoKhach("");
    await loadContacts();
  } catch (err) {
    toast(err.message, true);
    nut.disabled = false;
  }
});

/* ==================== Danh sách khách hàng bên trái ==================== */

async function loadContacts() {
  const listSeq = (state.contactListSeq = (state.contactListSeq || 0) + 1);
  _taiDanhMucNhanKhach();
  const idsNhan = _khachNhanDangLoc();
  const qsNhan = idsNhan.map((id) => `&nhan_ids=${encodeURIComponent(id)}`).join("");
  const contacts = await api(`/contacts?limit=100&q=${encodeURIComponent(state.contactQuery || "")}${qsNhan}`);
  if (listSeq !== state.contactListSeq || state.view !== "khachhang") return;

  const loc = state.chuLoc || "tat_ca";
  const hien = contacts.filter((c) =>
    loc === "cua_toi" ? c.owner_user_id && c.owner_user_id === state.toiId
    : loc === "vo_chu" ? !c.owner_user_id
    : true);
  state.danhSachKhach = contacts;
  $("#c-khachhang").textContent = contacts.length || "";

  const demToi = contacts.filter((c) => c.owner_user_id && c.owner_user_id === state.toiId).length;
  const demVoChu = contacts.filter((c) => !c.owner_user_id).length;
  const datDem = (sel, n) => {
    const chip = $(sel);
    if (chip) chip.querySelector(".chip__dem").textContent = n ? ` ${n}` : "";
  };
  datDem('[data-chuloc="tat_ca"]', contacts.length);
  datDem('[data-chuloc="cua_toi"]', demToi);
  datDem('[data-chuloc="vo_chu"]', demVoChu);
  gopDoO(contacts);
  _veChipLocKhach();

  const giaoDuoc = state.toiQuyen.has("khach.giao");
  const gopDuoc = state.toiQuyen.has("khach.gop");
  const nutChon = $("#khachChonMo");
  if (nutChon) nutChon.hidden = !giaoDuoc;
  const nutGop = $("#gopMo");
  if (nutGop) nutGop.hidden = !gopDuoc;

  const cheDo = state.khachCheDo || "";
  const hienTick = (cheDo === "giao" && giaoDuoc) || (cheDo === "gop" && gopDuoc);
  state.khachDaChon = state.khachDaChon || new Set();
  for (const id of [...state.khachDaChon]) {
    if (!contacts.some((c) => c.id === id)) state.khachDaChon.delete(id);
  }

  const listHtml = hien.length ? hien.map((contact) => {
    const kenh = _kenhKhachTomTat(contact);
    return `
    <div class="row-wrap">${hienTick ? `<label class="chonkhach" title="${cheDo === "gop" ? "Chọn để gộp khách hàng" : "Chọn để phân công hàng loạt"}">
      <input type="checkbox" data-chon="${contact.id}"${state.khachDaChon.has(contact.id) ? " checked" : ""}></label>` : ""}
    <button type="button" class="row kh-row ${state.openContact === contact.id ? "is-on" : ""}" data-contact="${contact.id}">
      <span class="kh-row__top"><span class="row__title">${esc(contact.display_name || "Khách")}</span><span class="row__time">${clock(contact.last_seen)}</span></span>
      <span class="kh-row__kenh">${esc(kenh || "—")}</span>
    </button></div>`;
  }).join("")
    : `<p class="empty">${loc === "cua_toi"
        ? "Chưa có khách nào được giao cho bạn."
        : loc === "vo_chu"
          ? "Mọi khách trong phạm vi của bạn đều đã có người phụ trách."
          : "Không tìm thấy khách hàng trong phạm vi tài khoản của bạn."}</p>`;

  const box = $("#contactlist");
  const listSig = JSON.stringify([
    loc, cheDo, hienTick, state.openContact || "",
    [...(state.khachDaChon || [])],
    hien.map((c) => [c.id, c.display_name, c.last_seen, c.channels]),
  ]);
  if (box && box._contactListSig !== listSig) {
    const cuon = box.scrollTop;
    box.innerHTML = listHtml;
    box._contactListSig = listSig;
    box.scrollTop = cuon;
  } else if (box) {
    // Dữ liệu không đổi -> chỉ cập nhật nhãn thời gian tương đối tại chỗ, không dựng lại DOM
    hien.forEach((c) => {
      const tEl = box.querySelector(`[data-contact="${c.id}"] .row__time`);
      const moi = clock(c.last_seen);
      if (!tEl || tEl.textContent === moi) return;
      if (tEl.firstChild && tEl.firstChild.nodeType === 3) tEl.firstChild.nodeValue = moi;
      else tEl.textContent = moi;
    });
  }
  veChonBar();
  if (state.openContact) await loadContactDetail(state.openContact);
}

$("#contactlist")?.addEventListener("click", (ev) => {
  const row = ev.target.closest("[data-contact]");
  if (!row) return;
  const cid = row.dataset.contact;
  if (state.openContact !== cid) {
    state.openContact = cid;
    state.contactTab = "tong_quan";
    const oGoc = $("#contactdetail");
    if (oGoc) {
      oGoc.dataset.contactId = "";
      oGoc.dataset.contactSig = "";
      oGoc.innerHTML = '<p class="empty">Đang tải hồ sơ khách hàng…</p>';
    }
    if (typeof _dongBoUrl === "function") _dongBoUrl("push");
  }
  loadContacts();
});

$("#contactlist")?.addEventListener("change", (ev) => {
  const o = ev.target.closest("[data-chon]");
  if (!o) return;
  const id = o.dataset.chon;
  if (state.khachCheDo === "gop") {
    if (o.checked) {
      if (state.khachDaChon.size >= 2) {
        o.checked = false;
        toast("Chế độ gộp chỉ chọn tối đa 2 khách hàng.", true);
        return;
      }
      state.khachDaChon.add(id);
    } else {
      state.khachDaChon.delete(id);
    }
    const chon = [...state.khachDaChon];
    if (chon[0] && $("#gopNguon")) $("#gopNguon").value = chon[0];
    if (chon[1] && $("#gopDich")) $("#gopDich").value = chon[1];
  } else {
    if (o.checked) state.khachDaChon.add(id);
    else state.khachDaChon.delete(id);
  }
  veChonBar();
});

function veChonBar() {
  const n = (state.khachDaChon || new Set()).size;
  const cheDo = state.khachCheDo || "";
  const hienBar = (cheDo === "giao" && state.toiQuyen.has("khach.giao"))
    || (cheDo === "gop" && state.toiQuyen.has("khach.gop"))
    || n > 0;
  $("#chonbar")?.classList.toggle("is-hidden", !hienBar);
  const d = $("#chonDem");
  if (d) {
    d.textContent = cheDo === "gop"
      ? `Chế độ gộp: đã chọn ${n}/2 khách`
      : `Đã chọn ${n} khách`;
  }
  const nutGiao = document.getElementById("chonGiao");
  if (nutGiao) {
    nutGiao.hidden = cheDo === "gop";
    nutGiao.disabled = n === 0;
  }
}

$("#chonHuy")?.addEventListener("click", () => {
  _datCheDoKhach("");
});

$("#chonGiao")?.addEventListener("click", async () => {
  const ids = [...(state.khachDaChon || [])];
  if (!ids.length) return;
  let ds;
  try { ds = (await api("/nguoi-dung")).nguoi_dung.filter((n) => !n.khoa); }
  catch (e) { toast(e.message, true); return; }

  const o = $("#giaoAi");
  o.innerHTML = '<option value="">— Thu hồi: các khách này quay về của chung —</option>'
    + ds.map((n) => `<option value="${esc(n.id)}">${esc(n.ho_ten || n.ten_dang_nhap)} (${esc(n.ten_dang_nhap)})</option>`).join("");
  $("#giaoKhachTen").textContent = `${ids.length} khách đã chọn.`;
  $("#giaoLyDo").value = "Phân công ca trực";
  $("#congGiao").classList.remove("is-off");
  o.focus();

  const form = $("#giaoform");
  const dong = () => { $("#congGiao").classList.add("is-off"); form.onsubmit = null; $("#giaoHuy").onclick = null; };
  $("#giaoHuy").onclick = (e) => { e.preventDefault(); dong(); };
  form.onsubmit = async (e) => {
    e.preventDefault();
    const nut = form.querySelector("button[type=submit]");
    nut.disabled = true;
    try {
      const r = await api("/contacts/chu-so-huu/hang-loat", {
        method: "PUT",
        body: JSON.stringify({ contact_ids: ids, owner_user_id: o.value || null,
                               ly_do: $("#giaoLyDo").value.trim() }),
      });
      toast(r.owner_ho_ten
        ? `Đã giao ${r.so_khach} khách cho ${r.owner_ho_ten}.`
        : `Đã thu hồi ${r.so_khach} khách về của chung.`);
      dong();
      state.khachLichSu = {};
      _datCheDoKhach("");
      if (dangMo("cv-ca-truc")) {
        if (typeof loadTongQuanCa === "function") await loadTongQuanCa();
        await loadOverview();
      }
    } catch (err) { toast(err.message, true); }
    finally { nut.disabled = false; }
  };
});

$("#contactloc")?.addEventListener("click", (e) => {
  const chip = e.target.closest("[data-chuloc]");
  if (!chip) return;
  state.chuLoc = chip.dataset.chuloc;
  $$("#contactloc .chip").forEach((c) => c.classList.toggle("is-on", c === chip));
  loadContacts();
});

async function giaoKhach(id, chuHienTai) {
  let ds;
  try { ds = (await api("/nguoi-dung")).nguoi_dung.filter((n) => !n.khoa); }
  catch (e) { toast(e.message, true); return; }

  const o = $("#giaoAi");
  o.innerHTML = '<option value="">— Thu hồi: khách quay về của chung —</option>'
    + ds.map((n) => `<option value="${esc(n.id)}"${
        n.ten_dang_nhap === chuHienTai ? " selected" : ""}>${
        esc(n.ho_ten || n.ten_dang_nhap)} (${esc(n.ten_dang_nhap)})</option>`).join("");
  $("#giaoKhachTen").textContent = chuHienTai
    ? `Đang do ${chuHienTai} phụ trách.` : "Khách chưa ai phụ trách.";
  $("#giaoLyDo").value = "Phân công ca trực";
  $("#congGiao").classList.remove("is-off");
  o.focus();

  return new Promise((xong) => {
    const form = $("#giaoform");
    const dong = () => { $("#congGiao").classList.add("is-off"); form.onsubmit = null; $("#giaoHuy").onclick = null; };
    $("#giaoHuy").onclick = (e) => { e.preventDefault(); dong(); xong(false); };
    form.onsubmit = async (e) => {
      e.preventDefault();
      const ai = o.value, ly_do = $("#giaoLyDo").value.trim();
      const nut = form.querySelector("button[type=submit]");
      nut.disabled = true;
      try {
        if (!ai) {
          await api(`/contacts/${id}/chu-so-huu?ly_do=${encodeURIComponent(ly_do)}`,
                    { method: "DELETE" });
          toast("Đã thu hồi. Khách quay về của chung.");
        } else {
          await api(`/contacts/${id}/chu-so-huu`, {
            method: "PUT", body: JSON.stringify({ owner_user_id: ai, ly_do }),
          });
          toast(`Đã giao cho ${o.options[o.selectedIndex].text}.`);
        }
        dong();
        state.khachLichSu = {};
        if (state.view === "khachhang") await loadContacts();
        xong(true);
      } catch (err) { toast(err.message, true); }
      finally { nut.disabled = false; }
    };
  });
}

/* ==================== Trường tùy chỉnh & Giữ dữ liệu đang gõ ==================== */

function oTruongKhach(contact) {
  if (!truongKhach.ds.length) return "";
  const co = contact.profile || {};
  const o = truongKhach.ds.map((t) => {
    const v = co[t.ma];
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
      <button class="btn btn--sm" type="submit">Lưu thông tin thêm</button></form></section>`;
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

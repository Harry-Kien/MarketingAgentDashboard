/* ---------------- Trả lời nhanh ---------------- */
/* Gõ "/" ở ĐẦU ô nhắn tin → khung gợi ý mẫu; ↑↓ chọn, Enter/Tab chèn, Esc đóng.
 *
 * Khung nằm NGOÀI #convdetail (gắn vào <body>): vòng làm mới 6 giây dựng lại
 * cả panel hội thoại, khung nằm trong đó thì cứ 6 giây biến mất một lần giữa
 * lúc người trực đang chọn. `ganMauNhanh` được gọi lại sau mỗi lần dựng nên
 * luôn bám đúng ô nhắn tin hiện tại. */
const mauNhanh = { ds: [], chon: 0, o: null, hen: null, lan: 0 };

function _khungMau() {
  let k = $("#mau-nhanh");
  if (!k) {
    k = document.createElement("div");
    k.id = "mau-nhanh";
    k.className = "mau-nhanh";
    k.setAttribute("role", "listbox");
    k.setAttribute("aria-label", "Mẫu trả lời nhanh");
    k.hidden = true;
    document.body.appendChild(k);
    // mousedown chứ không click: click tới SAU khi ô nhắn tin mất focus.
    k.addEventListener("mousedown", (ev) => {
      const d = ev.target.closest("[data-mau]");
      if (!d) return;
      ev.preventDefault();
      _chenMau(Number(d.dataset.mau));
    });
  }
  return k;
}

function _dongMau() {
  const k = $("#mau-nhanh");
  if (k) k.hidden = true;
  mauNhanh.ds = [];
}

function _veMau() {
  const k = _khungMau();
  const o = mauNhanh.o;
  if (!o || !document.body.contains(o) || !mauNhanh.ds.length) { _dongMau(); return; }
  k.innerHTML = mauNhanh.ds.map((m, i) => `
    <div class="mau-nhanh__dong${i === mauNhanh.chon ? " is-chon" : ""}" role="option"
         aria-selected="${i === mauNhanh.chon}" data-mau="${i}">
      <b>/${esc(m.ma_tat)}</b> <span>${esc(m.noi_dung)}</span>
    </div>`).join("");
  const r = o.getBoundingClientRect();
  k.style.left = `${Math.max(8, r.left)}px`;
  k.style.width = `${Math.min(r.width, window.innerWidth - 16)}px`;
  k.style.bottom = `${window.innerHeight - r.top + 6}px`;
  k.hidden = false;
}

function _chenMau(i) {
  const m = mauNhanh.ds[i];
  const o = mauNhanh.o;
  if (!m || !o) return;
  o.value = m.noi_dung;
  _dongMau();
  o.focus();
  o.setSelectionRange(o.value.length, o.value.length);
  // Báo cho trình giữ bản nháp biết chữ đã đổi.
  o.dispatchEvent(new Event("input", { bubbles: true }));
}

async function _timMau(q) {
  const lan = ++mauNhanh.lan;
  try {
    const r = await api(`/tra-loi-nhanh?q=${encodeURIComponent(q)}`);
    if (lan !== mauNhanh.lan) return;     // đã có lần gõ mới hơn
    mauNhanh.ds = r.mau.slice(0, 8);
    mauNhanh.chon = 0;
    _veMau();
  } catch { _dongMau(); }                  // thiếu quyền / lỗi mạng: im, không chặn gõ
}

function ganMauNhanh(o) {
  mauNhanh.o = o;
  if (mauNhanh.ds.length) _veMau();        // panel vừa dựng lại: bám ô mới
  o.addEventListener("input", () => {
    const v = o.value;
    const m = /^\/(\S{0,32})$/.exec(v);
    if (!m) { _dongMau(); return; }
    clearTimeout(mauNhanh.hen);
    mauNhanh.hen = setTimeout(() => _timMau(m[1]), 150);
  });
  o.addEventListener("keydown", (ev) => {
    const k = $("#mau-nhanh");
    if (!k || k.hidden || !mauNhanh.ds.length) return;
    if (ev.isComposing || ev.keyCode === 229) return;
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
      ev.preventDefault();
      const n = mauNhanh.ds.length;
      mauNhanh.chon = (mauNhanh.chon + (ev.key === "ArrowDown" ? 1 : n - 1)) % n;
      _veMau();
    } else if (ev.key === "Enter" || ev.key === "Tab") {
      ev.preventDefault();
      ev.stopImmediatePropagation();       // không để Enter thành "Gửi"
      _chenMau(mauNhanh.chon);
    } else if (ev.key === "Escape") {
      ev.preventDefault();
      _dongMau();
    }
  });
  // Chỉ đóng khi người dùng THẬT SỰ rời ô nhắn tin. Vòng làm mới 6 giây vứt
  // ô cũ (nó nhận `blur`) rồi trả focus cho ô mới — đóng vô điều kiện là
  // khung tự biến mất mỗi 6 giây giữa lúc đang chọn (đo được trên bản xem
  // trước 14.10.2026).
  o.addEventListener("blur", () => setTimeout(() => {
    if (document.activeElement !== mauNhanh.o) _dongMau();
  }, 120));
}

async function loadMauNhanh() {
  const ds = $("#mauNhanhDs");
  if (!ds) return;
  const sua = state.toiQuyen && state.toiQuyen.has("tra_loi_nhanh.sua");
  $("#mauNhanhForm").hidden = !sua;
  const r = await api("/tra-loi-nhanh");
  ds.innerHTML = r.mau.length ? r.mau.map((m) => `
    <div class="row">
      <span class="row__flag row__flag--plain"></span>
      <span class="row__body"><span class="row__title">/${esc(m.ma_tat)}</span>
        <span class="row__sub">${esc(m.noi_dung)}</span></span>
      ${sua ? `<span class="row__side">
        <button type="button" class="btn btn--sm" data-mau-sua="${esc(m.id)}">Sửa</button>
        <button type="button" class="btn btn--sm btn--halt" data-mau-xoa="${esc(m.id)}">Xoá</button>
      </span>` : ""}
    </div>`).join("")
    : '<p class="empty">Chưa có mẫu nào.</p>';
  ds.querySelectorAll("[data-mau-sua]").forEach((b) => b.addEventListener("click", () => {
    const m = r.mau.find((x) => x.id === b.dataset.mauSua);
    const f = $("#mauNhanhForm");
    f.mau_id.value = m.id; f.ma_tat.value = m.ma_tat; f.noi_dung.value = m.noi_dung;
    f.ma_tat.focus();
  }));
  ds.querySelectorAll("[data-mau-xoa]").forEach((b) => b.addEventListener("click", async () => {
    try {
      await api(`/tra-loi-nhanh/${b.dataset.mauXoa}`, { method: "DELETE" });
      toast("Đã xoá mẫu.");
      loadMauNhanh();
    } catch (e) { toast(e.message, true); }
  }));
}

$("#mauNhanhForm")?.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  const id = f.mau_id.value;
  const body = JSON.stringify({
    ma_tat: f.ma_tat.value.trim().toLowerCase(),
    noi_dung: f.noi_dung.value
  });
  try {
    await api(id ? `/tra-loi-nhanh/${id}` : "/tra-loi-nhanh",
      { method: id ? "PUT" : "POST", body });
    toast("Đã lưu mẫu.");
    f.reset(); f.mau_id.value = "";
    loadMauNhanh();
  } catch (e) { toast(e.message, true); }   // 422 cụm cấm: giữ chữ để sửa
});
$("#mauNhanhHuy")?.addEventListener("click", () => {
  const f = $("#mauNhanhForm");
  f.reset(); f.mau_id.value = "";
});

/* ---------------- Nhãn, ghi chú, tìm hội thoại ---------------- */
/* Nhãn mô tả MỘT VỤ VIỆC ("chờ hàng về"), khác nhãn của khách ở Customer
 * 360. Thêm nhãn và ghi chú bằng hộp hỏi (`hoiHop`) chứ không bằng ô trong
 * panel: vòng làm mới 6 giây dựng lại cả panel, chữ đang gõ trong đó sẽ mất. */

/* Lọc hộp thư 3 cột: Trạng thái đọc | Thẻ hội thoại | Thẻ khách hàng.
 * Mở/đóng dropdown, chọn và áp dụng KHÔNG đẩy Browser History entry.
 * Đây là bộ lọc thẻ DUY NHẤT của hộp thư (chọn nhiều, lọc ở máy chủ theo
 * ID); gắn/gỡ thẻ là ô "Phân loại" ở 21-nhan.js. */
const locHopThuUi = {
  mo: false,
  nhap: { doc: "", nhanHoiThoai: [], nhanKhach: [] },
  dmHoiThoai: [],
  dmKhach: [],
  nhanTheoId: {},
  daTaiHoiThoai: false,
  daTaiKhach: false,
  khongQuyenKhach: false,
};

function _chuanConvLoc() {
  state.convLoc = state.convLoc || {};
  if (typeof state.convLoc.doc !== "string") state.convLoc.doc = "";
  if (!Array.isArray(state.convLoc.nhanHoiThoai)) state.convLoc.nhanHoiThoai = [];
  if (!Array.isArray(state.convLoc.nhanKhach)) state.convLoc.nhanKhach = [];
  return state.convLoc;
}

function _demLocNhan() {
  const l = _chuanConvLoc();
  return (l.doc ? 1 : 0) + l.nhanHoiThoai.length + l.nhanKhach.length + (state.convNhan ? 1 : 0);
}

function _thongTinNhanLoc(id, loai) {
  const sId = String(id);
  const cu = locHopThuUi.nhanTheoId[sId];
  if (cu) return cu;
  return { id: sId, loai, ten: "(thẻ)", mau: MAU_NHAN_MAC_DINH, dang_dung: true };
}

function _veNutMoLocNhan() {
  const nut = $("#btn-loc-nhan");
  const dem = $("#loc-nhan-dem");
  const xoa = $("#btn-xoa-loc-nhan");
  const tong = _demLocNhan();
  if (nut) {
    nut.setAttribute("aria-expanded", locHopThuUi.mo ? "true" : "false");
    nut.classList.toggle("is-on", tong > 0 || locHopThuUi.mo);
  }
  if (dem) {
    dem.hidden = tong === 0;
    dem.textContent = String(tong);
  }
  if (xoa) xoa.hidden = tong === 0;
}

function _veKhungLocNhan() {
  const khung = $("#nhanLocKhung");
  const dsHop = $(".convo__list");
  if (!khung) return;
  if (!locHopThuUi.mo) {
    khung.hidden = true;
    dsHop?.classList.remove("is-loc-mo");
    _veNutMoLocNhan();
    return;
  }
  dsHop?.classList.add("is-loc-mo");
  khung.hidden = false;
  const nhap = locHopThuUi.nhap;
  const htSet = new Set((nhap.nhanHoiThoai || []).map(String));
  const khSet = new Set((nhap.nhanKhach || []).map(String));
  const coQuyenKhach = (typeof coQuyen === "function" ? coQuyen("khach.doc") : true) && !locHopThuUi.khongQuyenKhach;

  const cotDoc = `
    <div class="nhan-loc__cot">
      <div class="nhan-loc__cot-dau">Trạng thái đọc</div>
      <div class="nhan-loc__ds">
        ${[["", "Tất cả"], ["da_doc", "Đã đọc"], ["chua_doc", "Chưa đọc"]].map(([val, ten]) => `
          <label class="nhan-loc__muc">
            <input type="radio" name="loc_trang_thai_doc" data-loc-doc="${esc(val)}" value="${esc(val)}"${nhap.doc === val ? " checked" : ""}>
            <span>${esc(ten)}</span>
          </label>`).join("")}
      </div>
    </div>`;

  const veDsNhan = (ds, attr, daChon) => {
    if (!ds.length) return '<p class="nhan-loc__trong">Chưa có thẻ nào.</p>';
    return ds.map((n) => `
      <label class="nhan-loc__muc" title="${esc(n.mo_ta || n.ten)}">
        <input type="checkbox" ${attr}="${esc(n.id)}" value="${esc(n.id)}"${daChon.has(String(n.id)) ? " checked" : ""}>
        ${chipNhan(n)}
      </label>`).join("");
  };

  const cotHoiThoai = `
    <div class="nhan-loc__cot">
      <div class="nhan-loc__cot-dau">Thẻ hội thoại</div>
      <div class="nhan-loc__ds">${locHopThuUi.daTaiHoiThoai
      ? veDsNhan(locHopThuUi.dmHoiThoai, "data-loc-ht", htSet)
      : '<p class="nhan-loc__trong">Đang tải…</p>'
    }</div>
    </div>`;

  const cotKhach = `
    <div class="nhan-loc__cot${coQuyenKhach ? "" : " is-khoa"}">
      <div class="nhan-loc__cot-dau">Thẻ khách hàng</div>
      <div class="nhan-loc__ds">${!coQuyenKhach
      ? '<p class="nhan-loc__quyen-tb">Đã khoá: cần quyền xem khách hàng (<code>khach.doc</code>) để lọc theo thẻ khách hàng.</p>'
      : locHopThuUi.daTaiKhach
        ? veDsNhan(locHopThuUi.dmKhach, "data-loc-kh", khSet)
        : '<p class="nhan-loc__trong">Đang tải…</p>'
    }</div>
    </div>`;

  const html = `
    <div class="nhan-loc__cot-ds">${cotDoc}${cotHoiThoai}${cotKhach}</div>
    <div class="nhan-loc__chan">
      <span class="nhan-loc__goi-y">Chọn nhiều thẻ: trong một cột là «hoặc», giữa các cột là «và».</span>
      <div class="nhan-loc__chan-nut">
        <button type="button" class="btn btn--sm btn--ghost" data-loc-xoa="1">Xoá bộ lọc</button>
        <button type="button" class="btn btn--sm btn--primary" data-loc-ap-dung="1">Áp dụng</button>
      </div>
    </div>`;
  const sig = JSON.stringify({
    ht: locHopThuUi.dmHoiThoai.map((n) => [n.id, n.ten, n.mau, n.mo_ta]),
    kh: coQuyenKhach ? locHopThuUi.dmKhach.map((n) => [n.id, n.ten, n.mau, n.mo_ta]) : null,
    tht: locHopThuUi.daTaiHoiThoai,
    tkh: locHopThuUi.daTaiKhach,
    quyen: coQuyenKhach,
  });
  if (khung.dataset.sig !== sig) {
    const cuon = $$(".nhan-loc__ds", khung).map((el) => el.scrollTop);
    khung.innerHTML = html;
    khung.dataset.sig = sig;
    $$(".nhan-loc__ds", khung).forEach((el, i) => {
      if (cuon[i]) el.scrollTop = cuon[i];
    });
  } else {
    $$("[data-loc-doc]", khung).forEach((el) => {
      const want = (el.value || "") === (nhap.doc || "");
      if (el.checked !== want) el.checked = want;
    });
    $$("[data-loc-ht]", khung).forEach((el) => {
      const want = htSet.has(String(el.dataset.locHt));
      if (el.checked !== want) el.checked = want;
    });
    $$("[data-loc-kh]", khung).forEach((el) => {
      const want = khSet.has(String(el.dataset.locKh));
      if (el.checked !== want) el.checked = want;
    });
  }
  _veNutMoLocNhan();
}

function veLocNhan(ds) {
  if (Array.isArray(ds) && ds.length) {
    ds.forEach((n) => {
      if (n && n.id) locHopThuUi.nhanTheoId[String(n.id)] = { ...n, loai: n.loai || "hoi_thoai" };
    });
  }
  const k = $("#nhanfilter");
  if (k) {
    const l = _chuanConvLoc();
    const chips = [];
    if (l.doc === "chua_doc" || l.doc === "da_doc") {
      const tenDoc = l.doc === "chua_doc" ? "Chưa đọc" : "Đã đọc";
      chips.push(`<span class="nhan-loc__chip"><span>Đọc: <b>${esc(tenDoc)}</b></span>
        <button type="button" class="nhan__go nhan-loc__bo" data-bo-loc-doc="1" aria-label="Bỏ lọc trạng thái đọc">×</button></span>`);
    }
    if (state.convNhan) {
      const n = _thongTinNhanLoc(state.convNhan, "hoi_thoai");
      chips.push(`<span class="nhan-loc__chip nhan-loc__chip--nhan">${chipNhan(n)}
        <button type="button" class="nhan__go nhan-loc__bo" data-bo-loc-ht="${esc(n.id)}" aria-label="Bỏ lọc thẻ ${esc(n.ten)}">×</button></span>`);
    }
    l.nhanHoiThoai.forEach((id) => {
      const n = _thongTinNhanLoc(id, "hoi_thoai");
      chips.push(`<span class="nhan-loc__chip nhan-loc__chip--nhan">${chipNhan(n)}
        <button type="button" class="nhan__go nhan-loc__bo" data-bo-loc-ht="${esc(id)}" aria-label="Bỏ lọc thẻ hội thoại ${esc(n.ten)}">×</button></span>`);
    });
    l.nhanKhach.forEach((id) => {
      const n = _thongTinNhanLoc(id, "khach");
      chips.push(`<span class="nhan-loc__chip nhan-loc__chip--nhan">${chipNhan(n)}
        <button type="button" class="nhan__go nhan-loc__bo" data-bo-loc-kh="${esc(id)}" aria-label="Bỏ lọc thẻ khách hàng ${esc(n.ten)}">×</button></span>`);
    });
    k.hidden = !chips.length;
    k.innerHTML = chips.length
      ? chips.join("") + `<button type="button" class="btn btn--sm btn--ghost nhan-loc__bo-tat" id="btn-xoa-loc-nhan" data-bo-loc-tat-ca="1">Xoá bộ lọc</button>`
      : "";
  }
  _veNutMoLocNhan();
  if (locHopThuUi.mo) _veKhungLocNhan();
}

function dongBoDanhMucLocNhan(htDs, khDs, khoaKhach) {
  const l = _chuanConvLoc();
  const biGo = [];

  if (Array.isArray(htDs)) {
    locHopThuUi.daTaiHoiThoai = true;
    locHopThuUi.dmHoiThoai = htDs;
    htDs.forEach((n) => { locHopThuUi.nhanTheoId[String(n.id)] = { ...n, loai: "hoi_thoai" }; });
    const hopLeHt = new Set(htDs.map((n) => String(n.id)));
    if (state.convNhan && !hopLeHt.has(String(state.convNhan))) {
      biGo.push(_thongTinNhanLoc(state.convNhan, "hoi_thoai").ten);
      state.convNhan = "";
    }
    const giuHt = [];
    l.nhanHoiThoai.forEach((id) => {
      if (hopLeHt.has(String(id))) giuHt.push(String(id));
      else biGo.push(_thongTinNhanLoc(id, "hoi_thoai").ten);
    });
    l.nhanHoiThoai = giuHt;
    locHopThuUi.nhap.nhanHoiThoai = locHopThuUi.nhap.nhanHoiThoai.filter((id) => hopLeHt.has(String(id)));
  }

  locHopThuUi.khongQuyenKhach = !!khoaKhach;
  if (khoaKhach) {
    locHopThuUi.dmKhach = [];
    locHopThuUi.daTaiKhach = true;
    if (l.nhanKhach.length) {
      l.nhanKhach = [];
      biGo.push("thẻ khách hàng (thiếu quyền)");
    }
    locHopThuUi.nhap.nhanKhach = [];
  } else if (Array.isArray(khDs)) {
    locHopThuUi.daTaiKhach = true;
    locHopThuUi.dmKhach = khDs;
    khDs.forEach((n) => { locHopThuUi.nhanTheoId[String(n.id)] = { ...n, loai: "khach" }; });
    const hopLeKh = new Set(khDs.map((n) => String(n.id)));
    const giuKh = [];
    l.nhanKhach.forEach((id) => {
      if (hopLeKh.has(String(id))) giuKh.push(String(id));
      else biGo.push(_thongTinNhanLoc(id, "khach").ten);
    });
    l.nhanKhach = giuKh;
    locHopThuUi.nhap.nhanKhach = locHopThuUi.nhap.nhanKhach.filter((id) => hopLeKh.has(String(id)));
  }

  veLocNhan();
  if (biGo.length) {
    const duyNhat = [...new Set(biGo)];
    toast(`Thẻ «${duyNhat.join(", ")}» không còn hiệu lực — đã gỡ khỏi bộ lọc.`, true);
    return true;
  }
  return false;
}

async function _moHoacDongLocNhan(epMo) {
  const moi = typeof epMo === "boolean" ? epMo : !locHopThuUi.mo;
  locHopThuUi.mo = moi;
  if (moi) {
    const l = _chuanConvLoc();
    locHopThuUi.nhap = {
      doc: l.doc,
      nhanHoiThoai: [...l.nhanHoiThoai],
      nhanKhach: [...l.nhanKhach],
    };
    _veKhungLocNhan();
    const xemKhach = typeof coQuyen === "function" ? coQuyen("khach.doc") : true;
    try {
      const [htRes, khRes] = await Promise.all([
        api("/nhan/hoi-thoai").catch(() => null),
        xemKhach ? api("/nhan/khach").catch(() => null) : Promise.resolve({ nhan: [] }),
      ]);
      dongBoDanhMucLocNhan(
        htRes ? (htRes.nhan || []) : null,
        khRes ? (khRes.nhan || []) : null,
        !xemKhach,
      );
    } catch { /* bỏ qua lỗi mạng tạm */ }
  } else {
    _veKhungLocNhan();
  }
}

function _xoaTatCaLocNhan() {
  const l = _chuanConvLoc();
  l.doc = "";
  l.nhanHoiThoai = [];
  l.nhanKhach = [];
  l.giu = "";
  l.sla = false;
  state.convNhan = "";
  locHopThuUi.nhap = { doc: "", nhanHoiThoai: [], nhanKhach: [] };
  locHopThuUi.mo = false;
  _veKhungLocNhan();
  veLocNhan();
  loadConversations();
}

$("#btn-loc-nhan")?.addEventListener("click", (ev) => {
  ev.stopPropagation();
  _moHoacDongLocNhan();
});

$("#nhanLocKhung")?.addEventListener("change", (ev) => {
  const o = ev.target;
  if (o.matches("[data-loc-doc]")) {
    locHopThuUi.nhap.doc = o.value || "";
    _veKhungLocNhan();
  } else if (o.matches("[data-loc-ht]")) {
    const id = String(o.dataset.locHt);
    const s = new Set(locHopThuUi.nhap.nhanHoiThoai.map(String));
    if (o.checked) s.add(id); else s.delete(id);
    locHopThuUi.nhap.nhanHoiThoai = [...s];
    _veKhungLocNhan();
  } else if (o.matches("[data-loc-kh]")) {
    const id = String(o.dataset.locKh);
    const s = new Set(locHopThuUi.nhap.nhanKhach.map(String));
    if (o.checked) s.add(id); else s.delete(id);
    locHopThuUi.nhap.nhanKhach = [...s];
    _veKhungLocNhan();
  }
});

$("#nhanLocKhung")?.addEventListener("click", (ev) => {
  if (ev.target.closest("[data-loc-ap-dung]")) {
    const l = _chuanConvLoc();
    const xemKhach = (typeof coQuyen === "function" ? coQuyen("khach.doc") : true) && !locHopThuUi.khongQuyenKhach;
    l.doc = locHopThuUi.nhap.doc || "";
    l.nhanHoiThoai = [...locHopThuUi.nhap.nhanHoiThoai];
    l.nhanKhach = xemKhach ? [...locHopThuUi.nhap.nhanKhach] : [];
    state.convNhan = "";
    locHopThuUi.mo = false;
    _veKhungLocNhan();
    veLocNhan();
    loadConversations();
    return;
  }
  if (ev.target.closest("[data-loc-xoa]")) {
    _xoaTatCaLocNhan();
  }
});

$("#nhanfilter")?.addEventListener("click", (ev) => {
  const l = _chuanConvLoc();
  if (ev.target.closest("[data-bo-loc-tat-ca]")) {
    _xoaTatCaLocNhan();
    return;
  }
  if (ev.target.closest("[data-bo-loc-doc]")) {
    l.doc = "";
    locHopThuUi.nhap.doc = "";
    veLocNhan();
    loadConversations();
    return;
  }
  const ht = ev.target.closest("[data-bo-loc-ht]");
  if (ht) {
    const id = String(ht.dataset.boLocHt);
    if (String(state.convNhan || "") === id) state.convNhan = "";
    l.nhanHoiThoai = l.nhanHoiThoai.filter((x) => String(x) !== id);
    locHopThuUi.nhap.nhanHoiThoai = locHopThuUi.nhap.nhanHoiThoai.filter((x) => String(x) !== id);
    veLocNhan();
    loadConversations();
    return;
  }
  const kh = ev.target.closest("[data-bo-loc-kh]");
  if (kh) {
    const id = String(kh.dataset.boLocKh);
    l.nhanKhach = l.nhanKhach.filter((x) => String(x) !== id);
    locHopThuUi.nhap.nhanKhach = locHopThuUi.nhap.nhanKhach.filter((x) => String(x) !== id);
    veLocNhan();
    loadConversations();
  }
});

document.addEventListener("click", (ev) => {
  if (!locHopThuUi.mo) return;
  const wrap = $("#nhanLocWrap");
  if (wrap && !wrap.contains(ev.target)) {
    _moHoacDongLocNhan(false);
  }
});

document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape" && locHopThuUi.mo) {
    _moHoacDongLocNhan(false);
    $("#btn-loc-nhan")?.focus();
  }
});

$("#convtim")?.addEventListener("input", (ev) => {
  clearTimeout(state.henTim);
  state.henTim = setTimeout(() => {
    const q = ev.target.value.trim();
    state.convTim = q.length >= 2 ? q : "";
    loadConversations();
  }, 300);
});

// Gắn/gỡ THẺ hội thoại: ô "Phân loại" — xem 21-nhan.js. Ghi chú nội bộ
// là một kiểu soạn trong ô soạn tin — xem 03b-thanh-hoi-thoai.js.

/* ---------------- Hiệu suất nhân viên ---------------- */
function _ngayVN(d) {
  // YYYY-MM-DD theo giờ máy người xem — dashboard dùng ở VN.
  const z = new Date(d.getTime() - d.getTimezoneOffset() * 60000);
  return z.toISOString().slice(0, 10);
}

function _giay(g) {
  if (g == null) return "—";
  if (g < 60) return `${Math.round(g)} giây`;
  if (g < 3600) return `${Math.round(g / 60)} phút`;
  return `${(g / 3600).toFixed(1)} giờ`;
}

/* Bảng hiệu suất nhân viên giờ dựng ở màn Phân tích (19-phan-tich.js),
   thu hẹp theo bộ lọc chung; hai hàm trên là tiện ích dùng chung. */

/* ---------------- VietQR ---------------- */
/* Ủy quyền một trình nghe ở document: danh sách đơn dựng lại mỗi lần làm
 * mới, gắn vào từng nút là gắn lại mãi. */
document.addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-oqr-gui]");
  if (!b) return;
  b.disabled = true;
  try {
    const r = await api(`/orders/${b.dataset.oqrGui}/vietqr/gui`, { method: "POST" });
    toast(r.duplicate ? "Mã QR này đã gửi trước đó." : "Đã xếp hàng gửi mã QR cho khách.");
  } catch (e) { toast(e.message, true); }
  finally { b.disabled = false; }
});

/* ---------------- Đã giải quyết ---------------- */
document.addEventListener("click", async (ev) => {
  if (!ev.target.closest("#btn-giai-quyet") || !state.openConv || state.dangXuLyHT) return;
  const cid = state.openConv;
  state.moHanhDong = null;
  if (typeof _datDangXuLyHT === "function") _datDangXuLyHT(cid, true);
  let xongApi = false;
  try {
    const r = await api(`/inbox/conversations/${cid}/giai-quyet`, { method: "POST" });
    xongApi = true;
    if (typeof _datDangXuLyHT === "function") _datDangXuLyHT(cid, false);
    toast(r.da_truoc ? "Hội thoại đã được giải quyết từ trước."
      : `Đã giải quyết${r.csat === "đã hỏi" ? " — đã hỏi khách chấm điểm" : ""}.`);
    loadConversations();
  } catch (e) { toast(e.message, true); }
  finally {
    if (!xongApi && typeof _datDangXuLyHT === "function") _datDangXuLyHT(cid, false);
  }
});

/* ---------------- Bảo mật hai bước (TOTP) ---------------- */
/* Bật là HAI bước: quét QR, rồi gõ một mã thật — bật ngay khi sinh bí mật
 * là khoá người dùng ra ngoài nếu họ quét hỏng. Mã dự phòng chỉ hiện MỘT
 * lần, ngay sau khi bật. */
document.addEventListener("click", async (ev) => {
  if (!ev.target.closest("#haibuoc")) return;
  ev.preventDefault();
  try {
    const tt = await api("/toi/hai-buoc");
    if (tt.bat) {
      const d = await hoiHop({
        tieu_de: "Tắt xác thực hai bước",
        phu: `Đang bật · còn ${tt.ma_du_phong_con} mã dự phòng. Tắt thì chỉ còn mật khẩu bảo vệ tài khoản.`,
        truong: [{ name: "mat_khau", label: "Gõ lại mật khẩu", type: "password", required: true }],
        nut: "Tắt", nguy_hiem: true,
      });
      if (!d || !d.mat_khau) return;
      await api("/toi/hai-buoc/tat", { method: "POST", body: JSON.stringify({ mat_khau: d.mat_khau }) });
      toast("Đã tắt xác thực hai bước.");
      return;
    }
    // Máy chủ đòi gõ lại mật khẩu trước khi sinh bí mật: phiên bị chiếm
    // không được tự gắn điện thoại của kẻ khác vào tài khoản.
    const xn = await hoiHop({
      tieu_de: "Bật xác thực hai bước",
      phu: "Gõ lại mật khẩu để tiếp tục.",
      truong: [{ name: "mat_khau", label: "Mật khẩu", type: "password", required: true }],
      nut: "Tiếp",
    });
    if (!xn || !xn.mat_khau) return;
    const moi = await api("/toi/hai-buoc/bat-dau", {
      method: "POST", body: JSON.stringify({ mat_khau: xn.mat_khau }),
    });
    const cho = hoiHop({
      tieu_de: "Bật xác thực hai bước",
      phu: "Quét mã bằng Google Authenticator, Authy hoặc 1Password, rồi nhập mã 6 số đang hiện.",
      truong: [{ name: "ma", label: "Mã 6 số", required: true, maxlength: 6 }],
      nut: "Bật",
    });
    // Ảnh QR do MÁY CHỦ vẽ (segno) — chèn vào phần mô tả của hộp hỏi.
    const phu = $("#hoiPhu");
    phu.innerHTML = `${esc(phu.textContent)}<span class="qr-2fa">${moi.svg}</span>`
      + `<small>Không quét được: nhập tay khoá trong <code>${esc(moi.uri.split("secret=")[1]?.split("&")[0] || "")}</code></small>`;
    const d = await cho;
    if (!d || !d.ma) return;
    const r = await api("/toi/hai-buoc/xac-nhan", { method: "POST", body: JSON.stringify({ ma: d.ma }) });
    await hoiHop({
      tieu_de: "Đã bật — lưu mã dự phòng",
      phu: "Mỗi mã dùng MỘT lần khi mất điện thoại. Lưu ở nơi an toàn; trang này sẽ không hiện lại.\n\n"
        + r.ma_du_phong.join("   "),
      truong: [], nut: "Đã lưu",
    });
  } catch (e) { toast(e.message, true); }
});

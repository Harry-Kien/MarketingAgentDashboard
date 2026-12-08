/* ---------------- Quản lý thẻ phân loại (Cấu hình chung → tab "Thẻ phân loại") ---------------- */
/* Kiểu "Quản lý thẻ phân loại" của Zalo: hai tab con Thẻ hội thoại / Thẻ
 * khách hàng; mỗi dòng: kéo để xếp (hoặc ↑↓), màu bấm-chọn, tên sửa tại
 * chỗ, số đang dùng, công tắc dùng/ngừng, xoá khi chưa dùng. Thứ tự ở đây
 * là thứ tự ở MỌI nơi (ô Phân loại, bộ lọc, dấu màu trên danh sách).
 *
 * Đăng ký như một mô-đun gắn được: khung tab (01b-dieu-huong.js `ganKhe`)
 * gọi `GAN_TAB['cc-nhan'](khung)` một lần, lần đầu tab hiện ra. Màn này
 * KHÔNG nằm trong vòng làm mới 6 giây — ô đổi tên đang gõ không bị xoá. */
window.GAN_TAB = window.GAN_TAB || {};
GAN_TAB["cc-nhan"] = (el) => moQuanLyNhan(el);

const QL = { loai: "hoi_thoai", sua: null, mau: null, keo: null, hang: null };

async function moQuanLyNhan(el) {
  if (!el) return;
  if (!el.dataset.nhanGan) {
    el.dataset.nhanGan = "1";
    el.addEventListener("click", (ev) => _bamQuanLyNhan(el, ev));
    el.addEventListener("submit", (ev) => _guiQuanLyNhan(el, ev));
    el.addEventListener("change", (ev) => _doiTuyChonNhan(el, ev));
    el.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && QL.sua) { QL.sua = null; _veQuanLyNhan(el, true); }
    });
    _ganKeoTha(el);
    // Tab hiện lại thì tải lại: thẻ có thể vừa được tạo từ ô Phân loại.
    el.closest(".tabpanel")?.addEventListener("tab:hien", () => _veQuanLyNhan(el));
  }
  await _veQuanLyNhan(el);
}

async function _veQuanLyNhan(el, chiVe = false) {
  if (typeof coQuyen === "function" && !coQuyen("cau_hinh.doc")) {
    el.innerHTML = '<p class="empty">Bạn không có quyền xem danh mục thẻ (cần quyền <code>cau_hinh.doc</code>).</p>';
    return;
  }
  if (!chiVe) {
    try { el._nhan = await api("/nhan"); }
    catch (e) { el.innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
    el._tuyChon = await api("/cai-dat-api").then((r) => r).catch(() => null);
  }
  const d = el._nhan;
  const sua = _coQ("cau_hinh.sua");
  const L = LOAI_NHAN[QL.loai];
  const ds = d.nhan.filter((n) => n.loai === QL.loai)
    .sort((a, b) => a.thu_tu - b.thu_tu || a.ten.localeCompare(b.ten, "vi"));
  const thieuGoiY = (d.bo_goi_y[QL.loai] || []).filter(
    (t) => !d.nhan.some((n) => n.loai === QL.loai && n.ten.toLowerCase() === t.toLowerCase()));
  const tab = (loai) => `<button type="button" role="tab" class="the-ql__tab" data-ql-loai="${loai}"
      aria-selected="${QL.loai === loai}">${esc(LOAI_NHAN[loai].ten)}
      <b class="chip__dem">${d.nhan.filter((n) => n.loai === loai).length}</b></button>`;
  const dong = ds.map((n, i) => {
    const dung = Number(n.so_khach || 0) + Number(n.so_hoi_thoai || 0) + Number(n.so_quy_tac || 0);
    const dem = QL.loai === "khach" ? `${n.so_khach} khách`
      : `${n.so_hoi_thoai_mo} đang mở · ${n.so_hoi_thoai} tổng`;
    const ten = QL.sua === n.id
      ? `<form class="the-ql__sua" data-ql-form="${esc(n.id)}">
           <input name="ten" maxlength="80" required value="${esc(n.ten)}" aria-label="Tên thẻ" autocomplete="off">
           <input name="mo_ta" maxlength="300" value="${esc(n.mo_ta || "")}" placeholder="Mô tả ngắn (tuỳ chọn)" aria-label="Mô tả">
           <button type="submit" class="btn btn--sm btn--primary">Lưu</button>
           <button type="button" class="btn btn--sm btn--ghost" data-ql-huy>Huỷ</button></form>`
      : `<span class="the-ql__ten">${chipNhan(n)}${n.mo_ta ? `<span class="thongtin" tabindex="0"
          title="${esc(n.mo_ta)}" aria-label="${esc(n.mo_ta)}">ⓘ</span>` : ""}</span>`;
    return `<div class="the-ql__dong${n.dang_dung ? "" : " is-ngung"}" data-ql-id="${esc(n.id)}"${sua ? ' draggable="true"' : ""}>
      ${sua ? `<span class="the-ql__keo" title="Kéo để xếp" aria-hidden="true">⋮⋮</span>` : ""}
      ${sua ? `<button type="button" class="bang-mau__o" data-ql-mau="${esc(n.id)}" style="--nhan-nen:${_mauNhan(n.mau)}"
          title="Đổi màu" aria-label="Đổi màu thẻ ${esc(n.ten)}" aria-expanded="${QL.mau === n.id}"></button>` : ""}
      <span class="the-ql__than">${ten}<span class="the-ql__dem">${esc(dem)}${n.so_quy_tac ? ` · ${n.so_quy_tac} quy tắc` : ""}</span></span>
      ${sua ? `<span class="the-ql__nut">
        <button type="button" class="btn btn--sm btn--ghost btn--icon" data-ql-len="${esc(n.id)}" aria-label="Lên"${i ? "" : " disabled"}>↑</button>
        <button type="button" class="btn btn--sm btn--ghost btn--icon" data-ql-xuong="${esc(n.id)}" aria-label="Xuống"${i < ds.length - 1 ? "" : " disabled"}>↓</button>
        <button type="button" class="btn btn--sm btn--ghost" data-ql-doi-ten="${esc(n.id)}">Đổi tên</button>
        <label class="the-ql__bat" title="${n.dang_dung ? "Đang dùng" : "Ngừng dùng"}"><input type="checkbox" role="switch"
          data-ql-bat="${esc(n.id)}"${n.dang_dung ? " checked" : ""} aria-label="Dùng thẻ ${esc(n.ten)}"> Dùng</label>
        ${dung ? "" : `<button type="button" class="btn btn--sm btn--ghost btn--halt" data-ql-xoa="${esc(n.id)}"
          title="Chỉ xoá được thẻ chưa từng dùng">Xoá</button>`}
      </span>` : ""}
      ${QL.mau === n.id ? `<div class="the-ql__bang">${bangMauHtml(d.bang_mau_chon, _mauNhan(n.mau), "ql-chon-mau")}</div>` : ""}
    </div>`;
  }).join("");
  const html = `<section class="panel the-ql"><h2 class="panel__head">Thẻ phân loại</h2>
    <div class="the-ql__dau">
      <div class="the-ql__tabs" role="tablist" aria-label="Loại thẻ">${tab("hoi_thoai")}${tab("khach")}</div>
      <span class="thongtin" tabindex="0" title="${esc(L.goi_y)}" aria-label="${esc(L.goi_y)}">ⓘ</span>
      <span class="convo__spacer"></span>
      ${sua && thieuGoiY.length ? `<button type="button" class="btn btn--sm btn--ghost" data-ql-goi-y
        title="${esc(thieuGoiY.join(", "))}">Tạo bộ gợi ý (${thieuGoiY.length})</button>` : ""}
      ${sua ? `<button type="button" class="btn btn--sm btn--primary" data-ql-them>+ Thêm thẻ</button>` : ""}
    </div>
    <div class="the-ql__ds">${dong || `<p class="empty">Chưa có ${esc(L.ten.toLowerCase())} nào.</p>`}</div>
    ${_tuyChonNhanHtml(el._tuyChon, sua)}
  </section>`;
  // Chỉ thay khi đổi: thay lại cả khối là nút đang được rê chuột nhấp nháy.
  if (el.innerHTML !== html) el.innerHTML = html;
  if (QL.sua) $(`[data-ql-form="${CSS.escape(QL.sua)}"] input[name=ten]`, el)?.focus();
}

/* Ba tuỳ chọn (agent/cau_hinh_dong.py, nhóm `nhan`). Đọc cần `cau_hinh.doc`
 * (đường /cai-dat-api); không đọc được thì không vẽ — vẽ ô trống là mời
 * người ta tưởng tuỳ chọn đang TẮT. */
function _tuyChonNhanHtml(d, sua) {
  if (!d || !Array.isArray(d.muc)) return "";
  const m = Object.fromEntries(d.muc.filter((x) => x.nhom === "nhan").map((x) => [x.khoa, x]));
  if (!m.NHAN_TOI_DA_HOI_THOAI) return "";
  const khoa = !sua || !d.vault_san_sang ? " disabled" : "";
  const bat = (k, macDinh) => ((m[k].hien || macDinh) === "bat" ? " checked" : "");
  const ii = (k) => `<span class="thongtin" tabindex="0" title="${esc(m[k].y_nghia)}" aria-label="${esc(m[k].y_nghia)}">ⓘ</span>`;
  return `<fieldset class="the-ql__tuy-chon"><legend>Tuỳ chọn${d.vault_san_sang ? ""
      : ' <span class="thongtin" tabindex="0" title="Máy chủ chưa cấu hình vault — chỉ xem được." aria-label="Máy chủ chưa cấu hình vault — chỉ xem được.">ⓘ</span>'}</legend>
    <label class="quyen__o"><input type="checkbox" data-ql-tuy="NHAN_HIEN_THE_KHACH"${bat("NHAN_HIEN_THE_KHACH", "bat")}${khoa}>
      ${esc(m.NHAN_HIEN_THE_KHACH.nhan)}</label>${ii("NHAN_HIEN_THE_KHACH")}
    <label class="quyen__o"><input type="checkbox" data-ql-tuy="NHAN_NV_TAO_THE"${bat("NHAN_NV_TAO_THE", "tat")}${khoa}>
      ${esc(m.NHAN_NV_TAO_THE.nhan)}</label>${ii("NHAN_NV_TAO_THE")}
    <label class="the-ql__so">${esc(m.NHAN_TOI_DA_HOI_THOAI.nhan)}
      <input type="number" min="1" max="10" data-ql-tuy="NHAN_TOI_DA_HOI_THOAI"
        value="${esc(m.NHAN_TOI_DA_HOI_THOAI.hien || "5")}"${khoa}></label>${ii("NHAN_TOI_DA_HOI_THOAI")}
  </fieldset>`;
}

async function _doiTuyChonNhan(el, ev) {
  const o = ev.target.closest("[data-ql-tuy]");
  if (!o) {
    const bat = ev.target.closest("[data-ql-bat]");
    if (bat) await _doiTrangThaiNhan(el, bat);
    return;
  }
  const gia_tri = o.type === "checkbox" ? (o.checked ? "bat" : "tat") : String(o.value).trim();
  try {
    await api(`/cai-dat-api/${o.dataset.qlTuy}`, { method: "PUT", body: JSON.stringify({ gia_tri }) });
    toast("Đã lưu — có hiệu lực ngay.");
  } catch (e) { toast(e.message, true); }
  await _veQuanLyNhan(el);
}

async function _doiTrangThaiNhan(el, o) {
  const n = el._nhan.nhan.find((x) => x.id === o.dataset.qlBat);
  if (!n) return;
  try {
    if (!o.checked) {
      const ok = await hoiHop({ tieu_de: `Ngừng dùng «${n.ten}»?`,
        phu: "Ẩn khỏi ô Phân loại; chỗ đã gắn giữ nguyên (xám). Bật lại lúc nào cũng được.",
        nut: "Ngừng dùng", nguy_hiem: true });
      if (!ok) { o.checked = true; return; }
      const r = await api(`/nhan/${n.id}/ngung`, { method: "POST" });
      toast(r.canh_bao || "Đã ngừng dùng thẻ.", Boolean(r.canh_bao));
    } else {
      await api(`/nhan/${n.id}/dung-lai`, { method: "POST" });
      toast("Đã dùng lại thẻ.");
    }
  } catch (e) { toast(e.message, true); }
  await _veQuanLyNhan(el);
}

/* Xếp lại: gửi TOÀN BỘ thẻ của loại đang xem theo thứ tự mới; máy chủ
 * 409 nếu danh sách đã cũ. Vẽ lạc quan trước, hỏng thì nạp lại từ máy chủ. */
async function _xepNhan(el, ids) {
  const d = el._nhan;
  const cu = d.nhan.map((n) => ({ ...n }));
  ids.forEach((id, i) => { const n = d.nhan.find((x) => x.id === id); if (n) n.thu_tu = (i + 1) * 10; });
  await _veQuanLyNhan(el, true);
  // XẾP HÀNG các lần gửi: bấm ↑ hai lần nhanh là hai PATCH bay song song,
  // và cái tới máy chủ SAU thắng — đo được trên bản xem trước: thẻ chỉ
  // lên một bậc dù màn hình vẽ hai. Gửi nối đuôi thì thứ tự cuối là thứ
  // tự người ta thấy.
  const gui = (QL.hang || Promise.resolve()).catch(() => {})
    .then(() => api("/nhan/thu-tu", { method: "PATCH", body: JSON.stringify({ loai: QL.loai, ids }) }));
  QL.hang = gui;
  try {
    await gui;
  } catch (e) {
    d.nhan = cu;
    toast(e.message, true);
    await _veQuanLyNhan(el);
  }
}

function _idsDangHien(el) {
  return $$("[data-ql-id]", el).map((x) => x.dataset.qlId);
}

function _ganKeoTha(el) {
  el.addEventListener("dragstart", (ev) => {
    const d = ev.target.closest && ev.target.closest("[data-ql-id]");
    if (!d) return;
    QL.keo = d.dataset.qlId;
    d.classList.add("is-keo");
    ev.dataTransfer.effectAllowed = "move";
  });
  el.addEventListener("dragover", (ev) => {
    if (!QL.keo || !ev.target.closest("[data-ql-id]")) return;
    ev.preventDefault();
  });
  el.addEventListener("drop", async (ev) => {
    const dich = ev.target.closest("[data-ql-id]");
    if (!QL.keo || !dich) return;
    ev.preventDefault();
    const ids = _idsDangHien(el).filter((x) => x !== QL.keo);
    const r = dich.getBoundingClientRect();
    const sau = ev.clientY > r.top + r.height / 2;
    let i = ids.indexOf(dich.dataset.qlId);
    if (i < 0) i = ids.length; else if (sau) i += 1;
    ids.splice(i, 0, QL.keo);
    QL.keo = null;
    await _xepNhan(el, ids);
  });
  el.addEventListener("dragend", () => {
    QL.keo = null;
    $$(".is-keo", el).forEach((x) => x.classList.remove("is-keo"));
  });
}

async function _guiQuanLyNhan(el, ev) {
  const f = ev.target.closest("[data-ql-form]");
  if (!f) return;
  ev.preventDefault();
  try {
    await api(`/nhan/${f.dataset.qlForm}`, { method: "PUT",
      body: JSON.stringify({ ten: f.ten.value, mo_ta: f.mo_ta.value }) });
    QL.sua = null;
    toast("Đã lưu thẻ.");
    await _veQuanLyNhan(el);
  } catch (e) { toast(e.message, true); }
}

async function _bamQuanLyNhan(el, ev) {
  const b = ev.target.closest("[data-ql-loai], [data-ql-them], [data-ql-goi-y], [data-ql-doi-ten], [data-ql-huy], "
    + "[data-ql-mau], [data-ql-chon-mau], [data-ql-len], [data-ql-xuong], [data-ql-xoa]");
  if (!b) return;
  const d = el._nhan || { nhan: [], bang_mau_chon: [] };
  const tim = (id) => d.nhan.find((n) => n.id === id);
  try {
    if (b.dataset.qlLoai) { QL.loai = b.dataset.qlLoai; QL.sua = null; QL.mau = null; return _veQuanLyNhan(el, true); }
    if (b.hasAttribute("data-ql-huy")) { QL.sua = null; return _veQuanLyNhan(el, true); }
    if (b.dataset.qlDoiTen) { QL.sua = b.dataset.qlDoiTen; QL.mau = null; return _veQuanLyNhan(el, true); }
    if (b.dataset.qlMau) { QL.mau = QL.mau === b.dataset.qlMau ? null : b.dataset.qlMau; return _veQuanLyNhan(el, true); }
    if (b.dataset.qlChonMau) {
      const id = b.closest("[data-ql-id]").dataset.qlId;
      await api(`/nhan/${id}`, { method: "PUT", body: JSON.stringify({ mau: b.dataset.qlChonMau }) });
      QL.mau = null;
      toast("Đã đổi màu.");
    } else if (b.dataset.qlLen || b.dataset.qlXuong) {
      const ids = _idsDangHien(el);
      const id = b.dataset.qlLen || b.dataset.qlXuong;
      const i = ids.indexOf(id);
      const j = b.dataset.qlLen ? i - 1 : i + 1;
      if (i < 0 || j < 0 || j >= ids.length) return;
      [ids[i], ids[j]] = [ids[j], ids[i]];
      return _xepNhan(el, ids);
    } else if (b.hasAttribute("data-ql-them")) {
      const L = LOAI_NHAN[QL.loai];
      const v = await hoiHop({ tieu_de: `Thêm ${L.ten.toLowerCase()}`,
        truong: [{ name: "ten", label: "Tên thẻ", required: true, maxlength: 80 },
                 { name: "mo_ta", label: "Mô tả ngắn", maxlength: 300, hint: "tuỳ chọn, hiện khi rê chuột" }],
        nut: "Tạo thẻ" });
      if (!v) return;
      // Màu: ô kế tiếp trong bảng dựng sẵn, đổi được ngay trên dòng sau đó.
      const so = d.nhan.filter((n) => n.loai === QL.loai).length;
      const mau = (d.bang_mau_chon[so % d.bang_mau_chon.length] || {}).mau;
      await api("/nhan", { method: "POST", body: JSON.stringify({ loai: QL.loai, ten: v.ten, mau, mo_ta: v.mo_ta || "" }) });
      toast("Đã tạo thẻ.");
    } else if (b.hasAttribute("data-ql-goi-y")) {
      const r = await api("/nhan/bo-goi-y", { method: "POST", body: JSON.stringify({ loai: QL.loai }) });
      toast(`Đã tạo ${r.tao.length} thẻ gợi ý.`);
    } else if (b.dataset.qlXoa) {
      const n = tim(b.dataset.qlXoa);
      if (!n) return;
      const ok = await hoiHop({ tieu_de: `Xoá thẻ «${n.ten}»?`,
        phu: "Chỉ xoá được thẻ chưa từng gắn ở đâu. Thẻ đã dùng thì hãy ngừng dùng.",
        nut: "Xoá", nguy_hiem: true });
      if (!ok) return;
      await api(`/nhan/${n.id}`, { method: "DELETE" });
      toast("Đã xoá thẻ.");
    }
    await _veQuanLyNhan(el);
  } catch (e) { toast(e.message, true); }
}

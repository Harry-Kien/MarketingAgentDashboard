/* ---------------- Lọc theo thẻ: "Phân loại ▾" ở hộp thư, ô chọn ở Khách hàng ---------------- */
/* Lọc ở MÁY CHỦ theo ID (`nhan_id` / `nhan_khach_id`), không lọc 100 dòng
 * đã tải: hội thoại thứ 101 mang thẻ thì lọc phía giao diện nói "không có
 * ai" — sai mà trông đúng. Đổi tên thẻ không làm gãy bộ lọc đang chọn.
 * Số đếm (`so_mo`) do máy chủ tính trong PHẠM VI kênh người này thấy. */

function _theDangLoc() {
  const L = state.locNhan || { ht: [], kh: [] };
  if (state.convNhan) return { loai: "hoi_thoai", n: L.ht.find((n) => n.id === state.convNhan) };
  if (state.convNhanKhach) return { loai: "khach", n: L.kh.find((n) => n.id === state.convNhanKhach) };
  return null;
}

function veLocNhan(ds, dsKhach = []) {
  const k = $("#nhanfilter");
  if (!k) return;
  state.locNhan = { ht: ds || [], kh: dsKhach || [] };
  const dang = _theDangLoc();
  k.hidden = !ds.length && !dsKhach.length && !dang;
  const chip = dang
    ? `<span class="loc-the__dang">${dang.loai === "khach" ? chipTheKhach(dang.n || { ten: "(thẻ ngừng dùng)" })
        : chipNhan(dang.n || { id: "", ten: "(thẻ ngừng dùng)", dang_dung: false })}<button type="button"
        class="loc-the__bo" data-loc-the-bo aria-label="Bỏ lọc theo thẻ">×</button></span>` : "";
  const html = `<button type="button" class="chip loc-the${dang ? " is-on" : ""}" data-loc-the-mo
      aria-haspopup="menu" aria-expanded="${$("#locThePop") ? "true" : "false"}">${ICON_THE} Phân loại ▾</button>${chip}`;
  // Chỉ thay khi khác: vòng 6 giây vẽ lại nút đang được bấm là nuốt cú bấm.
  if (k.dataset.html !== html) { k.innerHTML = html; k.dataset.html = html; }
  if ($("#locThePop")) _veLocThePop();
}

function _dongLocThe() { $("#locThePop")?.remove(); $("[data-loc-the-mo]")?.setAttribute("aria-expanded", "false"); }

function _veLocThePop() {
  const p = $("#locThePop");
  if (!p) return;
  const L = state.locNhan || { ht: [], kh: [] };
  const muc = (n, attr, dang) => `<button type="button" class="pl-pop__muc" role="menuitemradio"
      aria-checked="${dang === n.id}" data-${attr}="${esc(n.id)}" title="${esc(n.mo_ta || n.ten)}">
      <span class="pl-pop__cham" style="--nhan-nen:${n.dang_dung === false ? MAU_NHAN_MAC_DINH : _mauNhan(n.mau)}"></span>
      <span class="pl-pop__ten">${esc(n.ten)}</span><span class="pl-pop__dem" title="Hội thoại đang mở">${Number(n.so_mo || 0)}</span></button>`;
  p.innerHTML = `<div class="pl-pop__dau"><b>Lọc theo thẻ</b><span class="pl-pop__phu">số = đang mở</span>
      <button type="button" class="pl-pop__dong" data-loc-the-dong aria-label="Đóng">×</button></div>
    <div class="pl-pop__ds" role="menu">
      <span class="pl-pop__nhom">Thẻ hội thoại</span>
      ${L.ht.length ? L.ht.map((n) => muc(n, "loc-nhan", state.convNhan)).join("") : '<p class="pl-pop__rong">Chưa có thẻ.</p>'}
      ${L.kh.length ? `<span class="pl-pop__nhom">Thẻ khách hàng</span>${L.kh.map((n) => muc(n, "loc-nhan-khach", state.convNhanKhach)).join("")}` : ""}
    </div>
    ${state.convNhan || state.convNhanKhach ? '<button type="button" class="pl-pop__them" data-loc-the-bo>Bỏ lọc</button>' : ""}`;
}

function _moLocThe(neo) {
  _dongLocThe();
  const p = document.createElement("div");
  p.id = "locThePop";
  p.className = "pl-pop";
  p.setAttribute("role", "dialog");
  p.setAttribute("aria-label", "Lọc theo thẻ");
  document.body.appendChild(p);
  _veLocThePop();
  _plDatCho(p, neo);
  neo.setAttribute("aria-expanded", "true");
  ($("[aria-checked=true]", p) || $("[data-loc-nhan], [data-loc-nhan-khach]", p) || p).focus();
}

function _datLocThe(ht, kh) {
  state.convNhan = ht || "";
  state.convNhanKhach = kh || "";
  _dongLocThe();
  loadConversations();
}

document.addEventListener("click", (ev) => {
  const mo = ev.target.closest("[data-loc-the-mo]");
  if (mo) { ev.stopPropagation(); if ($("#locThePop")) _dongLocThe(); else _moLocThe(mo); return; }
  if (ev.target.closest("[data-loc-the-bo]")) { _datLocThe("", ""); return; }
  const p = $("#locThePop");
  if (!p) return;
  if (!p.contains(ev.target)) { _dongLocThe(); return; }
  if (ev.target.closest("[data-loc-the-dong]")) { _dongLocThe(); return; }
  const a = ev.target.closest("[data-loc-nhan]");
  const b = ev.target.closest("[data-loc-nhan-khach]");
  // Bấm lại thẻ đang lọc = bỏ lọc (một chạm, như chip cũ).
  if (a) _datLocThe(state.convNhan === a.dataset.locNhan ? "" : a.dataset.locNhan, "");
  else if (b) _datLocThe("", state.convNhanKhach === b.dataset.locNhanKhach ? "" : b.dataset.locNhanKhach);
});

document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape" && $("#locThePop")) { _dongLocThe(); $("[data-loc-the-mo]")?.focus(); }
});

/* Ô lọc danh sách khách theo thẻ khách, kèm số khách NGƯỜI NÀY thấy. */
async function napLocNhanKhach() {
  const o = $("#contactLocNhan");
  if (!o) return;
  let ds = [];
  try { ds = (await api(LOAI_NHAN.khach.duong)).nhan || []; } catch { o.hidden = true; return; }
  const html = '<option value="">Mọi thẻ khách hàng</option>'
    + ds.map((n) => `<option value="${esc(n.id)}">${esc(n.ten)} (${Number(n.so || 0)})</option>`).join("");
  if (o.dataset.html !== html) {
    o.innerHTML = html;
    o.dataset.html = html;
    o.value = state.khachNhan || "";
  }
  o.hidden = !ds.length && !state.khachNhan;
}

$("#contactLocNhan")?.addEventListener("change", (ev) => {
  state.khachNhan = ev.target.value;
  loadContacts();
});

/* ---------------- Thẻ trong quy tắc tự động (mục 7.8) ---------------- */
/* Sáu ô chọn của biểu mẫu quy tắc: ô `data-qt-nhan="hoi_thoai"` chỉ có thẻ
 * hội thoại, ô `"khach"` chỉ có thẻ khách. Quy tắc giữ ID thẻ: đổi tên hay
 * xếp lại thứ tự không làm gãy quy tắc. Tên theo id giữ trong
 * `state.tenNhan` để câu mô tả quy tắc đọc được ("có thẻ Chờ hàng"). */
async function napONhanQuyTac() {
  state.tenNhan = state.tenNhan || {};
  for (const loai of Object.keys(LOAI_NHAN)) {
    let ds = [];
    try { ds = (await api(LOAI_NHAN[loai].duong)).nhan || []; } catch { ds = []; }
    ds.forEach((n) => { state.tenNhan[n.id] = n.ten; });
    const html = '<option value="">— không xét —</option>'
      + ds.map((n) => `<option value="${esc(n.id)}">${esc(n.ten)}</option>`).join("");
    $$(`[data-qt-nhan="${loai}"]`).forEach((o) => {
      // Giữ lựa chọn đang có; chỉ thay khi danh sách đổi (làm mới 6 giây).
      if (o.dataset.html === html) return;
      const giu = o.value;
      o.innerHTML = html;
      o.dataset.html = html;
      if (giu) _datONhan(o, giu);
    });
  }
}

/* Chọn một id trong ô; thẻ đã ngừng (không có trong ô) thì thêm một dòng
 * "(ngừng dùng)" — không thì mở sửa quy tắc là mất lặng lẽ điều kiện cũ. */
function _datONhan(o, id) {
  if (!id) { o.value = ""; return; }
  if (![...o.options].some((x) => x.value === id)) {
    const x = document.createElement("option");
    x.value = id;
    x.textContent = `${tenNhanTheoId(id)} (ngừng dùng)`;
    o.appendChild(x);
  }
  o.value = id;
}

function tenNhanTheoId(id) {
  return (state.tenNhan && state.tenNhan[id]) || "(thẻ ngừng dùng)";
}

/* ---------------- Thẻ phân loại (kiểu "Phân loại" của Zalo) ---------------- */
/* MỘT danh mục, HAI loại độc lập (migration 0056, agent/core/nhan.py):
 *   Thẻ hội thoại   phân loại MỘT vụ việc (Chờ hàng về, Khiếu nại); gắn
 *                   bằng ô "Phân loại" trên dòng danh sách hoặc đầu hội thoại.
 *   Thẻ khách hàng  thuộc về CON NGƯỜI, đi theo họ qua mọi hội thoại và mọi
 *                   kênh (VIP, Khách sỉ); SỬA chỉ ở Customer 360, ở hộp thư
 *                   chỉ để xem.
 * Mã nội bộ giữ `hoi_thoai`/`khach` — đổi tên hiển thị không đổi dữ liệu.
 * Thẻ đã ngừng không có trong ô chọn, nhưng chỗ đã gắn vẫn hiện (chip xám
 * "Ngừng dùng", xem `chipNhan`). */

const LOAI_NHAN = {
  khach: { ten: "Thẻ khách hàng", duong: "/nhan/khach",
           goi_y: "Thuộc về khách, đi theo khách qua mọi hội thoại và mọi kênh. Sửa ở Customer 360." },
  hoi_thoai: { ten: "Thẻ hội thoại", duong: "/nhan/hoi-thoai",
               goi_y: "Phân loại riêng vụ việc này; không thay trạng thái xử lý." },
};
const MAU_NHAN_MAC_DINH = "#4b5563";

/* Màu đi vào thuộc tính `style` — chỉ nhận đúng dạng #rrggbb. Máy chủ đã
 * kiểm, nhưng một chuỗi lạ lọt vào đây là chèn được CSS tuỳ ý. */
function _mauNhan(m) {
  return /^#[0-9a-f]{6}$/i.test(String(m || "")) ? String(m).toLowerCase() : MAU_NHAN_MAC_DINH;
}

/* Chữ trắng hay chữ đậm — cùng công thức WCAG với `mau_chu()` bên máy chủ.
 * Người quản trị chọn màu tuỳ ý; nhãn vàng nhạt chữ trắng là nhãn không ai
 * đọc được. */
function mauChuNhan(nen) {
  const m = _mauNhan(nen);
  const sang = (hex) => {
    const k = [1, 3, 5].map((i) => {
      const c = parseInt(hex.slice(i, i + 2), 16) / 255;
      return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * k[0] + 0.7152 * k[1] + 0.0722 * k[2];
  };
  const tp = (a, b) => { const [x, y] = [sang(a), sang(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
  return tp(m, "#ffffff") >= tp(m, "#111827") ? "#ffffff" : "#111827";
}

/* Thẻ đã ngừng hiện MỘT kiểu ở mọi nơi (UX-06-01): chip nền xám viền
 * đứt, kèm chữ "Ngừng dùng" — không gạch ngang. Gạch ngang đọc như "đã gỡ"
 * hay "sai", trong khi thẻ vẫn GẮN đó và vẫn lọc được; chỉ là không gắn
 * MỚI được. Màu gốc bỏ đi vì chính màu là thứ người ta quét mắt tìm. */
const GOI_Y_NGUNG = "Ngừng dùng — không gắn mới được; chỗ đã gắn giữ nguyên và vẫn lọc được";

const _coQ = (q) => !!(state.toiQuyen && state.toiQuyen.has(q));

/* Một chip thẻ. `go` = { loai, dich } thì có nút × gỡ. */
function chipNhan(n, go) {
  const mau = _mauNhan(n.mau);
  const ngung = n.dang_dung === false;
  const nut = go
    ? `<button type="button" class="nhan__go" data-nhan-go="${esc(n.id)}" data-nhan-loai="${esc(go.loai)}"
        data-nhan-dich="${esc(go.dich)}" aria-label="Gỡ thẻ ${esc(n.ten)}">×</button>`
    : "";
  const tieuDe = n.mo_ta ? `${n.ten} — ${n.mo_ta}` : n.ten;
  if (ngung) {
    return `<span class="nhan is-ngung" title="${esc(n.ten)} — ${esc(GOI_Y_NGUNG)}">${esc(n.ten)}<span
      class="nhan__ngung">Ngừng dùng</span>${nut}</span>`;
  }
  return `<span class="nhan nhan--mau" style="--nhan-nen:${mau};--nhan-chu:${mauChuNhan(mau)}"
    title="${esc(tieuDe)}">${esc(n.ten)}${nut}</span>`;
}

/* Thẻ KHÁCH HÀNG chỉ để xem: viền màu, nền trong — khác hẳn thẻ hội thoại
 * (nền đặc) để không ai tưởng bấm vào sửa được ở đây. */
function chipTheKhach(n) {
  const mau = n.dang_dung === false ? MAU_NHAN_MAC_DINH : _mauNhan(n.mau);
  return `<span class="the-khach" style="--nhan-nen:${mau}" title="Thẻ khách hàng: ${esc(n.ten)}">${esc(n.ten)}</span>`;
}

const ICON_THE = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor"
  stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path
  d="M20.6 13.4 13.4 20.6a2 2 0 0 1-2.8 0L3 13V3h10l7.6 7.6a2 2 0 0 1 0 2.8z"/><circle cx="7.5" cy="7.5" r="1.5"/></svg>`;

/* Dấu màu cạnh tên khách trên dòng danh sách (như Zalo): màu của thẻ hội
 * thoại ĐẦU TIÊN theo thứ tự danh mục — thứ tự người quản lý kéo là thứ
 * tự ưu tiên màu. */
function dauMauDong(c) {
  const ds = (c.nhan_chi_tiet || []).filter((n) => n.dang_dung !== false);
  if (!ds.length) return "";
  return `<span class="the-cham" style="--nhan-nen:${_mauNhan(ds[0].mau)}"
    title="${esc(ds.map((n) => n.ten).join(", "))}" aria-hidden="true"></span>`;
}

/* Hàng thẻ dưới tin cuối: tối đa HAI thẻ hội thoại + "+N", rồi thẻ khách
 * (viền, chỉ xem). Dòng danh sách là chỗ quét mắt — mười chip là mười chỗ
 * phải đọc. Phản hồi cũ chỉ có `nhan` (tên). */
function chipNhanDong(c) {
  const ds = Array.isArray(c.nhan_chi_tiet) ? c.nhan_chi_tiet
    : (c.nhan || []).map((t) => ({ id: "", ten: t, mau: MAU_NHAN_MAC_DINH }));
  const khach = Array.isArray(c.nhan_khach_chi_tiet) ? c.nhan_khach_chi_tiet : [];
  if (!ds.length && !khach.length) return "";
  const du = ds.length > 2
    ? `<span class="the-them" title="${esc(ds.slice(2).map((n) => n.ten).join(", "))}">+${ds.length - 2}</span>` : "";
  return `<span class="row__nhan">${ds.slice(0, 2).map((n) => chipNhan(n)).join("")}${du}${
    khach.slice(0, 2).map(chipTheKhach).join("")}${khach.length > 2
    ? `<span class="the-them">+${khach.length - 2}</span>` : ""}</span>`;
}

/* Nút "Phân loại" trên dòng: hiện khi rê chuột (máy tính) / luôn hiện mờ
 * (màn cảm ứng). Nằm NGOÀI nút dòng — nút lồng trong nút là HTML hỏng và
 * bấm vào sẽ mở hội thoại thay vì mở ô phân loại. */
function nutPhanLoaiDong(c) {
  if (!_coQ("hoi_thoai.ghi_chu")) return "";
  return `<button type="button" class="row__phan-loai" data-phan-loai="${esc(c.id)}"
    title="Phân loại hội thoại" aria-label="Phân loại hội thoại ${esc(c.customer_name || "")}">${ICON_THE}</button>`;
}

/* Hàng thẻ dưới tên khách trên đầu hội thoại (mục 6.3). Chỉ thẻ HỘI THOẠI:
 * thẻ khách sống ở Customer 360 (mục 6.4) và trong ô Phân loại (chỉ xem). */
function nhanHoiThoaiHtml(c) {
  // Gắn/gỡ thẻ hội thoại đi theo `hoi_thoai.ghi_chu` (migration 0058) — cùng
  // quyền máy chủ đòi ở POST/DELETE .../nhan.
  const sua = _coQ("hoi_thoai.ghi_chu");
  const ds = c.nhan_chi_tiet || [];
  return `${ds.map((n) => chipNhan(n, sua ? { loai: "hoi_thoai", dich: c.id } : null)).join("")}
    ${sua ? `<button type="button" class="btn btn--sm btn--ghost nut-phan-loai" data-phan-loai="${esc(c.id)}"
      aria-haspopup="dialog">${ICON_THE} Phân loại</button>` : ""}`;
}

/* Khối thẻ khách trong Customer 360 (mục 6.4): nút "Phân loại" cùng hàng
 * tiêu đề, căn phải — khối tự mang tiêu đề, nơi gọi không đặt thêm. */
function nhanKhachHtml(contact) {
  const sua = _coQ("khach.sua");
  const ds = contact.nhan || [];
  state.theKhachMo = { id: String(contact.id), ds };
  return `<div class="kh-sec__head">
    <h3 class="subhead">Thẻ khách hàng</h3>
    ${sua ? `<button type="button" class="btn btn--sm btn--ghost nut-phan-loai" data-phan-loai-khach="${esc(contact.id)}"
      aria-haspopup="dialog">${ICON_THE} Phân loại</button>` : ""}
  </div>
  <div class="profile-tags" id="contact-nhan">${ds.length
    ? ds.map((n) => chipNhan(n, sua ? { loai: "khach", dich: contact.id } : null)).join("")
    : '<p class="kh-empty">Chưa có thẻ.</p>'}</div>`;
}

function _napLaiSauNhan(loai, dich) {
  if (loai === "hoi_thoai") return loadConversations();
  if (typeof loadContactDetail === "function") return loadContactDetail(dich);
}

/* × trên chip: gỡ ngay, không hỏi — gỡ nhầm thì gắn lại bằng một chạm. */
document.addEventListener("click", async (ev) => {
  const go = ev.target.closest("[data-nhan-go]");
  if (!go) return;
  ev.stopPropagation();
  const loai = go.dataset.nhanLoai;
  const dich = go.dataset.nhanDich;
  const goc = loai === "hoi_thoai" ? `/inbox/conversations/${dich}/nhan` : `/contacts/${dich}/nhan`;
  try {
    await api(`${goc}/${encodeURIComponent(go.dataset.nhanGo)}`, { method: "DELETE" });
    toast("Đã gỡ thẻ.");
    await _napLaiSauNhan(loai, dich);
  } catch (e) { toast(e.message, true); }
});

/* Ô màu dựng sẵn — dùng chung cho ô Phân loại và màn Quản lý thẻ. */
function bangMauHtml(bang, chon, ten = "mau") {
  const ds = [...(bang || [])];
  if (chon && !ds.some((o) => o.mau === chon)) ds.push({ ten: "Màu hiện tại", mau: chon });
  return `<div class="bang-mau" role="radiogroup" aria-label="Màu thẻ">${ds.map((o) => `<button type="button"
    class="bang-mau__o" role="radio" aria-checked="${o.mau === chon ? "true" : "false"}"
    data-${ten}="${esc(_mauNhan(o.mau))}" style="--nhan-nen:${_mauNhan(o.mau)}"
    title="${esc(o.ten)}" aria-label="${esc(o.ten)}"></button>`).join("")}</div>`;
}

/* ---------------- Ô "Phân loại" (popover) ---------------- */
/* Gắn ở <body>, KHÔNG trong danh sách hay đầu hội thoại: hai vùng ấy được
 * vòng làm mới 6 giây dựng lại — ô nằm trong đó sẽ đóng giữa lúc đang bấm,
 * và chữ đang gõ ở "+ Thêm phân loại" mất. Bấm thẻ là gắn/gỡ NGAY (lạc
 * quan), ô vẫn mở để bấm tiếp; máy chủ từ chối thì trả lại và báo. */
const PL = { mo: null };

function _plDong(traFocus = true) {
  const p = $("#phanLoaiPop");
  if (p) p.remove();
  const neo = PL.mo && PL.mo.neo;
  PL.mo = null;
  if (traFocus && neo && document.body.contains(neo)) neo.focus();
}

async function moPhanLoai(neo, { loai, dich }) {
  _plDong(false);
  let d;
  try { d = await api(LOAI_NHAN[loai].duong); } catch (e) { toast(e.message, true); return; }
  const ht = loai === "hoi_thoai"
    ? (state.convDangMo && String(state.convDangMo.id) === String(dich) ? state.convDangMo
      : (state.convTheoId || {})[dich]) || {}
    : null;
  const daGan = loai === "hoi_thoai" ? (ht.nhan_chi_tiet || [])
    : ((state.theKhachMo && state.theKhachMo.id === String(dich)) ? state.theKhachMo.ds : []);
  PL.mo = { neo, loai, dich, ds: d.nhan || [], cd: d.cai_dat || {}, ht,
            gan: new Set(daGan.map((n) => String(n.id))), dangGui: new Set(),
            tim: "", tenMoi: "", tao: false, mau: ((d.cai_dat || {}).bang_mau_chon || [{}])[0].mau || "#1d4ed8" };
  const p = document.createElement("div");
  p.id = "phanLoaiPop";
  p.className = "pl-pop";
  p.setAttribute("role", "dialog");
  p.setAttribute("aria-label", LOAI_NHAN[loai].ten);
  document.body.appendChild(p);
  _plVe();
  _plDatCho(p, neo);
  ($(".pl-pop__tim", p) || $("[data-pl-chon]", p) || $("[data-pl-mo-tao]", p) || p).focus();
}

function _plDatCho(p, neo) {
  // Màn hẹp: tấm trượt đáy (CSS), không tính toạ độ.
  if (window.matchMedia && window.matchMedia("(max-width: 640px)").matches) return;
  const r = neo.getBoundingClientRect();
  const w = p.offsetWidth || 280;
  const h = p.offsetHeight || 320;
  const left = Math.max(8, Math.min(r.left, window.innerWidth - w - 8));
  const top = r.bottom + 6 + h > window.innerHeight && r.top - 6 - h > 8 ? r.top - 6 - h : r.bottom + 6;
  p.style.left = `${left}px`;
  // Không chỗ trên lẫn dưới (neo giữa màn hình thấp): kéo lên cho vừa
  // đáy — ô tràn khỏi màn hình là mấy thẻ cuối không ai bấm tới được.
  p.style.top = `${Math.max(8, Math.min(top, window.innerHeight - h - 8))}px`;
}

function _plVe() {
  const m = PL.mo;
  const p = $("#phanLoaiPop");
  if (!m || !p) return;
  const L = LOAI_NHAN[m.loai];
  const tim = m.tim.trim().toLowerCase();
  const ds = m.ds.filter((n) => !tim || n.ten.toLowerCase().includes(tim));
  const muc = ds.map((n) => {
    const co = m.gan.has(String(n.id));
    return `<button type="button" class="pl-pop__muc" role="menuitemcheckbox" aria-checked="${co}"
      data-pl-chon="${esc(n.id)}" title="${esc(n.mo_ta || n.ten)}"${m.dangGui.has(String(n.id)) ? " aria-busy=\"true\"" : ""}>
      <span class="pl-pop__cham" style="--nhan-nen:${_mauNhan(n.mau)}"></span>
      <span class="pl-pop__ten">${esc(n.ten)}</span><span class="pl-pop__tick" aria-hidden="true">${co ? "✓" : ""}</span></button>`;
  }).join("");
  const rong = !m.ds.length
    ? `<p class="pl-pop__rong">Chưa có ${esc(L.ten.toLowerCase())} nào.${_coQ("cau_hinh.sua")
      ? ` <button type="button" class="btn btn--sm btn--ghost" data-pl-goi-y>Tạo bộ gợi ý</button>` : ""}</p>`
    : (!ds.length ? '<p class="pl-pop__rong">Không có thẻ khớp.</p>' : "");
  const tao = !m.cd.duoc_tao ? "" : m.tao
    ? `<form class="pl-pop__tao" data-pl-form>
         <input class="pl-pop__o" name="ten" maxlength="80" required placeholder="Tên thẻ mới"
           aria-label="Tên thẻ mới" autocomplete="off" value="${esc(m.tenMoi)}">
         ${bangMauHtml(m.cd.bang_mau_chon, m.mau, "pl-mau")}
         <span class="pl-pop__nut"><button type="button" class="btn btn--sm btn--ghost" data-pl-huy-tao>Huỷ</button>
         <button type="submit" class="btn btn--sm btn--primary">Tạo và gắn</button></span>
       </form>`
    : `<button type="button" class="pl-pop__them" data-pl-mo-tao>+ Thêm phân loại</button>`;
  let khach = "";
  if (m.loai === "hoi_thoai" && _coQ("khach.doc")) {
    const tk = m.ht.nhan_khach_chi_tiet || [];
    const sua360 = m.ht.contact_id && !(typeof laNhom === "function" && laNhom(m.ht));
    khach = `<div class="pl-pop__khach"><span class="pl-pop__nhom">Thẻ khách hàng
      <span class="thongtin" tabindex="0" title="${esc(LOAI_NHAN.khach.goi_y)}" aria-label="${esc(LOAI_NHAN.khach.goi_y)}">ⓘ</span></span>
      <span class="row__nhan">${tk.length ? tk.map(chipTheKhach).join("") : '<span class="empty">Chưa có.</span>'}</span>
      ${sua360 ? `<button type="button" class="pl-pop__lien-ket" data-pl-c360="${esc(m.ht.contact_id)}">Sửa trong Customer 360</button>` : ""}</div>`;
  }
  const toiDa = m.loai === "hoi_thoai" && m.cd.toi_da_hoi_thoai ? ` · tối đa ${m.cd.toi_da_hoi_thoai}` : "";
  const tieuDiem = document.activeElement && p.contains(document.activeElement) ? document.activeElement : null;
  const giuChon = tieuDiem && tieuDiem.dataset ? tieuDiem.dataset.plChon : null;
  const dangGo = tieuDiem && tieuDiem.matches && tieuDiem.matches("input") ? tieuDiem.name || "tim" : null;
  p.innerHTML = `<div class="pl-pop__dau"><b>${esc(L.ten)}</b><span class="pl-pop__phu">${m.gan.size} đã gắn${toiDa}</span>
      <button type="button" class="pl-pop__dong" data-pl-dong aria-label="Đóng">×</button></div>
    ${m.ds.length > 7 ? `<input type="search" class="pl-pop__tim" name="tim" placeholder="Tìm thẻ…" aria-label="Tìm thẻ"
      autocomplete="off" value="${esc(m.tim)}">` : ""}
    <div class="pl-pop__ds" role="menu">${muc}${rong}</div>${tao}${khach}`;
  // Vẽ lại sau mỗi lần bấm mà không làm mất chỗ con trỏ: bàn phím đang ở
  // thẻ nào thì vẫn ở thẻ ấy, đang gõ ô nào thì vẫn gõ ô ấy.
  const lai = giuChon ? $(`[data-pl-chon="${CSS.escape(giuChon)}"]`, p)
    : dangGo ? $(dangGo === "tim" ? ".pl-pop__tim" : `input[name="${dangGo}"]`, p) : null;
  if (lai) { lai.focus(); if (lai.setSelectionRange && lai.value) lai.setSelectionRange(lai.value.length, lai.value.length); }
}

function _plDuongGan(m) {
  return m.loai === "hoi_thoai" ? `/inbox/conversations/${m.dich}/nhan` : `/contacts/${m.dich}/nhan`;
}

async function _plBat(id) {
  const m = PL.mo;
  if (!m || m.dangGui.has(id)) return;
  const co = m.gan.has(id);
  if (!co && m.loai === "hoi_thoai" && m.cd.toi_da_hoi_thoai && m.gan.size >= m.cd.toi_da_hoi_thoai) {
    toast(`Tối đa ${m.cd.toi_da_hoi_thoai} thẻ trên một hội thoại — gỡ bớt một thẻ trước.`, true);
    return;
  }
  // Lạc quan: đổi ngay trên ô, gọi máy chủ sau; hỏng thì trả lại đúng chỗ.
  if (co) m.gan.delete(id); else m.gan.add(id);
  m.dangGui.add(id);
  _plVe();
  try {
    if (co) await api(`${_plDuongGan(m)}/${encodeURIComponent(id)}`, { method: "DELETE" });
    else await api(_plDuongGan(m), { method: "POST", body: JSON.stringify({ nhan_id: id }) });
  } catch (e) {
    if (PL.mo === m) { if (co) m.gan.add(id); else m.gan.delete(id); }
    toast(e.message, true);
  } finally {
    m.dangGui.delete(id);
    if (PL.mo === m) _plVe();
  }
  _plDongBo(m);
}

/* Đồng bộ phần nền SAU khi máy chủ trả lời — không chờ, ô vẫn mở. */
function _plDongBo(m) {
  const ds = m.ds.filter((n) => m.gan.has(String(n.id)));
  if (m.loai === "hoi_thoai") {
    if (m.ht && Array.isArray(m.ht.nhan_chi_tiet)) {
      const ngung = m.ht.nhan_chi_tiet.filter((n) => n.dang_dung === false && m.gan.has(String(n.id)));
      m.ht.nhan_chi_tiet = [...ds, ...ngung];
    }
    Promise.resolve(loadConversations()).catch(() => {});
  } else {
    if (state.theKhachMo && state.theKhachMo.id === String(m.dich)) state.theKhachMo.ds = ds;
    if (typeof loadContactDetail === "function") Promise.resolve(loadContactDetail(m.dich)).catch(() => {});
  }
}

async function _plTao(form) {
  const m = PL.mo;
  const ten = form.ten.value.trim();
  if (!m || !ten) return;
  try {
    let n;
    if (m.loai === "hoi_thoai") {
      // Một lời gọi, một giao dịch: tạo + gắn (hỏng giữa chừng không để
      // lại thẻ mồ côi). Máy chủ chốt ai được tạo.
      n = await api(`/inbox/conversations/${m.dich}/nhan/tao`, { method: "POST",
        body: JSON.stringify({ ten, mau: m.mau }) });
    } else {
      // Thẻ khách: chỉ người có quyền cấu hình — tạo ở danh mục rồi gắn.
      n = await api("/nhan", { method: "POST", body: JSON.stringify({ loai: "khach", ten, mau: m.mau }) });
      await api(_plDuongGan(m), { method: "POST", body: JSON.stringify({ nhan_id: n.id }) });
    }
    if (!m.ds.some((x) => String(x.id) === String(n.id))) m.ds.push(n);
    m.gan.add(String(n.id));
    m.tao = false;
    m.tim = "";
    m.tenMoi = "";
    toast(`Đã gắn «${n.ten}».`);
    _plVe();
    _plDongBo(m);
  } catch (e) { toast(e.message, true); }
}

document.addEventListener("click", async (ev) => {
  const mo = ev.target.closest("[data-phan-loai], [data-phan-loai-khach]");
  if (mo) {
    ev.preventDefault();
    ev.stopPropagation();
    const dich = mo.dataset.phanLoai || mo.dataset.phanLoaiKhach;
    if (PL.mo && PL.mo.neo === mo) { _plDong(); return; }
    await moPhanLoai(mo, { loai: mo.dataset.phanLoai ? "hoi_thoai" : "khach", dich });
    return;
  }
  const p = $("#phanLoaiPop");
  if (!p || !PL.mo) return;
  if (!p.contains(ev.target)) { _plDong(false); return; }
  const b = ev.target.closest("[data-pl-chon], [data-pl-dong], [data-pl-mo-tao], [data-pl-huy-tao], [data-pl-mau], [data-pl-c360], [data-pl-goi-y]");
  if (!b) return;
  if (b.dataset.plChon) return _plBat(b.dataset.plChon);
  if (b.hasAttribute("data-pl-dong")) return _plDong();
  if (b.hasAttribute("data-pl-mo-tao")) { PL.mo.tao = true; PL.mo.tenMoi = PL.mo.tim; _plVe(); $("#phanLoaiPop input[name=ten]")?.focus(); return; }
  if (b.hasAttribute("data-pl-huy-tao")) { PL.mo.tao = false; _plVe(); return; }
  if (b.dataset.plMau) {
    PL.mo.mau = b.dataset.plMau;
    const ten = $("#phanLoaiPop input[name=ten]");
    // Giữ chữ đang gõ ở ô TÊN MỚI, tách khỏi ô tìm: dùng chung một biến
    // là gõ tên mới thì danh sách bị lọc theo nó và co lại dưới tay
    // người bấm — nút "Tạo và gắn" chạy mất (đo được trên bản xem trước).
    PL.mo.tenMoi = ten ? ten.value : PL.mo.tenMoi;
    _plVe();
    return;
  }
  if (b.dataset.plC360) { const id = b.dataset.plC360; _plDong(false); openCustomer(id); return; }
  if (b.hasAttribute("data-pl-goi-y")) {
    try {
      const r = await api("/nhan/bo-goi-y", { method: "POST", body: JSON.stringify({ loai: PL.mo.loai }) });
      toast(`Đã tạo ${r.tao.length} thẻ gợi ý.`);
      const d = await api(LOAI_NHAN[PL.mo.loai].duong);
      PL.mo.ds = d.nhan || [];
      _plVe();
    } catch (e) { toast(e.message, true); }
  }
});

document.addEventListener("submit", (ev) => {
  const f = ev.target.closest("[data-pl-form]");
  if (!f) return;
  ev.preventDefault();
  _plTao(f);
});

document.addEventListener("input", (ev) => {
  if (!PL.mo || !ev.target.closest("#phanLoaiPop")) return;
  if (ev.target.classList.contains("pl-pop__tim")) { PL.mo.tim = ev.target.value; _plVe(); }
});

document.addEventListener("keydown", (ev) => {
  if (!PL.mo) return;
  if (ev.key === "Escape") { ev.stopPropagation(); _plDong(); return; }
  // Mũi tên lên/xuống đi giữa các thẻ, như một menu thật.
  if (ev.key !== "ArrowDown" && ev.key !== "ArrowUp") return;
  const ds = $$("#phanLoaiPop [data-pl-chon]");
  if (!ds.length) return;
  const i = ds.indexOf(document.activeElement);
  ev.preventDefault();
  ds[(i + (ev.key === "ArrowDown" ? 1 : -1) + ds.length) % ds.length].focus();
});

/* Đổi khổ thì đặt lại chỗ, KHÔNG đóng: trên điện thoại bàn phím ảo bật
 * lên là một lần đổi khổ — đóng ở đó là ô "Tên thẻ mới" biến mất ngay khi
 * người ta chạm vào để gõ. */
window.addEventListener("resize", () => {
  const p = $("#phanLoaiPop");
  if (PL.mo && p && document.body.contains(PL.mo.neo)) _plDatCho(p, PL.mo.neo);
});

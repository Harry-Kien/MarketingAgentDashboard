/* ---------------- Tin nhắn tự động (Cấu hình chung → tab "Tin nhắn tự động") ----------------
 *
 * Bốn loại, mỗi loại một khung, xếp ĐÚNG thứ tự ưu tiên máy chủ chạy:
 * Từ khoá → Ngoài giờ → Chào mừng, rồi Vắng mặt (chạy ở vòng nền, không do
 * tin khách kích). Máy chủ kiểm lại MỌI thứ (agent/omnichannel/tin_tu_dong.py
 * `chuan_hoa`); ở đây chỉ dựng hộp điền cho dễ.
 *
 * Bảng "AI và nhân viên" và các câu chính sách lấy NGUYÊN từ API
 * (`bang_nhuong`, `chinh_sach`) — không viết lại ở JS. Bản giải thích viết
 * tay là bản sẽ lệch khỏi luật thật sau lần sửa mã đầu tiên.
 *
 * Gắn bằng GAN_TAB, KHÔNG nằm trong vòng làm mới 6 giây: tab hiện lại thì
 * tải lại (`tab:hien`). Sửa bằng `hoiHop()` — không `prompt()`. */
window.GAN_TAB = window.GAN_TAB || {};
GAN_TAB["cc-tin-tu-dong"] = (el) => moTinTuDong(el);

const TTD = { du_lieu: null };

const TTD_MO_TA = {
  tu_khoa: "Khách nhắn có chứa từ khoá → gửi câu trả lời soạn sẵn.",
  ngoai_gio: "Khách nhắn NGOÀI giờ làm việc → báo giờ mở cửa. Một lần mỗi đợt nghỉ.",
  chao_mung: "Tin ĐẦU TIÊN của khách mới → chào. Một lần mỗi khách.",
  vang_mat: "Trong giờ làm việc, hội thoại đã chuyển nhân viên mà khách chờ quá X phút chưa ai trả lời → báo khách đang được xử lý.",
};
const TTD_KHUNG = { moi_luc: "mọi lúc", trong_gio: "chỉ trong giờ làm việc", ngoai_gio: "chỉ ngoài giờ làm việc" };
const TTD_COT_NHUONG = [
  ["ai", "AI đang phụ trách"], ["cho_nguoi", "Đã chuyển nhân viên"], ["chua_ai", "Chưa ai phụ trách (AI tắt)"],
];

async function moTinTuDong(el) {
  if (!el) return;
  if (!el.dataset.ttdGan) {
    el.dataset.ttdGan = "1";
    el.addEventListener("click", (ev) => _bamTinTuDong(el, ev));
    el.addEventListener("change", (ev) => _doiTinTuDong(el, ev));
    el.closest(".tabpanel")?.addEventListener("tab:hien", () => _veTinTuDong(el));
  }
  await _veTinTuDong(el);
}

function _ttdSua() { return !!(state.toiQuyen && state.toiQuyen.has("dinh_tuyen.sua")); }

function _ttdTenKenh(k) {
  return (typeof TEN_KENH === "object" && TEN_KENH[k]) || k;
}

/* Một dòng mô tả điều kiện của câu — đọc được không cần mở hộp sửa. */
function ttdMoTa(t) {
  const phan = [];
  if (t.loai === "tu_khoa") phan.push("từ khoá «" + (t.tu_khoa || []).join("», «") + "»");
  if (t.loai === "vang_mat") phan.push(`chờ ${t.so_phut} phút`);
  if ((t.loai === "tu_khoa" || t.loai === "chao_mung") && t.khung_gio !== "moi_luc") {
    phan.push(TTD_KHUNG[t.khung_gio] || t.khung_gio);
  }
  phan.push((t.kenh || []).length ? "kênh " + t.kenh.map(_ttdTenKenh).join("/") : "mọi kênh");
  if (t.tra_loi_thay_ai) phan.push("trả lời thay AI");
  return phan.join(" · ");
}

function _ttdDong(t, i, n, sua) {
  const d = t.dem_7_ngay || {};
  const id = esc(t.id);
  const dem = [d.da_gui ? `${d.da_gui} lần gửi` : (t.bat ? "chưa gửi lần nào" : ""),
               d.bo_qua ? `${d.bo_qua} lần bỏ qua` : ""].filter(Boolean).join(", ");
  return `<div class="row qt-dong${t.bat ? "" : " is-tat"}">
    <span class="row__flag ${!t.bat ? "row__flag--plain" : d.hong ? "row__flag--halt" : "row__flag--auto"}"></span>
    <span class="row__body">
      <span class="qt-dong__dau">
        <span class="qt-dong__so" title="Xét thứ ${i + 1} trong loại này">${i + 1}</span>
        <span class="row__title">${esc(t.ten)}</span>
        ${t.bat ? "" : '<span class="tag tag--plain">Đang tắt</span>'}
        ${d.hong ? `<span class="pill pill--halt">${esc(d.hong)} lần lỗi</span>` : ""}
      </span>
      <span class="qt-dong__vi"><b class="qt-dong__nhan">Khi</b> ${esc(ttdMoTa(t))}</span>
      <span class="qt-dong__vi"><b class="qt-dong__nhan">Gửi</b> ${esc(t.noi_dung.length > 160 ? t.noi_dung.slice(0, 160) + "…" : t.noi_dung)}</span>
      ${dem ? `<span class="row__sub">7 ngày: ${esc(dem)}</span>` : ""}
      ${t.ghi_chu ? `<span class="row__sub">${esc(t.ghi_chu)}</span>` : ""}
    </span>
    <span class="row__side qt-dong__nut">
      <label class="switch" title="${t.bat ? "Đang bật — bấm để tắt" : "Đang tắt — bấm để bật"}">
        <input type="checkbox" role="switch" data-ttd-bat="${id}" ${t.bat ? "checked" : ""} ${sua ? "" : "disabled"}
          aria-label="Bật tin «${esc(t.ten)}»"> ${t.bat ? "Bật" : "Tắt"}</label>
      ${sua ? `<span class="qt-dong__hang">
        <button type="button" class="btn btn--sm btn--ghost btn--icon" data-ttd-len="${id}" ${i === 0 ? "disabled" : ""}
          aria-label="Đưa «${esc(t.ten)}» lên trước" title="Xét sớm hơn">↑</button>
        <button type="button" class="btn btn--sm btn--ghost btn--icon" data-ttd-xuong="${id}" ${i === n - 1 ? "disabled" : ""}
          aria-label="Đưa «${esc(t.ten)}» xuống sau" title="Xét muộn hơn">↓</button>
        <button type="button" class="btn btn--sm" data-ttd-sua="${id}">Sửa</button>
        <button type="button" class="btn btn--sm btn--halt" data-ttd-xoa="${id}">Xoá</button>
      </span>` : ""}
    </span>
  </div>`;
}

function _ttdBangNhuong(r) {
  const thu = [...(r.uu_tien || []), "vang_mat"];
  const ten = Object.fromEntries((r.loai || []).map((l) => [l.ma, l.ten]));
  return `<table class="bang ttd-bang" aria-label="Tin tự động nhường AI và nhân viên thế nào">
    <thead><tr><th>Loại</th>${TTD_COT_NHUONG.map(([, t]) => `<th>${esc(t)}</th>`).join("")}</tr></thead>
    <tbody>${thu.map((m) => `<tr><th scope="row">${esc(ten[m] || m)}</th>${
      TTD_COT_NHUONG.map(([k]) => `<td>${esc(((r.bang_nhuong || {})[m] || {})[k] || "")}</td>`).join("")}</tr>`).join("")}
    </tbody></table>`;
}

async function _veTinTuDong(el) {
  if (!(state.toiQuyen && state.toiQuyen.has("dinh_tuyen.doc"))) {
    el.innerHTML = '<p class="empty">Bạn chưa có quyền xem tin nhắn tự động.</p>';
    return;
  }
  let r;
  try { r = await api("/tin-tu-dong"); } catch (e) {
    el.innerHTML = `<p class="empty">Không tải được tin nhắn tự động: ${esc(e.message)}</p>`;
    return;
  }
  TTD.du_lieu = r;
  const sua = _ttdSua();
  const ten = Object.fromEntries((r.loai || []).map((l) => [l.ma, l.ten]));
  const thu = [...(r.uu_tien || []), "vang_mat"];
  const khung = thu.map((loai, k) => {
    const ds = r.tin.filter((t) => t.loai === loai);
    const so = loai === "vang_mat" ? "" : `<span class="qt-dong__so" title="Ưu tiên ${k + 1}">${k + 1}</span> `;
    return `<section class="panel" data-ttd-loai="${esc(loai)}">
      <h2 class="panel__head qt-dau">${so}${esc(ten[loai] || loai)}
        <span class="panel__note">${esc(TTD_MO_TA[loai] || "")}</span>
        ${sua ? `<button type="button" class="btn btn--sm btn--primary" data-ttd-tao="${esc(loai)}">+ Thêm</button>` : ""}
      </h2>
      <div class="rows">${ds.length ? ds.map((t, i) => _ttdDong(t, i, ds.length, sua)).join("")
        : '<p class="empty">Chưa có câu nào — loại này không gửi gì.</p>'}</div>
    </section>`;
  }).join("");
  el.innerHTML = `
    <section class="panel">
      <h2 class="panel__head">Tin nhắn tự động
        <span class="panel__note">bây giờ đang ${r.trong_gio ? "TRONG" : "NGOÀI"} giờ làm việc
          — sửa giờ ở SLA &amp; Giờ làm việc</span></h2>
      <details class="chi-tiet" id="ttdChinhSach" open>
        <summary>Thứ tự ưu tiên và cách nhường AI / nhân viên</summary>
        <ul>${(r.chinh_sach || []).map((c) => `<li>${esc(c)}</li>`).join("")}</ul>
        ${_ttdBangNhuong(r)}
      </details>
    </section>
    ${khung}
    <section class="panel">
      <h2 class="panel__head">Nhật ký gửi gần đây
        <span class="panel__note">mỗi lần gửi hoặc bỏ qua kèm lý do</span></h2>
      <div class="rows" data-ttd-nhat-ky><p class="empty">Đang tải…</p></div>
    </section>`;
  await _veNhatKyTinTuDong(el);
}

async function _veNhatKyTinTuDong(el) {
  const o = $("[data-ttd-nhat-ky]", el);
  if (!o) return;
  let r;
  try { r = await api("/tin-tu-dong/lan-gui?gioi_han=30"); } catch (e) {
    o.innerHTML = `<p class="empty">${esc(e.message)}</p>`;
    return;
  }
  const NHAN = { da_gui: "Đã gửi", bo_qua: "Bỏ qua", hong: "Lỗi" };
  o.innerHTML = r.lan_gui.length ? r.lan_gui.map((l) => `<div class="row">
      <span class="row__flag ${l.ket_qua === "hong" ? "row__flag--halt" : l.ket_qua === "da_gui" ? "row__flag--auto" : "row__flag--plain"}"></span>
      <span class="row__body"><span class="row__title">${esc(NHAN[l.ket_qua] || l.ket_qua)} · ${esc(l.ten_tin || l.ten_loai)}</span>
        <span class="row__sub">${esc(l.customer_name || "khách")}${l.ly_do ? " — " + esc(l.ly_do) : ""}</span></span>
      <span class="row__side">${esc(clock(l.luc))}</span>
    </div>`).join("") : '<p class="empty">Chưa có tin tự động nào được xét.</p>';
}

/* Hộp sửa — trường thay đổi theo loại. Kênh là MỘT ô chọn: "mọi kênh" hoặc
 * một kênh; câu chuyển từ quy tắc cũ có nhiều kênh thì giữ nguyên tổ hợp ấy
 * làm một lựa chọn, để mở hộp rồi Lưu không lặng lẽ đổi kênh. */
function ttdTruong(loai, t, kenhCo) {
  const kenhNay = (t && t.kenh) || [];
  const opt = [{ value: "", label: "mọi kênh" }, ...kenhCo.map((k) => ({ value: k, label: _ttdTenKenh(k) }))];
  if (kenhNay.length > 1) opt.push({ value: kenhNay.join(","), label: kenhNay.map(_ttdTenKenh).join(" / ") });
  const truong = [
    { name: "ten", label: "Tên (chỉ người vận hành thấy)", value: t ? t.ten : "", required: true, maxlength: 80 },
    { name: "noi_dung", label: "Nội dung gửi khách", type: "textarea", rows: 4, value: t ? t.noi_dung : "",
      required: true, maxlength: 2000, hint: "máy chủ chặn cụm cấm quảng cáo mỹ phẩm" },
  ];
  if (loai === "tu_khoa") {
    truong.push({ name: "tu_khoa", label: "Từ khoá", value: t ? (t.tu_khoa || []).join(", ") : "", required: true,
                  hint: "cách nhau bằng dấu phẩy, không phân biệt dấu" });
    truong.push({ name: "tra_loi_thay_ai", label: "Khi AI đang phụ trách", type: "select",
                  value: t && t.tra_loi_thay_ai ? "1" : "",
                  options: [{ value: "", label: "Nhường AI trả lời (mặc định)" },
                            { value: "1", label: "Trả lời thay AI — AI bỏ qua tin đó" }] });
  }
  if (loai === "tu_khoa" || loai === "chao_mung") {
    truong.push({ name: "khung_gio", label: "Khung giờ", type: "select", value: t ? t.khung_gio : "moi_luc",
                  options: Object.entries(TTD_KHUNG).map(([value, label]) => ({ value, label })) });
  }
  if (loai === "vang_mat") {
    truong.push({ name: "so_phut", label: "Gửi sau bao nhiêu phút khách chờ", type: "number", min: 1, max: 1440,
                  value: t ? t.so_phut : 10, required: true });
  }
  truong.push({ name: "kenh", label: "Kênh", type: "select", value: kenhNay.join(","), options: opt });
  return truong;
}

function ttdThan(loai, v, t) {
  return {
    loai, ten: v.ten || "", noi_dung: v.noi_dung || "", bat: t ? t.bat : true,
    thu_tu: t ? t.thu_tu : null,
    tu_khoa: String(v.tu_khoa || "").split(",").map((x) => x.trim()).filter(Boolean),
    kenh: String(v.kenh || "").split(",").map((x) => x.trim()).filter(Boolean),
    khung_gio: v.khung_gio || "moi_luc",
    so_phut: Number(v.so_phut || (t ? t.so_phut : 10)),
    tra_loi_thay_ai: v.tra_loi_thay_ai === "1",
  };
}

async function _moHopTinTuDong(el, loai, t) {
  const r = TTD.du_lieu || {};
  const ten = Object.fromEntries((r.loai || []).map((l) => [l.ma, l.ten]));
  const v = await hoiHop({
    tieu_de: t ? `Sửa «${t.ten}»` : `Thêm tin ${String(ten[loai] || loai).toLowerCase()}`,
    phu: TTD_MO_TA[loai] || "",
    truong: ttdTruong(loai, t, r.kenh || []),
    nut: "Lưu",
  });
  if (!v) return;
  try {
    await api(t ? `/tin-tu-dong/${t.id}` : "/tin-tu-dong",
              { method: t ? "PUT" : "POST", body: JSON.stringify(ttdThan(loai, v, t)) });
    toast("Đã lưu tin tự động.");
  } catch (e) { toast(e.message, true); }
  await _veTinTuDong(el);
}

async function _bamTinTuDong(el, ev) {
  const b = ev.target.closest("[data-ttd-tao], [data-ttd-sua], [data-ttd-xoa], [data-ttd-len], [data-ttd-xuong]");
  if (!b) return;
  if (b.dataset.ttdTao) { await _moHopTinTuDong(el, b.dataset.ttdTao, null); return; }
  const id = b.dataset.ttdSua || b.dataset.ttdXoa || b.dataset.ttdLen || b.dataset.ttdXuong;
  const ds = (TTD.du_lieu && TTD.du_lieu.tin) || [];
  const t = ds.find((x) => x.id === id);
  if (!t) return;
  try {
    if (b.dataset.ttdSua) { await _moHopTinTuDong(el, t.loai, t); return; }
    if (b.dataset.ttdXoa) {
      const ok = await hoiHop({ tieu_de: `Xoá «${t.ten}»?`,
        phu: "Nhật ký các lần đã gửi vẫn giữ. Muốn dừng tạm thì gạt công tắc sang Tắt.",
        nut: "Xoá", nguy_hiem: true });
      if (!ok) return;
      await api(`/tin-tu-dong/${id}`, { method: "DELETE" });
      toast("Đã xoá tin tự động.");
    } else {
      // Đổi chỗ TRONG CÙNG LOẠI rồi gửi cả nhóm — máy chủ đánh số lại 10, 20…
      const cung = ds.filter((x) => x.loai === t.loai).map((x) => x.id);
      const i = cung.indexOf(id);
      const j = i + (b.dataset.ttdLen ? -1 : 1);
      if (j < 0 || j >= cung.length) return;
      [cung[i], cung[j]] = [cung[j], cung[i]];
      await api("/tin-tu-dong/sap-xep", { method: "POST", body: JSON.stringify({ ids: cung }) });
      toast("Đã đổi thứ tự.");
    }
  } catch (e) { toast(e.message, true); }
  await _veTinTuDong(el);
}

/* Công tắc: gửi lại cả câu với `bat` đảo. Hỏng (422) thì vẽ lại theo máy
 * chủ — công tắc không được nói dối. */
async function _doiTinTuDong(el, ev) {
  const b = ev.target.closest("[data-ttd-bat]");
  if (!b) return;
  const t = ((TTD.du_lieu && TTD.du_lieu.tin) || []).find((x) => x.id === b.dataset.ttdBat);
  if (!t) return;
  try {
    await api(`/tin-tu-dong/${t.id}`, { method: "PUT", body: JSON.stringify({
      loai: t.loai, ten: t.ten, noi_dung: t.noi_dung, bat: !t.bat, thu_tu: t.thu_tu,
      tu_khoa: t.tu_khoa, kenh: t.kenh, khung_gio: t.khung_gio, so_phut: t.so_phut,
      tra_loi_thay_ai: t.tra_loi_thay_ai }) });
    toast(t.bat ? "Đã tắt." : "Đã bật.");
  } catch (e) { toast(e.message, true); }
  await _veTinTuDong(el);
}

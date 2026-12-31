/* ---------------- Tin nhắn & Mẫu trả lời (Cấu hình chung → tab gộp BA-AI-06) ----------------
 *
 * Một trang gồm hai khu vực dọc độc lập về API lẫn phân quyền:
 *   1. Tin nhắn tự động  — GET/POST/PUT/PATCH/DELETE /api/tin-tu-dong (`dinh_tuyen.doc` / `dinh_tuyen.sua`)
 *   2. Mẫu trả lời nhanh — GET/POST/PUT/DELETE /api/tra-loi-nhanh (`hoi_thoai.tra_loi` / `tra_loi_nhanh.sua`)
 *
 * Thiếu quyền một khu vực chỉ hiển thị thông báo ở đúng khu vực đó và KHÔNG gọi API
 * của khu vực đó — tránh hoàn toàn lỗi 403 chéo quyền.
 *
 * Gắn bằng `GAN_TAB["cc-tin-tu-dong"]`, tải lại khi chuyển về tab (`tab:hien`). */
window.GAN_TAB = window.GAN_TAB || {};
GAN_TAB["cc-tin-tu-dong"] = (el) => moTinTuDong(el);

const TEN_KENH = {
  facebook: "Facebook",
  instagram: "Instagram",
  whatsapp: "WhatsApp",
  zalo_oa: "Zalo OA",
  zalo_personal: "Zalo cá nhân",
  webchat: "Webchat",
  telegram: "Telegram",
  chatwoot: "Qua kênh trung gian cũ (FB/IG/web)",
  zalocrm: "Qua hệ thống Zalo cũ",
  messenger: "Messenger (cũ)",
};
const KENH_CHINH = [
  "facebook",
  "instagram",
  "whatsapp",
  "zalo_oa",
  "zalo_personal",
  "webchat",
  "telegram",
];
const TEN_THU_NGAN = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"];

const TTD_MAC_DINH = {
  loai: [
    { ma: "chao_mung", ten: "Chào mừng" },
    { ma: "ngoai_gio", ten: "Ngoài giờ làm việc" },
    { ma: "vang_mat", ten: "Vắng mặt" },
    { ma: "tu_khoa", ten: "Từ khóa" },
  ],
  doi_tuong: [
    { ma: "tat_ca", ten: "Tất cả khách hàng" },
    { ma: "khach_moi", ten: "Khách hàng mới" },
    { ma: "khach_cu", ten: "Khách hàng cũ" },
  ],
  doi_tuong_theo_loai: {
    chao_mung: ["tat_ca", "khach_moi"],
    ngoai_gio: ["tat_ca", "khach_moi", "khach_cu"],
    vang_mat: ["tat_ca", "khach_moi", "khach_cu"],
    tu_khoa: ["tat_ca", "khach_moi", "khach_cu"],
  },
  khung_gio: [
    { ma: "moi_luc", ten: "Luôn trả lời" },
    { ma: "trong_gio", ten: "Trong giờ làm việc" },
    { ma: "ngoai_gio", ten: "Ngoài giờ làm việc" },
    { ma: "tuy_chinh", ten: "Khung thời gian tùy chỉnh" },
  ],
  khung_gio_theo_loai: {
    chao_mung: ["moi_luc", "ngoai_gio", "tuy_chinh"],
    ngoai_gio: ["ngoai_gio", "tuy_chinh"],
    vang_mat: ["trong_gio", "tuy_chinh"],
    tu_khoa: ["moi_luc", "ngoai_gio", "tuy_chinh"],
  },
  tan_suat: [
    { ma: "mot_lan_khach", ten: "1 lần duy nhất mỗi khách" },
    { ma: "mot_lan_hoi_thoai", ten: "1 lần mỗi hội thoại" },
    { ma: "mot_lan_24h", ten: "1 lần mỗi 24 giờ" },
    { ma: "moi_dot_nghi", ten: "1 lần mỗi đợt ngoài giờ" },
    { ma: "moi_luot_cho", ten: "1 lần mỗi lượt chờ nhân viên" },
  ],
  tan_suat_theo_loai: {
    chao_mung: ["mot_lan_khach", "mot_lan_hoi_thoai", "mot_lan_24h"],
    ngoai_gio: ["moi_dot_nghi", "mot_lan_24h", "mot_lan_hoi_thoai", "mot_lan_khach"],
    vang_mat: ["moi_luot_cho", "mot_lan_hoi_thoai", "mot_lan_24h", "mot_lan_khach"],
    tu_khoa: ["mot_lan_24h", "mot_lan_hoi_thoai", "mot_lan_khach"],
  },
};

const TTD = {
  el: null,
  du_lieu: null,
  mau_ds: [],
  nhat_ky_loc: "",
};

function _ttdCoQuyen(q) {
  return !!(state.toiQuyen && state.toiQuyen.has(q));
}

function _ttdDocTin() { return _ttdCoQuyen("dinh_tuyen.doc"); }
function _ttdSuaTin() { return _ttdCoQuyen("dinh_tuyen.sua"); }
function _ttdDocMau() { return _ttdCoQuyen("hoi_thoai.tra_loi") || _ttdCoQuyen("tra_loi_nhanh.sua"); }
function _ttdSuaMau() { return _ttdCoQuyen("tra_loi_nhanh.sua"); }

function _ttdTenKenh(k) {
  return TEN_KENH[k] || k;
}

function _ttdBangTen(ds) {
  return Object.fromEntries((ds || []).map((x) => [x.ma, x.ten]));
}

function _ttdMeta() {
  const r = TTD.du_lieu || {};
  return {
    loai: r.loai || TTD_MAC_DINH.loai,
    doi_tuong: r.doi_tuong || TTD_MAC_DINH.doi_tuong,
    doi_tuong_theo_loai: r.doi_tuong_theo_loai || TTD_MAC_DINH.doi_tuong_theo_loai,
    khung_gio: r.khung_gio || TTD_MAC_DINH.khung_gio,
    khung_gio_theo_loai: r.khung_gio_theo_loai || TTD_MAC_DINH.khung_gio_theo_loai,
    tan_suat: r.tan_suat || TTD_MAC_DINH.tan_suat,
    tan_suat_theo_loai: r.tan_suat_theo_loai || TTD_MAC_DINH.tan_suat_theo_loai,
    kenh: r.kenh || KENH_CHINH,
  };
}

function _ttdTomTatTin(t) {
  const meta = _ttdMeta();
  const tenDt = _ttdBangTen(meta.doi_tuong);
  const tenKg = _ttdBangTen(meta.khung_gio);
  const tenTs = _ttdBangTen(meta.tan_suat);
  const phan = [];
  if (t.loai === "tu_khoa" && (t.tu_khoa || []).length) {
    phan.push("Từ khóa: " + t.tu_khoa.join(", "));
  }
  if (t.loai === "vang_mat") {
    phan.push(`Sau ${t.so_phut || 10} phút chờ`);
  }
  if (t.doi_tuong && t.doi_tuong !== "tat_ca") {
    phan.push(tenDt[t.doi_tuong] || t.doi_tuong);
  }
  if (t.khung_gio === "tuy_chinh" && t.gio_bat_dau && t.gio_ket_thuc) {
    const ngay = (t.ngay_trong_tuan || []).map((n) => TEN_THU_NGAN[n] || n).join(", ");
    phan.push(`${t.gio_bat_dau}–${t.gio_ket_thuc}${ngay ? ` (${ngay})` : ""}`);
  } else if (t.khung_gio && t.khung_gio !== "moi_luc") {
    phan.push(tenKg[t.khung_gio] || t.khung_gio);
  }
  if (t.tan_suat) {
    phan.push(tenTs[t.tan_suat] || t.tan_suat);
  }
  return phan.join(" · ");
}

function _ttdBannerHtml(aiDangBat, trongGio) {
  if (aiDangBat) {
    return `<div class="ttd-banner ttd-banner--tam-ngung" id="ttdAiBanner" role="status">
      <strong>AI Agent đang bật</strong> — toàn bộ tin nhắn tự động tạm ngừng hoạt động (trạng thái bật/tắt của từng tin được giữ nguyên).
    </div>`;
  }
  const gio = trongGio === true
    ? "Đang trong giờ làm việc"
    : trongGio === false
      ? "Đang ngoài giờ làm việc"
      : "";
  return `<div class="ttd-banner ttd-banner--hoat-dong" id="ttdAiBanner" role="status">
    <strong>AI Agent đang tắt</strong> — tin nhắn tự động đang hoạt động theo cấu hình đã lưu.${gio ? ` <span class="ttd-banner__gio">${esc(gio)}</span>` : ""}
  </div>`;
}

function ttdCapNhatTrangThaiAi(aiBat) {
  if (TTD.du_lieu) TTD.du_lieu.ai_dang_bat = !!aiBat;
  const b = $("#ttdAiBanner");
  if (!b) return;
  const trongGio = TTD.du_lieu ? TTD.du_lieu.trong_gio : null;
  b.outerHTML = _ttdBannerHtml(!!aiBat, trongGio);
}

async function moTinTuDong(el) {
  if (!el) return;
  TTD.el = el;
  if (!el.dataset.ttdGan) {
    el.dataset.ttdGan = "1";
    el.addEventListener("click", (ev) => _bamTrangTin(el, ev));
    el.addEventListener("change", (ev) => _doiCongTacTin(el, ev));
    // Nghe `tab:hien` trên chính khung `.tab__gan` để bỏ qua lượt phát trùng
    // lúc gắn lần đầu (`vuaGan` ở 01b-dieu-huong.js) mà vẫn nạp lại khi quay lại tab.
    el.addEventListener("tab:hien", () => _taiCaHaiKhuVuc(el));
  }
  _dungKhungTrang(el);
  await _taiCaHaiKhuVuc(el);
}

function _dungKhungTrang(el) {
  el.innerHTML = `<div class="ttd-trang">
    <section class="panel" id="ttdKhuVuc" aria-label="Tin nhắn tự động">
      <div class="ttd-head">
        <div class="ttd-head__trai">
          <h2 class="ttd-head__tieu">Tin nhắn tự động</h2>
        </div>
        <div class="ttd-head__nut" id="ttdHeadNut"></div>
      </div>
      <div id="ttdNoiDung"><p class="empty">Đang tải…</p></div>
    </section>
    <section class="panel" id="mauNhanhKhuVuc" aria-label="Mẫu trả lời nhanh">
      <div class="ttd-head">
        <div class="ttd-head__trai">
          <h2 class="ttd-head__tieu">Mẫu trả lời nhanh</h2>
          <span class="panel__note">Gõ <b>/</b> + mã tắt trong ô nhắn tin hội thoại</span>
        </div>
        <div class="ttd-head__nut" id="mauNhanhHeadNut"></div>
      </div>
      <div id="mauNhanhNoiDung"><p class="empty">Đang tải…</p></div>
    </section>
  </div>`;
}

async function _taiCaHaiKhuVuc(el) {
  if (!el || !$("#ttdKhuVuc", el)) _dungKhungTrang(el);
  await Promise.all([_taiKhuVucTinTuDong(el), _taiKhuVucMauNhanh(el)]);
}

/* ---------------- Khu vực 1: Tin nhắn tự động ---------------- */

async function _taiKhuVucTinTuDong(el) {
  const nutBox = $("#ttdHeadNut", el);
  const ndBox = $("#ttdNoiDung", el);
  if (!nutBox || !ndBox) return;
  if (!_ttdDocTin()) {
    nutBox.innerHTML = "";
    ndBox.innerHTML = '<p class="empty">Bạn chưa có quyền xem Tin nhắn tự động.</p>';
    return;
  }
  const sua = _ttdSuaTin();
  nutBox.innerHTML = `
    <button type="button" class="btn btn--sm" data-ttd-mo-nhat-ky>Nhật ký gửi tin</button>
    ${sua ? '<button type="button" class="btn btn--sm btn--primary" data-ttd-tao>+ Thêm tin nhắn</button>' : ""}`;
  let r;
  try {
    r = await api("/tin-tu-dong");
  } catch (e) {
    ndBox.innerHTML = `<p class="empty">Không tải được tin nhắn tự động: ${esc(e.message)}</p>`;
    return;
  }
  TTD.du_lieu = r;
  const tenLoai = _ttdBangTen(r.loai || TTD_MAC_DINH.loai);
  const ds = r.tin || [];
  const bang = ds.length
    ? `<div class="bang-cuon">
        <table class="bang ttd-bang ttd-bang--tin" aria-label="Danh sách tin nhắn tự động">
          <thead>
            <tr>
              <th>Tên tin nhắn</th>
              <th>Loại tin nhắn</th>
              <th>Kênh áp dụng</th>
              <th>Bật/tắt</th>
              <th class="ttd-cot-thao-tac">Thao tác</th>
            </tr>
          </thead>
          <tbody>
            ${ds.map((t) => {
              const id = esc(t.id);
              const kenh = (t.kenh || []).length
                ? t.kenh.map(_ttdTenKenh).join(", ")
                : "Tất cả kênh";
              const tomTat = _ttdTomTatTin(t);
              const xemTruoc = t.noi_dung.length > 110
                ? t.noi_dung.slice(0, 110) + "…"
                : t.noi_dung;
              return `<tr class="${t.bat ? "" : "ttd-row--tat"}">
                <td>
                  <div class="ttd-ten">${esc(t.ten)}</div>
                  <div class="ttd-phu">${esc(xemTruoc)}</div>
                  ${tomTat ? `<div class="ttd-meta">${esc(tomTat)}</div>` : ""}
                </td>
                <td><span class="tag tag--plain">${esc(tenLoai[t.loai] || t.loai)}</span></td>
                <td>${esc(kenh)}</td>
                <td>
                  <label class="ttd-switch" title="${t.bat ? "Đang bật — bấm để tắt" : "Đang tắt — bấm để bật"}">
                    <input type="checkbox" role="switch" data-ttd-bat="${id}"
                      ${t.bat ? "checked" : ""} ${sua ? "" : "disabled"}
                      aria-label="Bật hoặc tắt tin «${esc(t.ten)}»">
                    <span class="ttd-switch__track" aria-hidden="true"></span>
                  </label>
                </td>
                <td class="ttd-cot-thao-tac">
                  ${sua ? `<div class="ttd-hanh-dong">
                    <button type="button" class="btn btn--sm" data-ttd-sua="${id}">Sửa</button>
                    <button type="button" class="btn btn--sm btn--halt" data-ttd-xoa="${id}">Xóa</button>
                  </div>` : '<span class="ttd-phu">—</span>'}
                </td>
              </tr>`;
            }).join("")}
          </tbody>
        </table>
      </div>`
    : '<p class="empty">Chưa có tin nhắn tự động nào. Bấm «+ Thêm tin nhắn» để tạo mới.</p>';
  ndBox.innerHTML = _ttdBannerHtml(!!r.ai_dang_bat, r.trong_gio) + bang;
}

/* ---------------- Khu vực 2: Mẫu trả lời nhanh ---------------- */

async function _taiKhuVucMauNhanh(el) {
  const nutBox = $("#mauNhanhHeadNut", el);
  const ndBox = $("#mauNhanhNoiDung", el);
  if (!nutBox || !ndBox) return;
  if (!_ttdDocMau()) {
    nutBox.innerHTML = "";
    ndBox.innerHTML = '<p class="empty">Bạn chưa có quyền xem Mẫu trả lời nhanh.</p>';
    return;
  }
  const sua = _ttdSuaMau();
  nutBox.innerHTML = sua
    ? '<button type="button" class="btn btn--sm btn--primary" data-mau-tao>+ Thêm mẫu</button>'
    : "";
  let r;
  try {
    r = await api("/tra-loi-nhanh");
  } catch (e) {
    ndBox.innerHTML = `<p class="empty">Không tải được mẫu trả lời nhanh: ${esc(e.message)}</p>`;
    return;
  }
  TTD.mau_ds = r.mau || [];
  if (!TTD.mau_ds.length) {
    ndBox.innerHTML = '<p class="empty">Chưa có mẫu trả lời nhanh nào.</p>';
    return;
  }
  ndBox.innerHTML = `<div class="bang-cuon">
    <table class="bang ttd-bang" id="mauNhanhDs" aria-label="Danh sách mẫu trả lời nhanh">
      <thead>
        <tr>
          <th class="ttd-cot-ma">Mã tắt</th>
          <th>Nội dung</th>
          <th class="ttd-cot-thao-tac">Thao tác</th>
        </tr>
      </thead>
      <tbody>
        ${TTD.mau_ds.map((m) => `<tr>
          <td class="ttd-cot-ma"><code>/${esc(m.ma_tat)}</code></td>
          <td class="ttd-noi-dung">${esc(m.noi_dung)}</td>
          <td class="ttd-cot-thao-tac">
            ${sua ? `<div class="ttd-hanh-dong">
              <button type="button" class="btn btn--sm" data-mau-sua="${esc(m.id)}">Sửa</button>
              <button type="button" class="btn btn--sm btn--halt" data-mau-xoa="${esc(m.id)}">Xóa</button>
            </div>` : '<span class="ttd-phu">—</span>'}
          </td>
        </tr>`).join("")}
      </tbody>
    </table>
  </div>`;
}

/* ---------------- Sự kiện trên trang ---------------- */

async function _bamTrangTin(el, ev) {
  const b = ev.target.closest(
    "[data-ttd-tao], [data-ttd-sua], [data-ttd-xoa], [data-ttd-mo-nhat-ky], "
    + "[data-mau-tao], [data-mau-sua], [data-mau-xoa]"
  );
  if (!b) return;
  if ("ttdMoNhatKy" in b.dataset) {
    await _moModalNhatKy();
    return;
  }
  if ("ttdTao" in b.dataset) {
    _moModalTin(el, null);
    return;
  }
  if (b.dataset.ttdSua) {
    const t = ((TTD.du_lieu && TTD.du_lieu.tin) || []).find((x) => x.id === b.dataset.ttdSua);
    if (t) _moModalTin(el, t);
    return;
  }
  if (b.dataset.ttdXoa) {
    const t = ((TTD.du_lieu && TTD.du_lieu.tin) || []).find((x) => x.id === b.dataset.ttdXoa);
    if (!t) return;
    const ok = await hoiHop({
      tieu_de: `Xóa «${t.ten}»?`,
      phu: "Nhật ký các lần đã gửi vẫn được giữ lại. Muốn tạm dừng thì gạt công tắc sang Tắt.",
      nut: "Xóa",
      nguy_hiem: true,
    });
    if (!ok) return;
    try {
      await api(`/tin-tu-dong/${t.id}`, { method: "DELETE" });
      toast("Đã xóa tin nhắn tự động.");
    } catch (e) { toast(e.message, true); }
    await _taiKhuVucTinTuDong(el);
    return;
  }
  if ("mauTao" in b.dataset) {
    _moModalMauNhanh(el, null);
    return;
  }
  if (b.dataset.mauSua) {
    const m = TTD.mau_ds.find((x) => x.id === b.dataset.mauSua);
    if (m) _moModalMauNhanh(el, m);
    return;
  }
  if (b.dataset.mauXoa) {
    const m = TTD.mau_ds.find((x) => x.id === b.dataset.mauXoa);
    if (!m) return;
    const ok = await hoiHop({
      tieu_de: `Xóa mẫu /${m.ma_tat}?`,
      phu: "Nhân viên sẽ không còn dùng được mã tắt này trong khung nhắn tin.",
      nut: "Xóa",
      nguy_hiem: true,
    });
    if (!ok) return;
    try {
      await api(`/tra-loi-nhanh/${m.id}`, { method: "DELETE" });
      toast("Đã xóa mẫu trả lời nhanh.");
    } catch (e) { toast(e.message, true); }
    await _taiKhuVucMauNhanh(el);
  }
}

async function _doiCongTacTin(el, ev) {
  const input = ev.target.closest("[data-ttd-bat]");
  if (!input) return;
  const id = input.dataset.ttdBat;
  const batMoi = !!input.checked;
  input.disabled = true;
  try {
    await api(`/tin-tu-dong/${id}/bat`, {
      method: "PATCH",
      body: JSON.stringify({ bat: batMoi }),
    });
    toast(batMoi ? "Đã bật tin nhắn tự động." : "Đã tắt tin nhắn tự động.");
  } catch (e) {
    toast(e.message, true);
  }
  await _taiKhuVucTinTuDong(el);
}

/* ---------------- Modal Thêm / Sửa Tin nhắn tự động ---------------- */

function _dongModalTheoId(id) {
  const m = document.getElementById(id);
  if (!m) return;
  if (typeof m._ttdCleanup === "function") {
    m._ttdCleanup();
    m._ttdCleanup = null;
  }
  m.remove();
}

function _ganDongModal(overlay, id) {
  const dong = () => _dongModalTheoId(id);
  overlay.addEventListener("click", (ev) => {
    if (ev.target === overlay) dong();
  });
  overlay.querySelectorAll("[data-ttd-modal-dong]").forEach((btn) => {
    btn.addEventListener("click", dong);
  });
  const onKey = (ev) => {
    if (ev.key === "Escape") {
      ev.stopImmediatePropagation();
      dong();
    }
  };
  document.addEventListener("keydown", onKey, true);
  overlay._ttdCleanup = () => document.removeEventListener("keydown", onKey, true);
}

function _moModalTin(el, t) {
  _dongModalTheoId("ttdModal");
  const meta = _ttdMeta();
  const kenhCo = [...new Set([...KENH_CHINH, ...((t && t.kenh) || [])])];
  const kenhDaChon = new Set((t && t.kenh) || []);
  const tatCaKenh = kenhDaChon.size === 0;
  const ngayChon = new Set(
    (t && t.ngay_trong_tuan && t.ngay_trong_tuan.length)
      ? t.ngay_trong_tuan
      : [0, 1, 2, 3, 4, 5, 6]
  );

  const overlay = document.createElement("div");
  overlay.id = "ttdModal";
  overlay.className = "cong cong--hop";
  overlay.setAttribute("role", "dialog");
  overlay.setAttribute("aria-modal", "true");
  overlay.setAttribute("aria-labelledby", "ttdModalTieu");
  overlay.innerHTML = `<form class="cong__form ttd-modal" id="ttdForm" novalidate>
    <div class="ttd-modal__dau">
      <h2 class="cong__ten" id="ttdModalTieu">${t ? `Chỉnh sửa «${esc(t.ten)}»` : "Thêm tin nhắn tự động"}</h2>
      <button type="button" class="btn btn--sm btn--ghost" data-ttd-modal-dong aria-label="Đóng hộp thoại">✕</button>
    </div>
    <div class="ttd-modal__than">
      <div class="ttd-grid-2">
        <label class="field">
          <span>Tên tin nhắn</span>
          <input name="ten" required maxlength="80" value="${esc(t ? t.ten : "")}" placeholder="Ví dụ: Chào khách mới">
        </label>
        <label class="field">
          <span>Loại tin nhắn</span>
          <select name="loai">
            ${meta.loai.map((l) => `<option value="${esc(l.ma)}"${(t ? t.loai : "chao_mung") === l.ma ? " selected" : ""}>${esc(l.ten)}</option>`).join("")}
          </select>
        </label>
      </div>

      <label class="field">
        <span>Nội dung tin nhắn <em class="hint">hệ thống chặn cụm cấm quảng cáo mỹ phẩm</em></span>
        <textarea name="noi_dung" rows="4" required maxlength="2000" placeholder="Nhập nội dung gửi tự động cho khách…">${esc(t ? t.noi_dung : "")}</textarea>
      </label>

      <div id="ttdKhoiTuKhoa" hidden>
        <label class="field">
          <span>Từ khóa kích hoạt <em class="hint">cách nhau bằng dấu phẩy, không phân biệt dấu</em></span>
          <input name="tu_khoa" value="${esc(t ? (t.tu_khoa || []).join(", ") : "")}" placeholder="phí ship, giao hàng, freeship">
        </label>
      </div>

      <div id="ttdKhoiSoPhut" hidden>
        <label class="field">
          <span>Số phút chờ trước khi gửi <em class="hint">1–1440 phút</em></span>
          <input name="so_phut" type="number" min="1" max="1440" value="${esc(t ? t.so_phut : 10)}">
        </label>
      </div>

      <div class="ttd-grid-2">
        <label class="field">
          <span>Đối tượng nhận</span>
          <select name="doi_tuong"></select>
        </label>
        <label class="field">
          <span>Tần suất gửi</span>
          <select name="tan_suat"></select>
        </label>
      </div>

      <div class="field">
        <span>Kênh áp dụng</span>
        <div class="ttd-kenh-luoi" id="ttdKenhLuoi">
          <label class="ttd-chip-check">
            <input type="checkbox" data-ttd-tat-ca-kenh ${tatCaKenh ? "checked" : ""}>
            <span>Tất cả kênh</span>
          </label>
          ${kenhCo.map((k) => `<label class="ttd-chip-check">
            <input type="checkbox" name="kenh" value="${esc(k)}" ${kenhDaChon.has(k) ? "checked" : ""}>
            <span>${esc(_ttdTenKenh(k))}</span>
          </label>`).join("")}
        </div>
      </div>

      <label class="field">
        <span>Thời gian trả lời</span>
        <select name="khung_gio"></select>
        <small class="hint" id="ttdKhungGhiChu"></small>
      </label>

      <div class="ttd-tuy-chinh" id="ttdTuyChinhBox" hidden>
        <div class="ttd-grid-2">
          <label class="field">
            <span>Giờ bắt đầu</span>
            <input type="time" name="gio_bat_dau" value="${esc((t && t.gio_bat_dau) || "22:00")}">
          </label>
          <label class="field">
            <span>Giờ kết thúc</span>
            <input type="time" name="gio_ket_thuc" value="${esc((t && t.gio_ket_thuc) || "07:00")}">
          </label>
        </div>
        <div class="field">
          <span>Các ngày trong tuần</span>
          <div class="ttd-ngay-luoi">
            ${TEN_THU_NGAN.map((ten, idx) => `<label class="ttd-ngay-nut">
              <input type="checkbox" name="ngay_trong_tuan" value="${idx}" ${ngayChon.has(idx) ? "checked" : ""}>
              <span>${ten}</span>
            </label>`).join("")}
          </div>
        </div>
        <p class="hint ttd-qua-dem" id="ttdQuaDemGhiChu" hidden></p>
      </div>

      <div class="ttd-bat-hang">
        <span class="ttd-bat-hang__nhan">Trạng thái hoạt động</span>
        <label class="ttd-switch">
          <input type="checkbox" role="switch" name="bat" ${(!t || t.bat) ? "checked" : ""}>
          <span class="ttd-switch__track" aria-hidden="true"></span>
          <span class="ttd-switch__chu" id="ttdBatChu">${(!t || t.bat) ? "Đang bật" : "Đang tắt"}</span>
        </label>
      </div>

      <p class="cong__loi" id="ttdModalLoi" role="alert"></p>
    </div>
    <div class="ttd-modal__chan">
      <button type="button" class="btn btn--sm" data-ttd-modal-dong>Hủy</button>
      <button type="submit" class="btn btn--sm btn--primary" id="ttdLuuNut">Lưu tin nhắn</button>
    </div>
  </form>`;

  document.body.appendChild(overlay);
  _ganDongModal(overlay, "ttdModal");

  const form = $("#ttdForm", overlay);
  const selLoai = form.elements.loai;
  const selDt = form.elements.doi_tuong;
  const selKg = form.elements.khung_gio;
  const selTs = form.elements.tan_suat;
  const tenDt = _ttdBangTen(meta.doi_tuong);
  const tenKg = _ttdBangTen(meta.khung_gio);
  const tenTs = _ttdBangTen(meta.tan_suat);

  function _napSelect(sel, maHop, bangTen, giaTriUutien) {
    const chon = maHop.includes(giaTriUutien) ? giaTriUutien : maHop[0];
    sel.innerHTML = maHop
      .map((ma) => `<option value="${esc(ma)}"${ma === chon ? " selected" : ""}>${esc(bangTen[ma] || ma)}</option>`)
      .join("");
  }

  function _capNhatQuaDem() {
    const bd = form.elements.gio_bat_dau.value;
    const kt = form.elements.gio_ket_thuc.value;
    const o = $("#ttdQuaDemGhiChu", overlay);
    if (!bd || !kt) { o.hidden = true; return; }
    if (bd === kt) {
      o.textContent = "Giờ bắt đầu và giờ kết thúc không được trùng nhau.";
      o.hidden = false;
    } else if (bd > kt) {
      o.textContent = `Khung giờ qua nửa đêm: từ ${bd} hôm nay đến ${kt} sáng hôm sau.`;
      o.hidden = false;
    } else {
      o.textContent = `Áp dụng trong ngày: từ ${bd} đến ${kt} (giờ Việt Nam UTC+7).`;
      o.hidden = false;
    }
  }

  function _capNhatTheoKhungGio() {
    const kg = selKg.value;
    $("#ttdTuyChinhBox", overlay).hidden = kg !== "tuy_chinh";
    const ghi = $("#ttdKhungGhiChu", overlay);
    if (kg === "ngoai_gio" || kg === "trong_gio") {
      ghi.textContent = "Sử dụng lịch làm việc hiện có tại Cấu hình chung → SLA & Giờ làm việc.";
    } else if (kg === "tuy_chinh") {
      ghi.textContent = "Chọn giờ bắt đầu, giờ kết thúc và ngày áp dụng (hỗ trợ khung giờ qua nửa đêm).";
    } else {
      ghi.textContent = "Kích hoạt ở mọi thời điểm khi thỏa điều kiện.";
    }
    if (kg === "tuy_chinh") _capNhatQuaDem();
  }

  function _capNhatTheoLoai(giuBanDau) {
    const loai = selLoai.value;
    $("#ttdKhoiTuKhoa", overlay).hidden = loai !== "tu_khoa";
    $("#ttdKhoiSoPhut", overlay).hidden = loai !== "vang_mat";
    _napSelect(
      selDt,
      meta.doi_tuong_theo_loai[loai] || ["tat_ca"],
      tenDt,
      giuBanDau && t ? t.doi_tuong : selDt.value,
    );
    _napSelect(
      selKg,
      meta.khung_gio_theo_loai[loai] || ["moi_luc"],
      tenKg,
      giuBanDau && t ? t.khung_gio : selKg.value,
    );
    _napSelect(
      selTs,
      meta.tan_suat_theo_loai[loai] || ["mot_lan_24h"],
      tenTs,
      giuBanDau && t ? t.tan_suat : selTs.value,
    );
    _capNhatTheoKhungGio();
  }

  _capNhatTheoLoai(true);
  selLoai.addEventListener("change", () => _capNhatTheoLoai(false));
  selKg.addEventListener("change", _capNhatTheoKhungGio);
  form.elements.gio_bat_dau.addEventListener("input", _capNhatQuaDem);
  form.elements.gio_ket_thuc.addEventListener("input", _capNhatQuaDem);
  form.elements.bat.addEventListener("change", () => {
    $("#ttdBatChu", overlay).textContent = form.elements.bat.checked ? "Đang bật" : "Đang tắt";
  });

  // Ràng buộc checkbox "Tất cả kênh" và các kênh lẻ.
  const kenhLuoi = $("#ttdKenhLuoi", overlay);
  const cbTatCa = $("[data-ttd-tat-ca-kenh]", overlay);
  kenhLuoi.addEventListener("change", (ev) => {
    const dsLe = [...kenhLuoi.querySelectorAll('input[name="kenh"]')];
    if (ev.target === cbTatCa) {
      if (cbTatCa.checked) dsLe.forEach((c) => { c.checked = false; });
    } else if (ev.target.name === "kenh") {
      cbTatCa.checked = !dsLe.some((c) => c.checked);
    }
  });

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const loiEl = $("#ttdModalLoi", overlay);
    loiEl.textContent = "";
    const loai = selLoai.value;
    const ten = form.elements.ten.value.trim();
    const noiDung = form.elements.noi_dung.value.trim();
    const bat = !!form.elements.bat.checked;
    const tuKhoa = String(form.elements.tu_khoa.value || "")
      .split(",").map((x) => x.trim()).filter(Boolean);
    const kenh = cbTatCa.checked
      ? []
      : [...kenhLuoi.querySelectorAll('input[name="kenh"]:checked')].map((c) => c.value);
    const khungGio = selKg.value;
    const ngay = [...overlay.querySelectorAll('input[name="ngay_trong_tuan"]:checked')]
      .map((c) => Number(c.value));

    if (!ten) { loiEl.textContent = "Vui lòng nhập tên tin nhắn."; return; }
    if (!noiDung) { loiEl.textContent = "Vui lòng nhập nội dung tin nhắn."; return; }
    if (loai === "tu_khoa" && bat && !tuKhoa.length) {
      loiEl.textContent = "Tin từ khóa đang bật cần ít nhất một từ khóa.";
      return;
    }
    if (khungGio === "tuy_chinh") {
      const bd = form.elements.gio_bat_dau.value;
      const kt = form.elements.gio_ket_thuc.value;
      if (!bd || !kt) { loiEl.textContent = "Vui lòng chọn giờ bắt đầu và giờ kết thúc."; return; }
      if (bd === kt) { loiEl.textContent = "Giờ bắt đầu và giờ kết thúc không được trùng nhau."; return; }
      if (!ngay.length) { loiEl.textContent = "Vui lòng chọn ít nhất một ngày trong tuần."; return; }
    }

    const body = {
      loai,
      ten,
      noi_dung: noiDung,
      bat,
      thu_tu: t ? t.thu_tu : null,
      tu_khoa: loai === "tu_khoa" ? tuKhoa : [],
      kenh,
      doi_tuong: selDt.value,
      khung_gio: khungGio,
      gio_bat_dau: khungGio === "tuy_chinh" ? form.elements.gio_bat_dau.value : null,
      gio_ket_thuc: khungGio === "tuy_chinh" ? form.elements.gio_ket_thuc.value : null,
      ngay_trong_tuan: khungGio === "tuy_chinh" ? ngay : [],
      tan_suat: selTs.value,
      so_phut: loai === "vang_mat" ? Number(form.elements.so_phut.value || 10) : 10,
    };

    const nut = $("#ttdLuuNut", overlay);
    nut.disabled = true;
    try {
      await api(t ? `/tin-tu-dong/${t.id}` : "/tin-tu-dong", {
        method: t ? "PUT" : "POST",
        body: JSON.stringify(body),
      });
      _dongModalTheoId("ttdModal");
      toast(t ? "Đã cập nhật tin nhắn tự động." : "Đã thêm tin nhắn tự động.");
      await _taiKhuVucTinTuDong(el);
    } catch (e) {
      loiEl.textContent = e.message;
      nut.disabled = false;
    }
  });

  setTimeout(() => form.elements.ten.focus(), 0);
}

/* ---------------- Modal Nhật ký gửi tin ---------------- */

async function _moModalNhatKy() {
  _dongModalTheoId("ttdNhatKyModal");
  TTD.nhat_ky_loc = "";
  const overlay = document.createElement("div");
  overlay.id = "ttdNhatKyModal";
  overlay.className = "cong cong--hop";
  overlay.setAttribute("role", "dialog");
  overlay.setAttribute("aria-modal", "true");
  overlay.setAttribute("aria-labelledby", "ttdNhatKyTieu");
  overlay.innerHTML = `<div class="cong__form ttd-modal ttd-modal--rong">
    <div class="ttd-modal__dau">
      <h2 class="cong__ten" id="ttdNhatKyTieu">Nhật ký gửi tin nhắn tự động</h2>
      <button type="button" class="btn btn--sm btn--ghost" data-ttd-modal-dong aria-label="Đóng nhật ký">✕</button>
    </div>
    <div class="ttd-nk-thanh">
      <div class="chips" role="group" aria-label="Lọc trạng thái nhật ký">
        <button type="button" class="chip is-on" data-ttd-nk-loc="">Tất cả</button>
        <button type="button" class="chip" data-ttd-nk-loc="da_gui">Đã gửi</button>
        <button type="button" class="chip" data-ttd-nk-loc="bo_qua">Bỏ qua</button>
        <button type="button" class="chip" data-ttd-nk-loc="hong">Lỗi</button>
      </div>
    </div>
    <div class="ttd-modal__than" id="ttdNhatKyNoiDung">
      <p class="empty">Đang tải nhật ký…</p>
    </div>
    <div class="ttd-modal__chan">
      <button type="button" class="btn btn--sm" data-ttd-modal-dong>Đóng</button>
    </div>
  </div>`;
  document.body.appendChild(overlay);
  _ganDongModal(overlay, "ttdNhatKyModal");

  overlay.addEventListener("click", async (ev) => {
    const nut = ev.target.closest("[data-ttd-nk-loc]");
    if (!nut) return;
    TTD.nhat_ky_loc = nut.dataset.ttdNkLoc || "";
    overlay.querySelectorAll("[data-ttd-nk-loc]").forEach((c) => {
      c.classList.toggle("is-on", c === nut);
    });
    await _taiNhatKyTrongModal(overlay);
  });

  await _taiNhatKyTrongModal(overlay);
}

async function _taiNhatKyTrongModal(overlay) {
  const box = $("#ttdNhatKyNoiDung", overlay);
  if (!box) return;
  box.innerHTML = '<p class="empty">Đang tải…</p>';
  const q = TTD.nhat_ky_loc ? `&ket_qua=${encodeURIComponent(TTD.nhat_ky_loc)}` : "";
  let r;
  try {
    r = await api(`/tin-tu-dong/lan-gui?gioi_han=50${q}`);
  } catch (e) {
    box.innerHTML = `<p class="empty">${esc(e.message)}</p>`;
    return;
  }
  const NHAN = { da_gui: "Đã gửi", bo_qua: "Bỏ qua", hong: "Lỗi" };
  const LOP = { da_gui: "pill--auto", bo_qua: "pill--plain", hong: "pill--halt" };
  const ds = r.lan_gui || [];
  if (!ds.length) {
    box.innerHTML = '<p class="empty">Chưa có bản ghi nhật ký phù hợp.</p>';
    return;
  }
  box.innerHTML = `<div class="bang-cuon">
    <table class="bang ttd-bang" aria-label="Nhật ký gửi tin nhắn tự động">
      <thead>
        <tr>
          <th>Thời gian</th>
          <th>Tin nhắn</th>
          <th>Khách hàng</th>
          <th>Kết quả</th>
          <th>Ghi chú / Lý do</th>
        </tr>
      </thead>
      <tbody>
        ${ds.map((l) => `<tr>
          <td class="ttd-nk-gio">${esc(clock(l.luc))}</td>
          <td>${esc(l.ten_tin || l.ten_loai)}</td>
          <td>${esc(l.customer_name || "Khách")}</td>
          <td><span class="pill ${LOP[l.ket_qua] || "pill--plain"}">${esc(NHAN[l.ket_qua] || l.ket_qua)}</span></td>
          <td>${esc(l.ly_do || "—")}</td>
        </tr>`).join("")}
      </tbody>
    </table>
  </div>`;
}

/* ---------------- Modal Thêm / Sửa Mẫu trả lời nhanh ---------------- */

function _moModalMauNhanh(el, m) {
  _dongModalTheoId("mauNhanhModal");
  const overlay = document.createElement("div");
  overlay.id = "mauNhanhModal";
  overlay.className = "cong cong--hop";
  overlay.setAttribute("role", "dialog");
  overlay.setAttribute("aria-modal", "true");
  overlay.setAttribute("aria-labelledby", "mauNhanhModalTieu");
  overlay.innerHTML = `<form class="cong__form ttd-modal ttd-modal--gon" id="mauNhanhModalForm" novalidate>
    <div class="ttd-modal__dau">
      <h2 class="cong__ten" id="mauNhanhModalTieu">${m ? `Chỉnh sửa mẫu /${esc(m.ma_tat)}` : "Thêm mẫu trả lời nhanh"}</h2>
      <button type="button" class="btn btn--sm btn--ghost" data-ttd-modal-dong aria-label="Đóng hộp thoại">✕</button>
    </div>
    <div class="ttd-modal__than">
      <label class="field">
        <span>Mã tắt <em class="hint">chữ thường không dấu, số, gạch ngang hoặc gạch dưới</em></span>
        <div class="ttd-ma-nhap">
          <span class="ttd-ma-nhap__tien-to" aria-hidden="true">/</span>
          <input name="ma_tat" maxlength="32" pattern="[a-z0-9_\\-]{1,32}" required
            autocomplete="off" value="${esc(m ? m.ma_tat : "")}" placeholder="ship">
        </div>
      </label>
      <label class="field">
        <span>Nội dung <em class="hint">hệ thống chặn cụm cấm quảng cáo mỹ phẩm</em></span>
        <textarea name="noi_dung" rows="4" maxlength="2000" required
          placeholder="Dạ shop giao toàn quốc, phí ship 30.000đ ạ.">${esc(m ? m.noi_dung : "")}</textarea>
      </label>
      <p class="cong__loi" id="mauNhanhModalLoi" role="alert"></p>
    </div>
    <div class="ttd-modal__chan">
      <button type="button" class="btn btn--sm" data-ttd-modal-dong>Hủy</button>
      <button type="submit" class="btn btn--sm btn--primary" id="mauNhanhLuuNut">Lưu mẫu</button>
    </div>
  </form>`;

  document.body.appendChild(overlay);
  _ganDongModal(overlay, "mauNhanhModal");

  const form = $("#mauNhanhModalForm", overlay);
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const loiEl = $("#mauNhanhModalLoi", overlay);
    loiEl.textContent = "";
    const ma = form.elements.ma_tat.value.trim().toLowerCase();
    const nd = form.elements.noi_dung.value.trim();
    if (!ma) { loiEl.textContent = "Vui lòng nhập mã tắt."; return; }
    if (!nd) { loiEl.textContent = "Vui lòng nhập nội dung mẫu."; return; }
    const nut = $("#mauNhanhLuuNut", overlay);
    nut.disabled = true;
    try {
      await api(m ? `/tra-loi-nhanh/${m.id}` : "/tra-loi-nhanh", {
        method: m ? "PUT" : "POST",
        body: JSON.stringify({ ma_tat: ma, noi_dung: nd }),
      });
      _dongModalTheoId("mauNhanhModal");
      toast(m ? "Đã cập nhật mẫu trả lời nhanh." : "Đã thêm mẫu trả lời nhanh.");
      await _taiKhuVucMauNhanh(el);
    } catch (e) {
      loiEl.textContent = e.message;
      nut.disabled = false;
    }
  });

  setTimeout(() => form.elements.ma_tat.focus(), 0);
}

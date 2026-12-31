/* ---------------- kết nối kênh ----------------
 *
 * Tách khỏi 10-vong-lam-moi.js (quá 1000 dòng). Dùng hàm của tệp ấy —
 * quetQR, veFormKenh, lyDoKetNoi, goc_cong_khai — nên đứng SAU nó khi đóng gói.
 */

/* =====================================================================
 * KẾT NỐI KÊNH: tình trạng (hàng đợi cần xử lý) → điều kiện chung → nối
 * kênh mới → danh sách tài khoản (18a-ket-noi-tai-khoan.js).
 *
 * Luật trạng thái nằm ở MÁY CHỦ (agent/omnichannel/suc_khoe_kenh.py),
 * không ở đây: giao diện chỉ vẽ. Hai nơi cùng giữ luật là hai nơi lệch nhau.
 * ===================================================================== */
const KN_NUT = {
  dang_nhap_meta: "Đăng nhập Facebook",
  quet_qr: "Quét QR",
  doi_token: "Dán bot token mới",
  doi_token_whatsapp: "Dán lại access token",
  xac_minh: "Xác minh lại",
  nhan_tin: "Bật nhận tin",
  nhan_thu: "Kiểm lại",
  bat_lai: "Bật lại",
};

/* Chỉ gán innerHTML khi nội dung ĐỔI: vòng làm mới 6 giây dựng lại mà
 * không đổi gì là đóng `<details>` người dùng vừa mở và cướp tiêu điểm. */
function knVe(o, html) {
  if (!o || o._knHtml === html) return;
  o._knHtml = html;
  o.innerHTML = html;
}

/* Những tài khoản CẦN NGƯỜI làm gì đó. Tạm ngắt là người ta chủ động — không
 * cần xử lý; tài khoản adapter cũ đã gỡ cũng không báo sự cố; hoạt động mà có
 * cảnh báo (token sắp hết, chưa thấy tin nào về) thì có. */
function knCanXuLy(k) {
  if (typeof ADAPTER_KENH_CU !== "undefined" && ADAPTER_KENH_CU.has(String(k.channel || "").toLowerCase())) {
    return false;
  }
  return ["loi", "can_xac_thuc", "chua_ket_noi"].includes(k.trang_thai) || Boolean(k.canh_bao);
}

/* Nhãn mặc định theo màu. Máy chủ gửi `nhan` riêng khi màu không đủ nói: một
 * mục ĐÃ nhập đủ nhưng chưa kiểm cũng màu vàng, mà gọi nó là "Chưa cấu hình"
 * là bảo người ta đi nhập lại thứ đã nhập. */
const KN_DK_NHAN = { xanh: "Sẵn sàng", vang: "Chưa cấu hình", do: "Cần kiểm tra" };

function knVeThietLapNenTang(dieuKien) {
  const ds = dieuKien || [];
  const dat = ds.filter((k) => k.muc === "xanh").length;
  const dongHtml = ds.map((k) => `<div class="kn-dk">
      <span class="kn-cham kn-cham--${esc(k.muc)}" aria-hidden="true"></span>
      <span class="kn-dk__ten"><b>${esc(k.ten)}</b>
        <span class="tag tag--${k.muc === "xanh" ? "auto" : (k.muc === "do" ? "halt" : "assist")}">${esc(k.nhan || KN_DK_NHAN[k.muc] || k.muc)}</span></span>
      <span class="kn-dk__viec">${esc(k.viec)}</span>
    </div>`).join("");
  const tip = `<span class="sla-tip-boc">
    <button type="button" class="sla-goi-y" data-sla-tip aria-expanded="false" aria-label="Giải thích Thiết lập nền tảng">?</button>
    <span class="sla-tip" role="tooltip">
      <span class="sla-tip__y">Cấu hình địa chỉ công khai và ứng dụng Meta / Zalo OA dùng cho đăng nhập OAuth và nhận webhook.</span>
      <span class="sla-tip__y">Dữ liệu ưu tiên lưu mã hóa trong CSDL và tự đồng bộ cho mọi tiến trình; mặc định máy chủ chỉ là nguồn dự phòng.</span>
    </span>
  </span>`;
  return `<details class="kn-tlnt" data-kn-mo="dieukien"${knMo("dieukien", false)}>
    <summary class="panel__head kntt-dau-panel">
      <span class="kntt-dau-panel__trai">Thiết lập nền tảng ${tip}</span>
      <span class="tag ${dat === ds.length && ds.length ? "tag--auto" : "tag--assist"}" id="kn-tlnt-dem">${dat}/${ds.length} sẵn sàng</span>
    </summary>
    <div class="kn-tlnt__forms" id="kn-tlnt-forms" hidden></div>
    <div class="kn-tlnt__ds" id="kn-tlnt-doc">${dongHtml}</div>
  </details>`;
}

/* Cập nhật phần tóm tắt/chỉ-đọc theo vòng làm mới 6 giây mà KHÔNG dựng lại
 * `#kn-tlnt-forms` (ô quản trị viên đang nhập không bị xoá mất khi làm mới). */
function knCapNhatThietLapNenTang(dieuKien) {
  const hop = $("#kn-dieukien");
  if (!hop) return;
  const ds = dieuKien || [];
  if (!hop.querySelector(".kn-tlnt")) {
    hop.innerHTML = knVeThietLapNenTang(ds);
    return;
  }
  const dat = ds.filter((k) => k.muc === "xanh").length;
  const dem = $("#kn-tlnt-dem");
  if (dem) {
    dem.textContent = `${dat}/${ds.length} sẵn sàng`;
    dem.className = `tag ${dat === ds.length && ds.length ? "tag--auto" : "tag--assist"}`;
  }
  const dongHtml = ds.map((k) => `<div class="kn-dk">
      <span class="kn-cham kn-cham--${esc(k.muc)}" aria-hidden="true"></span>
      <span class="kn-dk__ten"><b>${esc(k.ten)}</b>
        <span class="tag tag--${k.muc === "xanh" ? "auto" : (k.muc === "do" ? "halt" : "assist")}">${esc(k.nhan || KN_DK_NHAN[k.muc] || k.muc)}</span></span>
      <span class="kn-dk__viec">${esc(k.viec)}</span>
    </div>`).join("");
  knVe($("#kn-tlnt-doc"), dongHtml);
}

async function loadSucKhoeKenh() {
  let d;
  const panelCan = $("#kn-suckhoe-panel");
  try {
    d = await api("/channel-accounts/suc-khoe-tong");
  } catch (e) {
    if (panelCan) panelCan.hidden = false;
    knVe($("#kn-suckhoe"), `<p class="empty">Không tải được tình trạng kết nối: ${esc(e.message)}</p>`);
    return;
  }
  if (typeof d.dia_chi_cong_khai === "string") PUBLIC_BASE = d.dia_chi_cong_khai;
  state.knDangNhap = d.dang_nhap || {};
  /* Kênh nào đang dùng ứng dụng của nhà cung cấp dịch vụ (qua cổng nền tảng). */
  state.knQuaCong = d.qua_cong || {};
  state.knNhanTT = d.nhan_trang_thai || {};
  state.knSucKhoe = Object.fromEntries(d.kenh.map((k) => [k.id, k]));
  state.knDieuKien = d.dieu_kien || [];

  /* Thiết lập nền tảng (KN-01 / KN-02.2): cập nhật trạng thái sẵn sàng mà giữ nguyên form đang nhập. */
  knCapNhatThietLapNenTang(state.knDieuKien);

  const canXuLy = d.kenh.filter(knCanXuLy);
  const demEl = $("#kn-dem");
  if (demEl) demEl.textContent = canXuLy.length ? `${canXuLy.length} tài khoản` : "";
  const nav = $("#kn-nav-dem");
  if (nav) { nav.textContent = canXuLy.length ? String(canXuLy.length) : ""; nav.hidden = !canXuLy.length; }

  /* Chỉ hiển thị khối "Cần xử lý" khi thật sự có tài khoản cần quản trị viên xử lý (KN-01). */
  if (panelCan) panelCan.hidden = !canXuLy.length;
  knVe($("#kn-suckhoe"), canXuLy.map((k) => `<div class="kn-dong knh-can">
    <span class="knh-tt knh-tt--${esc(k.canh_bao || (k.trang_thai === "loi" && k.muc === "vang") ? "canh-bao" : k.trang_thai)}">${esc(k.canh_bao ? "Cần để ý" : k.nhan_trang_thai)}</span>
    <span><b>${esc(k.display_name)}</b><small>${esc(CHANNEL_LABEL[k.channel] || k.channel)}</small></span>
    <span>${esc(knViecDeDoc(k) || (k.giai_thich && k.giai_thich.tieu_de) || k.viec)}<small>${k.tin_vao_gan_nhat
      ? "Tin khách gần nhất: " + esc(clock(k.tin_vao_gan_nhat)) : "Chưa có tin khách nào"}${
      k.token_con_ngay != null ? ` · quyền Meta còn ${Math.max(0, Math.floor(k.token_con_ngay))} ngày` : ""}</small></span>
    <span class="knh-can__nut">${k.hanh_dong && KN_NUT[k.hanh_dong]
      ? `<button type="button" class="btn btn--sm${k.muc === "do" ? " btn--primary" : ""}"
           data-kn-lam="${esc(k.hanh_dong)}" data-kn-id="${esc(k.id)}">${esc(KN_NUT[k.hanh_dong])}</button>` : ""}
      <button type="button" class="btn btn--sm btn--ghost" data-kn-den="${esc(k.id)}">Xem</button></span>
  </div>`).join(""));

  if (typeof knCapNhatTomTatBang === "function" && Array.isArray(state.knTaiKhoan)) {
    knCapNhatTomTatBang(state.knTaiKhoan);
  }
  if (typeof knChiTietDangMo === "function" && knChiTietDangMo()) {
    knVeLaiChiTiet();
  }
  if ($("#knThemHop") && !$("#knThemHop").classList.contains("is-off")) {
    knLamMoiHopThem();
  }
}

/* Đưa tới đúng tài khoản và mở cửa sổ Chi tiết & Quản lý tài khoản. */
function knDenTaiKhoan(id) {
  knChonPhan("kenh");
  if (typeof knMoChiTietTaiKhoan === "function") {
    knMoChiTietTaiKhoan(id);
    return;
  }
  const dong = document.getElementById("kn-tk-" + id);
  if (dong) dong.scrollIntoView({ behavior: "smooth", block: "center" });
}

$("#kn-suckhoe")?.addEventListener("click", async (e) => {
  const den = e.target.closest("[data-kn-den]");
  if (den) { knDenTaiKhoan(den.dataset.knDen); return; }
  const b = e.target.closest("[data-kn-lam]");
  if (b) await knLam(b);
});

/* Nút chính theo sức khoẻ — dùng chung cho hàng đợi "Cần xử lý" và dòng tài
 * khoản (18a-ket-noi-tai-khoan.js), để hai chỗ không bao giờ làm hai việc khác
 * nhau cho cùng một nhãn nút. */
async function knLam(b) {
  const id = b.dataset.knId, lam = b.dataset.knLam;
  b.disabled = true;
  try {
    if (lam === "dang_nhap_meta") {
      /* Gọi thẳng, KHÔNG await gì trước: cửa sổ đăng nhập phải mở ngay trong
       * cú bấm này (xem `knBatDauOAuth`). */
      const kq = await knBatDauOAuth("meta");
      if (!kq.ok) toast(kq.tin, true);
      return;
    }
    if (lam === "quet_qr") { await quetQR(id); return; }
    if (lam === "doi_token") { await knDoiTokenTelegram(id); return; }
    if (lam === "doi_token_whatsapp") { await knDoiKhoaWhatsApp(id); return; }
    if (lam === "nhan_thu") {
      toast("Dùng một tài khoản cá nhân nhắn một tin vào kênh này, đợi vài giây rồi bấm lại. "
        + "Vẫn chưa thấy tin thì địa chỉ webhook khai bên hãng chưa đúng.");
      await loadSucKhoeKenh();
      return;
    }
    if (lam === "bat_lai") {
      await api(`/channel-accounts/${id}/enable`, { method: "POST" });
      toast("Đã bật lại kênh.");
    } else if (lam === "nhan_tin") {
      const r = await api(`/channel-accounts/${id}/dang-ky-webhook`, { method: "POST" });
      toast(r && r.ok === false ? "Chưa bật được nhận tin: " + (r.ly_do || "") : "Đã bật nhận tin.", r && r.ok === false);
    } else if (lam === "xac_minh") {
      const kq = await api(`/channel-accounts/${id}/verify`, { method: "POST" });
      /* `/verify` trả 200 kèm `{ok:false}` khi hãng từ chối — đọc `ok`,
         không thì báo xanh giả. */
      toast(kq && kq.ok ? "Đã xác minh xong." : "Chưa xác minh được: " + lyDoKetNoi(kq || {}), !(kq && kq.ok));
    }
    await loadSucKhoeKenh();
    await loadKetNoi();
  } catch (err) {
    toast(err.message, true);
  } finally {
    b.disabled = false;
  }
}

/* ---------------- ba khu vực của tab ----------------
 *
 * Tab từng là MỘT trang dọc hơn 2.500px: điều kiện chung, nối kênh, sức khoẻ,
 * lưới tài khoản, checklist, rồi ERPNext/GHN/GHTK, rồi plugin kênh, rồi lịch
 * sử ở tận đáy (UX-08-01). Kênh nói chuyện với KHÁCH và hệ thống ngoài của
 * CỬA HÀNG là hai việc của hai lúc khác nhau (MD-UX-20-01) — tách thành khu
 * vực riêng, mỗi lúc chỉ hiện một.
 *
 * Phần tử thuộc khu vực nào khai bằng `data-kn-thuoc`; khối mô-đun gắn vào
 * (22-ket-noi-tich-hop.js) cũng tự khai, nên một hàm ẩn/hiện được hết. */
const KN_PHAN = ["kenh", "tich-hop", "lich-su"];

function knChonPhan(phan) {
  const tab = $("#cc-ket-noi");
  if (!tab || !KN_PHAN.includes(phan)) return;
  state.knPhan = phan;
  $$("[data-kn-phan-nut]", tab).forEach((b) => {
    const on = b.dataset.knPhanNut === phan;
    b.classList.toggle("is-on", on);
    b.setAttribute("aria-selected", on ? "true" : "false");
    b.tabIndex = on ? 0 : -1;
  });
  $$("[data-kn-thuoc]", tab).forEach((o) => { o.hidden = o.dataset.knThuoc !== phan; });
  // Nhớ khu vực theo từng người xem — tiện, không phải dữ liệu.
  try { localStorage.setItem("kn.phan", phan); } catch { /* chế độ riêng tư: bỏ qua */ }
  if (phan === "lich-su" && typeof knLsMo === "function") knLsMo();
}

$(".kn-phan-nav")?.addEventListener("click", (e) => {
  const b = e.target.closest("[data-kn-phan-nut]");
  if (b) knChonPhan(b.dataset.knPhanNut);
});
// Phím mũi tên giữa các khu vực, như thanh tab chuẩn (role="tablist").
$(".kn-phan-nav")?.addEventListener("keydown", (e) => {
  if (!["ArrowLeft", "ArrowRight"].includes(e.key)) return;
  const i = KN_PHAN.indexOf(state.knPhan || "kenh");
  const moi = KN_PHAN[(i + (e.key === "ArrowRight" ? 1 : KN_PHAN.length - 1)) % KN_PHAN.length];
  knChonPhan(moi);
  $(`[data-kn-phan-nut="${moi}"]`)?.focus();
});
{
  let nho = "kenh";
  try { nho = localStorage.getItem("kn.phan") || "kenh"; } catch { /* không có bộ nhớ: mặc định */ }
  knChonPhan(KN_PHAN.includes(nho) ? nho : "kenh");
}

/* ---------------- Cửa sổ "+ Thêm tài khoản" — trình hướng dẫn hai bước (KN-01) ----------------
 * Bước 1 chọn kênh, bước 2 làm theo hướng dẫn NGAY TRONG cửa sổ ấy.
 *
 * Bản trước: chọn thẻ → bấm "Tiếp tục" → mỗi kênh mở thêm một hộp khác, riêng
 * WhatsApp rơi xuống form sáu ô dùng chung ở cuối trang. Ba chỗ làm người mới
 * bỏ dở, đều đo được trên chính màn hình ấy:
 *   - bảy thẻ ngang hàng, không nói kênh nào hai phút là xong, kênh nào phải
 *     chờ nền tảng duyệt — người ta chọn Facebook trước rồi kẹt ở đó.
 *   - thiếu điều kiện thì chỉ có dòng chữ đỏ và nút bị mờ: ngõ cụt.
 *   - nối hỏng (dán nhầm token) là hộp đóng, mất hết thứ vừa gõ, và tài khoản
 *     hỏng đã kịp nằm lại trong danh sách — sửa xong thành hai tài khoản.
 */

/* Ô nhập bot token dùng chung cho nối mới và dán token mới. */
const KN_O_TOKEN_TELEGRAM = {
  name: "bot_token", label: "Bot token", type: "password", required: true, maxlength: 200,
  placeholder: "123456789:AA…",
  hint: "Mở Telegram → nhắn @BotFather → /newbot (bot mới) hoặc /mybots → API Token (bot đã có)",
};

/* Mọi ô mà bước 2 có thể hỏi. Mỗi kênh chỉ khai TÊN các ô nó cần, nên một
 * kênh không bao giờ hiện ô của kênh khác (form cũ có ô nhãn "Refresh token /
 * sidecar secret / widget secret" cho cả sáu kênh). */
const KN_O_NHAP = {
  ten: { name: "ten", label: "Tên gợi nhớ", required: true, maxlength: 120 },
  bot_token: KN_O_TOKEN_TELEGRAM,
  web: { name: "web", label: "Địa chỉ website", required: true, placeholder: "https://tencuahang.vn",
    hint: "Trang chủ là đủ. Khung chat chỉ mở được trên đúng website này." },
  external_account_id: { name: "external_account_id", label: "Phone number ID", required: true,
    maxlength: 240,
    hint: "Meta App Dashboard → WhatsApp → API Setup → Phone number ID (không phải số điện thoại)" },
  access_token: { name: "access_token", label: "Access token", type: "password", required: true,
    hint: "Cùng trang API Setup. Token tạm thời chỉ sống khoảng một ngày — dùng token của System User để khỏi dán lại." },
  app_secret: { name: "app_secret", label: "App secret", type: "password", required: true,
    hint: "Meta App Dashboard → App settings → Basic → App secret" },
  /* Máy sinh sẵn: bắt người tự nghĩ ra một chuỗi bí mật là nhận về "123456". */
  verify_token: { name: "verify_token", label: "Verify token", required: true, maxlength: 120,
    value: () => knBiMat().slice(0, 32),
    hint: "Hệ thống đã sinh sẵn. Sau khi lưu, dán đúng chuỗi này vào ô Verify token khi khai webhook bên Meta." },
};

const KN_NHOM_NEN_TANG = [
  { ma: "ngay", ten: "Nối ngay", phu: "Khoảng hai phút, không chờ ai duyệt." },
  { ma: "thiet_lap", ten: "Cần thiết lập trước",
    phu: "Cần ứng dụng nhà phát triển của nền tảng và một địa chỉ công khai." },
];

const KN_NEN_TANG_THEM = [
  /* Kênh duy nhất nối xong trong một phút mà không phụ thuộc ai: không xét
   * duyệt ứng dụng, không cần địa chỉ công khai (hệ thống tự kéo tin về). */
  { ma: "telegram", ten: "Telegram", nhom: "ngay", nut: "Nối bot", ten_san: "Telegram CSKH",
    phuong_thuc: "Dán bot token lấy từ @BotFather",
    truong: ["ten", "bot_token"],
    buoc: ["Mở Telegram, nhắn @BotFather lệnh /newbot rồi đặt tên cho bot.",
      "Sao chép chuỗi token BotFather trả về (dạng 123456789:AA…).",
      "Dán vào ô dưới rồi bấm Nối bot. Khách nhắn cho bot là tin vào hộp thư ngay."] },
  { ma: "webchat", ten: "Web chat", nhom: "ngay", nut: "Tạo kênh và lấy mã nhúng", ten_san: "Chat website",
    phuong_thuc: "Nhập địa chỉ website, nhận một dòng mã nhúng",
    truong: ["ten", "web"],
    buoc: ["Nhập địa chỉ website của cửa hàng.",
      "Bấm nút bên dưới — hệ thống trả về một dòng mã nhúng.",
      "Dán dòng mã ấy vào cuối trang web, ngay trước thẻ đóng body."] },
  { ma: "zalo_personal", ten: "Zalo cá nhân", nhom: "ngay", nut: "Tạo và quét QR",
    ten_mau: "Zalo shop — Lan", phuong_thuc: "Quét mã QR bằng ứng dụng Zalo",
    luu_y: "Kênh không chính thức — Zalo có thể hạn chế tài khoản. Kênh bền lâu dài là Zalo OA.",
    truong: ["ten"],
    buoc: ["Đặt tên gợi nhớ cho nick Zalo này.",
      "Bấm Tạo và quét QR — mã QR hiện ra.",
      "Mở Zalo trên điện thoại, quét mã rồi xác nhận đăng nhập."] },
  { ma: "facebook", ten: "Facebook", nhom: "thiet_lap", nut: "Đăng nhập Facebook",
    phuong_thuc: "Đăng nhập Facebook, chọn Trang", can: "meta", can_cong_khai: true,
    buoc: ["Bấm Đăng nhập Facebook — một cửa sổ Facebook mở ra.",
      "Đăng nhập bằng tài khoản đang quản trị Trang, chọn Trang muốn nối và đồng ý các quyền.",
      "Cửa sổ tự đóng, Trang hiện trong danh sách tài khoản."] },
  { ma: "instagram", ten: "Instagram", nhom: "thiet_lap", nut: "Đăng nhập Facebook",
    phuong_thuc: "Đăng nhập Facebook, chọn Trang liên kết Instagram Business",
    can: "meta", can_cong_khai: true,
    buoc: ["Tài khoản Instagram phải là loại Business và đã liên kết với một Trang Facebook.",
      "Bấm Đăng nhập Facebook, chọn đúng Trang đang liên kết với Instagram ấy.",
      "Cửa sổ tự đóng, Instagram hiện trong danh sách tài khoản."] },
  { ma: "zalo_oa", ten: "Zalo OA", nhom: "thiet_lap", nut: "Cấp quyền Zalo OA",
    phuong_thuc: "Đăng nhập và cấp quyền qua Zalo", can: "zalo_oa", can_cong_khai: true,
    buoc: ["Bấm Cấp quyền Zalo OA — trang cấp quyền của Zalo mở ra.",
      "Đăng nhập bằng tài khoản quản trị OA rồi đồng ý cấp quyền.",
      "Quay lại đây, OA hiện trong danh sách tài khoản."] },
  { ma: "whatsapp", ten: "WhatsApp", nhom: "thiet_lap", nut: "Lưu và kiểm tra", ten_san: "WhatsApp CSKH",
    phuong_thuc: "Nhập Phone number ID và Access token từ Meta", can_cong_khai: true,
    truong: ["ten", "external_account_id", "access_token", "app_secret", "verify_token"],
    buoc: ["Mở Meta App Dashboard → WhatsApp → API Setup, lấy Phone number ID và Access token.",
      "Lấy App secret ở App settings → Basic.",
      "Điền các ô dưới rồi bấm Lưu và kiểm tra.",
      "Khai webhook bên Meta bằng địa chỉ và Verify token hiện ra sau khi lưu."] },
];

let knNenTangChon = "";
/* Tài khoản bước 2 vừa tạo mà CHƯA xác minh được. Lần bấm sau sửa khoá của
 * chính nó thay vì tạo thêm một tài khoản nữa. */
let knNoiDo = "";
/* Kênh của tài khoản đang dở: quay lại bước 1 rồi chọn LẠI đúng kênh ấy thì
 * vẫn sửa chính nó, không tạo thêm một tài khoản hỏng nằm cạnh. */
let knNoiDoKenh = "";
/* Dấu của bước 2 đang hiện (kênh + điều kiện lúc vẽ) — xem `knLamMoiHopThem`. */
let knBuoc2DaVe = "";

function knKiemDieuKienNenTang(ma) {
  const p = KN_NEN_TANG_THEM.find((x) => x.ma === ma);
  if (!p) return { chan: [], luuY: [], quaCong: false, mayChu: false };
  /* Ứng dụng của nhà cung cấp dịch vụ: chủ cửa hàng không tạo ứng dụng, không
   * khai webhook, không chờ ai duyệt — chỉ đăng nhập. */
  const quaCong = Boolean(p.can && (state.knQuaCong || {})[p.can]);
  const dn = state.knDangNhap || {};
  const dk = state.knDieuKien || [];
  const chan = [];
  const luuY = [];
  if (p.can === "meta" && dn.meta === false) {
    const m = dk.find((x) => /meta/i.test(x.ten || ""));
    chan.push((m && m.viec) || "Chưa khai META_APP_ID / META_APP_SECRET trong Thiết lập nền tảng (hoặc mặc định máy chủ) — chưa thể kết nối bằng đăng nhập Facebook.");
  }
  if (p.can === "zalo_oa" && dn.zalo_oa === false) {
    const z = dk.find((x) => /zalo oa/i.test(x.ten || ""));
    chan.push((z && z.viec) || "Chưa khai ZALO_OA_APP_ID / ZALO_OA_SECRET_KEY trong Thiết lập nền tảng (hoặc mặc định máy chủ) — chưa thể cấp quyền Zalo OA.");
  }
  /* Điều kiện chặn do MÁY CHỦ khai: `chan` là những kênh nó CHẮC CHẮN sẽ từ
   * chối. Máy chủ là nơi từ chối nên nó là nơi biết chắc; giao diện tự đoán
   * thì hai nơi lệch nhau — đã xảy ra hai lần: Zalo cá nhân thiếu bí mật
   * sidecar cho điền hết rồi 503 sau sáu giây, và đăng nhập Facebook thiếu
   * HTTPS chỉ hiện là một dòng "Lưu ý" trước khi 503 (bấm thật 25.12.2026). */
  let soMayChu = 0;
  const biChan = (k) => Array.isArray(k.chan) && k.chan.includes(p.ma);
  for (const k of dk.filter(biChan)) {
    chan.push(k.ly_do_chan || k.viec || `${k.ten} chưa sẵn sàng.`);
    if (k.sua_o === "may_chu") soMayChu += 1;
  }
  if (p.can_cong_khai) {
    const dc = dk.find((x) => /địa chỉ công khai/i.test(x.ten || ""));
    /* Đã chặn vì nó thì không nhắc lại lần nữa dưới dạng lưu ý. */
    if (dc && dc.muc !== "xanh" && !biChan(dc)) {
      luuY.push(`Địa chỉ công khai chưa sẵn sàng: ${dc.viec}`);
    }
  }
  if (p.luu_y) luuY.push(p.luu_y);
  /* Chỗ người dùng hay kẹt nhất ở ba kênh Meta không phải kỹ thuật mà là
   * KHÔNG BIẾT mình đang chờ ai. Nói rõ ngay lúc chọn kênh. */
  if (["facebook", "instagram", "whatsapp"].includes(p.ma) && !quaCong) {
    luuY.push("Dùng ứng dụng Meta do chính cửa hàng tạo thì nối và thử được ngay với tài khoản có "
      + "vai trò trong ứng dụng. Để nhận tin từ mọi khách, Meta có thể yêu cầu xét duyệt ứng dụng.");
  }
  /* `mayChu`: MỌI lý do chặn đều là việc của người quản trị máy chủ — khi ấy
   * đừng đẩy người dùng tới Thiết lập nền tảng, nơi không sửa được nó. */
  return { chan, luuY, quaCong, mayChu: chan.length > 0 && soMayChu === chan.length };
}

function knVeChonNenTang(dangChon = "") {
  /* Kênh "cần thiết lập" mà nhà cung cấp đã lo phần ứng dụng thì với chủ cửa
   * hàng nó là kênh nối ngay — xếp đúng chỗ người ta sẽ tìm. */
  const nhomCua = (p) => (p.nhom === "thiet_lap" && knKiemDieuKienNenTang(p.ma).quaCong ? "ngay" : p.nhom);
  return KN_NHOM_NEN_TANG.map((n) => {
    const the = KN_NEN_TANG_THEM.filter((p) => nhomCua(p) === n.ma).map((p) => {
      const { chan } = knKiemDieuKienNenTang(p.ma);
      return `<button type="button" class="kn-chon-the${dangChon === p.ma ? " is-chon" : ""}${chan.length ? " is-thieu" : ""}"
        data-kn-chon-nt="${esc(p.ma)}">
        <span class="kn-chon-the__dau">${srcBadge(p.ma)}<b>${esc(p.ten)}</b>${
          chan.length ? '<span class="tag tag--assist">Thiếu điều kiện</span>' : ""}</span>
        <span class="kn-chon-the__pt">${esc(p.phuong_thuc)}</span>
      </button>`;
    }).join("");
    return `<div class="kn-chon-nhom">
      <p class="kn-chon-nhom__ten"><b>${esc(n.ten)}</b><span>${esc(n.phu)}</span></p>
      <div class="kn-chon-ds">${the}</div>
    </div>`;
  }).join("");
}

function knVeO(t, macDinh = "", goiY = "") {
  const giaTri = typeof t.value === "function" ? t.value() : (t.value ?? macDinh);
  const mau = t.placeholder || goiY;
  return `<label class="field"><span>${esc(t.label)}</span>
    <input type="${esc(t.type || "text")}" name="${esc(t.name)}"${t.required ? " required" : ""}${
      mau ? ` placeholder="${esc(mau)}"` : ""}${t.maxlength ? ` maxlength="${t.maxlength}"` : ""
    } value="${esc(giaTri)}" autocomplete="${t.type === "password" ? "new-password" : "off"}">${
      t.hint ? `<small class="field__goiy">${esc(t.hint)}</small>` : ""}</label>`;
}

function knVeBuocNoi(ma) {
  const p = KN_NEN_TANG_THEM.find((x) => x.ma === ma);
  if (!p) return "";
  const { chan, luuY, mayChu } = knKiemDieuKienNenTang(ma);
  const dau = `<h3 class="kn-hop__ten kn-noi__ten" id="knThemTieuDe2">${srcBadge(p.ma)}<span>Nối ${esc(p.ten)}</span></h3>`;
  const buoc = `<ol class="kn-buoc">${p.buoc.map((b) => `<li>${esc(b)}</li>`).join("")}</ol>`;
  const nhac = luuY.map((c) => `<p class="kn-them-dk__luuy"><b>Lưu ý:</b> ${esc(c)}</p>`).join("");
  if (chan.length) {
    /* Thiếu điều kiện thì KHÔNG hiện ô nhập: điền xong mới biết không nối
     * được là bắt người ta làm việc thừa. Chỉ đúng một việc: đi khai cho đủ. */
    return `${dau}<div class="kn-them-dk">${
      chan.map((c) => `<p class="kn-them-dk__chan"><b>Chưa nối được:</b> ${esc(c)}</p>`).join("")}</div>
      ${mayChu
    ? `<p class="row__sub kn-noi__phu">Việc này làm trên máy chủ, không làm được từ màn hình này — nhờ người quản trị máy chủ. Xong thì mở lại cửa sổ này; các bước sau đó:</p>
      ${buoc}`
    : `<p class="row__sub kn-noi__phu">Khai xong ở mục Thiết lập nền tảng rồi quay lại đây — các bước sau đó:</p>
      ${buoc}
      <button type="button" class="btn btn--sm btn--primary" data-kn-mo-thiet-lap>Mở Thiết lập nền tảng</button>`}`;
  }
  const o = (p.truong || []).map((ten) =>
    knVeO(KN_O_NHAP[ten], ten === "ten" ? (p.ten_san || "") : "", ten === "ten" ? (p.ten_mau || "") : "")).join("");
  return `${dau}${buoc}${nhac ? `<div class="kn-them-dk">${nhac}</div>` : ""}${
    o ? `<div class="kn-noi__o${(p.truong || []).length > 3 ? " kn-noi__o--hai" : ""}">${o}</div>` : ""}`;
}

function knBaoLoiNoi(loi) {
  const o = $("#knThemLoi");
  if (!o) return;
  o.textContent = loi || "";
  o.hidden = !loi;
}

function knDauBuoc2(ma) {
  return `${ma}|${JSON.stringify(knKiemDieuKienNenTang(ma))}`;
}

function knVeHopThem() {
  const b1 = $("#knThemBuoc1");
  const b2 = $("#knThemBuoc2");
  if (!b1 || !b2) return;
  const p = KN_NEN_TANG_THEM.find((x) => x.ma === knNenTangChon);
  b1.hidden = Boolean(p);
  b2.hidden = !p;
  if (!p) {
    knBuoc2DaVe = "";
    const ds = $("#knThemDs");
    if (ds) ds.innerHTML = knVeChonNenTang();
    return;
  }
  knBuoc2DaVe = knDauBuoc2(p.ma);
  $("#knThemNoiDung").innerHTML = knVeBuocNoi(p.ma);
  knBaoLoiNoi("");
  const nut = $("#knThemTiepTuc");
  nut.textContent = p.nut;
  nut.disabled = false;
  nut.hidden = knKiemDieuKienNenTang(p.ma).chan.length > 0;
}

/* Vòng làm mới 6 giây đi vào đây, KHÔNG vào `knVeHopThem`. Gán lại `innerHTML`
 * của bước 2 mỗi 6 giây là xoá token người dùng đang gõ dở, xoá thông báo lỗi
 * vừa hiện, và sinh lại verify token — chuỗi họ chép sang Meta khác chuỗi đã
 * lưu. Bước 2 chỉ vẽ lại khi điều kiện THẬT SỰ đổi, và vẫn giữ thứ đã gõ. */
function knLamMoiHopThem() {
  const p = KN_NEN_TANG_THEM.find((x) => x.ma === knNenTangChon);
  if (!p) { knVeHopThem(); return; }
  if (knDauBuoc2(p.ma) === knBuoc2DaVe) return;
  const giu = {};
  for (const o of $$("#knThemNoiDung input")) giu[o.name] = o.value;
  const loi = ($("#knThemLoi") || {}).textContent || "";
  knVeHopThem();
  for (const o of $$("#knThemNoiDung input")) {
    if (o.name in giu) o.value = giu[o.name];
  }
  knBaoLoiNoi(loi);
}

function knNhoTaiKhoanDo(kenh, id) {
  knNoiDo = id || "";
  knNoiDoKenh = id ? kenh : "";
}

function knChonNenTang(ma) {
  /* Tài khoản dở chỉ còn nghĩa khi nó CÒN trong danh sách: người dùng đã xoá
   * nó ở ngoài thì sửa tiếp là PUT vào hư không. */
  const conDo = knNoiDo && (!Array.isArray(state.knTaiKhoan)
    || state.knTaiKhoan.some((t) => t.id === knNoiDo));
  if (!conDo || (ma && ma !== knNoiDoKenh)) knNhoTaiKhoanDo("", "");
  knNenTangChon = ma;
  knVeHopThem();
  setTimeout(() => {
    /* Ô đầu tiên CÒN TRỐNG: tên gợi nhớ đã điền sẵn, con trỏ nằm ở đó là
       người ta gõ đè token lên tên. */
    const dich = knNenTangChon
      ? ($$("#knThemNoiDung input").find((o) => !o.value) || $("#knThemNoiDung input")
        || $("#knThemNoiDung [data-kn-mo-thiet-lap]") || $("#knThemTiepTuc"))
      : $("#knThemDs [data-kn-chon-nt]");
    dich?.focus();
  }, 0);
}

function knMoHopThem() {
  const hop = $("#knThemHop");
  if (!hop) return;
  knChonPhan("kenh");
  hop.classList.remove("is-off");
  knChonNenTang("");
}

function knDongHopThem() {
  const hop = $("#knThemHop");
  if (!hop || hop.classList.contains("is-off")) return;
  hop.classList.add("is-off");
  $("#connection-add-toggle")?.focus();
}

$("#connection-add-toggle")?.addEventListener("click", () => knMoHopThem());
$("#knThemDong")?.addEventListener("click", () => knDongHopThem());
$("#knThemHuy")?.addEventListener("click", () => knDongHopThem());
$("#knThemLui")?.addEventListener("click", () => knChonNenTang(""));
$("#knThemHop")?.addEventListener("click", (e) => {
  if (e.target === e.currentTarget) { knDongHopThem(); return; }
  /* MỘT cú bấm vào thẻ là sang bước 2 — không còn "chọn rồi bấm Tiếp tục". */
  const b = e.target.closest("[data-kn-chon-nt]");
  if (b) { knChonNenTang(b.dataset.knChonNt); return; }
  if (e.target.closest("[data-kn-mo-thiet-lap]")) {
    knDongHopThem();
    const tl = $("#kn-dieukien");
    const gap = tl?.querySelector("details");
    if (gap) gap.open = true;
    tl?.scrollIntoView({ behavior: "smooth", block: "start" });
  }
});
/* Phím mũi tên đi giữa các thẻ; Enter/Space là bấm (nút thường, không cần mã). */
$("#knThemDs")?.addEventListener("keydown", (e) => {
  if (!["ArrowRight", "ArrowDown", "ArrowLeft", "ArrowUp"].includes(e.key)) return;
  const the = $$("#knThemDs [data-kn-chon-nt]");
  const i = the.indexOf(document.activeElement);
  if (i < 0) return;
  e.preventDefault();
  const buoc = (e.key === "ArrowRight" || e.key === "ArrowDown") ? 1 : the.length - 1;
  the[(i + buoc) % the.length].focus();
});
/* Màn hình chưa có kênh nào tự đặt một nút bắt đầu ở giữa (18a). */
document.addEventListener("click", (e) => {
  if (e.target.closest?.("[data-kn-mo-them]")) knMoHopThem();
});

$("#kn-nhap-tay-mo")?.addEventListener("click", () => {
  $("#knThemHop")?.classList.add("is-off");
  const f = $("#connection-create");
  if (!f) return;
  f.classList.remove("is-hidden");
  f.scrollIntoView({ behavior: "smooth", block: "start" });
});
$("#kn-form-dong")?.addEventListener("click", () => {
  $("#connection-create")?.classList.add("is-hidden");
});

/* Bí mật ký phiên của widget: máy sinh, người không phải nghĩ ra chuỗi 32
   ký tự (form cũ bắt tự đặt — người ta gõ "123456" cho xong). */
function knBiMat() {
  const b = new Uint8Array(32);
  crypto.getRandomValues(b);
  return btoa(String.fromCharCode(...b)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function knGocWebsite(nhap) {
  /* Chỉ lấy GỐC (scheme + tên miền + cổng): máy chủ so Origin của trình
     duyệt, mà Origin không bao giờ mang đường dẫn. Dán cả "…/san-pham" mà
     lưu nguyên thì không phiên nào khớp. */
  let s = String(nhap || "").trim();
  if (s && !/^https?:\/\//i.test(s)) s = "https://" + s;
  let u;
  try { u = new URL(s); } catch { return ""; }
  /* `new URL()` nhận gần như mọi thứ: "khongcothat" thành https://khongcothat,
     và trình duyệt đổi dấu cách thành %20 thay vì báo lỗi. Kênh tạo từ chuỗi
     ấy bật xanh "Hoạt động" mà không website nào khớp được Origin (bấm thật
     25.12.2026). Chỉ nhận tên miền có dấu chấm, `localhost`, hoặc địa chỉ IP
     — máy chủ kiểm lại y như vậy (`_kiem_goc_webchat`). */
  const may = u.hostname.replace(/^\[|\]$/g, "");
  const laIp = /^\d{1,3}(\.\d{1,3}){3}$/.test(may) || may.includes(":");
  const nhan = may.split(".");
  const laTenMien = nhan.length >= 2 && !/^\d+$/.test(nhan[nhan.length - 1])
    && nhan.every((n) => /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$/.test(n));
  return (may === "localhost" || laIp || laTenMien) ? u.origin : "";
}

/* Mã nhúng lấy `widget.js` từ ĐỊA CHỈ CÔNG KHAI của hệ thống. Địa chỉ ấy còn
 * là địa chỉ nội bộ (mặc định xuất xưởng: http://host.docker.internal:8000)
 * hoặc không có HTTPS thì khách ngoài mạng không tải được tệp — trang HTTPS
 * còn chặn hẳn script HTTP. Khung chat không hiện và KHÔNG lỗi nào báo cho
 * chủ cửa hàng, nên phải nói ngay cạnh mã nhúng. Trả "" khi dùng được. */
function knCanhBaoGocNhung(goc) {
  let u = null;
  try { u = new URL(String(goc || "")); } catch { /* rỗng / không đọc được: coi như chưa khai */ }
  const may = u ? u.hostname.replace(/^\[|\]$/g, "") : "";
  const noiBo = !u || may === "localhost" || may === "host.docker.internal" || may.endsWith(".local")
    || !may.includes(".") || may.includes(":")
    || /^(127\.|10\.|192\.168\.|169\.254\.|172\.(1[6-9]|2\d|3[01])\.)/.test(may);
  if (u && u.protocol === "https:" && !noiBo) return "";
  return `Mã nhúng đang lấy khung chat từ ${goc || "một địa chỉ chưa khai"} — địa chỉ ${
    noiBo ? "nội bộ" : "không có HTTPS"}. Khách ngoài mạng này không tải được: khung chat sẽ KHÔNG hiện `
    + "trên website và không có lỗi nào báo. Khai Địa chỉ công khai (HTTPS) ở Thiết lập nền tảng, "
    + "rồi đổi địa chỉ trong dòng mã nhúng cho khớp.";
}

/* Khối kết quả sau khi nối: thứ người dùng phải mang đi dán ở NƠI KHÁC (mã
 * nhúng, địa chỉ webhook). Nằm lại trên trang tới khi họ tự đóng — toast biến
 * mất sau vài giây thì không kịp chép. */
function knHienKetQua(html, chep = {}) {
  const o = $("#kn-ketqua");
  if (!o) return;
  o.innerHTML = `<section class="panel kn-ma-panel">${html}
      <button type="button" class="btn btn--sm btn--ghost" data-kn-kq-dong>Đóng</button>
    </section>`;
  o.onclick = async (e) => {
    if (e.target.closest("[data-kn-kq-dong]")) { o.innerHTML = ""; return; }
    const b = e.target.closest("[data-kn-chep]");
    if (!b) return;
    try { await navigator.clipboard.writeText(chep[b.dataset.knChep] || ""); toast("Đã sao chép."); }
    catch { toast("Trình duyệt chặn sao chép — bôi đen rồi Ctrl+C.", true); }
  };
  o.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

async function knNoiWebsite(d) {
  const goc = knGocWebsite(d.web);
  if (!goc) return { ok: false, tin: "Địa chỉ website không hợp lệ — ví dụ đúng: https://tencuahang.vn" };
  const tk = await api("/channel-accounts", { method: "POST", body: JSON.stringify({
    channel: "webchat", display_name: d.ten,
    capabilities: { send_text: true, receive_message: true }, metadata: {},
    credentials: { widget_secret: knBiMat(), allowed_origins: [goc] },
  }) });
  await api(`/channel-accounts/${tk.id}/enable`, { method: "POST" });
  const ma = `<script src="${goc_cong_khai()}/widget.js" data-account-id="${tk.id}"></script>`;
  const canh = knCanhBaoGocNhung(goc_cong_khai());
  knHienKetQua(`<div class="kn-ma">
        <code id="kn-ma-nhung">${esc(ma)}</code>
        <button type="button" class="btn btn--sm btn--primary" data-kn-chep="ma">Sao chép</button>
      </div>
      <p class="row__sub">Dán đoạn này vào cuối trang của <b>${esc(goc)}</b> (trước thẻ &lt;/body&gt;).
        Khách mở website sẽ thấy khung chat; tin vào hộp thư chung.</p>${canh
    ? `<div class="kn-them-dk"><p class="kn-them-dk__chan"><b>Chưa dùng được với khách thật:</b> ${esc(canh)}</p></div>` : ""}`, { ma });
  return { ok: true, id: tk.id, tin: canh
    ? "Đã tạo kênh website, nhưng mã nhúng CHƯA dùng được với khách ngoài — xem cảnh báo cạnh mã nhúng."
    : "Đã tạo kênh website. Mã nhúng nằm ngay phía trên danh sách." };
}

async function knNoiZaloCaNhan(d) {
  const tk = await api("/channel-accounts", { method: "POST", body: JSON.stringify({
    channel: "zalo_personal", display_name: d.ten,
    capabilities: { send_text: true, receive_message: true }, metadata: {}, credentials: {},
  }) });
  /* Mã QR hiện SAU khi cửa sổ này đóng — hai hộp chồng nhau là hộp QR bị che. */
  return { ok: true, id: tk.id, sau: () => quetQR(tk.id) };
}

/* Kiểm tra ngay sau khi lưu token: không có bước này thì token dán sai chỉ lộ
 * ra khi khách đã nhắn mà không ai nhận được. */
async function knKiemTelegram(id) {
  const kq = await api(`/channel-accounts/${id}/verify`, { method: "POST" });
  /* Tên bot đi vào một đường link: chỉ nhận đúng bảng chữ Telegram cho phép. */
  const tho = String((kq.detail && kq.detail.username) || "");
  const username = /^[A-Za-z0-9_]{3,64}$/.test(tho) ? tho : "";
  const ten = username ? `@${username}` : "bot";
  return { ok: Boolean(kq.ok), id, username,
    tin: kq.ok ? `Đã nối ${ten}. Khách nhắn cho bot là tin vào hộp thư ngay.`
      : `Chưa nối được: ${lyDoKetNoi(kq)}` };
}

async function knNoiTelegram(d, idCu = "") {
  const credentials = { bot_token: String(d.bot_token || "").trim() };
  let id = idCu;
  if (id) {
    await api(`/channel-accounts/${id}/credentials`, { method: "PUT", body: JSON.stringify({ credentials }) });
  } else {
    const tk = await api("/channel-accounts", { method: "POST", body: JSON.stringify({
      channel: "telegram", display_name: d.ten,
      capabilities: { send_text: true, receive_message: true }, metadata: {}, credentials,
    }) });
    id = tk.id;
  }
  return knKiemTelegram(id);
}

async function knDoiTokenTelegram(id) {
  const d = await hoiHop({
    tieu_de: "Dán bot token mới",
    phu: "Dùng khi token cũ bị thu hồi hoặc dán nhầm. Hội thoại và lịch sử giữ nguyên.",
    truong: [KN_O_TOKEN_TELEGRAM],
    nut: "Lưu và kiểm tra",
  });
  if (!d) return;
  await api(`/channel-accounts/${id}/credentials`, { method: "PUT", body: JSON.stringify({
    credentials: { bot_token: String(d.bot_token || "").trim() },
  }) });
  const kq = await knKiemTelegram(id);
  toast(kq.tin, !kq.ok);
  await loadSucKhoeKenh();
  await loadKetNoi();
}

/* WhatsApp nối bằng token DÁN TAY, và token tạm thời chỉ sống khoảng một
 * ngày. Trước đây tài khoản hỏng vì token chỉ có nút "Đăng nhập Facebook" —
 * đường cấp token cho Trang, không cấp cho WhatsApp: bấm xong vẫn đỏ, không
 * còn gì khác để thử ngoài xoá tài khoản (bấm thật 25.12.2026). */
async function knDoiKhoaWhatsApp(id) {
  const d = await hoiHop({
    tieu_de: "Dán lại access token WhatsApp",
    phu: "Dùng khi Meta không còn nhận token cũ. Số điện thoại, webhook, hội thoại và lịch sử giữ nguyên.",
    truong: [
      { ...KN_O_NHAP.access_token },
      { name: "app_secret", label: "App secret (chỉ điền khi đã đổi)", type: "password", required: false,
        hint: "Để trống = giữ App secret đang lưu." },
    ],
    nut: "Lưu và kiểm tra",
  });
  if (!d) return;
  const credentials = { access_token: String(d.access_token || "").trim() };
  const biMat = String(d.app_secret || "").trim();
  if (biMat) credentials.app_secret = biMat;
  /* `giu_phan_con_lai`: lưu khoá là THAY cả bộ. Không xin giữ thì dán mỗi
   * access token là xoá App secret và verify token — webhook của Meta từ đó
   * sai chữ ký, tin khách bị từ chối im lặng trong khi tài khoản vừa xanh. */
  await api(`/channel-accounts/${id}/credentials`, { method: "PUT",
    body: JSON.stringify({ credentials, giu_phan_con_lai: true }) });
  /* `/verify` trả 200 kèm `{ok:false}` khi Meta từ chối — đọc `ok`, không thì xanh giả. */
  const kq = await api(`/channel-accounts/${id}/verify`, { method: "POST" });
  toast(kq && kq.ok ? "Meta đã nhận token mới — WhatsApp hoạt động lại."
    : `Đã lưu nhưng Meta chưa nhận: ${lyDoKetNoi(kq || {})}`, !(kq && kq.ok));
  await loadSucKhoeKenh();
  await loadKetNoi();
}

async function knNoiWhatsApp(d, idCu = "") {
  const so = String(d.external_account_id || "").trim();
  const credentials = { access_token: d.access_token, app_secret: d.app_secret, verify_token: d.verify_token };
  let id = idCu;
  if (id) {
    /* Sửa lại sau lần kiểm hỏng: adapter đọc `phone_number_id` trong khoá
     * trước, nên gõ nhầm cả Phone number ID cũng sửa được ở đây. */
    await api(`/channel-accounts/${id}/credentials`, { method: "PUT",
      body: JSON.stringify({ credentials: { ...credentials, phone_number_id: so } }) });
  } else {
    const tk = await api("/channel-accounts", { method: "POST", body: JSON.stringify({
      channel: "whatsapp", display_name: d.ten, external_account_id: so,
      capabilities: { send_text: true, receive_message: true }, metadata: {}, credentials,
    }) });
    id = tk.id;
  }
  /* `/verify` trả 200 kèm `{ok:false}` khi Meta từ chối — đọc `ok`, không thì xanh giả. */
  const kq = await api(`/channel-accounts/${id}/verify`, { method: "POST" });
  return { ok: Boolean(kq && kq.ok), id,
    tin: kq && kq.ok ? "Đã lưu và Meta nhận token. Còn một bước: khai webhook bên Meta (hướng dẫn ở phía trên danh sách)."
      : `Đã lưu nhưng Meta chưa nhận: ${lyDoKetNoi(kq || {})}` };
}

function knHienWebhookWhatsApp(verifyToken) {
  const url = `${goc_cong_khai()}/webhook/native/meta`;
  knHienKetQua(`<p class="row__sub"><b>Bước cuối cho WhatsApp:</b> Meta App Dashboard → WhatsApp → Configuration →
        Webhook → Edit, dán hai giá trị dưới đây, rồi đăng ký (Subscribe) trường <b>messages</b>.
        Chưa làm bước này thì gửi được nhưng tin khách không vào.</p>
      <div class="kn-ma"><code>${esc(url)}</code>
        <button type="button" class="btn btn--sm btn--primary" data-kn-chep="url">Chép Callback URL</button></div>
      <div class="kn-ma"><code>${esc(verifyToken)}</code>
        <button type="button" class="btn btn--sm" data-kn-chep="vt">Chép Verify token</button></div>`,
    { url, vt: verifyToken });
}

/* Trả `{ ok, id?, tin?, sau? }`. `ok: false` = chưa xong, cửa sổ ở lại cho sửa. */
async function knBatDauKetNoi(kenh, d = {}, idCu = "") {
  const { chan } = knKiemDieuKienNenTang(kenh);
  if (chan.length) return { ok: false, tin: chan[0] };
  /* CHỜ kết quả thật của bước mở đăng nhập. Bản trước bấm hộ một nút ẩn rồi
   * trả `ok: true` ngay: cửa sổ này tự đóng, và lỗi của máy chủ ("địa chỉ
   * công khai không trả lời") chỉ kịp hiện trong một toast vài giây. KHÔNG
   * await gì trước hai dòng này — cửa sổ đăng nhập phải mở ngay trong cú bấm. */
  if (kenh === "facebook" || kenh === "instagram" || kenh === "meta") return knBatDauOAuth("meta");
  if (kenh === "zalo_oa") return knBatDauOAuth("zalo_oa");
  if (kenh === "webchat") return knNoiWebsite(d);
  if (kenh === "zalo_personal") return knNoiZaloCaNhan(d);
  if (kenh === "telegram") {
    const kq = await knNoiTelegram(d, idCu);
    /* "Đã nối" mới là token đúng. Tự nhắn một tin rồi thấy nó vào hộp thư mới
       là lúc người dùng tin kênh chạy — đưa luôn đường mở bot. */
    if (kq.ok && kq.username) {
      knHienKetQua(`<p class="row__sub"><b>Đã nối @${esc(kq.username)}.</b> Nhắn thử một tin cho bot —
          vài giây sau tin hiện ở mục Hội thoại.</p>
        <div class="kn-ma"><a class="btn btn--sm btn--primary" href="https://t.me/${esc(kq.username)}"
          target="_blank" rel="noopener noreferrer">Mở bot trên Telegram</a></div>`);
    }
    return kq;
  }
  if (kenh === "whatsapp") {
    const kq = await knNoiWhatsApp(d, idCu);
    if (kq.ok) knHienWebhookWhatsApp(d.verify_token);
    return kq;
  }
  return { ok: false, tin: "Kênh này chưa nối được từ đây." };
}

$("#knThemForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const kenh = knNenTangChon;
  const nut = $("#knThemTiepTuc");
  if (!kenh || !nut || nut.disabled) return;
  const d = {};
  for (const [k, v] of new FormData(e.target)) d[k] = String(v ?? "").trim();
  const nhan = nut.textContent;
  nut.disabled = true;
  nut.textContent = "Đang nối…";
  knBaoLoiNoi("");
  let sau = null;
  try {
    const kq = await knBatDauKetNoi(kenh, d, knNoiDo);
    if (kq.ok === false) {
      /* Ở LẠI cửa sổ: đóng là mất hết thứ vừa gõ. Nhớ tài khoản đã tạo để lần
         bấm sau sửa chính nó. */
      knNhoTaiKhoanDo(kenh, kq.id || knNoiDo);
      knBaoLoiNoi(kq.tin || "Chưa nối được.");
    } else {
      knNhoTaiKhoanDo("", "");
      if (kq.tin) toast(kq.tin);
      sau = kq.sau || null;
      knDongHopThem();
    }
  } catch (err) {
    knBaoLoiNoi(err.message);
  } finally {
    nut.disabled = false;
    nut.textContent = nhan;
  }
  try {
    if (sau) await sau();
    await loadSucKhoeKenh();
    await loadKetNoi();
  } catch (err) {
    toast(err.message, true);
  }
});

document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if ($("#congHoi") && !$("#congHoi").classList.contains("is-off")) return;
  if ($("#knThemHop") && !$("#knThemHop").classList.contains("is-off")) {
    knDongHopThem();
  }
});

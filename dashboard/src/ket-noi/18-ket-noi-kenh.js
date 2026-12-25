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

const KN_DK_NHAN = { xanh: "Sẵn sàng", vang: "Chưa cấu hình", do: "Cần kiểm tra" };

function knVeThietLapNenTang(dieuKien) {
  const ds = dieuKien || [];
  const dat = ds.filter((k) => k.muc === "xanh").length;
  const dongHtml = ds.map((k) => `<div class="kn-dk">
      <span class="kn-cham kn-cham--${esc(k.muc)}" aria-hidden="true"></span>
      <span class="kn-dk__ten"><b>${esc(k.ten)}</b>
        <span class="tag tag--${k.muc === "xanh" ? "auto" : (k.muc === "do" ? "halt" : "assist")}">${esc(KN_DK_NHAN[k.muc] || k.muc)}</span></span>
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
        <span class="tag tag--${k.muc === "xanh" ? "auto" : (k.muc === "do" ? "halt" : "assist")}">${esc(KN_DK_NHAN[k.muc] || k.muc)}</span></span>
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
    <span class="knh-tt knh-tt--${esc(k.canh_bao ? "canh-bao" : k.trang_thai)}">${esc(k.canh_bao ? "Cần để ý" : k.nhan_trang_thai)}</span>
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
    knVeHopThem();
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
    if (lam === "dang_nhap_meta") { $("#btn-oauth-meta")?.click(); return; }
    if (lam === "quet_qr") { await quetQR(id); return; }
    if (lam === "doi_token") { await knDoiTokenTelegram(id); return; }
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

/* ---------------- Cửa sổ "+ Thêm tài khoản" — 7 kênh native (KN-01) ----------------
 * Gộp ba điểm bắt đầu cũ ("Thêm tài khoản", "Nối kênh mới", "Kênh chưa kết nối")
 * thành một cửa sổ chọn nền tảng duy nhất; chọn xong chuyển sang đúng luồng QR,
 * OAuth, Token hoặc Web chat sẵn có, không cho bỏ qua điều kiện kết nối. */
const KN_NEN_TANG_THEM = [
  { ma: "zalo_personal", ten: "Zalo cá nhân", phuong_thuc: "Quét mã QR bằng ứng dụng Zalo",
    luu_y: "Kênh không chính thức — Zalo có thể hạn chế tài khoản." },
  { ma: "zalo_oa", ten: "Zalo OA", phuong_thuc: "Đăng nhập & cấp quyền qua Zalo (OAuth)", can: "zalo_oa", can_cong_khai: true },
  { ma: "facebook", ten: "Facebook", phuong_thuc: "Đăng nhập Facebook, chọn Trang (OAuth)", can: "meta", can_cong_khai: true },
  { ma: "instagram", ten: "Instagram", phuong_thuc: "Đăng nhập Facebook, chọn Trang liên kết Instagram Business", can: "meta", can_cong_khai: true },
  { ma: "whatsapp", ten: "WhatsApp", phuong_thuc: "Nhập Phone number ID và Access token từ Meta", can_cong_khai: true },
  { ma: "webchat", ten: "Web chat", phuong_thuc: "Nhập địa chỉ website, nhận mã nhúng khung chat" },
  /* Kênh duy nhất nối xong trong một phút mà không phụ thuộc ai: không xét
   * duyệt ứng dụng, không cần địa chỉ công khai (hệ thống tự kéo tin về). */
  { ma: "telegram", ten: "Telegram", phuong_thuc: "Tạo bot ở @BotFather, dán bot token — dùng được ngay, không chờ xét duyệt" },
];


let knNenTangChon = "";

function knKiemDieuKienNenTang(ma) {
  const p = KN_NEN_TANG_THEM.find((x) => x.ma === ma);
  if (!p) return { chan: [], luuY: [] };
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
  if (p.can_cong_khai) {
    const dc = dk.find((x) => /địa chỉ công khai/i.test(x.ten || ""));
    if (dc && dc.muc !== "xanh") {
      luuY.push(`Địa chỉ công khai chưa sẵn sàng: ${dc.viec}`);
    }
  }
  if (p.luu_y) luuY.push(p.luu_y);
  /* Chỗ người dùng hay kẹt nhất ở ba kênh Meta không phải kỹ thuật mà là
   * KHÔNG BIẾT mình đang chờ ai. Nói rõ ngay lúc chọn kênh. */
  if (["facebook", "instagram", "whatsapp"].includes(p.ma)) {
    luuY.push("Dùng ứng dụng Meta do chính cửa hàng tạo thì nối và thử được ngay với tài khoản có "
      + "vai trò trong ứng dụng. Để nhận tin từ mọi khách, Meta có thể yêu cầu xét duyệt ứng dụng.");
  }
  return { chan, luuY };
}

function knVeChonNenTang(dangChon = "") {
  return KN_NEN_TANG_THEM.map((p) => {
    const { chan } = knKiemDieuKienNenTang(p.ma);
    const chon = dangChon === p.ma;
    return `<button type="button" role="radio" class="kn-chon-the${chon ? " is-chon" : ""}${chan.length ? " is-thieu" : ""}"
      data-kn-chon-nt="${esc(p.ma)}" aria-checked="${chon ? "true" : "false"}">
      <span class="kn-chon-the__dau">${srcBadge(p.ma)}<b>${esc(p.ten)}</b>${
        chan.length ? '<span class="tag tag--assist">Thiếu điều kiện</span>' : ""}</span>
      <span class="kn-chon-the__pt">${esc(p.phuong_thuc)}</span>
    </button>`;
  }).join("");
}

function knVeHopThem() {
  const ds = $("#knThemDs");
  if (ds) ds.innerHTML = knVeChonNenTang(knNenTangChon);
  const dkBox = $("#knThemDieuKien");
  const nut = $("#knThemTiepTuc");
  if (!knNenTangChon) {
    if (dkBox) { dkBox.innerHTML = ""; dkBox.hidden = true; }
    if (nut) nut.disabled = true;
    return;
  }
  const { chan, luuY } = knKiemDieuKienNenTang(knNenTangChon);
  const dong = [
    ...chan.map((c) => `<p class="kn-them-dk__chan"><b>Chưa đủ điều kiện kết nối:</b> ${esc(c)}</p>`),
    ...luuY.map((c) => `<p class="kn-them-dk__luuy"><b>Lưu ý:</b> ${esc(c)}</p>`),
  ];
  if (dkBox) {
    dkBox.innerHTML = dong.join("");
    dkBox.hidden = !dong.length;
  }
  if (nut) nut.disabled = chan.length > 0;
}

function knMoHopThem() {
  const hop = $("#knThemHop");
  if (!hop) return;
  knChonPhan("kenh");
  knNenTangChon = "";
  knVeHopThem();
  hop.classList.remove("is-off");
  setTimeout(() => hop.querySelector("[data-kn-chon-nt]")?.focus(), 0);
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
$("#knThemHop")?.addEventListener("click", (e) => {
  if (e.target === e.currentTarget) { knDongHopThem(); return; }
  const b = e.target.closest("[data-kn-chon-nt]");
  if (b) {
    knNenTangChon = b.dataset.knChonNt;
    knVeHopThem();
    $(`#knThemDs [data-kn-chon-nt="${knNenTangChon}"]`)?.focus();
  }
});
$("#knThemDs")?.addEventListener("keydown", (e) => {
  if (!["ArrowRight", "ArrowDown", "ArrowLeft", "ArrowUp"].includes(e.key)) return;
  e.preventDefault();
  const ds = KN_NEN_TANG_THEM.map((p) => p.ma);
  const idx = Math.max(0, ds.indexOf(knNenTangChon));
  const buoc = (e.key === "ArrowRight" || e.key === "ArrowDown") ? 1 : ds.length - 1;
  knNenTangChon = ds[(idx + buoc) % ds.length];
  knVeHopThem();
  $(`#knThemDs [data-kn-chon-nt="${knNenTangChon}"]`)?.focus();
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
  try { return new URL(s).origin; } catch { return ""; }
}

async function knNoiWebsite() {
  const d = await hoiHop({
    tieu_de: "Nối chat trên website",
    phu: "Khung chat chỉ mở được trên đúng website này.",
    truong: [
      { name: "ten", label: "Tên kênh", required: true, maxlength: 120, value: "Website BLANICA" },
      { name: "web", label: "Địa chỉ website", required: true, placeholder: "https://blanica.vn",
        hint: "trang chủ là đủ" },
    ],
    nut: "Tạo kênh",
  });
  if (!d) return;
  const goc = knGocWebsite(d.web);
  if (!goc) { toast("Địa chỉ website không hợp lệ.", true); return; }
  const tk = await api("/channel-accounts", { method: "POST", body: JSON.stringify({
    channel: "webchat", display_name: d.ten,
    capabilities: { send_text: true, receive_message: true }, metadata: {},
    credentials: { widget_secret: knBiMat(), allowed_origins: [goc] },
  }) });
  await api(`/channel-accounts/${tk.id}/enable`, { method: "POST" });
  const ma = `<script src="${goc_cong_khai()}/widget.js" data-account-id="${tk.id}"></script>`;
  $("#kn-ketqua").innerHTML = `<section class="panel kn-ma-panel">
      <div class="kn-ma">
        <code id="kn-ma-nhung">${esc(ma)}</code>
        <button type="button" class="btn btn--sm btn--primary" id="kn-chep">Sao chép</button>
        <button type="button" class="btn btn--sm btn--ghost" id="kn-ma-dong" aria-label="Đóng mã nhúng">Đóng</button>
      </div>
      <p class="row__sub">Dán đoạn này vào cuối trang của <b>${esc(goc)}</b> (trước thẻ &lt;/body&gt;).
        Khách mở website sẽ thấy khung chat; tin vào hộp thư chung.</p>
    </section>`;
  $("#kn-chep").addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(ma); toast("Đã sao chép mã nhúng."); }
    catch { toast("Trình duyệt chặn sao chép — bôi đen đoạn mã rồi Ctrl+C.", true); }
  });
  $("#kn-ma-dong")?.addEventListener("click", () => { $("#kn-ketqua").innerHTML = ""; });
  toast("Đã tạo kênh website.");
}

async function knNoiZaloCaNhan() {
  const d = await hoiHop({
    tieu_de: "Nối Zalo cá nhân",
    phu: "Không chính thức — Zalo có thể khoá nick. Kênh bền lâu dài là Zalo OA.",
    truong: [{ name: "ten", label: "Tên gợi nhớ", required: true, maxlength: 120, placeholder: "Zalo shop — Lan" }],
    nut: "Tạo và quét QR",
  });
  if (!d) return;
  const tk = await api("/channel-accounts", { method: "POST", body: JSON.stringify({
    channel: "zalo_personal", display_name: d.ten,
    capabilities: { send_text: true, receive_message: true }, metadata: {}, credentials: {},
  }) });
  await quetQR(tk.id);
}

/* Ô nhập bot token dùng chung cho nối mới và dán token mới. */
const KN_O_TOKEN_TELEGRAM = {
  name: "bot_token", label: "Bot token", type: "password", required: true, maxlength: 200,
  placeholder: "123456789:AA…",
  hint: "Mở Telegram → nhắn @BotFather → /newbot (bot mới) hoặc /mybots → API Token (bot đã có)",
};

/* Kiểm tra ngay sau khi lưu token: không có bước này thì token dán sai chỉ lộ
 * ra khi khách đã nhắn mà không ai nhận được. */
async function knKiemTelegram(id) {
  const kq = await api(`/channel-accounts/${id}/verify`, { method: "POST" });
  const ten = kq.detail && kq.detail.username ? `@${kq.detail.username}` : "bot";
  toast(kq.ok ? `Đã nối ${ten}. Khách nhắn cho bot là tin vào hộp thư ngay.`
    : `Đã lưu nhưng chưa nối được: ${lyDoKetNoi(kq)}`, !kq.ok);
  return kq.ok;
}

async function knNoiTelegram() {
  const d = await hoiHop({
    tieu_de: "Nối Telegram",
    phu: "Không cần xét duyệt và không cần địa chỉ công khai — hệ thống tự kéo tin về từ Telegram.",
    truong: [
      { name: "ten", label: "Tên gợi nhớ", required: true, maxlength: 120, placeholder: "Telegram CSKH" },
      KN_O_TOKEN_TELEGRAM,
    ],
    nut: "Nối bot",
  });
  if (!d) return;
  const tk = await api("/channel-accounts", { method: "POST", body: JSON.stringify({
    channel: "telegram", display_name: d.ten,
    capabilities: { send_text: true, receive_message: true }, metadata: {},
    credentials: { bot_token: String(d.bot_token || "").trim() },
  }) });
  await knKiemTelegram(tk.id);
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
  await knKiemTelegram(id);
  await loadSucKhoeKenh();
  await loadKetNoi();
}

async function knBatDauKetNoi(kenh) {
  const { chan } = knKiemDieuKienNenTang(kenh);
  if (chan.length) {
    toast(chan[0], true);
    return;
  }
  if (kenh === "facebook" || kenh === "instagram" || kenh === "meta") {
    $("#btn-oauth-meta")?.click();
    return;
  }
  if (kenh === "zalo_oa") {
    $("#btn-oauth-zalo-oa")?.click();
    return;
  }
  if (kenh === "webchat") {
    await knNoiWebsite();
  } else if (kenh === "zalo_personal") {
    await knNoiZaloCaNhan();
  } else if (kenh === "telegram") {
    await knNoiTelegram();
  } else if (kenh === "whatsapp") {
    $("#connection-create")?.classList.remove("is-hidden");
    const chon = $('#connectionform [name="channel"]');
    if (chon) {
      chon.value = "whatsapp";
      veFormKenh("whatsapp");
      $("#nhap-tay")?.setAttribute("open", "");
      chon.scrollIntoView({ behavior: "smooth", block: "center" });
    }
    return;
  }
  await loadSucKhoeKenh();
  await loadKetNoi();
}

$("#knThemTiepTuc")?.addEventListener("click", async () => {
  if (!knNenTangChon) return;
  const { chan } = knKiemDieuKienNenTang(knNenTangChon);
  if (chan.length) { toast(chan[0], true); return; }
  const kenh = knNenTangChon;
  $("#knThemHop")?.classList.add("is-off");
  try {
    await knBatDauKetNoi(kenh);
  } catch (e) {
    toast(e.message, true);
  }
});

document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if ($("#congHoi") && !$("#congHoi").classList.contains("is-off")) return;
  if ($("#knThemHop") && !$("#knThemHop").classList.contains("is-off")) {
    knDongHopThem();
  }
});
